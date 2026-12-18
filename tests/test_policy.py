from pathlib import Path
from shutil import copytree

import pytest
from ruamel.yaml import YAML

from openwrt_builder.config import resolve
from openwrt_builder.planning import plan


def test_policy_layers_are_deduplicated_and_feature_removal_drops_policy(root):
    (root / "config/common.yaml").write_text(
        "packages: [luci, -unused]\nservices:\n  disabled: [sample]\n"
    )
    (root / "config/features/monitoring.yaml").write_text(
        "packages: [htop]\nservices:\n  disabled: [netbird, sample]\n"
        "validation:\n  required_commands: [netbird, netbird]\n"
    )
    device = root / "config/devices/gl-mt6000.yaml"
    with device.open("a") as stream:
        stream.write("services:\n  disabled: [device-only]\n")
    inputs = resolve(root).devices["gl-mt6000"]
    assert inputs["services"]["disabled"] == ["device-only", "netbird", "sample"]
    assert inputs["validation"]["required_commands"] == ["netbird"]
    assert "-unused" in inputs["packages"]

    device.write_text(device.read_text().replace("features: [monitoring]", "features: []"))
    inputs = resolve(root).devices["gl-mt6000"]
    assert inputs["services"]["disabled"] == ["device-only", "sample"]
    assert inputs["validation"]["required_commands"] == []
    assert "htop" not in inputs["packages"]


@pytest.mark.parametrize(
    "content, diagnostic",
    [
        ("services:\n  enabled: [sample]\n", "Conflicting service states"),
        ("validation:\n  checks: [unknown-check]\n", "unknown-check"),
        ("validation:\n  required_packages: [-removed]\n", "-removed"),
        ("validation:\n  required_commands: [../escape]\n", "../escape"),
        ("services:\n  disabled: ['other start']\n", "other start"),
    ],
)
def test_invalid_policy(root, content, diagnostic):
    import re

    (root / "config/common.yaml").write_text("services:\n  disabled: [sample]\n")
    (root / "config/features/monitoring.yaml").write_text(content)
    with pytest.raises(ValueError, match=re.escape(diagnostic)):
        resolve(root)


@pytest.mark.parametrize(
    "policy, release",
    [
        ("services:\n  disabled: [netbird]\n", True),
        ("services:\n  enabled: [netbird]\n", False),
        ("validation:\n  required_commands: [netbird]\n", False),
    ],
)
def test_policy_only_planning(root, policy, release):
    stable = ["cudy-tr3000", "gl-mt6000", "rock-pi-e"]
    for name in stable:
        with (root / "config/devices" / f"{name}.yaml").open("a") as stream:
            stream.write("provisional: false\n")
    base = copytree(root / "config", root / "old/config").parent
    device = root / "config/devices/gl-mt6000.yaml"
    with device.open("a") as stream:
        stream.write(policy)
    pr = plan(root, base=base, event="pull_request", main=True, enabled=True)
    push = plan(root, base=base, event="push", main=True, enabled=True)
    assert pr["release"]["incremental"] == push["release"]["incremental"] == ["gl-mt6000"]
    assert pr["release"]["members"] == []
    assert push["release"]["members"] == (stable if release else [])


@pytest.mark.parametrize("eligible", [False, True])
def test_legacy_checkout_matches_migrated_build_inputs(tmp_path, eligible):
    repo = Path(__file__).resolve().parents[1]
    base = tmp_path / "base"
    head = tmp_path / "head"
    for name in ("config", "overlays"):
        copytree(repo / name, head / name)
    stable = ["cudy-tr3000", "gl-mt6000", "rock-pi-e"]
    if eligible:
        for device in stable:
            path = head / "config/devices" / f"{device}.yaml"
            path.write_text(path.read_text().replace("provisional: true", "provisional: false"))
    copytree(head, base)
    yaml = YAML(typ="safe")
    for path in (base / "config").rglob("*.yaml"):
        config = yaml.load(path)
        for field in ("services", "validation"):
            config.pop(field, None)
        yaml.dump(config, path)
    assert resolve(base, legacy=True).devices == resolve(head).devices
    result = plan(head, base=base, event="push", main=True, enabled=True)
    assert result["matrix"]["include"] == []
    assert result["release"]["members"] == []

    # During the transition, a change to policy resolution still exercises all stable images.
    destination = head / "src/openwrt_builder/policy.py"
    destination.parent.mkdir(parents=True)
    destination.write_text("# Moved policy resolution\n")
    result = plan(head, base=base, event="push", main=True, enabled=True)
    assert result["change_scope"] == "image"
    assert result["release"]["incremental"] == stable
    assert result["release"]["members"] == (stable if eligible else [])


def test_modern_base_without_declarations_does_not_infer_policy(root):
    (root / "config/common.yaml").write_text("packages: [netbird]\n")
    assert resolve(root, legacy=True).devices["gl-mt6000"]["services"]["disabled"] == [
        "netbird"
    ]
    marker = root / "src/openwrt_builder/policy.py"
    marker.parent.mkdir(parents=True)
    marker.touch()
    assert resolve(root, legacy=True).devices == resolve(root).devices
