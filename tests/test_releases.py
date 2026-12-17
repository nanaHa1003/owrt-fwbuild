import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from ruamel.yaml import YAML

from openwrt_builder import publication, releases
from openwrt_builder.comparison import compare

DEVICE = "gl-mt6000"
TAG = "v25.12.6-build.1"
IMAGE = "openwrt-25.12.6-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin"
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
        "imagebuilder_sha256": "a" * 64,
        "revision": "r33311-981c978eff",
        "image_prefix": "openwrt-25.12.6-mediatek-filogic-glinet_gl-mt6000",
        "channel": "stable",
        "configured_channel": "stable",
        "trigger": "push",
        "git_sha": ENV["GITHUB_SHA"],
        "run_id": "123",
        "run_attempt": "1",
        "provisional": False,
        "build_enabled": True,
        "migration": False,
        "release_member": True,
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

    def index(pin, upstream, target, *, stable, pinned):
        assert pinned
        version = "25.12.6" if stable else "snapshot"
        assert pin.name == f"pin-{version}-{target.replace('/', '-')}-1"
        profiles = {
            d["profile"]: {
                "image_prefix": d["image_prefix"].replace("25.12.6-", "")
                if not stable
                else d["image_prefix"]
            }
            for d in config.devices.values()
            if d["target"] == target
        }
        checksum = ("a" if target == "mediatek/filogic" else "b") * 64
        return (
            {"version_code": "r33311-981c978eff", "profiles": profiles},
            "",
            Path("archive"),
            f"{checksum} *archive".encode(),
        )

    monkeypatch.setattr(publication, "target_index", index)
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
    stable = [release(f"v25.12.{i}-build.1", i) for i in range(1, 7)]
    snapshots = [release(f"one/snapshot-r{i}-abc-build.1", i) for i in range(1, 5)]
    items = [
        *stable,
        *snapshots,
        release("legacy/" + TAG, 1),
        release("unrelated", 9),
        {**release(TAG, 10), "draft": True},
        {**release(TAG, 11), "author": {"login": "other"}},
    ]
    result = releases.retention(items)
    assert result["dry_run"] and result["preserve_tags"]
    assert len(result["keep"]) == 9 and "legacy/" + TAG in result["keep"]
    assert set(result["review"]) == {"v25.12.1-build.1", "one/snapshot-r1-abc-build.1"}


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
        publication.publish([bundle], ENV | change, apply=True)


def test_snapshot_requires_explicit_manual_publication(bundle):
    record, _ = publication.validate_bundle(bundle)
    publication.resolve(bundle).devices[DEVICE]["firmware"]["channel"] = "snapshot"
    record.update(channel="snapshot", configured_channel="snapshot", version="SNAPSHOT")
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
    result = publication.publish([bundle], {}, preview=DEVICE)
    assert result["dry_run"] and result["tag"] == TAG


@pytest.mark.parametrize("mismatch", ["", "digest", "heads/main", "tags/" + TAG, "lookup"])
def test_draft_verified_before_publication(bundle, monkeypatch, mismatch):
    commands = []
    drafts = []

    def fake_gh(*args):
        commands.append(args)
        if args[0] == "release":
            draft = release(TAG, 1) | {"draft": True}
            draft["assets"] = [
                {"name": p.name, "digest": "sha256:" + sha(p.read_bytes())}
                for p in map(Path, args[args.index("--notes") + 2 :])
            ]
            if mismatch == "digest":
                draft["assets"].pop()
            drafts.append(draft)
        elif drafts and len(args) == 2:
            if mismatch == "lookup":
                raise RuntimeError("Failed lookup")
            if mismatch and args[1].endswith("/git/ref/" + mismatch):
                return json.dumps({"object": {"sha": "b" * 40}})
        return json.dumps({"object": {"sha": ENV["GITHUB_SHA"]}})

    monkeypatch.setattr(publication, "gh", fake_gh)
    monkeypatch.setattr(publication, "list_pages", lambda resource: drafts)
    if mismatch:
        with pytest.raises(
            (ValueError, RuntimeError), match="digest mismatch|Changed ref|Failed lookup"
        ):
            publication.publish([bundle], ENV, apply=True)
        assert all("PATCH" not in args for args in commands)
    else:
        publication.publish([bundle], ENV, apply=True)
        assert commands[-3][1].endswith("/git/ref/heads/main")
        assert commands[-2][1].endswith("/git/ref/tags/" + TAG)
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
    item = release(DEVICE + "/" + TAG, 1)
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
    assert compare(None, "example - 1", [], Path("apk")) == {"baseline": None}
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
        publication.publish([bundle], ENV, apply=True)


def test_reject_stale_main(bundle, monkeypatch):
    monkeypatch.setattr(publication, "list_pages", lambda _: [])
    monkeypatch.setattr(publication, "gh", lambda *args: '{"object":{"sha":"new"}}')
    with pytest.raises(ValueError, match="advanced"):
        publication.publish([bundle], ENV, apply=True)


def test_current_provisional_devices_cannot_publish(root, monkeypatch):
    from openwrt_builder.planning import plan

    monkeypatch.chdir(root)
    result = plan(root, event="push", main=True, enabled=True)
    assert result["matrix"]["include"]
    assert all(
        row["provisional"] and not row["release_eligible"]
        for row in result["matrix"]["include"]
    )
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    with pytest.raises(ValueError, match="denied"):
        publication.authorize({"channel": "stable", "provisional": False}, DEVICE, ENV)


@pytest.mark.parametrize(
    "field", ["provisional", "build_enabled", "migration", "override", "release_member"]
)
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
            "filename": IMAGE.replace("sysupgrade", "factory"),
        }
    )
    publication.check_contract(record, trusted)
    record["artifacts"][1]["purposes"] = ["upgrade"]
    with pytest.raises(ValueError, match="factory"):
        publication.check_contract(record, trusted)


def update_record(path, **changes):
    record = json.loads((path / "build.json").read_bytes())
    record.update(changes)
    (path / "build.json").write_text(json.dumps(record))
    (path / "sha256sums").write_text(
        "".join(
            f"{sha(p.read_bytes())}  {p.name}\n"
            for p in sorted(path.iterdir())
            if p.name != "sha256sums"
        )
    )


@pytest.fixture
def fleet(bundle, tmp_path_factory):
    from shutil import copytree

    config = publication.resolve(bundle)
    base = json.loads((bundle / "build.json").read_bytes())
    paths = []
    for device, profile, target, rules in [
        (
            DEVICE,
            "glinet_gl-mt6000",
            "mediatek/filogic",
            [("sysupgrade", "bin", ["upgrade"]), ("factory", "bin", ["install"])],
        ),
        (
            "rock-pi-e",
            "radxa_rock-pi-e",
            "rockchip/armv8",
            [("sysupgrade", "img.gz", ["upgrade", "install", "recovery"])],
        ),
        (
            "cudy-tr3000",
            "cudy_tr3000-256mb-v1",
            "mediatek/filogic",
            [("sysupgrade", "bin", ["upgrade"])],
        ),
    ]:
        path = copytree(bundle, tmp_path_factory.mktemp("member") / device)
        (path / IMAGE).unlink()
        paths.append(path)
        prefix = f"openwrt-25.12.6-{target.replace('/', '-')}-{profile}"
        trusted = {
            **config.devices[DEVICE],
            "target": target,
            "profile": profile,
            "image_prefix": prefix,
            "artifacts": [],
        }
        config.devices[device] = trusted
        images = []
        for kind, extension, purposes in rules:
            suffix = f"-squashfs-{kind}.{extension}"
            name = prefix + suffix
            data = name.encode()
            (path / name).write_bytes(data)
            trusted["artifacts"].append(
                {"type": kind, "pattern": "*" + suffix, "purposes": purposes, "required": True}
            )
            images.append(
                {
                    "type": kind,
                    "purposes": purposes,
                    "filename": name,
                    "size": len(data),
                    "sha256": sha(data),
                }
            )
        update_record(
            path,
            device=device,
            profile=profile,
            target=target,
            image_prefix=prefix,
            artifacts=images,
            imagebuilder_sha256="b" * 64
            if device == "rock-pi-e"
            else base["imagebuilder_sha256"],
        )
    return paths


@pytest.mark.parametrize(
    "problem",
    [
        "missing",
        "extra",
        "digest",
        "override",
        "migration",
        "release_member",
        "duplicate",
        "unexpected",
        "validation",
        "checks",
        "collision",
        "revision",
        "run_attempt",
        "run_id",
        "git_sha",
        "version",
        "imagebuilder_sha256",
    ],
)
@pytest.mark.parametrize("preview", [False, True])
def test_invalid_set_never_writes(fleet, problem, monkeypatch, preview, tmp_path_factory):
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    monkeypatch.setattr(
        publication, "list_pages", lambda *args: pytest.fail("Unexpected API call")
    )
    env = ENV.copy()
    if preview:
        env = preview_inputs(fleet)
    match = None
    if problem == "missing":
        fleet.pop()
    elif problem == "extra":
        fleet.append(fleet[0])
    elif problem == "digest":
        (fleet[0] / IMAGE).write_bytes(b"altered")
    elif problem in ("override", "migration", "release_member"):
        update_record(fleet[0], **{problem: preview if problem == "release_member" else True})
    elif problem == "duplicate":
        fleet[-1] = fleet[0]
    elif problem == "unexpected":
        update_record(fleet[0], device="unknown")
    elif problem == "validation":
        (fleet[0] / "validation.json").write_text('{"passed":false}')
        update_record(fleet[0])
    elif problem == "checks":
        env["FIRMWARE_CHECKS"] = "failure"
    elif problem == "collision":
        from shutil import copytree

        path = copytree(fleet[0], fleet[1].parent / "collision")
        update_record(path, device="rock-pi-e")
        config = publication.resolve(path)
        config.devices["rock-pi-e"] = config.devices[DEVICE]
        fleet[1] = path
        match = "collision"
    else:
        value = {"revision": "r22-abc", "imagebuilder_sha256": "c" * 64}.get(problem, "other")
        update_record(fleet[1], **{problem: value})
    with pytest.raises(ValueError, match=match):
        publication.stage(
            fleet,
            tmp_path_factory.mktemp("stage"),
            env,
            apply=not preview,
            full_preview=preview,
        )


@pytest.mark.parametrize("interrupt", [False, True])
def test_aggregate_round_trip(fleet, monkeypatch, interrupt, tmp_path_factory):
    calls = []
    drafts = []
    data = {}

    def client(*args):
        calls.append(args)
        if args[0] == "release":
            if interrupt:
                raise RuntimeError("Interrupted upload")
            draft = release(TAG, 1) | {"draft": True}
            for name in args[args.index("--notes") + 2 :]:
                path = Path(name)
                data[path.name] = path.read_bytes()
                draft["assets"].append(
                    {
                        "name": path.name,
                        "id": path.name,
                        "digest": "sha256:" + sha(data[path.name]),
                    }
                )
            drafts.append(draft)
        return json.dumps({"object": {"sha": ENV["GITHUB_SHA"]}})

    monkeypatch.setattr(publication, "gh", client)
    monkeypatch.setattr(publication, "list_pages", lambda _: drafts)
    if interrupt:
        with pytest.raises(RuntimeError, match="Interrupted"):
            publication.publish(fleet, ENV, apply=True)
        assert not any("PATCH" in args for args in calls)
        return
    from shutil import copytree

    candidates = [
        copytree(path, tmp_path_factory.mktemp("candidate") / path.name) for path in fleet
    ]
    env = preview_inputs(candidates)
    output = tmp_path_factory.mktemp("preview")
    with monkeypatch.context() as offline:
        offline.setattr(publication, "list_pages", lambda _: pytest.fail("Unexpected API"))
        candidate = publication.stage(candidates, output, env, apply=False, full_preview=True)
    assert not calls
    assert candidate["tag"] is None
    assert len(candidate["files"]) == 18
    assert candidate["files"] == {
        path.name: sha(path.read_bytes()) for path in output.iterdir()
    }
    for line in (output / "sha256sums").read_text().splitlines():
        checksum, name = line.split()
        assert checksum == sha((output / name).read_bytes())
    preview = publication.publish(fleet, ENV)
    assert not calls
    result = publication.publish(list(reversed(fleet)), ENV, apply=True)
    assert result["files"] == preview["files"]
    assert set(result["files"]) == set(candidate["files"])
    assert result["files"] == {name: sha(content) for name, content in data.items()}
    for key, item in result["index"]["devices"].items():
        trial = candidate["index"]["devices"][key]
        assert trial["artifacts"] == item["artifacts"]
        assert trial["metadata"].keys() == item["metadata"].keys()
        assert not json.loads((output / f"{key}-build.json").read_text())["release_member"]
        assert json.loads(data[f"{key}-build.json"])["release_member"]
    assert "make_latest=true" in calls[-1]
    assert len(result["index"]["devices"]) == 3
    for line in data["sha256sums"].decode().splitlines():
        checksum, name = line.split()
        assert checksum == sha(data[name])
    drafts[0]["draft"] = False
    monkeypatch.setattr(releases, "list_pages", lambda _: drafts)
    monkeypatch.setattr(releases, "gh", lambda *args: data[args[-1].split("/")[-1]])
    assert releases.baseline("missing", "stable") is None
    assert releases.baseline(DEVICE, "stable")["manifest"] == "luci - 1\n"
    data[DEVICE + "-manifest.txt"] = b"corrupt"
    with pytest.raises(ValueError, match="digest"):
        releases.baseline(DEVICE, "stable")


@pytest.mark.parametrize(
    "members,disabled",
    [
        ([], []),
        ([DEVICE], []),
        ([DEVICE, "rock-pi-e"], ["cudy-tr3000"]),
        (["cudy-tr3000", DEVICE, "rock-pi-e"], []),
    ],
)
def test_push_membership(root, monkeypatch, members, disabled):
    from shutil import copytree

    from openwrt_builder.planning import plan

    monkeypatch.chdir(root)
    for key in members + disabled:
        with (root / f"config/devices/{key}.yaml").open("a") as stream:
            stream.write("provisional: false\n")
            if key in disabled:
                stream.write("build_enabled: false\n")
    base = copytree(root / "config", root / "previous/config").parent
    (root / "config/common.yaml").write_text("packages: [example]")
    result = plan(root, base=base, event="push", main=True, enabled=True)
    assert result["release"]["members"] == members
    assert result["release"]["eligible_stable"] == members
    for key in disabled:
        assert result["release"]["excluded"][key] == "disabled"
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    monkeypatch.setattr(publication, "list_pages", lambda *args: pytest.fail("Unexpected API"))
    if members:
        with pytest.raises(ValueError, match="Missing"):
            publication.publish([], ENV, apply=True)
    else:
        assert publication.publish([], ENV, apply=True) == {"skipped": "empty stable set"}


@pytest.mark.parametrize(
    "count,status,passed",
    [
        ("0", "skipped", True),
        ("1", "success", True),
        ("1", "failure", False),
        ("1", "cancelled", False),
        ("1", "skipped", False),
        ("", "success", False),
        ("0", "failure", False),
    ],
)
def test_fixed_gate(count, status, passed):
    import subprocess

    workflow = YAML(typ="safe", pure=True).load(Path(".github/workflows/build.yml"))
    gate = workflow["jobs"]["firmware-checks"]
    env = dict(
        CHECK_UPX="true",
        UPX_RESULT="success",
        CHECKS="success",
        PLAN="success",
        COUNT=count,
        MATRIX=json.dumps(
            {
                "include": [{"device": "demo", "builder": "a", "publish": False}]
                if count == "1"
                else []
            }
        ),
        MEMBERS="[]",
        BUILDERS=json.dumps({"include": [{"builder": "a"}] if count == "1" else []}),
        CANDIDATE=status,
    )
    result = subprocess.run(["bash", "-c", gate["steps"][-1]["run"]], env=env)
    assert (result.returncode == 0) == passed
    if passed:
        for key in ("PLAN", "CHECKS", "MATRIX", "BUILDERS", "MEMBERS", "UPX_RESULT"):
            assert subprocess.run(
                ["bash", "-c", gate["steps"][-1]["run"]], env=env | {key: ""}
            ).returncode


def test_explicit_snapshot_prerelease(bundle, monkeypatch):
    config = publication.resolve(bundle)
    config.devices[DEVICE]["firmware"]["channel"] = "snapshot"
    record, _ = publication.validate_bundle(bundle)
    name = IMAGE.replace("25.12.6-", "")
    (bundle / IMAGE).rename(bundle / name)
    record["artifacts"][0]["filename"] = name
    update_record(
        bundle,
        channel="snapshot",
        configured_channel="snapshot",
        version="SNAPSHOT",
        trigger="workflow_dispatch",
        image_prefix=record["image_prefix"].replace("25.12.6-", ""),
        artifacts=record["artifacts"],
    )
    env = ENV | {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "PUBLISH_REQUESTED": "true",
        "REQUEST": DEVICE,
    }
    calls = []
    drafts = []

    def client(*args):
        calls.append(args)
        if args[0] == "release":
            assert "--prerelease" in args
            draft = release(args[2], 1) | {"draft": True}
            for name in args[args.index("--prerelease") + 1 :]:
                path = Path(name)
                draft["assets"].append(
                    {"name": path.name, "digest": "sha256:" + sha(path.read_bytes())}
                )
            drafts.append(draft)
        return json.dumps({"object": {"sha": ENV["GITHUB_SHA"]}})

    monkeypatch.setattr(publication, "gh", client)
    monkeypatch.setattr(publication, "list_pages", lambda _: drafts)
    result = publication.publish([bundle], env, apply=True)
    assert result["tag"].startswith(DEVICE + "/snapshot-")
    assert "make_latest=false" in calls[-1]


def preview_inputs(paths):
    for path in paths:
        update_record(path, trigger="workflow_dispatch", release_member=False)
    return ENV | {
        "FULL_STABLE": "true",
        "PUBLISH_REQUESTED": "false",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "RELEASES_ENABLED": "false",
    }


def test_preview_cannot_publish(fleet, monkeypatch, tmp_path_factory):
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    monkeypatch.setattr(publication, "list_pages", lambda _: pytest.fail("Unexpected API"))
    env = preview_inputs(fleet)
    output = tmp_path_factory.mktemp("preview")
    with pytest.raises(ValueError, match="candidate-only"):
        publication.stage(fleet, output, env, apply=True, full_preview=True)
    with pytest.raises(ValueError, match="denied"):
        publication.publish(
            fleet, env | {"PUBLISH_REQUESTED": "true", "RELEASES_ENABLED": "true"}, apply=True
        )


def test_empty_full_preview(root, monkeypatch):
    monkeypatch.chdir(root)
    monkeypatch.setattr(publication, "gh", lambda *args: pytest.fail("Unexpected write"))
    monkeypatch.setattr(publication, "list_pages", lambda _: pytest.fail("Unexpected API"))
    output = root / "out"
    output.mkdir()
    result = publication.stage([], output, preview_inputs([]), apply=False, full_preview=True)
    assert result == {"skipped": "empty stable set"}
    assert not list(output.iterdir())


def test_preview_workflow():
    workflow = YAML(typ="safe", pure=True).load(Path(".github/workflows/build.yml"))
    job = workflow["jobs"]["preview"]
    assert job.get("permissions", workflow["permissions"]) == {"contents": "read"}
    assert "firmware-checks" in job["needs"]
    assert "!inputs.publish" in job["if"]
    steps = str(job["steps"])
    assert "--preview-dir" in steps and "--apply" not in steps
    assert "GH_TOKEN" not in steps
    for prefix in ("pin", "candidate"):
        assert prefix + "-*-${{ github.run_attempt }}" in steps
