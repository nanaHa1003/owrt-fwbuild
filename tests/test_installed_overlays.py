from pathlib import Path
from shutil import copy2

import pytest

from openwrt_builder.config import resolve
from openwrt_builder.inventory import check_overlay_files, verify_inventory

REPO = Path(__file__).resolve().parents[1]
SERVICE_LINKS = "lib/upgrade/keep.d/optional-services"
NETBIRD_STATE = "lib/upgrade/keep.d/netbird"
USB_HOOK = "etc/hotplug.d/usb/40-usbmuxd"


def test_upgrade_retention_matches_named_policy():
    # This is the preservation policy for optional administrator-managed services.
    # ZRAM follows its upstream enabled policy, and future services need their own review.
    names = {
        "lldpd",
        "netbird",
        "travelmate",
        "avahi-daemon",
        "usbmuxd",
        "lm-sensors",
        "nlbwmon",
        "sqm",
    }
    path = REPO / "overlays/common" / SERVICE_LINKS
    patterns = [
        line for line in path.read_text().splitlines() if line and not line.startswith("#")
    ]
    assert sorted(patterns) == sorted(f"/etc/rc.d/[SK][0-9][0-9]{name}" for name in names)
    devices = resolve(REPO).resolved_devices.values()
    disabled = set()
    for inputs in devices:
        assert SERVICE_LINKS in inputs.overlays
        disabled.update(inputs.services.disabled)
        assert (NETBIRD_STATE in inputs.overlays) == ("netbird" in inputs.packages)
        assert (USB_HOOK in inputs.overlays) == ("usbmuxd" in inputs.packages)
    assert names <= disabled
    assert (REPO / "overlays/features/netbird" / NETBIRD_STATE).read_text().splitlines() == [
        "/root/.config/netbird/"
    ]


@pytest.mark.parametrize(
    "problem",
    ["valid", "missing", "bytes", "mode", "link", "parent-link", "directory", "escape"],
)
def test_installed_overlays_are_regular_and_unchanged(tmp_path, historical_root, problem):
    inputs = resolve(historical_root).resolved_devices["cudy-tr3000"]
    root = tmp_path / "root"
    overlay_files = {
        SERVICE_LINKS: "common",
        NETBIRD_STATE: "features/netbird",
        USB_HOOK: "features/usb-tethering",
    }
    for name, layer in overlay_files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        copy2(historical_root / "overlays" / layer / name, path)
    hook = root / USB_HOOK
    if problem == "valid":
        check_overlay_files(root, inputs.overlays)
        return
    if problem == "missing":
        hook.unlink()
    elif problem == "bytes":
        hook.write_text("modified")
    elif problem == "mode":
        hook.chmod(0o755)
    elif problem in {"link", "parent-link"}:
        replaced = hook if problem == "link" else hook.parent
        outside = tmp_path / "outside"
        replaced.rename(outside)
        replaced.symlink_to(outside)
    elif problem == "directory":
        hook.unlink()
        hook.mkdir()
    elif problem == "escape":
        inputs.overlays["../outside"] = inputs.overlays[USB_HOOK]
    with pytest.raises(ValueError, match="[Oo]verlay"):
        check_overlay_files(root, inputs.overlays)


@pytest.mark.parametrize("filesystem", ["squashfs", "ext4"])
def test_packaged_overlay_verification(tmp_path, historical_root, monkeypatch, filesystem):
    from openwrt_builder import inventory

    config = resolve(historical_root)
    inputs = config.resolved_devices["rock-pi-e"]
    inputs.firmware.filesystem = filesystem
    root = tmp_path / "root"
    for name in inputs.overlays:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        layer = "common" if name == SERVICE_LINKS else "features/netbird"
        copy2(historical_root / "overlays" / layer / name, path)
    builder = tmp_path / "builder"
    image = builder / "build_dir/target-test/linux-test/root.squashfs"
    image.parent.mkdir(parents=True)
    image.touch()
    monkeypatch.setattr(inventory, "check_root", lambda *args: {})
    calls = []
    altered = False

    def extract(args, *, capture_output, check):
        calls.append(args)
        assert capture_output and check
        assert args[:4] == ["unsquashfs", "-no-wildcards", "-no-progress", "-strict-errors"]
        assert args[6] == image
        for name in args[7:]:
            path = args[5] / name
            path.parent.mkdir(parents=True, exist_ok=True)
            copy2(root / name, path)
        if altered:
            (args[5] / SERVICE_LINKS).write_text("different payload")

    monkeypatch.setattr(inventory.subprocess, "run", extract)
    result = verify_inventory(root, builder, inputs)
    expected = ["staging", "prepared_root"]
    if filesystem == "squashfs":
        expected.append("squashfs_payload")
    assert result["overlay_checks"] == expected
    assert len(calls) == int(filesystem == "squashfs")
    if filesystem == "squashfs":
        altered = True
        with pytest.raises(ValueError, match="Installed overlay verification failed"):
            verify_inventory(root, builder, inputs)
