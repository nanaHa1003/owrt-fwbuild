import json
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from ruamel.yaml import YAML

from .config import Configuration, eligible, resolve
from .models import Channel, ResolvedDevice
from .upstream import download, target_index


def project_scope(root: Path, base: Path) -> str:
    def read(checkout: Path):
        path = checkout / "pyproject.toml"
        if not path.exists():
            return None, {}
        try:
            with path.open("rb") as stream:
                data = tomllib.load(stream)
        except (tomllib.TOMLDecodeError, UnicodeError) as exc:
            raise ValueError(f"Invalid TOML in {path}: {exc}") from exc
        project = data.pop("project", {})
        runtime = (
            data.pop("build-system", None),
            project.pop("dependencies", None),
            project.pop("requires-python", None),
        )
        for key in (
            "description",
            "readme",
            "authors",
            "maintainers",
            "keywords",
            "classifiers",
            "urls",
        ):
            project.pop(key, None)
        optional = project.pop("optional-dependencies", {})
        optional.pop("dev", None)
        tools = data.pop("tool", {})
        for key in ("ruff", "pytest"):
            tools.pop(key, None)
        return runtime, (data, project, optional, tools)

    before, after = read(base), read(root)
    if before[0] != after[0]:
        return "image"
    if before[1] != after[1]:
        return "validation"
    return "none"


def change_scope(root: Path, base: Path, project: str) -> str:
    """Separate firmware production from validation and release administration."""
    workflow = Path(".github/workflows/build.yml")
    paths = {workflow}
    for checkout in (root, base):
        for directory in ("src", "scripts"):
            paths.update(p.relative_to(checkout) for p in (checkout / directory).rglob("*.py"))
    scope = project
    if scope == "image":
        return scope
    for path in sorted(paths):
        before, after = (
            p.read_bytes() if p.is_file() else None for p in (base / path, root / path)
        )
        if before == after:
            continue
        if path == workflow and before and after:
            left, right = (YAML(typ="safe", pure=True).load(data) for data in (before, after))
            if isinstance(left, dict) and isinstance(right, dict):
                for config in (left, right):
                    config.get("jobs", {}).pop("publish", None)
                if left == right:
                    continue
        if str(path) in {
            "scripts/publish.py",
            "scripts/cleanup.py",
            "scripts/refresh_external.py",
            "src/openwrt_builder/publication.py",
            "src/openwrt_builder/releases.py",
        }:
            continue
        if str(path) in {
            "scripts/build.py",
            "src/openwrt_builder/build.py",
            "src/openwrt_builder/upstream.py",
            "src/openwrt_builder/external.py",
            "src/openwrt_builder/policy.py",
            "src/openwrt_builder/config.py",
        }:
            return "image"
        scope = "validation"
    return scope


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


def image_inputs(device: ResolvedDevice | None) -> tuple:
    if device is None:
        return ()
    return (
        device.target,
        device.profile,
        device.firmware,
        device.packages,
        device.external_packages,
        device.overlays,
        device.services.disabled,
    )


def plan(
    root: Path,
    *,
    stable_targets: Path | None = None,
    verify_update: bool = False,
    event: str = "local",
    main: bool = False,
    enabled: bool = False,
    publish: bool = False,
    full_stable: bool = False,
    base: Path | None = None,
    device: str | None = None,
    channel: Channel | None = None,
) -> dict:
    current = resolve(root)
    if device is not None and device not in current.resolved_devices:
        raise ValueError(f"Unknown device: {device}")
    if channel and not device:
        raise ValueError("A channel override requires --device")
    stable = eligible(current, "stable")
    if full_stable and (base or device or channel):
        raise ValueError("Full stable selection cannot include a device or override")
    if publish:
        if event != "workflow_dispatch" or not main or not enabled or channel:
            raise ValueError(
                "Publishing requires main, configured channel and RELEASES_ENABLED=true"
            )
        if not full_stable and device not in eligible(current, "snapshot"):
            raise ValueError(
                "Partial stable, disabled and provisional publication is forbidden"
            )
    previous = resolve(base, legacy=True) if base and not device else None
    project = project_scope(root, base) if previous else "none"
    scope = change_scope(root, base, project) if previous else "none"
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
    for key, inputs in current.resolved_devices.items():
        configured = inputs.firmware.channel
        if not inputs.build_enabled:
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
            raise ValueError(f"{key}: Unsupported stable profile: {inputs.profile}")
        if device is not None:
            if key != device:
                reasons[key] = "not_requested"
                continue
            reason = "manual"
        elif full_stable:
            if key not in stable:
                reasons[key] = "outside_stable_set"
                continue
            reason = "full_stable"
        elif key in candidates:
            reminders.append(key)
            reason = "new_stable_support"
        elif previous is None:
            reason = "initial"
        elif previous.resolved_devices.get(key) != inputs:
            reason = "configuration_changed"
        elif getattr(previous.upstream, configured) != getattr(current.upstream, configured):
            reason = "upstream_changed"
        elif scope != "none":
            reason = f"{scope}_changed"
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
                "provisional": inputs.provisional,
                "release_eligible": (
                    not inputs.provisional
                    and key not in candidates
                    and not channel
                    and main
                    and event in {"push", "workflow_dispatch"}
                    and selected == configured
                ),
            }
        )
    if previous:
        for key in sorted(previous.resolved_devices.keys() - current.resolved_devices.keys()):
            reasons[key] = "removed"
    incremental = [row["device"] for row in include if not full_stable]
    trigger = "no_eligible_image_change"
    members = []
    if publish:
        members = stable if full_stable else [device]
        trigger = "manual" if members else "empty_stable_set"
    elif event != "push" or not main or not enabled or not previous:
        trigger = "candidate_only"
    elif any(
        key in incremental
        and (
            scope == "image"
            or updated
            or image_inputs(current.resolved_devices[key])
            != image_inputs(previous.resolved_devices.get(key))
        )
        for key in stable
    ):
        trigger = "stable_image_changed"
        members = stable
    for key in members:
        if key not in {row["device"] for row in include}:
            reasons[key] = "full_stable_rebuild"
            include.append(
                {
                    "device": key,
                    "channel": "stable",
                    "provisional": False,
                    "migration": False,
                    "version": version,
                    "release_eligible": True,
                }
            )
    include.sort(key=lambda row: row["device"])
    exclusions = {}
    for key, item in current.resolved_devices.items():
        if key in members:
            continue
        if not item.build_enabled:
            exclusions[key] = "disabled"
        elif key in candidates:
            exclusions[key] = "migration"
        elif item.provisional:
            exclusions[key] = "provisional"
        elif channel:
            exclusions[key] = "channel_override"
        elif item.firmware.channel == "snapshot":
            exclusions[key] = "manual_snapshot_only"
        else:
            exclusions[key] = trigger
    builders = {}
    for row in include:
        row["publish"] = row["device"] in members
        target = current.resolved_devices[row["device"]].target
        key = f"{row['version'] or 'snapshot'}-{target.replace('/', '-')}"
        row["builder"] = key
        row["target"] = target
        builders[key] = {"builder": key, "channel": row["channel"], "target": target}
    return {
        "release": {
            "trigger": trigger,
            "members": members,
            "preview_members": stable if full_stable and not publish else [],
            "eligible_stable": stable,
            "excluded": exclusions,
            "incremental": incremental,
        },
        "builders": {"include": list(builders.values())},
        "matrix": {"include": include},
        "reasons": reasons,
        "manual_snapshots": reminders,
        "stable_support": support,
        "stable_update": updated,
        "change_scope": scope,
        "pyproject": {
            "image": "build or runtime inputs changed",
            "validation": "unclassified project changes",
            "none": "no firmware-relevant project changes",
        }[project]
        if previous
        else "not compared",
    }
