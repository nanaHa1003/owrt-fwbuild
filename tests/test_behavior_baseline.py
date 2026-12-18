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


def test_resolved_firmware_baseline():
    expected = YAML(typ="safe").load(Path(__file__).parent / "fixtures/resolved-baseline.yaml")
    config = resolve(REPO)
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


@pytest.mark.parametrize("eligible", [False, True], ids=["provisional", "eligible"])
@pytest.mark.parametrize(
    ("path", "before", "after", "incremental", "manual", "release", "scope"),
    [
        ("config/common.yaml", "  - nano", "  - vim", STABLE, [SNAPSHOT], True, "none"),
        (
            "config/features/wifi-full.yaml",
            "wpad-mbedtls]",
            "wpad-mbedtls, htop-test]",
            STABLE[:2],
            [],
            True,
            "none",
        ),
        (
            "config/devices/gl-mt6000.yaml",
            "",
            "packages: [htop-test]\n",
            ["gl-mt6000"],
            [],
            True,
            "none",
        ),
        ("config/external/upx.yaml", "e227cff8", "ffffffff", STABLE, [SNAPSHOT], True, "none"),
        (
            "overlays/features/usb-tethering/etc/hotplug.d/usb/40-usbmuxd",
            "",
            "# Validation fixture\n",
            ["cudy-tr3000"],
            [],
            True,
            "none",
        ),
        (
            "src/openwrt_builder/validation.py",
            "",
            "# Inspection\n",
            STABLE,
            [SNAPSHOT],
            False,
            "validation",
        ),
        (
            "src/openwrt_builder/inventory.py",
            "",
            "# Inventory inspection\n",
            STABLE,
            [SNAPSHOT],
            False,
            "validation",
        ),
        (
            "src/openwrt_builder/policy.py",
            "",
            "# Service inputs\n",
            STABLE,
            [SNAPSHOT],
            True,
            "image",
        ),
        ("scripts/build.py", "", "# Build inputs\n", STABLE, [SNAPSHOT], True, "image"),
        ("src/openwrt_builder/publication.py", "", "# Release-only\n", [], [], False, "none"),
        ("README.md", "", "# Documentation\n", [], [], False, "none"),
    ],
)
def test_change_impact_baseline(
    tmp_path, path, before, after, incremental, manual, release, scope, eligible
):
    head = tmp_path / "head"
    for folder in ("config", "overlays"):
        copytree(REPO / folder, head / folder)
    source = head / path
    if not source.exists():
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes((REPO / path).read_bytes())
    if eligible:
        for device in STABLE:
            config = head / "config/devices" / f"{device}.yaml"
            config.write_text(
                config.read_text().replace("provisional: true", "provisional: false")
            )
    base = copytree(head, tmp_path / "base")
    original = source.read_text()
    assert before in original
    source.write_text(original.replace(before, after, 1) if before else original + after)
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
        assert {builder["builder"] for builder in result["builders"]["include"]} == {
            "25.12.6-rockchip-armv8" if key == "rock-pi-e" else "25.12.6-mediatek-filogic"
            for key in expected
        }
