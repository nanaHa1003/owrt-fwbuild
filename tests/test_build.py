import base64
import json
import tarfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from openwrt_builder import upstream
from openwrt_builder.validation import collect, validate_packages


def test_signature(monkeypatch):
    key = Ed25519PrivateKey.generate()
    header = b"Ed12345678"
    monkeypatch.setattr(upstream, "PUBLIC_KEY", header + key.public_key().public_bytes_raw())
    signature = b"untrusted comment: test\n" + base64.b64encode(header + key.sign(b"sums"))
    upstream.verify_signature(b"sums", signature)
    with pytest.raises(ValueError, match="Invalid checksum signature"):
        upstream.verify_signature(b"changed", signature)


def test_bad_download(tmp_path, monkeypatch):
    path = tmp_path / "test.tar.zst"
    monkeypatch.setattr(upstream, "download", lambda url, file: file.write_bytes(b"bad"))
    with pytest.raises(ValueError, match="Expected one"):
        upstream.verified_download("example", path, b"")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        upstream.verified_download("example", path, b"0" * 64 + b" *test.tar.zst\n")


@pytest.mark.parametrize("request_list", [["htop"], ["-luci"]])
def test_wrong_packages(request_list):
    with pytest.raises(ValueError, match="package"):
        validate_packages("luci - 1.0\n", request_list)


def test_candidate_files(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    inputs = {
        "profile": "test",
        "packages": ["luci"],
        "artifacts": [{"type": "sysupgrade", "pattern": "*-sysupgrade.bin", "required": True}],
    }
    metadata = {"image_prefix": "openwrt-test"}
    with pytest.raises(ValueError, match="manifest"):
        collect(tmp_path, dest, inputs, metadata)
    (tmp_path / "openwrt-test.manifest").write_text("luci - 1.0\n")
    with pytest.raises(ValueError, match="Expected one sysupgrade"):
        collect(tmp_path, dest, inputs, metadata)
    image = tmp_path / "openwrt-test-sysupgrade.bin"
    image.touch()
    with pytest.raises(ValueError, match="empty image"):
        collect(tmp_path, dest, inputs, metadata)
    image.write_bytes(b"fixture")
    artifacts = collect(tmp_path, dest, inputs, metadata)
    assert artifacts[0]["sha256"] == upstream.digest(dest / image.name)
    (tmp_path / "profiles.json").write_text(json.dumps({"target": "other"}))
    with pytest.raises(ValueError, match="metadata mismatch"):
        collect(tmp_path, dest, {**inputs, "target": "test"}, metadata)


@pytest.mark.parametrize(
    "target", ["/usr/bin/diff", "/etc/passwd", "../../../../../../outside"]
)
def test_builder_links(tmp_path, target):
    archive = tmp_path / "builder.tar"
    with tarfile.open(archive, "w") as bundle:
        directory = tarfile.TarInfo("builder/staging_dir/host/bin")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        bundle.addfile(directory)
        link = tarfile.TarInfo(f"{directory.name}/diff")
        link.type = tarfile.SYMTYPE
        link.linkname = target
        bundle.addfile(link)
    if target == "/usr/bin/diff":
        builder = upstream.extract_builder(archive, tmp_path / "out")
        assert (builder / "staging_dir/host/bin/diff").samefile(target)
    else:
        with pytest.raises(tarfile.FilterError):
            upstream.extract_builder(archive, tmp_path / "out")
