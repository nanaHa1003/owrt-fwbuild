import json
import subprocess
import sys
from shutil import copytree

import pytest
from ruamel.yaml import YAML

from openwrt_builder.planning import plan

STABLE = ["cudy-tr3000", "gl-mt6000", "rock-pi-e"]
SNAPSHOT = "bpi-r4-pro-4e"


@pytest.fixture
def base(root):
    return copytree(root / "config", root / "previous/config").parent


def selected(result):
    return [item["device"] for item in result["matrix"]["include"]]


@pytest.mark.parametrize(
    "path,content,expected,manual",
    [
        ("README.md", "Documentation", [], []),
        ("config/common.yaml", "# Comment\npackages: [luci]", [], []),
        ("config/common.yaml", "packages: [luci, tcpdump]", STABLE, [SNAPSHOT]),
        ("config/features/monitoring.yaml", "packages: [top]", STABLE[1:], [SNAPSHOT]),
        ("overlays/devices/gl-mt6000/etc/example", "test", ["gl-mt6000"], []),
        ("overlays/features/monitoring/etc/example", "test", STABLE[1:], [SNAPSHOT]),
        ("src/openwrt_builder/config.py", "# Change", STABLE, [SNAPSHOT]),
    ],
)
def test_changes(root, base, path, content, expected, manual):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    result = plan(root, base=base)
    assert selected(result) == expected
    assert result["manual_snapshots"] == manual


def test_device_change(root, base):
    with (root / "config/devices/cudy-tr3000.yaml").open("a") as stream:
        stream.write("packages: [htop]\n")
    assert selected(plan(root, base=base)) == ["cudy-tr3000"]


@pytest.mark.parametrize("rename", [True, False])
def test_removed_feature(root, base, rename):
    feature = root / "config/features/monitoring.yaml"
    if rename:
        feature.rename(feature.with_name("stats.yaml"))
    else:
        feature.unlink()
    for path in (root / "config/devices").glob("*.yaml"):
        path.write_text(path.read_text().replace("[monitoring]", "[stats]" if rename else "[]"))
    result = plan(root, base=base)
    assert selected(result) == STABLE[1:]
    assert result["manual_snapshots"] == [SNAPSHOT]


def test_stable_update(root, base):
    path = root / "config/upstream.yaml"
    path.write_text(path.read_text().replace("25.12.6", "25.12.7"))
    result = plan(root, base=base)
    assert selected(result) == STABLE
    assert result["reasons"][SNAPSHOT] == "unchanged"


def test_manual(root):
    assert selected(plan(root)) == STABLE
    result = plan(root, device=SNAPSHOT)
    assert selected(result) == [SNAPSHOT]
    assert result["matrix"]["include"][0]["channel"] == "snapshot"
    override = plan(root, device=SNAPSHOT, channel="stable")
    assert override["matrix"]["include"][0]["channel"] == "stable"
    assert selected(plan(root)) == STABLE


@pytest.mark.parametrize("args", [["--device", "missing"], ["--channel", "snapshot"]])
def test_invalid_request(args):
    run = subprocess.run([sys.executable, "scripts/plan.py", *args], capture_output=True)
    assert run.returncode == 2
    assert not run.stdout
    assert b"error:" in run.stderr


@pytest.mark.parametrize("script,key", [("validate_config", "devices"), ("plan", "matrix")])
def test_json(script, key):
    output = subprocess.check_output([sys.executable, f"scripts/{script}.py"])
    assert key in json.loads(output)


def test_local_stable_index(root):
    targets = root / "targets"
    path = targets / "test/target/profiles.json"
    path.parent.mkdir(parents=True)
    index = {
        "target": "test/target",
        "version_number": "25.12.6",
        "profiles": {f"test_{key}": {} for key in STABLE},
    }
    path.write_text(json.dumps(index))
    assert plan(root, stable_targets=targets)["stable_support"][SNAPSHOT] == "unsupported"
    with pytest.raises(ValueError, match="Unsupported stable profile"):
        plan(root, stable_targets=targets, device=SNAPSHOT, channel="stable")
    index["profiles"][f"test_{SNAPSHOT}"] = {}
    path.write_text(json.dumps(index))
    result = plan(root, stable_targets=targets)
    assert result["stable_support"][SNAPSHOT] == "supported"
    assert selected(result) == STABLE
    index["version_number"] = "25.12.5"
    path.write_text(json.dumps(index))
    with pytest.raises(ValueError, match="mismatched"):
        plan(root, stable_targets=targets)


def test_added_and_removed_devices(root, base):
    (root / "config/devices/gl-mt6000.yaml").rename(root / "config/devices/new.yaml")
    result = plan(root, base=base)
    assert selected(result) == ["new"]
    assert result["reasons"]["gl-mt6000"] == "removed"


@pytest.mark.parametrize(
    "path,scope",
    [
        ("scripts/cleanup.py", "none"),
        ("scripts/publish.py", "none"),
        ("src/openwrt_builder/releases.py", "none"),
        ("tests/test_example.py", "none"),
        ("scripts/build.py", "image"),
        ("src/openwrt_builder/build.py", "image"),
        ("src/openwrt_builder/diagnostics.py", "validation"),
        ("src/openwrt_builder/upstream.py", "image"),
        ("src/openwrt_builder/validation.py", "validation"),
        ("scripts/unknown.py", "validation"),
        (".github/workflows/build.yml", "validation"),
    ],
)
def test_dependency_scope(root, base, path, scope):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("changed")
    result = plan(root, base=base)
    assert result["change_scope"] == scope
    assert selected(result) == ([] if scope == "none" else STABLE)
    assert result["manual_snapshots"] == ([] if scope == "none" else [SNAPSHOT])


def test_publish_step_only(root, base):
    for folder in (root, base):
        path = folder / ".github/workflows/build.yml"
        path.parent.mkdir(parents=True)
        path.write_text(f"jobs:\n  publish:\n    name: {folder.name}")
    assert selected(plan(root, base=base)) == []


@pytest.fixture
def verified(root):
    for path in (root / "config/devices").glob("*.yaml"):
        with path.open("a") as stream:
            stream.write("provisional: false\n")
    return copytree(root / "config", root / "old/config").parent


@pytest.mark.parametrize("with_ruff", [False, True])
def test_aggregate_trigger(root, verified, with_ruff):
    if with_ruff:
        (verified / "pyproject.toml").write_text("tool.ruff.line-length=80")
        (root / "pyproject.toml").write_text("tool.ruff.line-length=96")
    with (root / "config/devices/gl-mt6000.yaml").open("a") as stream:
        stream.write("packages: [nano]\n")
    args = dict(base=verified, enabled=True, main=True)
    pr = plan(root, event="pull_request", **args)
    assert selected(pr) == ["gl-mt6000"] and not pr["release"]["members"]
    push = plan(root, event="push", **args)
    assert selected(push) == push["release"]["members"] == STABLE
    assert push["release"]["incremental"] == ["gl-mt6000"]
    assert selected(plan(root, event="push", base=verified, main=True)) == ["gl-mt6000"]


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "scripts/cleanup.py",
        "scripts/publish.py",
        "tests/test_new.py",
        "scripts/check.py",
        ".github/workflows/build.yml",
    ],
)
def test_no_administrative_release(root, verified, path):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("change")
    result = plan(root, event="push", base=verified, main=True, enabled=True)
    assert not result["release"]["members"]
    assert bool(selected(result)) == (
        path in {"scripts/check.py", ".github/workflows/build.yml"}
    )


def test_manual_publication_policy(root, verified):
    args = dict(event="workflow_dispatch", enabled=True, main=True)
    assert selected(plan(root, device=STABLE[0], **args)) == STABLE[:1]
    assert not plan(root, device=SNAPSHOT, **args)["release"]["members"]
    assert plan(root, device=SNAPSHOT, publish=True, **args)["release"]["members"] == [SNAPSHOT]
    preview = plan(root, full_stable=True, **args)
    assert preview["release"]["preview_members"] == STABLE
    assert not preview["release"]["members"]
    assert not any(row["publish"] for row in preview["matrix"]["include"])
    assert plan(root, full_stable=True, publish=True, **args)["release"]["members"] == STABLE
    with pytest.raises(ValueError, match="Partial"):
        plan(root, device=STABLE[0], publish=True, **args)
    with pytest.raises(ValueError, match="configured"):
        plan(root, device=SNAPSHOT, publish=True, channel="snapshot", **args)


def test_display_name_change_does_not_publish(root, verified):
    path = root / "config/devices/gl-mt6000.yaml"
    path.write_text(path.read_text().replace("name: gl-mt6000", "name: Pilot"))
    result = plan(root, event="push", base=verified, main=True, enabled=True)
    assert selected(result) == ["gl-mt6000"]
    assert not result["release"]["members"]


@pytest.mark.parametrize(
    "before,after,scope",
    [
        (
            'project.optional-dependencies.dev=["pytest>=9"]',
            'project.optional-dependencies.dev=["pytest>=9.1"]',
            "none",
        ),
        (
            'project.optional-dependencies.dev=["ruff"]',
            'project.optional-dependencies.dev=["ruff>=1"]',
            "none",
        ),
        ("", "tool.ruff.line-length=80", "none"),
        ("", "tool.pytest.ini_options.testpaths=[]", "none"),
        ("", 'project.description="description"', "none"),
        ("", "# formatting only", "none"),
        ("", 'project.dependencies=["example"]', "image"),
        ("", 'project.requires-python=">=3.16"', "image"),
        ("", 'build-system.requires=["setuptools"]', "image"),
        ("", "tool.unknown.setting=true", "validation"),
    ],
)
def test_project_inputs(root, verified, before, after, scope):
    (verified / "pyproject.toml").write_text(before)
    (root / "pyproject.toml").write_text(after)
    result = plan(root, base=verified, main=True, enabled=True, event="push")
    assert result["change_scope"] == scope
    assert result["release"]["members"] == (STABLE if scope == "image" else [])
    assert bool(result["builders"]["include"]) == (scope != "none")


def test_project_parse_failure(root, verified):
    (root / "pyproject.toml").write_text("[bad")
    with pytest.raises(ValueError, match="Invalid TOML.*pyproject"):
        plan(root, base=verified)


@pytest.mark.parametrize("flag", ["promotion", "artifact"])
def test_policy_only_changes(root, verified, flag):
    name = "config/devices/gl-mt6000.yaml"
    yaml = YAML()
    path = (verified if flag == "promotion" else root) / name
    data = yaml.load(path)
    if flag == "promotion":
        data["provisional"] = True
    else:
        data["artifacts"][0]["pattern"] = "*-squashfs-sysupgrade.itb"
    yaml.dump(data, path)
    assert yaml.load(path) == data
    result = plan(root, base=verified, main=True, enabled=True, event="push")
    assert selected(result) == ["gl-mt6000"]
    assert not result["release"]["members"]


@pytest.mark.parametrize("transition", [True, False])
def test_build_module_move_keeps_release_impact(root, verified, transition):
    script = "scripts/build.py"
    module = "src/openwrt_builder/build.py"
    original = script if transition else module
    for checkout, path in ((verified, original), (root, module)):
        source = checkout / path
        source.parent.mkdir(parents=True)
        source.write_text("# build orchestration\n" if transition else f"# {checkout.name}\n")

    pr = plan(root, base=verified, event="pull_request", main=True, enabled=True)
    push = plan(root, base=verified, event="push", main=True, enabled=True)
    assert pr["change_scope"] == push["change_scope"] == "image"
    assert selected(pr) == selected(push) == STABLE
    assert pr["release"]["members"] == []
    assert push["release"]["members"] == STABLE
