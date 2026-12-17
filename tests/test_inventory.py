import pytest

from openwrt_builder.inventory import check_capabilities, check_root, disabled_services


def test_service_scope(tmp_path):
    assert disabled_services(["lldpd", "lldpd", "-netbird", "dnsmasq"]) == ["lldpd"]
    (tmp_path / "etc/init.d").mkdir(parents=True)
    (tmp_path / "etc/init.d/lldpd").touch()
    check_root(tmp_path, ["lldpd"])
    (tmp_path / "etc/rc.d").mkdir()
    (tmp_path / "etc/rc.d/S90lldpd").touch()
    with pytest.raises(ValueError, match="lldpd"):
        check_root(tmp_path, ["lldpd"])


def test_wifi_provider():
    good = dict.fromkeys(["wpad-mbedtls", "hostapd-common", "kmod-mt7915e"], "1")
    check_capabilities(good, ["wpad-mbedtls"])
    for additional in [{"wpad-basic-mbedtls": "1"}, {"hostapd-common": "2"}]:
        with pytest.raises(ValueError, match="provider"):
            check_capabilities(good | additional, ["wpad-mbedtls"])


def test_dependency_checks():
    with pytest.raises(ValueError, match="kmod-wireguard"):
        check_capabilities({}, ["netbird"])
    with pytest.raises(ValueError, match="stream"):
        check_capabilities({}, ["luci-ssl"])


def test_absolute_target_alternative(tmp_path):
    (tmp_path / "etc/init.d").mkdir(parents=True)
    (tmp_path / "usr/bin").mkdir(parents=True)
    (tmp_path / "usr/libexec").mkdir()
    link = tmp_path / "usr/bin/lsusb"
    link.symlink_to("/usr/libexec/lsusb-usbutils")
    target = tmp_path / "usr/libexec/lsusb-usbutils"
    target.touch()
    target.chmod(0o755)
    check_root(tmp_path, ["usbutils"])
    target.chmod(0o644)
    with pytest.raises(ValueError, match="lsusb"):
        check_root(tmp_path, ["usbutils"])


def test_zram_keeps_upstream_startup(tmp_path):
    (tmp_path / "etc/init.d").mkdir(parents=True)
    (tmp_path / "etc/init.d/zram").touch()
    (tmp_path / "etc/rc.d").mkdir()
    with pytest.raises(ValueError, match="ZRAM"):
        check_root(tmp_path, ["zram-swap"])
    (tmp_path / "etc/rc.d/S15zram").symlink_to("../init.d/zram")
    check_root(tmp_path, ["zram-swap"])
    with pytest.raises(ValueError, match="kmod-zram"):
        check_capabilities({}, ["zram-swap"])
