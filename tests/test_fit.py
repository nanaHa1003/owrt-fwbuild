import gzip
import struct
import zlib

import pytest

from openwrt_builder import fit


@pytest.mark.parametrize("failure", ["", "wan-sfp", "orphan", "malformed", "sd"])
def test_fit_and_sd(monkeypatch, tmp_path, failure):
    def read(image, node, prop):
        if failure == "malformed" or (failure == "wan-sfp" and node.endswith(failure)):
            raise ValueError("Missing configuration")
        if prop == "default":
            return "config-" + fit.BOARD
        if prop == "type":
            if failure == "orphan" and node.endswith("cn13"):
                raise ValueError("Missing image")
            return {"kernel": "kernel", "loadables": "filesystem"}.get(
                node.split("/")[-1], "flat_dt"
            )
        if prop == "fdt":
            return "fdt-" + node.split("/")[-1]
        return prop

    monkeypatch.setattr(fit, "read_fit", read)
    data = gzip.compress(sd_fixture(tmp_path))
    (tmp_path / "sd").write_bytes(data[:-1] if failure == "sd" else data)
    args = (
        "bananapi_bpi-r4-pro-4e",
        tmp_path,
        [{"type": "sdcard", "filename": "sd"}, {"type": "sysupgrade", "filename": "itb"}],
    )
    if failure:
        with pytest.raises((ValueError, EOFError)):
            fit.validate_media(*args)
    else:
        assert len(fit.validate_media(*args)) == 2


def test_non_fit(tmp_path):
    assert fit.validate_media("glinet_gl-mt6000", tmp_path, []) == []


def sd_fixture(root, *, start=40, end=99, backup=132):
    table = bytearray(128 * 128)
    table[:32] = bytes(range(32))
    struct.pack_into("<QQ", table, 32, start, end)
    table[56:76] = "production".encode("utf-16le")
    header = bytearray(512)
    struct.pack_into(
        "<8sIIIIQQQQ16sQIII",
        header,
        0,
        b"EFI PART",
        65536,
        92,
        0,
        0,
        1,
        backup,
        34,
        99,
        bytes(range(16)),
        2,
        128,
        128,
        zlib.crc32(table),
    )
    struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
    payload = struct.pack(">II", 0xD00DFEED, 512) + bytes(1016)
    (root / "itb").write_bytes(payload + struct.pack(">4s8xI", b"FWx0", 16))
    return bytes(512) + header + table + bytes(6 * 512) + payload


@pytest.mark.parametrize(
    "failure",
    [
        "signature",
        "header",
        "table",
        "short",
        "outside",
        "reversed",
        "overlap",
        "backup",
        "start",
        "truncated",
        "crc",
        "too_long",
    ],
)
def test_sd_bounds(tmp_path, failure):
    params = {
        "outside": {"end": 100},
        "reversed": {"start": 45, "end": 44},
        "backup": {"backup": 100},
        "start": {"start": 80},
    }
    data = bytearray(sd_fixture(tmp_path, **params.get(failure, {})))
    if failure == "signature":
        data = data[:520]
    if failure == "header":
        data[530] ^= 1
    if failure == "table":
        data[1100] ^= 1
    if failure == "short":
        data = data[:16000]
    if failure == "overlap":
        data[1152:1280] = data[1024:1152]
        struct.pack_into("<I", data, 600, zlib.crc32(data[1024:17408]))
        struct.pack_into("<I", data, 528, 0)
        struct.pack_into("<I", data, 528, zlib.crc32(data[512:604]))
    if failure == "truncated":
        data = data[:-1]
    if failure == "too_long":
        data += bytes(100 * 512)
    stream = bytearray(gzip.compress(data))
    if failure == "crc":
        stream[-8] ^= 1
    (tmp_path / "sd").write_bytes(stream)
    with pytest.raises((ValueError, gzip.BadGzipFile)):
        fit.validate_sd(tmp_path / "sd", tmp_path / "itb")
