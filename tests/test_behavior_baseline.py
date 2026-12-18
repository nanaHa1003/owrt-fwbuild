"""Record the effective firmware inputs before the core refactor."""

from pathlib import Path
from shutil import copytree

import pytest
from ruamel.yaml import YAML

from openwrt_builder.config import resolve
from openwrt_builder.planning import plan
from openwrt_builder.publication import check_contract

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = "bpi-r4-pro-4e"
STABLE = ["cudy-tr3000", "gl-mt6000", "rock-pi-e"]


def test_resolved_firmware_baseline(historical_root):
    expected = YAML(typ="safe").load(Path(__file__).parent / "fixtures/resolved-baseline.yaml")
    config = resolve(historical_root)
    version = expected["stable_version"]
    assert config.upstream.stable.version == version
    assert config.devices.keys() == expected["devices"].keys()
    for device, baseline in expected["devices"].items():
        channel = baseline["channel"]
        actual = config.build_inputs(device, channel, manual=channel == "snapshot").model_dump(
            mode="json"
        )
        for field in ("name", "profile", "target"):
            assert actual[field] == baseline[field], (device, field)
        assert actual["firmware"] == {"channel": channel, "filesystem": "squashfs"}
        assert actual["build_enabled"] is actual["provisional"] is True
        packages = sorted(
            expected["shared_packages"].split() + baseline.get("packages", "").split()
        )
        assert actual["packages"] == packages, device
        assert actual["services"]["disabled"] == baseline["disabled"], device
        assert actual["services"]["enabled"] == (["zram"] if device == SNAPSHOT else [])
        assert actual["external_packages"] == expected["external_packages"], device
        assert actual["overlays"] == (
            expected["shared_overlays"] | baseline.get("overlays", {})
        ), device
        assert actual["artifacts"] == [
            {"type": kind, "pattern": "*" + suffix, "purposes": uses, "required": True}
            for kind, suffix, uses in baseline["media"]
        ], device
        prefix = "-".join(
            [
                "openwrt",
                *([version] if channel == "stable" else []),
                baseline["target"].replace("/", "-"),
                baseline["profile"],
            ]
        )
        check_contract(
            {
                "version": version if channel == "stable" else "SNAPSHOT",
                "channel": channel,
                "filesystem": "squashfs",
                "image_prefix": prefix,
                "external_packages": expected["external_packages"],
                "artifacts": [
                    {"type": kind, "filename": prefix + suffix, "purposes": uses}
                    for kind, suffix, uses in baseline["media"]
                ],
            },
            actual,
        )


def assert_builders(result, config):
    version = config.upstream.stable.version
    targets = {
        config.resolved_devices[row["device"]].target for row in result["matrix"]["include"]
    }
    assert {builder["builder"] for builder in result["builders"]["include"]} == {
        f"{version}-{target.replace('/', '-')}" for target in targets
    }


def test_live_configuration_selects_enabled_stable_candidates():
    config = resolve(REPO)
    result = plan(REPO, event="pull_request", main=True, enabled=True)
    stable = sorted(
        key
        for key, device in config.resolved_devices.items()
        if device.build_enabled and device.firmware.channel == "stable"
    )
    snapshots = sorted(
        key
        for key, device in config.resolved_devices.items()
        if device.build_enabled and device.firmware.channel == "snapshot"
    )
    assert [row["device"] for row in result["matrix"]["include"]] == stable
    assert all(not row["publish"] for row in result["matrix"]["include"])
    assert result["manual_snapshots"] == snapshots
    assert result["release"]["members"] == []
    assert_builders(result, config)


def update_yaml(path, change):
    yaml = YAML()
    data = yaml.load(path)
    change(data)
    yaml.dump(data, path)
    assert yaml.load(path) == data


def update_pin(pin):
    from hashlib import sha256

    major, minor, patch = map(int, pin["tag"][1:].split("."))
    old = pin["tag"][1:]
    version = f"{major}.{minor}.{patch + 1}"
    pin["tag"] = "v" + version
    for field in ("asset", "member"):
        pin[field] = pin[field].replace(old, version)
    pin["sha256"] = sha256(b"reviewed archive fixture").hexdigest()
    pin["executable_sha256"] = sha256(b"reviewed executable fixture").hexdigest()


@pytest.mark.parametrize("eligible", [False, True], ids=["provisional", "eligible"])
@pytest.mark.parametrize(
    "case,incremental,manual,release,scope",
    [
        ("common", STABLE, [SNAPSHOT], True, "none"),
        ("common-overlay", STABLE, [SNAPSHOT], True, "none"),
        ("wifi", STABLE[:2], [], True, "none"),
        ("device", ["gl-mt6000"], [], True, "none"),
        ("external", STABLE, [SNAPSHOT], True, "none"),
        ("feature-overlay", ["cudy-tr3000"], [], True, "none"),
        ("src/openwrt_builder/validation.py", STABLE, [SNAPSHOT], False, "validation"),
        ("src/openwrt_builder/inventory.py", STABLE, [SNAPSHOT], False, "validation"),
        ("src/openwrt_builder/policy.py", STABLE, [SNAPSHOT], True, "image"),
        ("scripts/build.py", STABLE, [SNAPSHOT], True, "image"),
        ("src/openwrt_builder/publication.py", [], [], False, "none"),
        ("README.md", [], [], False, "none"),
    ],
)
def test_change_impact_baseline(
    tmp_path, historical_root, case, incremental, manual, release, scope, eligible
):
    head = historical_root
    if eligible:
        for device in STABLE:
            update_yaml(
                head / "config/devices" / f"{device}.yaml",
                lambda data: data.update(provisional=False),
            )
    base = copytree(head, tmp_path / "base")
    if case == "common":
        update_yaml(
            head / "config/common.yaml", lambda data: data["packages"].append("fixture")
        )
    elif case == "wifi":
        update_yaml(
            head / "config/features/wifi-full.yaml",
            lambda data: data["packages"].extend(["-iw", "iw-full"]),
        )
    elif case == "device":
        update_yaml(
            head / "config/devices/gl-mt6000.yaml",
            lambda data: data.setdefault("packages", []).append("fixture"),
        )
    elif case == "external":
        update_yaml(head / "config/external/upx.yaml", update_pin)
    else:
        paths = {
            "feature-overlay": "overlays/features/usb-tethering/etc/hotplug.d/usb/40-usbmuxd",
            "common-overlay": "overlays/common/lib/upgrade/keep.d/optional-services",
        }
        path = head / paths.get(case, case)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as out:
            out.write("\n# Test change\n")

    config = resolve(head)
    for event in ("pull_request", "push"):
        members = STABLE if event == "push" and eligible and release else []
        result = plan(head, base=base, event=event, main=True, enabled=True)
        assert result["change_scope"] == scope
        assert result["manual_snapshots"] == manual
        assert result["release"]["incremental"] == incremental
        assert result["release"]["members"] == members
        assert result["release"]["excluded"][SNAPSHOT] == "provisional"
        assert result["release"]["eligible_stable"] == (STABLE if eligible else [])
        expected = members or incremental
        rows = result["matrix"]["include"]
        assert [row["device"] for row in rows] == expected
        assert [row["device"] for row in rows if row["publish"]] == members
        assert all(not row["migration"] and row["channel"] == "stable" for row in rows)
        assert_builders(result, config)


def test_flow_and_block_config_have_same_plan(tmp_path, historical_root):
    base = copytree(historical_root, tmp_path / "base")
    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    for path in (historical_root / "config").rglob("*.yaml"):
        data = yaml.load(path)
        yaml.dump(data, path)
    result = plan(historical_root, base=base, event="push", main=True, enabled=True)
    assert result["matrix"]["include"] == []
    assert result["release"]["members"] == []
    assert resolve(historical_root) == resolve(base)
