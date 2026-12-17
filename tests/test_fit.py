import gzip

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
    data = gzip.compress(bytes(512) + b"EFI PART")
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
