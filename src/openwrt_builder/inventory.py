"""Check requested capabilities against the installed image, including upstream defaults."""

import re
import shlex
import stat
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
    """Resolve each component inside the target, including absolute alternatives."""
    pending = list(path.relative_to(root).parts)
    current = root
    links = 0
    try:
        while pending:
            part = pending.pop(0)
            if part == "..":
                if current == root:
                    return False
                current = current.parent
                continue
            entry = current / part
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode):
                links += 1
                if links > 40:
                    return False
                link = entry.readlink()
                if link.is_absolute():
                    current = root
                    link = link.relative_to(link.anchor)
                pending[:0] = link.parts
            elif stat.S_ISDIR(info.st_mode):
                current = entry
            else:
                return (
                    not pending
                    and stat.S_ISREG(info.st_mode)
                    and info.st_size > 0
                    and bool(info.st_mode & 0o111)
                )
    except OSError:
        return False
    return False


def check_travelmate(config: str) -> None:
    """Accept only an unambiguous disabled setting in the named global section."""
    in_global = seen_global = False
    settings = []
    for line in config.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";")
        lexer.whitespace_split = True
        tokens = list(lexer)
        if ";" in tokens:
            raise ValueError("Expected one Travelmate directive per line")
        if not tokens:
            continue
        if tokens[0] == "config":
            in_global = tokens[2:] == ["global"]
            if in_global:
                if seen_global or tokens[1] != "travelmate":
                    raise ValueError("Invalid or duplicate Travelmate global section")
                seen_global = True
        elif in_global and tokens[1:2] == ["trm_enabled"]:
            settings.append(tokens)
    if settings != [["option", "trm_enabled", "0"]]:
        raise ValueError("Travelmate must have exactly one disabled global setting")


def check_root(root: Path, requests: list[str]) -> dict:
    if root.is_symlink() or not (root / "etc/init.d").is_dir():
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
    if "travelmate" in requests:
        check_travelmate((root / "etc/config/travelmate").read_text())
    return {
        "disabled_services": disabled,
        "commands": [v for k, v in binaries.items() if k in requests],
    }
