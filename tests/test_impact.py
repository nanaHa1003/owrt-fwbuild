from pathlib import Path

import pytest

from openwrt_builder.impact import (
    ADMINISTRATION_INPUTS,
    IMAGE_INPUTS,
    VALIDATION_INPUTS,
    Impact,
    change_scope,
    project_scope,
    source_paths,
    unclassified_sources,
)


def test_every_source_has_an_explicit_responsibility():
    root = Path(__file__).resolve().parents[1]
    assert unclassified_sources(root) == []
    assert not (IMAGE_INPUTS & VALIDATION_INPUTS)
    assert not (IMAGE_INPUTS & ADMINISTRATION_INPUTS)
    assert not (VALIDATION_INPUTS & ADMINISTRATION_INPUTS)
    declared_sources = IMAGE_INPUTS | VALIDATION_INPUTS | ADMINISTRATION_INPUTS
    assert {path for path in declared_sources if path.endswith(".py")} == {
        path.as_posix() for path in source_paths(root)
    }


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (None, "src/openwrt_builder/new_check.py", Impact.VALIDATION),
        ("src/openwrt_builder/new_check.py", None, Impact.VALIDATION),
        ("scripts/build.py", None, Impact.IMAGE),
        ("src/openwrt_builder/external.py", "src/openwrt_builder/argon.py", Impact.IMAGE),
        (None, "src/openwrt_builder/argon.py", Impact.IMAGE),
        (None, "src/openwrt_builder/github_assets.py", Impact.IMAGE),
        (None, "src/openwrt_builder/upx.py", Impact.IMAGE),
        (
            "src/openwrt_builder/upstream.py",
            "src/openwrt_builder/new_upstream.py",
            Impact.IMAGE,
        ),
        (
            "src/openwrt_builder/inventory.py",
            "src/openwrt_builder/diagnostics.py",
            Impact.VALIDATION,
        ),
        ("scripts/cleanup.py", None, Impact.NONE),
    ],
)
def test_added_removed_and_moved_sources(tmp_path, before, after, expected):
    base, head = tmp_path / "base", tmp_path / "head"
    for root, relative in ((base, before), (head, after)):
        root.mkdir()
        if relative:
            path = root / relative
            path.parent.mkdir(parents=True)
            path.write_text("# Fixture\n")
    assert change_scope(head, base, Impact.NONE) == expected
    if after and after.endswith("new_check.py"):
        assert unclassified_sources(head) == [after]


@pytest.mark.parametrize(
    "paths, project, expected",
    [
        (["scripts/cleanup.py"], "tool.lint.option = true", Impact.VALIDATION),
        (
            ["scripts/cleanup.py", "src/openwrt_builder/inventory.py"],
            'project.dependencies = ["example"]',
            Impact.IMAGE,
        ),
        (
            ["scripts/build.py", "src/openwrt_builder/validation.py", "scripts/publish.py"],
            "tool.lint.option = true",
            Impact.IMAGE,
        ),
        (
            ["scripts/publish.py", "tests/test_example.py"],
            'project.description = "Description"',
            Impact.NONE,
        ),
    ],
)
def test_highest_impact_wins(tmp_path, paths, project, expected):
    base, head = tmp_path / "base", tmp_path / "head"
    base.mkdir()
    head.mkdir()
    (base / "pyproject.toml").touch()
    (head / "pyproject.toml").write_text(project)
    for relative in paths:
        path = head / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Fixture\n")
    assert change_scope(head, base, project_scope(head, base)) == expected


def test_overlay_verifier_wiring_is_validation_only(root, historical_root):
    from ruamel.yaml import YAML

    from openwrt_builder.planning import plan

    yaml = YAML()
    head = historical_root
    for path in (head / "config/devices").glob("*.yaml"):
        data = yaml.load(path)
        if data["firmware"]["channel"] == "stable":
            data["provisional"] = False
            yaml.dump(data, path)

    base = root / "base"
    from shutil import copytree

    copytree(head, base)
    module = "src/openwrt_builder/build.py"
    current = (Path(__file__).resolve().parents[1] / module).read_text()
    previous = current.replace(
        "from .inventory import check_capabilities, verify_inventory",
        "from .inventory import check_capabilities, check_root",
    ).replace(
        "inventory = verify_inventory(root, builder, inputs)",
        "inventory = check_root(root, inputs.services, inputs.validation)",
    )
    assert previous != current
    for checkout, source in ((head, current), (base, previous)):
        path = checkout / module
        path.parent.mkdir(parents=True)
        path.write_text(source)
    options = dict(base=base, event="push", main=True, enabled=True)
    result = plan(head, **options)
    assert result["change_scope"] == "validation"
    assert len(result["matrix"]["include"]) == 3
    assert result["release"]["members"] == []
    changed = current.replace('"DISABLED_SERVICES="', '"DISABLED_SERVICES=example "')
    assert changed != current
    (head / module).write_text(changed)
    result = plan(head, **options)
    assert result["change_scope"] == "image"
    assert len(result["release"]["members"]) == 3
