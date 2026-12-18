"""Inspect, stage and verify the Argon APK and its theme defaults."""

import struct
import subprocess
import zlib
from pathlib import Path, PurePosixPath

from .models import Theme

APK_LIMIT = 8 * 1024 * 1024
THEME_ASSET_PATTERN = r"luci-theme-argon-[0-9.]+-r[0-9]+\.apk"
DEPENDENCIES = set(
    """libc luci-base wget-ssl ca-bundle jsonfilter ucode-mod-math
    flock coreutils coreutils-timeout""".split()
)


def inspect_theme(data: bytes, files: Path | None = None) -> tuple[str, list[str]]:
    """Read the bounded, deflated APK v3 package info block (apk-tools apk_adb.h)."""
    if data[:4] != b"ADBd":
        raise ValueError("Expected a deflated APK v3")
    stream = zlib.decompressobj(-15)
    raw = stream.decompress(data[4:], APK_LIMIT)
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


def prepare_theme(settings: list[str], files: Path) -> None:
    if "CONFIG_SIGNATURE_CHECK=y" not in settings:
        raise ValueError("ImageBuilder signature checks required")
    defaults = files / "etc/uci-defaults"
    defaults.mkdir(parents=True, exist_ok=True)
    for name, content in (("09-argon-preserve", PRESERVE), ("99-argon-default", DEFAULT)):
        with (defaults / name).open("x") as out:
            out.write(content)


def stage_theme(pin: Theme, builder: Path, files: Path, payload: bytes) -> None:
    path = builder / "packages" / pin.asset
    path.parent.mkdir(parents=True, exist_ok=True)
    inspect_theme(payload, files)
    with path.open("xb") as stream:
        stream.write(payload)


def verify_theme(
    name: str, pin: Theme, builder: Path, root: Path, installed: dict[str, str]
) -> None:
    subprocess.run(
        [
            builder / "staging_dir/host/bin/apk",
            "verify",
            "--keys-dir",
            builder / "keys",
            builder / "packages/packages.adb",
        ],
        check=True,
    )
    missing = DEPENDENCIES - installed.keys()
    if installed.get(name) != pin.version or missing:
        raise ValueError(f"Invalid Argon version or missing dependencies: {sorted(missing)}")
    if (
        not (root / "www/luci-static/argon").is_dir()
        or not (root / "etc/uci-defaults/30_luci-theme-argon").is_file()
    ):
        raise ValueError("Missing Argon theme files")
