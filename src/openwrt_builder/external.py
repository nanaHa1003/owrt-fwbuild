"""Resolve pinned release assets without running provider-supplied programs."""

import hashlib
import io
import json
import lzma
import re
import struct
import tarfile
import zlib
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .diagnostics import PublicDiagnosticNote
from .models import External, Theme, Tool

LIMIT = 8 * 1024 * 1024
DEPENDENCIES = set(
    """libc luci-base wget-ssl ca-bundle jsonfilter ucode-mod-math
    flock coreutils coreutils-timeout""".split()
)


def read(url: str, *, token: str | None = None) -> bytes:
    request = Request(url, headers={"User-Agent": "owrt-fwbuild"})
    if token and url.startswith("https://api.github.com/repos/"):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urlopen(request, timeout=60) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("External asset too large")
    return data


def inspect_theme(data: bytes, files: Path | None = None) -> tuple[str, list[str]]:
    """Read the bounded, deflated APK v3 package info block (apk-tools apk_adb.h)."""
    if data[:4] != b"ADBd":
        raise ValueError("Expected a deflated APK v3")
    stream = zlib.decompressobj(-15)
    raw = stream.decompress(data[4:], LIMIT)
    if not stream.eof or stream.unused_data or raw[:8] != b"ADB.pckg":
        raise ValueError("Invalid APK package stream")
    size = struct.unpack_from("<I", raw, 8)[0]
    if not 12 < size <= len(raw) - 8:
        raise ValueError("Invalid APK metadata length")
    block = raw[12 : 8 + size]

    def fields(ref: int) -> tuple[int, ...]:
        offset = ref & 0xFFFFFFF
        if ref >> 28 != 14:
            raise ValueError("Invalid APK object")
        n = struct.unpack_from("<I", block, offset)[0]
        if not 1 <= n <= 1024:
            raise ValueError("Invalid APK object size")
        return struct.unpack_from(f"<{n}I", block, offset)

    def text(ref: int) -> str:
        offset = ref & 0xFFFFFFF
        if ref >> 28 != 8 or offset >= len(block) or offset + 1 + block[offset] > len(block):
            raise ValueError("Invalid APK short string")
        return block[offset + 1 : offset + 1 + block[offset]].decode()

    root = fields(struct.unpack_from("<I", block, 4)[0])
    info = fields(root[1])
    if text(info[1]) != "luci-theme-argon" or text(info[5]) != "noarch":
        raise ValueError("Unexpected Argon package name or architecture")
    deps = sorted(text(fields(ref)[1]) for ref in fields(info[15])[1:])
    if deps != sorted(DEPENDENCIES):
        raise ValueError(f"Review changed Argon dependencies: {deps}")
    if files is not None:
        for ref in fields(root[2])[1:]:
            directory = fields(ref)
            parent = PurePosixPath(text(directory[1]) if directory[1] else ".")
            if parent.is_absolute() or ".." in parent.parts:
                raise ValueError("Unsafe APK directory")
            if len(directory) < 4:
                continue
            for item in fields(directory[3])[1:]:
                filename = text(fields(item)[1])
                dest = files / parent / filename
                if (
                    not filename
                    or "/" in filename
                    or filename in {".", ".."}
                    or dest.exists()
                    or any(p.is_file() for p in dest.parents)
                ):
                    raise ValueError(
                        f"Unsafe APK path or overlay collision: {parent / filename}"
                    )
    return text(info[2]), deps


def extract_tool(data: bytes, member: str) -> bytes:
    stream = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024 * 1024)
    raw = stream.decompress(data, max_length=LIMIT)
    if not stream.eof or stream.unused_data:
        raise ValueError("Invalid or oversized XZ stream")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        names = set()
        for entry in archive:
            path = PurePosixPath(entry.name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or path in names
                or not (entry.isfile() or entry.isdir())
                or entry.issparse()
                or entry.size > LIMIT
            ):
                raise ValueError("Unsafe or duplicate archive member")
            names.add(path)
        if PurePosixPath(member) not in names:
            raise ValueError("Missing UPX member")
        item = archive.getmember(member)
        if not item.isfile() or item.mode != 0o755 or not 64 <= item.size <= 4 * 1024 * 1024:
            raise ValueError("Invalid UPX executable")
        binary = archive.extractfile(item).read()
    offset = struct.unpack_from("<Q", binary, 32)[0]
    width, count = struct.unpack_from("<HH", binary, 54)
    if (
        binary[:7] != b"\x7fELF\x02\x01\x01"
        or binary[7] not in (0, 3)
        or struct.unpack_from("<HH", binary, 16) != (2, 183)
        or width != 56
        or not count
        or offset + count * width > len(binary)
    ):
        raise ValueError("Expected a Linux AArch64 ELF executable")
    types = {struct.unpack_from("<I", binary, offset + i * width)[0] for i in range(count)}
    if 1 not in types or types & {2, 3}:
        raise ValueError("UPX must be statically linked without an interpreter")
    return binary


def resolve_asset(
    provider: Theme | Tool, tag: str, *, token: str | None = None
) -> tuple[Theme | Tool, bytes]:
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Expected a stable release tag")
    repo = provider.repository
    try:
        release = json.loads(
            read(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", token=token)
        )
    except HTTPError as exc:
        if exc.code in (403, 429):
            # Only report numeric quota headers, never request credentials or response bodies.
            mode = "authenticated" if token else "anonymous"
            exc.add_note(
                PublicDiagnosticNote(f"GitHub release metadata for {repo} {tag} ({mode}).")
            )
            for header in (
                "X-RateLimit-Limit",
                "X-RateLimit-Remaining",
                "X-RateLimit-Reset",
                "Retry-After",
            ):
                value = (exc.headers or {}).get(header, "")
                if re.fullmatch(r"[0-9]{1,12}", value):
                    exc.add_note(PublicDiagnosticNote(f"{header}: {value}"))
        raise
    if release["tag_name"] != tag or release["draft"] or release["prerelease"]:
        raise ValueError("Expected a published stable release")
    base = f"upx-{tag[1:]}-arm64_linux"
    pattern = (
        r"luci-theme-argon-[0-9.]+-r[0-9]+\.apk"
        if isinstance(provider, Theme)
        else re.escape(base + ".tar.xz")
    )
    matches = [a for a in release["assets"] if re.fullmatch(pattern, a["name"])]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching release asset")
    asset = matches[0]
    name = asset["name"]
    value = asset.get("digest") or ""
    if not re.fullmatch("sha256:[0-9a-f]{64}", value):
        raise ValueError("Missing GitHub release digest")
    data = read(f"https://github.com/{repo}/releases/download/{tag}/{name}")
    checksum = hashlib.sha256(data).hexdigest()
    if value != "sha256:" + checksum or len(data) != asset["size"]:
        raise ValueError("Upstream asset digest or size mismatch")
    values = provider.model_dump() | {"asset": name, "sha256": checksum, "tag": tag}
    if isinstance(provider, Theme):
        values["version"], _ = inspect_theme(data)
    else:
        values["member"] = base + "/upx"
        data = extract_tool(data, values["member"])
        values["executable_sha256"] = hashlib.sha256(data).hexdigest()
    return External.model_validate(values).root, data


def verified_asset(pin: Theme | Tool, *, token: str | None = None) -> bytes:
    current, payload = resolve_asset(pin, pin.tag, token=token)
    if current != pin:
        raise ValueError("External pin differs from the verified upstream release")
    return payload


# OpenWrt restores 10_disable_services on settings-preserving sysupgrade.
# Register Argon early to prevent its own defaults from replacing a saved theme.
PRESERVE = """#!/bin/sh
if [ -f /etc/uci-defaults/10_disable_services ] &&
    uci -q get luci.main.mediaurlbase >/dev/null; then
    uci set luci.themes.Argon=/luci-static/argon
    uci commit luci
fi
exit 0
"""
DEFAULT = """#!/bin/sh
if [ ! -f /etc/uci-defaults/10_disable_services ]; then
    uci set luci.main.mediaurlbase=/luci-static/argon
    uci commit luci
fi
exit 0
"""


def stage_external(
    pins: dict, builder: Path, files: Path, architecture: str, *, token: str | None = None
) -> list[str]:
    settings = (builder / ".config").read_text().splitlines()
    packages = []
    for name, values in pins.items():
        pin = External.model_validate(values).root
        if isinstance(pin, Theme):
            if "CONFIG_SIGNATURE_CHECK=y" not in settings:
                raise ValueError("ImageBuilder signature checks required")
            path = builder / "packages" / pin.asset
            packages.append(name)
            defaults = files / "etc/uci-defaults"
            defaults.mkdir(parents=True, exist_ok=True)
            for script, content in [
                ("09-argon-preserve", PRESERVE),
                ("99-argon-default", DEFAULT),
            ]:
                with (defaults / script).open("x") as out:
                    out.write(content)
        else:
            if (
                not architecture.startswith("aarch64_")
                or f'CONFIG_TARGET_ARCH_PACKAGES="{architecture}"' not in settings
            ):
                raise ValueError("UPX requires a verified AArch64 target")
            path = files / pin.destination[1:]
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = verified_asset(pin, token=token)
        if isinstance(pin, Theme):
            inspect_theme(payload, files)
        with path.open("xb") as stream:
            stream.write(payload)
        if isinstance(pin, Tool):
            path.chmod(int(pin.mode, 8))
    return packages


def check_external(
    pins: dict, builder: Path, root: Path, installed: dict, filesystem: str
) -> None:
    import subprocess

    from .upstream import digest

    for name, values in pins.items():
        pin = External.model_validate(values).root
        if isinstance(pin, Theme):
            index = builder / "packages/packages.adb"
            subprocess.run(
                [
                    builder / "staging_dir/host/bin/apk",
                    "verify",
                    "--keys-dir",
                    builder / "keys",
                    index,
                ],
                check=True,
            )
            missing = DEPENDENCIES - installed.keys()
            if installed.get(name) != pin.version or missing:
                raise ValueError(
                    f"Invalid Argon version or missing dependencies: {sorted(missing)}"
                )
            if (
                not (root / "www/luci-static/argon").is_dir()
                or not (root / "etc/uci-defaults/30_luci-theme-argon").is_file()
            ):
                raise ValueError("Missing Argon theme files")
        else:
            path = root / pin.destination[1:]
            images = list((builder / "build_dir").glob("target-*/linux-*/root.squashfs"))
            if filesystem == "squashfs" and len(images) != 1:
                raise ValueError("Expected one generated SquashFS for UPX verification")
            for image in images:
                payload = subprocess.check_output(
                    ["unsquashfs", "-cat", image, pin.destination[1:]]
                )
                if hashlib.sha256(payload).hexdigest() != pin.executable_sha256:
                    raise ValueError("UPX checksum mismatch in SquashFS")
                print(f"Verified UPX in {image.name}: {pin.executable_sha256}")
            if (
                name in installed
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_mode & 0o7777 != int(pin.mode, 8)
                or digest(path) != pin.executable_sha256
            ):
                raise ValueError("Invalid installed UPX binary")
