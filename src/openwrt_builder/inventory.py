"""Check requested capabilities against the installed image, including upstream defaults."""

import re
import shlex
import stat
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryDirectory

from .diagnostics import Diagnostic, ValidationFailure
from .models import OverlayFile, ResolvedDevice, Services, Validation
from .upstream import digest


def check_capabilities(installed: dict[str, str], validation: Validation) -> None:
    if "mbedtls-stream" in validation.checks and not any(
        re.fullmatch("libustream-mbedtls[0-9]*", name) for name in installed
    ):
        raise ValueError("Missing mbedTLS stream provider")
    if "full-wpad" in validation.checks:
        providers = {p for p in installed if p == "wpad" or p.startswith("wpad-")}
        if (
            providers != {"wpad-mbedtls"}
            or installed.get("hostapd-common") != installed["wpad-mbedtls"]
        ):
            raise ValueError("Expected one matching full mbedTLS wpad provider")
    missing = set(validation.required_packages) - installed.keys()
    if missing:
        raise ValidationFailure(
            Diagnostic.CAPABILITIES, f"Missing image capabilities: {sorted(missing)}"
        )


def resolve_target(root: Path, path: Path, *, follow_links: bool = True) -> Path | None:
    """Resolve firmware paths without following links into the build host."""
    pending = list(path.relative_to(root).parts)
    current = root
    links = 0
    try:
        if root.is_symlink() or not root.is_dir():
            return None
        while pending:
            part = pending.pop(0)
            if part == "..":
                if current == root:
                    return None
                current = current.parent
                continue
            entry = current / part
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode):
                links += 1
                if not follow_links or links > 40:
                    return None
                link = entry.readlink()
                if link.is_absolute():
                    current = root
                    link = link.relative_to(link.anchor)
                pending[:0] = link.parts
            elif stat.S_ISDIR(info.st_mode) or not pending:
                current = entry
            else:
                return None
    except OSError:
        return None
    return current


def executable_file(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0 and bool(info.st_mode & 0o111)


def uci_directives(config: str, service: str):
    for line in config.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";")
        lexer.whitespace_split = True
        tokens = list(lexer)
        if any(set(token) == {";"} for token in tokens):
            raise ValueError(f"Expected one {service} directive per line")
        if tokens:
            yield tokens


def check_travelmate(config: str) -> None:
    """Accept only an unambiguous disabled setting in the named global section."""
    in_global = seen_global = False
    settings = []
    for tokens in uci_directives(config, "Travelmate"):
        if tokens[0] == "config":
            in_global = tokens[2:] == ["global"]
            if in_global:
                if seen_global or tokens[1] != "travelmate":
                    raise ValueError("Invalid or duplicate Travelmate global section")
                seen_global = True
        elif in_global and tokens[1:2] == ["trm_enabled"]:
            settings.append(tokens)
    if settings != [["option", "trm_enabled", "0"]]:
        raise ValueError("Travelmate must have exactly one disabled global setting")


def check_sqm(config: str) -> None:
    """Verify the shipped SQM queues with no active or ambiguous setting."""
    queues: list[list[list[str]]] = []
    queue = None
    for tokens in uci_directives(config, "SQM"):
        if tokens[0] == "config":
            queue = [] if tokens[1:2] == ["queue"] else None
            if queue is not None:
                queues.append(queue)
        elif queue is not None and tokens[1:2] == ["enabled"]:
            queue.append(tokens)
    if not queues or any(queue != [["option", "enabled", "0"]] for queue in queues):
        raise ValueError("Every shipped SQM queue must have exactly one disabled setting")


def check_root(root: Path, services: Services, validation: Validation) -> dict:
    init_dir = root / "etc/init.d"
    if resolve_target(root, init_dir, follow_links=False) != init_dir or not init_dir.is_dir():
        raise ValueError("Missing prepared root filesystem")
    rc_dir = root / "etc/rc.d"
    if rc_dir.is_symlink():
        raise ValueError("Unsafe service startup directory")
    try:
        startup = list(rc_dir.iterdir())
    except FileNotFoundError:
        startup = []
    for service in services.disabled:
        if not executable_file(resolve_target(root, init_dir / service)) or any(
            fnmatchcase(link.name, f"S[0-9][0-9]{service}") for link in startup
        ):
            raise ValidationFailure(
                Diagnostic.DISABLED_SERVICE,
                f"Missing or unexpectedly enabled service: {service}",
            )
    for service in services.enabled:
        expected = init_dir / service
        links = [link for link in startup if fnmatchcase(link.name, f"S[0-9][0-9]{service}")]
        if (
            not executable_file(expected)
            or not links
            or not all(
                link.is_symlink() and resolve_target(root, link) == expected for link in links
            )
        ):
            if service == "zram":
                raise ValueError("Missing ZRAM startup link")
            raise ValueError(f"Missing startup link: {service}")
    for command in validation.required_commands:
        if not any(
            executable_file(resolve_target(root, root / directory / command))
            for directory in ("usr/bin", "usr/libexec", "usr/lib", "usr/sbin", "bin", "sbin")
        ):
            raise ValidationFailure(Diagnostic.COMMAND, f"Missing installed command: {command}")
    if "travelmate-disabled" in validation.checks:
        check_travelmate((root / "etc/config/travelmate").read_text())
    if "sqm-disabled" in validation.checks:
        config = root / "etc/config/sqm"
        if resolve_target(root, config, follow_links=False) != config or not config.is_file():
            raise ValueError("Missing or unsafe SQM configuration")
        check_sqm(config.read_text())
    return {
        "disabled_services": services.disabled,
        # Preserve the order of the historical inventory report.
        "commands": sorted(
            validation.required_commands, key=lambda name: (name == "netbird", name)
        ),
    }


def check_overlay_files(root: Path, overlays: dict[str, OverlayFile]) -> None:
    for name, expected in overlays.items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != name:
            raise ValueError("Invalid resolved overlay path")
        path = root / relative
        if resolve_target(root, path, follow_links=False) != path:
            raise ValueError("Missing or unsafe installed overlay")
        mode = path.lstat().st_mode
        if (
            not stat.S_ISREG(mode)
            or stat.S_IMODE(mode) != expected.mode
            or digest(path) != expected.sha256
        ):
            raise ValueError("Installed overlay content or mode mismatch")


def verify_inventory(root: Path, builder: Path, inputs: ResolvedDevice) -> dict:
    inventory = check_root(root, inputs.services, inputs.validation)
    if not inputs.overlays:
        return inventory
    try:
        checks = verify_overlay_payload(root, builder, inputs)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise ValidationFailure(Diagnostic.OVERLAY, Diagnostic.OVERLAY.value) from exc
    return inventory | {"overlay_checks": checks}


def verify_overlay_payload(root: Path, builder: Path, inputs: ResolvedDevice) -> list[str]:
    check_overlay_files(root, inputs.overlays)
    checks = ["staging", "prepared_root"]
    if inputs.firmware.filesystem == "squashfs":
        images = list((builder / "build_dir").glob("target-*/linux-*/root.squashfs"))
        if len(images) != 1 or images[0].is_symlink() or not images[0].is_file():
            raise ValueError("Expected one SquashFS payload for overlay verification")
        with TemporaryDirectory() as folder:
            extracted = Path(folder) / "payload"
            subprocess.run(
                [
                    "unsquashfs",
                    "-no-wildcards",
                    "-no-progress",
                    "-strict-errors",
                    "-d",
                    extracted,
                    images[0],
                    *inputs.overlays,
                ],
                capture_output=True,
                check=True,
            )
            check_overlay_files(extracted, inputs.overlays)
        checks.append("squashfs_payload")
    return checks
