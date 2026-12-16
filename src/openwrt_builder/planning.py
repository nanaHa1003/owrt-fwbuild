import json
from pathlib import Path

from .config import Configuration, resolve
from .models import Channel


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


def plan(
    root: Path,
    *,
    stable_targets: Path | None = None,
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
    support = stable_support(current, stable_targets)
    include = []
    reasons = {}
    reminders = []
    for key, inputs in current.devices.items():
        configured = inputs["firmware"]["channel"]
        selected = channel or configured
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
                "version": current.upstream.stable.version if selected == "stable" else None,
                "provisional": inputs["provisional"],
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
    }
