import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import Configuration, resolve
from .models import Channel
from .upstream import download, target_index


def core_inputs(root: Path) -> dict[Path, bytes]:
    paths = [root / "pyproject.toml"]
    for directory in ("scripts", "src"):
        paths.extend((root / directory).rglob("*.py"))
    return {path.relative_to(root): path.read_bytes() for path in paths if path.is_file()}


def stable_support(config: Configuration, targets: Path | None) -> dict[str, str]:
    if targets is None:
        return dict.fromkeys(config.devices, "unchecked")
    profiles = {}
    for target in sorted({item["target"] for item in config.devices.values()}):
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
    return {
        key: "supported" if item["profile"] in profiles[item["target"]] else "unsupported"
        for key, item in config.devices.items()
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
            for key, item in current.devices.items()
            if item["firmware"]["channel"] == "snapshot" and item["build_enabled"]
        }
        for target in sorted({item["target"] for item in current.devices.values()}):
            path = targets / target
            path.mkdir(parents=True)
            target_index(path, current.upstream, target, stable=True)
        support = stable_support(current, targets)
        candidates = set()
        old_profiles = {}
        for key, item in snapshots.items():
            if support[key] != "supported":
                continue
            target = item["target"]
            if target not in old_profiles:
                path = work / "previous" / target
                path.mkdir(parents=True)
                index, *_ = target_index(path, previous.upstream, target, stable=True)
                old_profiles[target] = index["profiles"]
            if item["profile"] not in old_profiles[target]:
                candidates.add(key)
    return support, candidates


def plan(
    root: Path,
    *,
    stable_targets: Path | None = None,
    verify_update: bool = False,
    event: str = "local",
    base: Path | None = None,
    device: str | None = None,
    channel: Channel | None = None,
) -> dict:
    current = resolve(root)
    if device is not None and device not in current.devices:
        raise ValueError(f"Unknown device: {device}")
    if channel and not device:
        raise ValueError("A channel override requires --device")
    previous = resolve(base) if base and not device else None
    core_changed = previous is not None and core_inputs(root) != core_inputs(base)
    if verify_update and (not previous or stable_targets):
        raise ValueError("--verify-update requires --base and official indexes")
    version = current.upstream.stable.version
    old_version = previous.upstream.stable.version if previous else version
    if tuple(map(int, version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError(f"Stable downgrade rejected: {old_version} to {version}")
    updated = version != old_version
    candidates = set()
    if verify_update and updated:
        support, candidates = update_support(current, previous)
    else:
        support = stable_support(current, stable_targets)
    include = []
    reasons = {}
    reminders = []
    for key, inputs in current.devices.items():
        configured = inputs["firmware"]["channel"]
        if not inputs["build_enabled"]:
            if key == device:
                raise ValueError(f"Builds disabled for {key}")
            reasons[key] = "disabled"
            continue
        selected = "stable" if key in candidates else channel or configured
        if (
            (device is None or key == device)
            and selected == "stable"
            and support[key] == "unsupported"
        ):
            raise ValueError(f"{key}: Unsupported stable profile: {inputs['profile']}")
        if device is not None:
            if key != device:
                reasons[key] = "not_requested"
                continue
            reason = "manual"
        elif key in candidates:
            reason = "new_stable_support"
        elif previous is None:
            reason = "initial"
        elif previous.devices.get(key) != inputs:
            reason = "configuration_changed"
        elif getattr(previous.upstream, configured) != getattr(current.upstream, configured):
            reason = "upstream_changed"
        elif core_changed:
            reason = "core_changed"
        else:
            reasons[key] = "unchanged"
            continue
        if selected == "snapshot" and not device:
            reminders.append(key)
            reasons[key] = "manual_required"
            continue
        reasons[key] = reason
        include.append(
            {
                "device": key,
                "channel": selected,
                "migration": key in candidates,
                "version": current.upstream.stable.version if selected == "stable" else None,
                "provisional": inputs["provisional"],
                "release_eligible": (
                    not inputs["provisional"]
                    and key not in candidates
                    and not channel
                    and event in {"push", "workflow_dispatch"}
                    and selected == configured
                ),
            }
        )
    if previous:
        for key in sorted(previous.devices.keys() - current.devices.keys()):
            reasons[key] = "removed"
    return {
        "matrix": {"include": include},
        "reasons": reasons,
        "manual_snapshots": reminders,
        "stable_support": support,
        "stable_update": updated,
    }
