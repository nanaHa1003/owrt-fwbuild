"""Check requested capabilities against the installed image, including upstream defaults."""

import re
import shlex
import stat
from pathlib import Path

from .diagnostics import Diagnostic, ValidationFailure
from .models import Services, Validation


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


def executable(root: Path, path: Path) -> bool:
    """Resolve each component inside the target, including absolute alternatives."""
    pending = list(path.relative_to(root).parts)
    current = root
    links = 0
    try:
        while pending:
            part = pending.pop(0)
            if part == "..":
                if current == root:
                    return False
                current = current.parent
                continue
            entry = current / part
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode):
                links += 1
                if links > 40:
                    return False
                link = entry.readlink()
                if link.is_absolute():
                    current = root
                    link = link.relative_to(link.anchor)
                pending[:0] = link.parts
            elif stat.S_ISDIR(info.st_mode):
                current = entry
            else:
                return (
                    not pending
                    and stat.S_ISREG(info.st_mode)
                    and info.st_size > 0
                    and bool(info.st_mode & 0o111)
                )
    except OSError:
        return False
    return False


def check_travelmate(config: str) -> None:
    """Accept only an unambiguous disabled setting in the named global section."""
    in_global = seen_global = False
    settings = []
    for line in config.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";")
        lexer.whitespace_split = True
        tokens = list(lexer)
        if ";" in tokens:
            raise ValueError("Expected one Travelmate directive per line")
        if not tokens:
            continue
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


def check_root(root: Path, services: Services, validation: Validation) -> dict:
    if root.is_symlink() or not (root / "etc/init.d").is_dir():
        raise ValueError("Missing prepared root filesystem")
    for service in services.disabled:
        if not (root / "etc/init.d" / service).is_file() or any(
            (root / "etc/rc.d").glob(f"S[0-9][0-9]{service}")
        ):
            raise ValidationFailure(
                Diagnostic.DISABLED_SERVICE,
                f"Missing or unexpectedly enabled service: {service}",
            )
    for service in services.enabled:
        if not any(
            link.is_symlink() and link.resolve() == root / "etc/init.d" / service
            for link in (root / "etc/rc.d").glob(f"S[0-9][0-9]{service}")
            if link.is_file()
        ):
            if service == "zram":
                raise ValueError("Missing ZRAM startup link")
            raise ValueError(f"Missing startup link: {service}")
    for command in validation.required_commands:
        if not any(
            executable(root, root / directory / command)
            for directory in ("usr/bin", "usr/libexec", "usr/lib", "usr/sbin", "bin", "sbin")
        ):
            raise ValidationFailure(Diagnostic.COMMAND, f"Missing installed command: {command}")
    if "travelmate-disabled" in validation.checks:
        check_travelmate((root / "etc/config/travelmate").read_text())
    return {
        "disabled_services": services.disabled,
        # Preserve the order of the historical inventory report.
        "commands": sorted(
            validation.required_commands, key=lambda name: (name == "netbird", name)
        ),
    }
