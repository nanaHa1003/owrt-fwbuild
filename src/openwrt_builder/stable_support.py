"""Read stable profile indexes and identify newly supported snapshot devices."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import Configuration
from .upstream import download, target_index


def stable_support(config: Configuration, targets: Path | None) -> dict[str, str]:
    if targets is None:
        return dict.fromkeys(config.resolved_devices, "unchecked")
    profiles = {}
    for target in sorted({item.target for item in config.resolved_devices.values()}):
        path = targets / target / "profiles.json"
        index = json.loads(path.read_bytes())
        if (
            not isinstance(index, dict)
            or index.get("target") != target
            or index.get("version_number") != config.upstream.stable.version
            or not isinstance(index.get("profiles"), dict)
        ):
            raise ValueError(f"Invalid or mismatched stable index: {path}")
        profiles[target] = index["profiles"]
    return evaluate_support(config, profiles)


def evaluate_support(config: Configuration, profiles: dict[str, dict]) -> dict[str, str]:
    return {
        key: "supported" if item.profile in profiles[item.target] else "unsupported"
        for key, item in config.resolved_devices.items()
    }


def update_support(current: Configuration, previous: Configuration) -> tuple[dict, set[str]]:
    version = current.upstream.stable.version
    with TemporaryDirectory() as folder:
        work = Path(folder)
        versions = work / "versions.json"
        download("https://downloads.openwrt.org/.versions.json", versions)
        if json.loads(versions.read_bytes()).get("stable_version") != version:
            raise ValueError(f"OpenWrt does not list {version} as the current stable release")
        targets = work / "current"
        snapshots = {
            key: item
            for key, item in current.resolved_devices.items()
            if item.firmware.channel == "snapshot" and item.build_enabled
        }
        for target in sorted({item.target for item in current.resolved_devices.values()}):
            path = targets / target
            path.mkdir(parents=True)
            target_index(path, current.upstream, target, stable=True)
        support = stable_support(current, targets)
        candidates = set()
        old_profiles = {}
        for key, item in snapshots.items():
            if support[key] != "supported":
                continue
            target = item.target
            if target not in old_profiles:
                path = work / "previous" / target
                path.mkdir(parents=True)
                index, *_ = target_index(path, previous.upstream, target, stable=True)
                old_profiles[target] = index["profiles"]
            if item.profile not in old_profiles[target]:
                candidates.add(key)
    return support, candidates
