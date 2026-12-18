"""Classify checkout changes by their effect on the firmware pipeline."""

import tomllib
from enum import StrEnum
from pathlib import Path

from ruamel.yaml import YAML


class Impact(StrEnum):
    NONE = "none"
    VALIDATION = "validation"
    IMAGE = "image"


# Group files according to what their changes can affect. New Python paths
# conservatively select candidates until they receive an explicit assignment.
IMAGE_INPUTS = frozenset(
    {
        "scripts/build.py",
        "src/openwrt_builder/argon.py",
        "src/openwrt_builder/build.py",
        "src/openwrt_builder/config.py",
        "src/openwrt_builder/external.py",
        "src/openwrt_builder/github_assets.py",
        "src/openwrt_builder/policy.py",
        "src/openwrt_builder/upstream.py",
        "src/openwrt_builder/upx.py",
    }
)
VALIDATION_INPUTS = frozenset(
    {
        ".github/workflows/build.yml",
        "scripts/baseline.py",
        "scripts/generate_schemas.py",
        "scripts/plan.py",
        "scripts/prepare.py",
        "scripts/validate_config.py",
        "src/openwrt_builder/__init__.py",
        "src/openwrt_builder/comparison.py",
        "src/openwrt_builder/diagnostics.py",
        "src/openwrt_builder/fit.py",
        "src/openwrt_builder/impact.py",
        "src/openwrt_builder/inventory.py",
        "src/openwrt_builder/models.py",
        "src/openwrt_builder/planning.py",
        "src/openwrt_builder/stable_support.py",
        "src/openwrt_builder/validation.py",
    }
)
ADMINISTRATION_INPUTS = frozenset(
    {
        "scripts/cleanup.py",
        "scripts/publish.py",
        "scripts/refresh_external.py",
        "src/openwrt_builder/publication.py",
        "src/openwrt_builder/releases.py",
    }
)
BUILD_WORKFLOW = Path(".github/workflows/build.yml")
BUILD_MODULE = Path("src/openwrt_builder/build.py")
IMPACT_ORDER = {impact: rank for rank, impact in enumerate(Impact)}


def project_scope(root: Path, base: Path) -> Impact:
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
        return Impact.IMAGE
    if before[1] != after[1]:
        return Impact.VALIDATION
    return Impact.NONE


def source_paths(checkout: Path) -> set[Path]:
    return {
        path.relative_to(checkout)
        for directory in ("src", "scripts")
        for path in (checkout / directory).rglob("*.py")
    }


def unclassified_sources(checkout: Path) -> list[str]:
    known = IMAGE_INPUTS | VALIDATION_INPUTS | ADMINISTRATION_INPUTS
    return sorted(
        path.as_posix() for path in source_paths(checkout) if path.as_posix() not in known
    )


def source_impact(path: Path) -> Impact:
    name = path.as_posix()
    if name in IMAGE_INPUTS:
        return Impact.IMAGE
    if name in ADMINISTRATION_INPUTS:
        return Impact.NONE
    return Impact.VALIDATION


def publish_job_only(before: bytes, after: bytes) -> bool:
    left, right = (YAML(typ="safe", pure=True).load(data) for data in (before, after))
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    for workflow in (left, right):
        workflow.get("jobs", {}).pop("publish", None)
    return left == right


def inventory_wiring_only(before: bytes, after: bytes) -> bool:
    """Recognize the overlay verifier wiring while keeping other build edits image-scoped."""
    old_import = b"from .inventory import check_capabilities, check_root\n"
    old_call = b"inventory = check_root(root, inputs.services, inputs.validation)\n"
    new_import = b"from .inventory import check_capabilities, verify_inventory\n"
    new_call = b"inventory = verify_inventory(root, builder, inputs)\n"
    return (
        before.count(old_import) == before.count(old_call) == 1
        and before.replace(old_import, new_import).replace(old_call, new_call) == after
    )


def change_scope(root: Path, base: Path, project: Impact) -> Impact:
    scope = project
    for path in sorted(source_paths(root) | source_paths(base) | {BUILD_WORKFLOW}):
        if scope == Impact.IMAGE:
            break
        before, after = (
            file.read_bytes() if file.is_file() else None for file in (base / path, root / path)
        )
        if before == after:
            continue
        if path == BUILD_WORKFLOW and before and after and publish_job_only(before, after):
            continue
        impact = (
            Impact.VALIDATION
            if path == BUILD_MODULE
            and before
            and after
            and (inventory_wiring_only(before, after) or inventory_wiring_only(after, before))
            else source_impact(path)
        )
        scope = max(scope, impact, key=IMPACT_ORDER.__getitem__)
    return scope
