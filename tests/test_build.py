import base64
import json
import subprocess
import tarfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from openwrt_builder import upstream
from openwrt_builder.models import ResolvedDevice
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
    inputs = ResolvedDevice.model_validate(
        {
            "name": "Test",
            "target": "test/target",
            "profile": "test",
            "firmware": {"channel": "stable", "filesystem": "squashfs"},
            "external_packages": {},
            "overlays": {},
            "services": {},
            "validation": {},
            "packages": ["luci"],
            "artifacts": [
                {
                    "type": "sysupgrade",
                    "purposes": ["upgrade"],
                    "pattern": "*-squashfs-sysupgrade.bin",
                    "required": True,
                }
            ],
        }
    )
    metadata = {"image_prefix": "openwrt-test"}
    with pytest.raises(ValueError, match="manifest"):
        collect(tmp_path, dest, inputs, metadata)
    (tmp_path / "openwrt-test.manifest").write_text("luci - 1.0\n")
    with pytest.raises(ValueError, match="Expected one sysupgrade"):
        collect(tmp_path, dest, inputs, metadata)
    image = tmp_path / "openwrt-test-squashfs-sysupgrade.bin"
    image.touch()
    with pytest.raises(ValueError, match="empty image"):
        collect(tmp_path, dest, inputs, metadata)
    image.write_bytes(b"fixture")
    artifacts, installed = collect(tmp_path, dest, inputs, metadata)
    assert installed == {"luci": "1.0"}
    assert (dest / "manifest.txt").read_bytes() == (
        tmp_path / "openwrt-test.manifest"
    ).read_bytes()
    assert artifacts[0]["sha256"] == upstream.digest(dest / image.name)
    (tmp_path / "profiles.json").write_text(json.dumps({"target": "other"}))
    with pytest.raises(ValueError, match="metadata mismatch"):
        collect(tmp_path, dest, inputs, metadata)


@pytest.mark.parametrize(
    "name,target,expected",
    [
        ("diff", "/usr/bin/diff", "/usr/bin/diff"),
        ("python3", "/opt/venv/bin/python3.9", "/usr/bin/python3"),
        ("gcc", "/builder/build/ccache_cc.sh", "/usr/bin/gcc"),
        ("diff", "/etc/passwd", None),
        ("diff", "../../../../../../outside", None),
    ],
)
def test_builder_links(tmp_path, name, target, expected):
    archive = tmp_path / "builder.tar"
    with tarfile.open(archive, "w") as bundle:
        directory = tarfile.TarInfo("builder/staging_dir/host/bin")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        bundle.addfile(directory)
        link = tarfile.TarInfo(f"{directory.name}/{name}")
        link.type = tarfile.SYMTYPE
        link.linkname = target
        bundle.addfile(link)
    if expected:
        builder = upstream.extract_builder(archive, tmp_path / "out")
        assert (builder / "staging_dir/host/bin" / name).samefile(expected)
    else:
        with pytest.raises(tarfile.FilterError):
            upstream.extract_builder(archive, tmp_path / "out")


def test_abi_fix(tmp_path):
    metadata = {"version": "25.12.6"}
    makefile = tmp_path / "Makefile"
    makefile.write_text(
        "APK = echo openwrt:abiversion=123 openwrt:section=libs\n"
        "define GetABISuffix\n"
        "$(shell $(APK) query --fields tags --match provides $(1) | "
        "grep openwrt:abiversion | awk -F= '{print $$2; exit}')\nendef\n"
        "all:\n\t@unset MAKEFLAGS; $(MAKE) -s query\n"
        "query:\n\t@echo $(call GetABISuffix,example)\n"
    )
    for version in ("SNAPSHOT", "25.12.7"):
        original = makefile.read_bytes()
        upstream.apply_abi_fix(tmp_path, {"version": version})
        assert makefile.read_bytes() == original
    upstream.apply_abi_fix(tmp_path, metadata)
    result = subprocess.check_output(["make", "-s"], cwd=tmp_path, text=True)
    assert result.strip() == "123"
    assert metadata["imagebuilder_abi_fix"] == upstream.ABI_FIX
    with pytest.raises(ValueError, match="Unexpected GetABISuffix"):
        upstream.apply_abi_fix(tmp_path, metadata)


@pytest.mark.parametrize("filesystem", ["ext4", "squashfs"])
def test_rockchip_filesystem(tmp_path, filesystem):
    prefix = "openwrt-rockchip-armv8-radxa_rock-pi-e"
    profile = "radxa_rock-pi-e"
    dest = tmp_path / "dest"
    dest.mkdir()
    inputs = ResolvedDevice.model_validate(
        {
            "name": "Rock Pi E",
            "target": "rockchip/armv8",
            "external_packages": {},
            "overlays": {},
            "services": {},
            "validation": {},
            "profile": profile,
            "packages": [],
            "firmware": {"channel": "snapshot", "filesystem": filesystem},
            "artifacts": [
                {
                    "type": "sysupgrade",
                    "purposes": ["upgrade"],
                    "pattern": f"*-{filesystem}-sysupgrade.img.gz",
                    "required": True,
                }
            ],
        }
    )
    metadata = {"image_prefix": prefix, "revision": "r1"}
    images = []
    for fs in ["ext4", "squashfs"]:
        path = tmp_path / f"{prefix}-{fs}-sysupgrade.img.gz"
        path.write_text(fs)
        images.append(
            {
                "type": "sysupgrade",
                "purposes": ["upgrade"],
                "name": path.name,
                "filesystem": fs,
                "sha256": upstream.digest(path),
                "size": len(fs),
            }
        )
    info = {
        "target": inputs.target,
        "version_code": "r1",
        "profiles": {profile: {"image_prefix": prefix, "images": images}},
    }
    overview = tmp_path / "profiles.json"
    overview.write_text(json.dumps(info))
    (tmp_path / f"{prefix}.manifest").write_text("base-files - 1")
    result, _ = collect(tmp_path, dest, inputs, metadata)
    name = f"{prefix}-{filesystem}-sysupgrade.img.gz"
    assert [item["filename"] for item in result] == [name]
    assert list(dest.glob("*.img.gz")) == [dest / name]
    chosen = next(item for item in images if item["name"] == name)
    images.append(chosen)
    overview.write_text(json.dumps(info))
    with pytest.raises(ValueError, match="ambiguous"):
        collect(tmp_path, dest, inputs, metadata)
    images.pop()
    chosen["filesystem"] = "wrong"
    overview.write_text(json.dumps(info))
    with pytest.raises(ValueError, match="metadata mismatch"):
        collect(tmp_path, dest, inputs, metadata)
    (tmp_path / name).rename(tmp_path / name.replace(profile, profile + "-v3"))
    with pytest.raises(ValueError, match="Expected one"):
        collect(tmp_path, dest, inputs, metadata)


def test_conflicting_pattern(root):
    from openwrt_builder.config import resolve

    path = root / "config/devices/rock-pi-e.yaml"
    path.write_text(path.read_text().replace("squashfs-sysupgrade", "ext4-sysupgrade"))
    with pytest.raises(ValueError, match="filesystem"):
        resolve(root)


@pytest.mark.parametrize(
    "uses", [[], ["upgrade", "upgrade"], ["install"], ["upgrade", "install"]]
)
def test_sysupgrade_purposes(uses, root):

    from openwrt_builder.config import resolve
    from openwrt_builder.models import Device

    inputs = resolve(root).devices["cudy-tr3000"]
    inputs.pop("overlays")
    inputs["artifacts"][0]["purposes"] = uses
    with pytest.raises(ValueError):
        Device.model_validate(inputs)


def test_install_media_contracts():
    from pathlib import Path

    from openwrt_builder.config import resolve

    devices = resolve(Path.cwd()).devices
    purposes = {
        key: {rule["type"]: rule["purposes"] for rule in device["artifacts"]}
        for key, device in devices.items()
    }
    assert purposes["rock-pi-e"] == {"sysupgrade": ["upgrade", "install", "recovery"]}
    assert purposes["gl-mt6000"]["factory"] == ["install"]
    assert purposes["cudy-tr3000"]["sysupgrade"] == ["upgrade"]
    assert purposes["bpi-r4-pro-4e"]["sdcard"] == ["install", "recovery"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "demo\ndemo",
        " - 1",
        "demo - ",
        "demo -  ",
        "demo - 1 extra",
        "demo - 1\n\n",
        "demo - 1\ndemo - 1",
        "demo - 1\ndemo - 2",
    ],
)
def test_invalid_manifest_on_every_build(tmp_path, text):
    from openwrt_builder.comparison import compare

    valid = "demo - 1"
    previous = {"manifest": valid, "artifacts": [], "tag": "old"}
    with pytest.raises(ValueError, match="manifest"):
        validate_packages(text, [])
    for baseline in (None, previous):
        with pytest.raises(ValueError, match="manifest"):
            compare(baseline, text, [], tmp_path)
    with pytest.raises(ValueError, match="manifest"):
        compare(previous | {"manifest": text}, valid, [], tmp_path)


def test_first_manifest_versions(tmp_path):
    from openwrt_builder.comparison import compare

    manifest = "example - 26.345.78775~a82301f\r\nother - 1:3.5.3+git-r1\n"
    parsed = validate_packages(manifest, ["example", "-absent"])
    assert parsed == {"example": "26.345.78775~a82301f", "other": "1:3.5.3+git-r1"}
    assert compare(None, parsed, [], tmp_path) == {"baseline": None}
