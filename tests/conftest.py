import pytest


@pytest.fixture
def root(tmp_path):
    config = tmp_path / "config"
    (config / "devices").mkdir(parents=True)
    (config / "features").mkdir()
    (config / "upstream.yaml").write_text("""\
stable:
  version: "25.12.6"
  base_url: https://downloads.openwrt.org/releases
snapshot:
  base_url: https://downloads.openwrt.org/snapshots
""")
    (config / "common.yaml").write_text("packages: [luci]")
    (config / "features/monitoring.yaml").write_text("packages: [htop]")
    for key in ("cudy-tr3000", "gl-mt6000", "rock-pi-e", "bpi-r4-pro-4e"):
        channel = "snapshot" if key == "bpi-r4-pro-4e" else "stable"
        features = "[]" if key == "cudy-tr3000" else "[monitoring]"
        (config / f"devices/{key}.yaml").write_text(f"""\
name: {key}
target: test/target
profile: test_{key}
firmware:
  channel: {channel}
  filesystem: squashfs
features: {features}
artifacts:
  - type: sysupgrade
    purposes: [upgrade]
    pattern: "*-squashfs-sysupgrade.bin"
""")
    return tmp_path
