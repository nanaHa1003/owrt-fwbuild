"""Check requested capabilities against the installed image, including upstream defaults."""

import re
from pathlib import Path

OPTIONAL = {
    "netbird": "netbird",
    "lldpd": "lldpd",
    "travelmate": "travelmate",
    "avahi-nodbus-daemon": "avahi-daemon",
    "usbmuxd": "usbmuxd",
}


def disabled_services(requests: list[str]) -> list[str]:
    return sorted(OPTIONAL[p] for p in set(requests) & OPTIONAL.keys())


def check_capabilities(installed: dict[str, str], requests: list[str]) -> None:
    required = set()
    if "luci-ssl" in requests:
        required.update(
            """luci-light luci-app-package-manager px5g-mbedtls
        luci-theme-bootstrap luci-mod-network luci-app-firewall luci-proto-ipv6
        luci-proto-ppp uhttpd apk-mbedtls dropbear ppp ppp-mod-pppoe kmod-pppoe
        netifd firewall4 dnsmasq odhcp6c odhcpd-ipv6only""".split()
        )
        if not any(re.fullmatch("libustream-mbedtls[0-9]*", p) for p in installed):
            raise ValueError("Missing mbedTLS stream provider")
    if "netbird" in requests:
        required.add("kmod-wireguard")
    if "zram-swap" in requests:
        required.add("kmod-zram")
    if "wpad-mbedtls" in requests:
        providers = {p for p in installed if p == "wpad" or p.startswith("wpad-")}
        if (
            providers != {"wpad-mbedtls"}
            or installed.get("hostapd-common") != installed["wpad-mbedtls"]
        ):
            raise ValueError("Expected one matching full mbedTLS wpad provider")
        required.update({"hostapd-common", "kmod-mt7915e"})
    missing = required - installed.keys()
    if missing:
        raise ValueError(f"Missing image capabilities: {sorted(missing)}")


def executable(root: Path, path: Path) -> bool:
    if path.is_symlink():
        link = path.readlink()
        path = root / link.relative_to("/") if link.is_absolute() else path.parent / link
    return (
        path.resolve().is_relative_to(root.resolve())
        and path.is_file()
        and bool(path.stat().st_mode & 0o111)
    )


def check_root(root: Path, requests: list[str]) -> dict:
    if not (root / "etc/init.d").is_dir():
        raise ValueError("Missing prepared root filesystem")
    disabled = disabled_services(requests)
    for service in disabled:
        if not (root / "etc/init.d" / service).is_file() or any(
            (root / "etc/rc.d").glob(f"S[0-9][0-9]{service}")
        ):
            raise ValueError(f"Missing or unexpectedly enabled service: {service}")
    if "zram-swap" in requests and not any(
        link.is_symlink() and link.resolve() == root / "etc/init.d/zram"
        for link in (root / "etc/rc.d").glob("S[0-9][0-9]zram")
        if link.is_file()
    ):
        raise ValueError("Missing ZRAM startup link")
    binaries = {
        "libimobiledevice-utils": "idevicepair",
        "usbutils": "lsusb",
        "openssh-sftp-server": "sftp-server",
        "netbird": "netbird",
    }
    for package, command in binaries.items():
        if package in requests and not any(
            executable(root, root / d / command)
            for d in ("usr/bin", "usr/libexec", "usr/lib", "usr/sbin", "bin", "sbin")
        ):
            raise ValueError(f"Missing installed command: {command}")
    if "travelmate" in requests and not re.search(
        r"""option\s+trm_enabled\s+['"]?0""", (root / "etc/config/travelmate").read_text()
    ):
        raise ValueError("Travelmate must start disabled")
    return {
        "disabled_services": disabled,
        "commands": [v for k, v in binaries.items() if k in requests],
    }
