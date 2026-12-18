import base64
import hashlib
import json
import re
from pathlib import Path
from shutil import copytree

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from openwrt_builder import planning, stable_support, upstream
from openwrt_builder.config import resolve

R4 = "bpi-r4-pro-4e"


@pytest.fixture
def previous(root):
    return copytree(root / "config", root / "old/config").parent


def set_version(root, version):
    path = root / "config/upstream.yaml"
    path.write_text(path.read_text().replace("25.12.6", version))


@pytest.mark.parametrize("version", ["25.12.5", "24.10.80", "25.09.12"])
def test_reject_downgrades(root, previous, version):
    set_version(root, version)
    with pytest.raises(ValueError, match="downgrade"):
        planning.plan(root, base=previous, verify_update=True)


@pytest.mark.parametrize("version", ["25.12.7-rc1", "SNAPSHOT", "26.00.1", "26.13.2", "26.1.0"])
def test_invalid_release_tags(root, version):
    set_version(root, version)
    with pytest.raises(ValueError):
        resolve(root)


def test_renovate_matcher(renovate_rule):
    manager, dependency = renovate_rule("config/upstream.yaml")
    assert manager["depNameTemplate"] == "openwrt/openwrt"
    assert manager["datasourceTemplate"] == "github-releases"
    assert dependency == {"currentValue": resolve(Path.cwd()).upstream.stable.version}
    # Convert RE2 named groups to Python syntax for offline fixture checks.
    pattern = re.compile(manager["matchStrings"][0].replace("(?<", "(?P<"))
    extract = re.compile(manager["extractVersionTemplate"].replace("(?<", "(?P<"))
    yaml = Path("config/upstream.yaml").read_text() + 'other:\n  version: "26.01.0"\n'
    assert pattern.findall(yaml) == [resolve(Path.cwd()).upstream.stable.version]
    assert extract.fullmatch("v26.03.10")["version"] == "26.03.10"
    for tag in ("v26.03.1-rc1", "SNAPSHOT", "v25.12.7-beta", "26.03.1"):
        assert not extract.fullmatch(tag)


def test_disabled_device(root, previous):
    with (root / "config/devices/gl-mt6000.yaml").open("a") as stream:
        stream.write("build_enabled: false\n")
    result = planning.plan(root, base=previous)
    assert result["matrix"]["include"] == []
    assert result["reasons"]["gl-mt6000"] == "disabled"
    with pytest.raises(ValueError, match="disabled"):
        planning.plan(root, device="gl-mt6000")


@pytest.mark.parametrize("before,after", [(False, False), (False, True), (True, True)])
def test_verified_update(root, previous, monkeypatch, before, after):
    set_version(root, "26.03.10")
    current = resolve(root)
    profile = current.devices[R4]["profile"]
    original = (root / f"config/devices/{R4}.yaml").read_bytes()
    key = Ed25519PrivateKey.generate()
    header = b"Ed12345678"
    monkeypatch.setattr(upstream, "PUBLIC_KEY", header + key.public_key().public_bytes_raw())

    def download(url, path):
        assert "snapshots" not in url
        if path.name == "versions.json":
            path.write_text('{"stable_version":"26.03.10"}')
            return
        version = url.split("/releases/")[1].split("/")[0]
        profiles = {d["profile"]: {} for d in current.devices.values()}
        if not (after if version == "26.03.10" else before):
            del profiles[profile]
        index = json.dumps(
            {"profiles": profiles, "version_number": version, "target": "test/target"}
        ).encode()
        archive = f"openwrt-imagebuilder-{version}-test-target.Linux-x86_64.tar.zst"
        checksum = hashlib.sha256(index).hexdigest()
        sums = f"{checksum} *profiles.json\n{'a' * 64} *{archive}\n".encode()
        sig = b"untrusted comment: test\n" + base64.b64encode(header + key.sign(sums))
        path.write_bytes(
            {"profiles.json": index, "sha256sums": sums, "sha256sums.sig": sig}[path.name]
        )

    monkeypatch.setattr(stable_support, "download", download)
    monkeypatch.setattr(upstream, "download", download)
    result = planning.plan(root, base=previous, verify_update=True)
    jobs = {item["device"]: item for item in result["matrix"]["include"]}
    assert jobs.keys() - {R4} == {"gl-mt6000", "cudy-tr3000", "rock-pi-e"}
    assert all(job["channel"] == "stable" for job in jobs.values())
    assert (R4 in jobs) == (after and not before)
    if R4 in jobs:
        assert jobs[R4]["migration"] is True
        assert jobs[R4]["publish"] is jobs[R4]["release_eligible"] is False
        assert result["reasons"][R4] == "new_stable_support"
        assert result["manual_snapshots"] == [R4]
        assert result["release"]["excluded"][R4] == "migration"
        assert result["stable_support"][R4] == "supported"
        assert jobs[R4]["builder"] == "26.03.10-test-target"
        assert len(result["builders"]["include"]) == 1
        inputs = current.build_inputs(R4, jobs[R4]["channel"], manual=False)
        assert inputs.firmware.channel == "stable"
    assert current.devices[R4]["firmware"]["channel"] == "snapshot"
    assert (root / f"config/devices/{R4}.yaml").read_bytes() == original
    with pytest.raises(ValueError, match="manual dispatch"):
        current.build_inputs(R4, "snapshot", manual=False)


def test_unpublished_release(root, previous, monkeypatch):
    set_version(root, "26.01.0")
    monkeypatch.setattr(stable_support, "download", lambda url, path: path.write_text("{}"))
    with pytest.raises(ValueError, match="current stable"):
        planning.plan(root, base=previous, verify_update=True)


def test_renovate_cli_pin(renovate_rule):
    path = ".github/workflows/ci.yml"
    manager, dependency = renovate_rule(path)
    assert manager["depNameTemplate"] == "renovate"
    assert manager["datasourceTemplate"] == "npm"
    assert manager["versioningTemplate"] == "npm"
    (version,) = re.findall(
        r"^\s*run: npx --yes --package=renovate@(\d+\.\d+\.\d+) "
        r"-- renovate-config-validator --strict --no-global renovate\.json$",
        Path(path).read_text(),
        re.MULTILINE,
    )
    assert dependency == {"currentValue": version}
