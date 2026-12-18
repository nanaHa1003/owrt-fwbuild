"""Resolve startup policy and verification requirements from configuration layers."""

from .models import Layer, Services, Validation

ROUTING_AND_LUCI = """
luci-light luci-app-package-manager px5g-mbedtls luci-theme-bootstrap
luci-mod-network luci-app-firewall luci-proto-ipv6 luci-proto-ppp
uhttpd apk-mbedtls dropbear ppp ppp-mod-pppoe kmod-pppoe
netifd firewall4 dnsmasq odhcp6c odhcpd-ipv6only
""".split()


def legacy_policy(packages: list[str]) -> Layer:
    """Recover effective policy for base checkouts from before explicit policy fields."""
    requested = set(packages)
    disabled = {
        "netbird": "netbird",
        "lldpd": "lldpd",
        "travelmate": "travelmate",
        "avahi-nodbus-daemon": "avahi-daemon",
        "usbmuxd": "usbmuxd",
    }
    commands = {
        "libimobiledevice-utils": "idevicepair",
        "usbutils": "lsusb",
        "openssh-sftp-server": "sftp-server",
        "netbird": "netbird",
    }
    dependencies = {
        "luci-ssl": ROUTING_AND_LUCI,
        "netbird": ["kmod-wireguard"],
        "zram-swap": ["kmod-zram"],
        "wpad-mbedtls": ["hostapd-common", "kmod-mt7915e"],
    }
    checks = {
        "luci-ssl": "mbedtls-stream",
        "wpad-mbedtls": "full-wpad",
        "travelmate": "travelmate-disabled",
    }
    return Layer(
        services=Services(
            disabled=[value for key, value in disabled.items() if key in requested],
            enabled=["zram"] if "zram-swap" in requested else [],
        ),
        validation=Validation(
            required_packages=[
                item
                for key, items in dependencies.items()
                if key in requested
                for item in items
            ],
            required_commands=[value for key, value in commands.items() if key in requested],
            checks=[value for key, value in checks.items() if key in requested],
        ),
    )


def merge_policy(layers: list[Layer]) -> tuple[Services, Validation]:
    disabled = {name for layer in layers for name in layer.services.disabled}
    enabled = {name for layer in layers for name in layer.services.enabled}
    if conflict := disabled & enabled:
        raise ValueError(f"Conflicting service states: {sorted(conflict)}")
    services = Services(disabled=sorted(disabled), enabled=sorted(enabled))
    validation = Validation(
        required_packages=sorted(
            {name for layer in layers for name in layer.validation.required_packages}
        ),
        required_commands=sorted(
            {name for layer in layers for name in layer.validation.required_commands}
        ),
        checks=sorted({name for layer in layers for name in layer.validation.checks}),
    )
    return services, validation
