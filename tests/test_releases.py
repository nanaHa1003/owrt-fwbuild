import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from ruamel.yaml import YAML

from openwrt_builder import publication, releases
from openwrt_builder.comparison import compare

DEVICE = "gl-mt6000"
TAG = "gl-mt6000/v25.12.6-build.1"
IMAGE = "openwrt-gl-mt6000-squashfs-sysupgrade.bin"
ENV = {
    "FIRMWARE_CHECKS": "success",
    "RELEASES_ENABLED": "true",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_SHA": "a" * 40,
    "GITHUB_EVENT_NAME": "push",
    "GITHUB_RUN_ID": "123",
    "GITHUB_RUN_ATTEMPT": "1",
    "REQUESTED_CHANNEL": "configured",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    record = {
        "device": DEVICE,
        "schema_version": 2,
        "filesystem": "squashfs",
        "version": "25.12.6",
        "revision": "r33311-981c978eff",
        "image_prefix": "openwrt-gl-mt6000",
        "channel": "stable",
        "configured_channel": "stable",
        "trigger": "push",
        "git_sha": ENV["GITHUB_SHA"],
        "run_id": "123",
        "run_attempt": "1",
        "provisional": False,
        "build_enabled": True,
        "migration": False,
        "override": False,
        "profile": "glinet_gl-mt6000",
        "target": "mediatek/filogic",
        "artifacts": [
            {
                "type": "sysupgrade",
                "purposes": ["upgrade"],
                "filename": IMAGE,
                "size": 3,
                "sha256": sha(b"abc"),
            }
        ],
    }
    config = SimpleNamespace(
        devices={
            DEVICE: {
                **record,
                "firmware": {"channel": "stable", "filesystem": "squashfs"},
                "artifacts": [
                    {
                        "type": "sysupgrade",
                        "pattern": "*-squashfs-sysupgrade.bin",
                        "purposes": ["upgrade"],
                        "required": True,
                    }
                ],
            }
        },
        upstream=SimpleNamespace(stable=SimpleNamespace(version="25.12.6")),
    )
    monkeypatch.setattr(publication, "resolve", lambda _: config)
    (tmp_path / IMAGE).write_bytes(b"abc")
    (tmp_path / "build.json").write_text(json.dumps(record))
    (tmp_path / "validation.json").write_text('{"passed":true}')
    (tmp_path / "manifest.txt").write_text("luci - 1\n")
    (tmp_path / "diff.json").write_text('{"baseline":null}')
    checksums = "".join(
        f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(tmp_path.iterdir())
    )
    (tmp_path / "sha256sums").write_text(checksums)
    return tmp_path


def release(tag, number):
    return {
        "tag_name": tag,
        "id": number,
        "published_at": f"2026-01-{number:02}T00:00:00Z",
        "author": {"login": "github-actions[bot]"},
        "draft": False,
        "prerelease": "/snapshot-" in tag,
        "assets": [],
    }


def test_retention_per_device_and_channel():
    stable = [release(f"one/v25.12.{i}-build.1", i) for i in range(1, 7)]
    snapshots = [release(f"one/snapshot-r{i}-abc-build.1", i) for i in range(1, 5)]
    items = [
        *stable,
        *snapshots,
        release(TAG, 1),
        release("unrelated", 9),
        {**release(TAG, 10), "draft": True},
        {**release(TAG, 11), "author": {"login": "other"}},
    ]
    result = releases.retention(items)
    assert result["dry_run"] and result["preserve_tags"]
    assert len(result["keep"]) == 9 and TAG in result["keep"]
    assert set(result["review"]) == {"one/v25.12.1-build.1", "one/snapshot-r1-abc-build.1"}


def test_next_tag(bundle):
    record, _ = publication.validate_bundle(bundle)
    assert releases.next_tag(record, {TAG, TAG + "0"}) == TAG + "1"
    record["channel"] = "snapshot"
    prefix = "gl-mt6000/snapshot-r33311-981c978eff-build."
    assert releases.next_tag(record, {TAG}) == prefix + "1"
    assert releases.next_tag(record, {prefix + "2"}) == prefix + "3"


@pytest.mark.parametrize(
    "change",
    [
        {"GITHUB_EVENT_NAME": "pull_request"},
        {"GITHUB_EVENT_NAME": "pull_request_target"},
        {"RELEASES_ENABLED": "false"},
        {"GITHUB_REF": "refs/heads/feature"},
        {"REQUESTED_CHANNEL": "stable"},
        {"GITHUB_RUN_ATTEMPT": "2"},
        {"GITHUB_RUN_ID": "1"},
        {"GITHUB_SHA": "b" * 40},
    ],
)
def test_forbidden_publication(bundle, change, monkeypatch):
    monkeypatch.setattr(publication, "list_pages", lambda _: pytest.fail("Unexpected API call"))
    with pytest.raises(ValueError, match="denied"):
        publication.publish(bundle, DEVICE, ENV | change, apply=True)


def test_snapshot_requires_explicit_manual_publication(bundle):
    record, _ = publication.validate_bundle(bundle)
    publication.resolve(bundle).devices[DEVICE]["firmware"]["channel"] = "snapshot"
    record.update(channel="snapshot", configured_channel="snapshot")
    with pytest.raises(ValueError):
        publication.authorize(record, DEVICE, ENV)
    record["trigger"] = "workflow_dispatch"
    manual = ENV | {"GITHUB_EVENT_NAME": "workflow_dispatch"}
    with pytest.raises(ValueError):
        publication.authorize(record, DEVICE, manual)
    manual["PUBLISH_REQUESTED"] = "true"
    publication.authorize(record, DEVICE, manual)
    record["channel"] = "stable"
    with pytest.raises(ValueError):
        publication.authorize(record, DEVICE, manual)


@pytest.mark.parametrize("file", [IMAGE, "extra.txt", "validation.json", "sha256sums"])
def test_corrupted_bundle(bundle, file):
    (bundle / file).write_text("{}")
    with pytest.raises(ValueError):
        publication.validate_bundle(bundle)


def test_default_preview_has_no_writes(bundle, monkeypatch):
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    monkeypatch.setattr(publication, "list_pages", lambda name: [])
    result = publication.publish(bundle, DEVICE, {})
    assert result["dry_run"] and result["tag"] == TAG


@pytest.mark.parametrize("mismatch", [False, True])
def test_draft_verified_before_publication(bundle, monkeypatch, mismatch):
    commands = []
    drafts = []

    def fake_gh(*args):
        commands.append(args)
        if args[0] == "release":
            draft = release(TAG, 1) | {"draft": True}
            draft["assets"] = [
                {"name": p.name, "digest": "sha256:" + sha(p.read_bytes())}
                for p in bundle.iterdir()
            ]
            if mismatch:
                draft["assets"].pop()
            drafts.append(draft)
        return json.dumps({"object": {"sha": ENV["GITHUB_SHA"]}})

    monkeypatch.setattr(publication, "gh", fake_gh)
    monkeypatch.setattr(publication, "list_pages", lambda resource: drafts)
    if mismatch:
        with pytest.raises(ValueError, match="digest mismatch"):
            publication.publish(bundle, DEVICE, ENV, apply=True)
        assert all("PATCH" not in args for args in commands)
    else:
        publication.publish(bundle, DEVICE, ENV, apply=True)
        assert "draft=false" in commands[-1]
    assert "POST" in commands[1] and f"ref=refs/tags/{TAG}" in commands[1]
    assert "--draft" in commands[2] and "--verify-tag" in commands[2]


def test_release_baseline(monkeypatch):
    record = {
        "channel": "stable",
        "configured_channel": "stable",
        "device": DEVICE,
        "schema_version": 2,
        "filesystem": "squashfs",
        "version": "25.12.6",
        "artifacts": [],
    }
    files = [json.dumps(record).encode(), b"luci - 1"]
    item = release(TAG, 1)
    item["assets"] = [
        {"id": i, "name": name, "digest": "sha256:" + sha(files[i])}
        for i, name in enumerate(["build.json", "manifest.txt"])
    ]
    monkeypatch.setattr(releases, "list_pages", lambda _: [item])
    monkeypatch.setattr(releases, "gh", lambda *args: files[int(args[-1][-1])])
    assert releases.baseline(DEVICE, "snapshot") is None
    assert releases.baseline(DEVICE, "stable")["manifest"] == "luci - 1"
    files[1] = b"altered"
    with pytest.raises(ValueError, match="digest"):
        releases.baseline(DEVICE, "stable")


def test_package_and_image_changes(monkeypatch):
    assert compare(None, "", [], Path("apk")) == {"baseline": None}
    old = {
        "tag": TAG,
        "manifest": "a - 2\nb - 10\nc - 1",
        "artifacts": [{"type": "sysupgrade", "size": 11}],
    }

    def version(args, text):
        assert args[1:3] == ["version", "-t"]
        return "<" if int(args[3]) < int(args[4]) else ">"

    monkeypatch.setattr("subprocess.check_output", version)
    report = compare(
        old, "a - 10\nb - 2\nd - 3", [{"type": "sysupgrade", "size": 12}], Path("apk")
    )
    assert report["packages"]["added"] == {"d": "3"}
    assert report["packages"]["removed"] == {"c": "1"}
    assert set(report["packages"]["upgraded"]) == {"a"}
    assert set(report["packages"]["downgraded"]) == {"b"}
    assert report["image_bytes"]["sysupgrade"] == {"before": 11, "after": 12}


def test_workflow_permissions():
    yaml = YAML(typ="safe", pure=True)
    workflow = yaml.load(Path(".github/workflows/build.yml"))
    assert workflow["on"]["workflow_dispatch"]["inputs"]["publish"]["default"] is False
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        if name == "publish":
            assert job["permissions"] == {"contents": "write"}
            assert "github.event_name == 'push'" in job["if"]
            assert "github.event_name == 'workflow_dispatch'" in job["if"]
            assert "pull_request" not in job["if"]
        else:
            assert "permissions" not in job
    cleanup = yaml.load(Path(".github/workflows/cleanup.yml"))
    assert cleanup["permissions"] == {"contents": "read"}
    assert set(cleanup["on"]) == {"workflow_dispatch"}


def test_tag_race_never_updates_existing_ref(bundle, monkeypatch):
    def conflict(*args):
        if args[1] != "-X":
            return json.dumps({"object": {"sha": ENV["GITHUB_SHA"]}})
        assert args[2] == "POST" and args[3].endswith("/git/refs")
        raise RuntimeError("Reference already exists")

    monkeypatch.setattr(publication, "list_pages", lambda _: [])
    monkeypatch.setattr(publication, "gh", conflict)
    with pytest.raises(RuntimeError, match="already exists"):
        publication.publish(bundle, DEVICE, ENV, apply=True)


def test_reject_stale_main(bundle, monkeypatch):
    monkeypatch.setattr(publication, "list_pages", lambda _: [])
    monkeypatch.setattr(publication, "gh", lambda *args: '{"object":{"sha":"new"}}')
    with pytest.raises(ValueError, match="advanced"):
        publication.publish(bundle, DEVICE, ENV, apply=True)


def test_current_provisional_devices_cannot_publish(monkeypatch):
    from openwrt_builder.planning import plan

    result = plan(Path.cwd(), event="push")
    assert result["matrix"]["include"]
    assert all(
        row["provisional"] and not row["release_eligible"]
        for row in result["matrix"]["include"]
    )
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    with pytest.raises(ValueError, match="denied"):
        publication.authorize({"channel": "stable", "provisional": False}, DEVICE, ENV)


@pytest.mark.parametrize("field", ["provisional", "build_enabled", "migration", "override"])
def test_ineligible_or_missing_flags(bundle, field):
    record, _ = publication.validate_bundle(bundle)
    for value in [not record[field], None]:
        record[field] = value
        with pytest.raises(ValueError, match="denied"):
            publication.authorize(record, DEVICE, ENV)


def test_factory_contract(bundle):
    record, _ = publication.validate_bundle(bundle)
    trusted = publication.resolve(bundle).devices[DEVICE]
    trusted["artifacts"].append(
        {
            "type": "factory",
            "required": True,
            "purposes": ["install"],
            "pattern": "*-squashfs-factory.bin",
        }
    )
    with pytest.raises(ValueError, match="factory"):
        publication.check_contract(record, trusted)
    record["artifacts"].append(
        {
            "type": "factory",
            "purposes": ["install"],
            "filename": "openwrt-gl-mt6000-squashfs-factory.bin",
        }
    )
    publication.check_contract(record, trusted)
    record["artifacts"][1]["purposes"] = ["upgrade"]
    with pytest.raises(ValueError, match="factory"):
        publication.check_contract(record, trusted)
