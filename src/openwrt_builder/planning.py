"""Select candidate builds and publication members for one workflow request."""

from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Configuration, eligible, resolve
from .impact import Impact, change_scope, project_scope
from .models import Channel, ResolvedDevice
from .stable_support import stable_support, update_support


@dataclass(frozen=True)
class PlanRequest:
    event: str
    main: bool
    enabled: bool
    publish: bool
    full_stable: bool
    device: str | None
    channel: Channel | None

    @property
    def publishing_ref(self) -> bool:
        return self.main and self.event in {"push", "workflow_dispatch"}


@dataclass(frozen=True)
class Changes:
    previous: Configuration | None
    project: Impact
    scope: Impact
    stable_update: bool


@dataclass(frozen=True)
class Candidate:
    device: str
    channel: Channel
    migration: bool
    version: str | None
    provisional: bool
    release_eligible: bool


def validate_request(
    config: Configuration, request: PlanRequest, base: Path | None
) -> list[str]:
    if request.device is not None and request.device not in config.resolved_devices:
        raise ValueError(f"Unknown device: {request.device}")
    if request.channel and not request.device:
        raise ValueError("A channel override requires --device")
    stable = eligible(config, "stable")
    if request.full_stable and (base or request.device or request.channel):
        raise ValueError("Full stable selection cannot include a device or override")
    if request.publish:
        if (
            request.event != "workflow_dispatch"
            or not request.main
            or not request.enabled
            or request.channel
        ):
            raise ValueError(
                "Publishing requires main, configured channel and RELEASES_ENABLED=true"
            )
        if not request.full_stable and request.device not in eligible(config, "snapshot"):
            raise ValueError(
                "Partial stable, disabled and provisional publication is forbidden"
            )
    return stable


def detect_changes(
    root: Path,
    base: Path | None,
    current: Configuration,
    *,
    verify_update: bool,
    stable_targets: Path | None,
) -> Changes:
    previous = resolve(base, legacy=True) if base else None
    project = project_scope(root, base) if base else Impact.NONE
    scope = change_scope(root, base, project) if base else Impact.NONE
    if verify_update and (not previous or stable_targets):
        raise ValueError("--verify-update requires --base and official indexes")
    version = current.upstream.stable.version
    old_version = previous.upstream.stable.version if previous else version
    if tuple(map(int, version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError(f"Stable downgrade rejected: {old_version} to {version}")
    return Changes(previous, project, scope, version != old_version)


def candidate_reason(
    key: str,
    inputs: ResolvedDevice,
    request: PlanRequest,
    current: Configuration,
    changes: Changes,
    stable: list[str],
    migrating: bool,
) -> tuple[str, bool]:
    if request.device is not None:
        return ("manual", True) if key == request.device else ("not_requested", False)
    if request.full_stable:
        return ("full_stable", True) if key in stable else ("outside_stable_set", False)
    if migrating:
        return "new_stable_support", True
    if changes.previous is None:
        return "initial", True
    if changes.previous.resolved_devices.get(key) != inputs:
        return "configuration_changed", True
    channel = inputs.firmware.channel
    if getattr(changes.previous.upstream, channel) != getattr(current.upstream, channel):
        return "upstream_changed", True
    if changes.scope != Impact.NONE:
        return f"{changes.scope}_changed", True
    return "unchanged", False


def select_candidates(
    current: Configuration,
    request: PlanRequest,
    changes: Changes,
    stable: list[str],
    support: dict[str, str],
    migrations: set[str],
) -> tuple[list[Candidate], dict[str, str], list[str]]:
    candidates = []
    reasons = {}
    reminders = []
    for key, inputs in current.resolved_devices.items():
        if not inputs.build_enabled:
            if key == request.device:
                raise ValueError(f"Builds disabled for {key}")
            reasons[key] = "disabled"
            continue
        configured = inputs.firmware.channel
        migrating = key in migrations
        selected = "stable" if migrating else request.channel or configured
        if (
            (request.device is None or key == request.device)
            and selected == "stable"
            and support[key] == "unsupported"
        ):
            raise ValueError(f"{key}: Unsupported stable profile: {inputs.profile}")
        reason, include = candidate_reason(
            key, inputs, request, current, changes, stable, migrating
        )
        if not include:
            reasons[key] = reason
            continue
        if reason == "new_stable_support":
            reminders.append(key)
        if selected == "snapshot" and not request.device:
            reminders.append(key)
            reasons[key] = "manual_required"
            continue
        reasons[key] = reason
        candidates.append(
            Candidate(
                device=key,
                channel=selected,
                migration=migrating,
                version=current.upstream.stable.version if selected == "stable" else None,
                provisional=inputs.provisional,
                release_eligible=(
                    not inputs.provisional
                    and not migrating
                    and not request.channel
                    and request.publishing_ref
                    and selected == configured
                ),
            )
        )
    if changes.previous:
        for key in sorted(
            changes.previous.resolved_devices.keys() - current.resolved_devices.keys()
        ):
            reasons[key] = "removed"
    return candidates, reasons, reminders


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


def select_release(
    current: Configuration,
    request: PlanRequest,
    changes: Changes,
    stable: list[str],
    incremental: list[str],
) -> tuple[list[str], str]:
    if request.publish:
        if request.full_stable:
            return stable, "manual" if stable else "empty_stable_set"
        assert request.device is not None
        return [request.device], "manual"
    if (
        request.event != "push"
        or not request.main
        or not request.enabled
        or not changes.previous
    ):
        return [], "candidate_only"
    if any(
        key in incremental
        and (
            changes.scope == Impact.IMAGE
            or changes.stable_update
            or image_inputs(current.resolved_devices[key])
            != image_inputs(changes.previous.resolved_devices.get(key))
        )
        for key in stable
    ):
        return stable, "stable_image_changed"
    return [], "no_eligible_image_change"


def release_exclusions(
    current: Configuration,
    request: PlanRequest,
    members: list[str],
    trigger: str,
    migrations: set[str],
) -> dict[str, str]:
    exclusions = {}
    for key, item in current.resolved_devices.items():
        if key in members:
            continue
        if not item.build_enabled:
            exclusions[key] = "disabled"
        elif key in migrations:
            exclusions[key] = "migration"
        elif item.provisional:
            exclusions[key] = "provisional"
        elif request.channel:
            exclusions[key] = "channel_override"
        elif item.firmware.channel == "snapshot":
            exclusions[key] = "manual_snapshot_only"
        else:
            exclusions[key] = trigger
    return exclusions


def build_matrices(
    current: Configuration,
    candidates: list[Candidate],
    members: list[str],
    reasons: dict[str, str],
) -> tuple[list[dict], list[dict]]:
    selected = {candidate.device: candidate for candidate in candidates}
    for key in members:
        if key not in selected:
            reasons[key] = "full_stable_rebuild"
            selected[key] = Candidate(
                key, "stable", False, current.upstream.stable.version, False, True
            )
    builders = {}
    rows = []
    for device, candidate in sorted(selected.items()):
        target = current.resolved_devices[device].target
        builder = f"{candidate.version or 'snapshot'}-{target.replace('/', '-')}"
        builders[builder] = {"builder": builder, "channel": candidate.channel, "target": target}
        rows.append(
            asdict(candidate)
            | {"publish": device in members, "builder": builder, "target": target}
        )
    return rows, list(builders.values())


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
    request = PlanRequest(event, main, enabled, publish, full_stable, device, channel)
    stable = validate_request(current, request, base)
    changes = detect_changes(
        root,
        base if not device else None,
        current,
        verify_update=verify_update,
        stable_targets=stable_targets,
    )
    migrations = set()
    if verify_update and changes.stable_update:
        assert changes.previous is not None
        support, migrations = update_support(current, changes.previous)
    else:
        support = stable_support(current, stable_targets)
    candidates, reasons, reminders = select_candidates(
        current, request, changes, stable, support, migrations
    )
    incremental = [candidate.device for candidate in candidates if not full_stable]
    members, trigger = select_release(current, request, changes, stable, incremental)
    rows, builders = build_matrices(current, candidates, members, reasons)
    return {
        "release": {
            "trigger": trigger,
            "members": members,
            "preview_members": stable if full_stable and not publish else [],
            "eligible_stable": stable,
            "excluded": release_exclusions(current, request, members, trigger, migrations),
            "incremental": incremental,
        },
        "builders": {"include": builders},
        "matrix": {"include": rows},
        "reasons": reasons,
        "manual_snapshots": reminders,
        "stable_support": support,
        "stable_update": changes.stable_update,
        "change_scope": changes.scope.value,
        "pyproject": {
            Impact.IMAGE: "build or runtime inputs changed",
            Impact.VALIDATION: "unclassified project changes",
            Impact.NONE: "no firmware-relevant project changes",
        }[changes.project]
        if changes.previous
        else "not compared",
    }
