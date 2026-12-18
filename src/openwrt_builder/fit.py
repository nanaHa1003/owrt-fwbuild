"""Inspect the R4 Pro 4E upgrade FIT and the separate SD disk image."""

import gzip
import struct
import subprocess
import zlib
from itertools import pairwise
from pathlib import Path

from .diagnostics import Diagnostic, ValidationFailure

BASE = "mt7988a-bananapi-bpi-r4-pro"
BOARD = BASE + "-4e"
OVERLAYS = (BOARD + "-wan-phy", BOARD + "-wan-sfp", BASE + "-cn13", BASE + "-cn14")


def read_fit(image: Path, node: str, prop: str) -> str:
    result = subprocess.run(
        ["fdtget", "-t", "s", image, node, prop], capture_output=True, text=True
    )
    if result.returncode:
        raise ValidationFailure(
            Diagnostic.FIT_PROPERTY,
            f"Malformed FIT or missing {node}/{prop}: {result.stderr.strip()}",
        )
    return result.stdout.strip()


def validate_fit(image: Path) -> None:
    base = "config-" + BOARD
    if read_fit(image, "/configurations", "default") != base:
        raise ValidationFailure(Diagnostic.FIT_DEFAULT, "Unexpected default FIT configuration")
    for config, prop, kind in [
        (base, "kernel", "kernel"),
        (base, "loadables", "filesystem"),
        (base, "fdt", "flat_dt"),
        *((overlay, "fdt", "flat_dt") for overlay in OVERLAYS),
    ]:
        ref = read_fit(image, "/configurations/" + config, prop)
        if not ref or "/" in ref or (config in OVERLAYS and ref != "fdt-" + config):
            raise ValidationFailure(
                Diagnostic.FIT_REFERENCE, f"Invalid FIT reference in {config}: {ref}"
            )
        if read_fit(image, "/images/" + ref, "type") != kind:
            raise ValidationFailure(
                Diagnostic.FIT_IMAGE_TYPE, f"Invalid FIT image type for {ref}"
            )


def production_size(image: Path) -> int:
    """Exclude the optional fwtool metadata trailer from the SD payload."""
    size = image.stat().st_size
    if size < 40:
        raise ValueError("Truncated upgrade FIT")
    with image.open("rb") as stream:
        magic, total = struct.unpack(">II", stream.read(8))
        stream.seek(-16, 2)
        trailer, extra = struct.unpack(">4s8xI", stream.read(16))
    if trailer == b"FWx0":
        if extra < 16:
            raise ValueError("Invalid fwtool trailer size")
        size -= extra
    if magic != 0xD00DFEED or not 40 <= total <= size:
        raise ValueError("Invalid production FIT length")
    return size


def validate_sd(image: Path, upgrade: Path) -> None:
    """Check the primary GPT and the compact OpenWrt production partition."""
    with gzip.open(image) as disk:
        header = bytearray(disk.read(1024)[512:])
        if len(header) != 512 or header[:8] != b"EFI PART":
            raise ValueError("Missing SD GPT header")
        revision, size, crc, reserved, current, backup, first, last = struct.unpack_from(
            "<IIIIQQQQ", header, 8
        )
        header[16:20] = bytes(4)
        offset, count, width, table_crc = struct.unpack_from("<QIII", header, 72)
        if (
            revision != 65536
            or not 92 <= size <= 512
            or reserved
            or current != 1
            or zlib.crc32(header[:size]) != crc
            or offset != 2
            or width != 128
            or not 1 <= count <= 4096
            or first * 512 < 1024 + count * width
            or first > last
            or (backup - last - 1) * 512 < count * width
        ):
            raise ValidationFailure(Diagnostic.GPT_BOUNDS, "Invalid SD GPT header or bounds")
        table = disk.read(count * width)
        if len(table) != count * width or zlib.crc32(table) != table_crc:
            raise ValidationFailure(
                Diagnostic.GPT_TABLE, "Truncated or corrupt GPT partition table"
            )
        parts = []
        for entry in range(0, len(table), width):
            if table[entry : entry + 16] == bytes(16):
                continue
            start, end = struct.unpack_from("<QQ", table, entry + 32)
            name = table[entry + 56 : entry + 128].decode("utf-16le").rstrip("\0")
            if not first <= start <= end <= last:
                raise ValueError("Partition outside GPT usable range")
            parts.append((start, end, name))
        parts.sort()
        if not parts or any(a[1] >= b[0] for a, b in pairwise(parts)):
            raise ValueError("Empty or overlapping GPT partitions")
        start, end, name = parts[-1]
        if name != "production" or end != last:
            raise ValueError("Unexpected final SD production partition")
        length = production_size(upgrade)
        if length > (end - start + 1) * 512:
            raise ValueError("Production FIT exceeds partition")
        # The upstream SD recipe stops after the production image. Unused
        # space at the end of the declared disk need not be materialized.
        if disk.seek(start * 512) != start * 512:
            raise ValueError("Missing SD production payload")
        with upgrade.open("rb") as source:
            while length:
                chunk = source.read(min(length, 1024 * 1024))
                if not chunk or disk.read(len(chunk)) != chunk:
                    raise ValueError("Truncated or mismatched SD production payload")
                length -= len(chunk)
        while disk.read(1024 * 1024):
            pass
        if disk.tell() > (backup + 1) * 512:
            raise ValueError("SD image exceeds GPT disk length")


def validate_media(profile: str, dest: Path, artifacts: list[dict]) -> list[str]:
    if profile != "bananapi_bpi-r4-pro-4e":
        return []
    files = {item["type"]: dest / item["filename"] for item in artifacts}
    if not {"sysupgrade", "sdcard"} <= files.keys():
        raise ValueError("Missing R4 Pro FIT or SD image")
    validate_fit(files["sysupgrade"])
    validate_sd(files["sdcard"], files["sysupgrade"])
    return ["fit_references", "sd_gpt_and_gzip"]
