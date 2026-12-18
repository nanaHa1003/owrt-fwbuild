import pytest

from openwrt_builder.inventory import check_capabilities, check_root
from openwrt_builder.models import Services, Validation


def write_init_script(path, mode=0o755):
    path.write_text("#!/bin/sh /etc/rc.common\n")
    path.chmod(mode)


def test_service_scope(tmp_path):
    services = Services(disabled=["lldpd"])
    (tmp_path / "etc/init.d").mkdir(parents=True)
    write_init_script(tmp_path / "etc/init.d/lldpd")
    check_root(tmp_path, services, Validation())
    (tmp_path / "etc/rc.d").mkdir()
    (tmp_path / "etc/rc.d/S90lldpd").touch()
    with pytest.raises(ValueError, match="lldpd"):
        check_root(tmp_path, services, Validation())


def test_wifi_provider():
    good = dict.fromkeys(["wpad-mbedtls", "hostapd-common", "kmod-mt7915e"], "1")
    check_capabilities(good, Validation(checks=["full-wpad"]))
    for additional in [{"wpad-basic-mbedtls": "1"}, {"hostapd-common": "2"}]:
        with pytest.raises(ValueError, match="provider"):
            check_capabilities(good | additional, Validation(checks=["full-wpad"]))


@pytest.mark.parametrize(
    ("missing", "diagnostic"),
    [
        ("wpad-mbedtls", "wpad provider"),
        ("hostapd-common", "wpad provider"),
        ("kmod-mt7915e", "kmod-mt7915e"),
    ],
)
def test_incomplete_full_wpad_inventory(missing, diagnostic):
    installed = dict.fromkeys(
        {"wpad-mbedtls", "hostapd-common", "kmod-mt7915e"} - {missing}, "1"
    )
    with pytest.raises(ValueError, match=diagnostic):
        check_capabilities(
            installed, Validation(checks=["full-wpad"], required_packages=["kmod-mt7915e"])
        )


def test_full_wpad_with_realtek_driver():
    installed = dict.fromkeys(["wpad-mbedtls", "hostapd-common", "kmod-rtw88-8822ce"], "1")
    check_capabilities(installed, Validation(checks=["full-wpad"]))


def test_dependency_checks():
    with pytest.raises(ValueError, match="kmod-wireguard"):
        check_capabilities({}, Validation(required_packages=["kmod-wireguard"]))
    with pytest.raises(ValueError, match="stream"):
        check_capabilities({}, Validation(checks=["mbedtls-stream"]))


def test_absolute_target_alternative(tmp_path):
    (tmp_path / "etc/init.d").mkdir(parents=True)
    (tmp_path / "usr/bin").mkdir(parents=True)
    (tmp_path / "usr/libexec").mkdir()
    link = tmp_path / "usr/bin/lsusb"
    link.symlink_to("/usr/libexec/lsusb-usbutils")
    target = tmp_path / "usr/libexec/lsusb-usbutils"
    target.write_bytes(b"fixture")
    target.chmod(0o755)
    check_root(tmp_path, Services(), Validation(required_commands=["lsusb"]))
    target.chmod(0o644)
    with pytest.raises(ValueError, match="lsusb"):
        check_root(tmp_path, Services(), Validation(required_commands=["lsusb"]))


@pytest.mark.parametrize(
    "target, mode, valid",
    [
        ("../init.d/zram", 0o755, True),
        ("/etc/init.d/zram", 0o755, True),
        ("../init.d/zram", 0o644, False),
        ("../init.d/zram", None, False),
        ("../init.d/missing", 0o755, False),
        ("../init.d/other", 0o755, False),
        ("../../../outside", 0o755, False),
        ("S15zram", 0o755, False),
    ],
)
def test_zram_startup_link(tmp_path, target, mode, valid):
    root = tmp_path / "firmware"
    init = root / "etc/init.d"
    init.mkdir(parents=True)
    write_init_script(init / "other")
    write_init_script(tmp_path / "outside")
    if mode is not None:
        write_init_script(init / "zram", mode)
    rc = root / "etc/rc.d"
    rc.mkdir()
    link = rc / "S15zram"
    link.symlink_to(target)
    services = Services(enabled=["zram"])
    if valid:
        check_root(root, services, Validation())
        (rc / "S16zram").symlink_to("../init.d/other")
        with pytest.raises(ValueError, match="ZRAM"):
            check_root(root, services, Validation())
        (rc / "S16zram").unlink()
        (init / "zram").write_bytes(b"")
    with pytest.raises(ValueError, match="ZRAM"):
        check_root(root, services, Validation())


def test_zram_package_is_required():
    with pytest.raises(ValueError, match="kmod-zram"):
        check_capabilities({}, Validation(required_packages=["kmod-zram"]))


@pytest.mark.parametrize(
    ("config", "disabled"),
    [
        ("config travelmate 'global'\n option trm_enabled '0' # disabled", True),
        (
            'config travelmate "global"\n option trm_enabled 0\n'
            "config uplink\n option trm_enabled 1",
            True,
        ),
        ("config travelmate global\noption trm_enabled 1", False),
        ("config travelmate global\n# option trm_enabled 0", False),
        ("config travelmate global\n# option trm_enabled 0\noption trm_enabled 1", False),
        ("config travelmate global\noption trm_enabled 0\noption trm_enabled 1", False),
        ("config travelmate global\noption trm_enabled 0\noption trm_enabled 0", False),
        ("config travelmate global\noption trm_enabled 0\nconfig travelmate global", False),
        ("config travelmate global\noption trm_enabled 00", False),
        ("config travelmate global\noption trm_enabled 0extra", False),
        ("config travelmate global\nlist trm_enabled 0", False),
        ("config travelmate global\noption trm_enabled 0\nlist trm_enabled 1", False),
        ("config travelmate global\noption trm_debug 0", False),
        ("config travelmate global\nconfig uplink\noption trm_enabled 0", False),
        ("config other global\noption trm_enabled 0", False),
        ("config travelmate guest\noption trm_enabled 0", False),
        (
            "config travelmate global\noption trm_enabled 0\n"
            "option trm_debug 0; option trm_enabled 1",
            False,
        ),
        ("option trm_enabled 0", False),
        ("", False),
    ],
)
def test_travelmate_global_setting(tmp_path, config, disabled):
    (tmp_path / "etc/init.d").mkdir(parents=True)
    write_init_script(tmp_path / "etc/init.d/travelmate")
    (tmp_path / "etc/config").mkdir()
    (tmp_path / "etc/config/travelmate").write_text(config)
    if disabled:
        check_root(tmp_path, Services(), Validation(checks=["travelmate-disabled"]))
    else:
        with pytest.raises(ValueError, match="Travelmate"):
            check_root(tmp_path, Services(), Validation(checks=["travelmate-disabled"]))


@pytest.mark.parametrize(
    "config",
    [
        None,
        "",
        "config queue wan\n# option enabled 0",
        "config queue wan\noption enabled 1",
        "config queue wan\noption enabled 0\noption enabled 1",
        "config queue wan\noption enabled 0;;option enabled 1",
        "config queue wan\nlist enabled 0",
        "config queue wan\noption enabled 0\nconfig queue lan\noption enabled 1",
        "config other wan\noption enabled 0",
    ],
)
def test_sqm_requires_disabled_queues(tmp_path, config):
    init = tmp_path / "etc/init.d"
    init.mkdir(parents=True)
    write_init_script(init / "sqm")
    uci = tmp_path / "etc/config/sqm"
    uci.parent.mkdir()
    if config is not None:
        uci.write_text(config)
    policy = Services(disabled=["sqm"])
    validation = Validation(checks=["sqm-disabled"])
    with pytest.raises(ValueError, match="SQM"):
        check_root(tmp_path, policy, validation)
    if uci.exists():
        uci.unlink()
    uci.symlink_to("/etc/config/sqm")
    with pytest.raises(ValueError, match="unsafe SQM"):
        check_root(tmp_path, policy, validation)
    uci.unlink()
    uci.write_text(
        "config queue 'wan'\noption enabled '0' # off\noption qdisc 'cake'\n"
        "config queue lan\noption enabled 0\n"
    )
    check_root(tmp_path, policy, validation)
    rc = tmp_path / "etc/rc.d"
    rc.mkdir()
    (rc / "S50sqm").symlink_to("../init.d/sqm")
    with pytest.raises(ValueError, match="enabled service: sqm"):
        check_root(tmp_path, policy, validation)


@pytest.mark.parametrize("command", ["netbird", "idevicepair", "lsusb", "sftp-server"])
@pytest.mark.parametrize(
    "kind",
    [
        "regular",
        "empty",
        "non_executable",
        "missing",
        "directory",
        "dangling",
        "absolute",
        "relative",
        "chain",
        "cycle",
        "escape",
        "parent_escape",
    ],
)
def test_target_commands(tmp_path, command, kind):
    root = tmp_path / "root"
    (root / "etc/init.d").mkdir(parents=True)
    write_init_script(root / "etc/init.d/netbird")
    (root / "usr").mkdir()
    (root / "usr/libexec").mkdir()
    if kind == "parent_escape":
        (root / "usr/bin").symlink_to("../..")
    else:
        (root / "usr/bin").mkdir()
    path = root / "usr/bin" / command
    target = root / "usr/libexec/utility"
    if kind in ("regular", "empty", "non_executable"):
        target = path
    elif kind == "directory":
        path.mkdir()
    elif kind == "dangling":
        path.symlink_to("missing")
    elif kind == "absolute":
        path.symlink_to("/usr/libexec/utility")
    elif kind == "relative":
        path.symlink_to("../libexec/utility")
    elif kind == "chain":
        path.symlink_to("alternative")
        path.with_name("alternative").symlink_to("/usr/libexec/utility")
    elif kind == "cycle":
        path.symlink_to(command)
    elif kind in ("escape", "parent_escape"):
        target = tmp_path / command
        if kind == "escape":
            path.symlink_to("../../../" + command)
    target.write_bytes(b"" if kind == "empty" else b"fixture")
    target.chmod(0o644 if kind == "non_executable" else 0o755)
    if kind in ("regular", "absolute", "relative", "chain"):
        check_root(root, Services(), Validation(required_commands=[command]))
    else:
        with pytest.raises(ValueError, match=command):
            check_root(root, Services(), Validation(required_commands=[command]))
