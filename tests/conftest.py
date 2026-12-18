import json
import re
from pathlib import Path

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


@pytest.fixture
def renovate_rule():
    """Find the single dependency match for the input Renovate scans."""
    managers = json.loads(Path("renovate.json").read_text())["customManagers"]

    def find(path):
        source = Path(path).read_text()
        matches = [
            (manager, match.groupdict())
            for manager in managers
            if any(re.search(pattern[1:-1], path) for pattern in manager["managerFilePatterns"])
            for pattern in manager["matchStrings"]
            for match in re.finditer(pattern.replace("(?<", "(?P<"), source)
        ]
        assert len(matches) == 1, (path, matches)
        return matches[0]

    return find


@pytest.fixture
def historical_root(tmp_path):
    from ruamel.yaml import YAML

    yaml = YAML()
    files = yaml.load(Path(__file__).parent / "fixtures/historical-inputs.yaml")
    checkout = tmp_path / "historical"
    for name, contents in files.items():
        path = checkout / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.startswith("overlays/"):
            path.write_text(contents)
            path.chmod(0o644)
        else:
            yaml.dump(contents, path)
    return checkout
