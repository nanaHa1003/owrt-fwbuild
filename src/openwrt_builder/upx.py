"""Extract and verify the pinned UPX executable for the target image."""

import hashlib
import io
import lzma
import struct
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

from .models import Tool
from .upstream import digest

ARCHIVE_LIMIT = 8 * 1024 * 1024


def archive_base(tag: str) -> str:
    return f"upx-{tag[1:]}-arm64_linux"


def extract_tool(data: bytes, member: str) -> bytes:
    stream = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024 * 1024)
    raw = stream.decompress(data, max_length=ARCHIVE_LIMIT)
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
                or entry.size > ARCHIVE_LIMIT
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


def check_target(settings: list[str], architecture: str) -> None:
    if (
        not architecture.startswith("aarch64_")
        or f'CONFIG_TARGET_ARCH_PACKAGES="{architecture}"' not in settings
    ):
        raise ValueError("UPX requires a verified AArch64 target")


def stage_tool(pin: Tool, files: Path, payload: bytes) -> None:
    path = files / pin.destination[1:]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(payload)
    path.chmod(int(pin.mode, 8))


def verify_tool(
    name: str, pin: Tool, builder: Path, root: Path, installed: dict[str, str], filesystem: str
) -> None:
    path = root / pin.destination[1:]
    images = list((builder / "build_dir").glob("target-*/linux-*/root.squashfs"))
    if filesystem == "squashfs" and len(images) != 1:
        raise ValueError("Expected one generated SquashFS for UPX verification")
    for image in images:
        payload = subprocess.check_output(["unsquashfs", "-cat", image, pin.destination[1:]])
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
