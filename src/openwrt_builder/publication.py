"""Verify a complete set of workflow artifacts before reserving a new release tag."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import eligible, resolve
from .releases import gh, list_pages, next_tag
from .upstream import digest, signed_digest, target_index


def artifact_directories(root: Path) -> list[Path]:
    """Handle independent single and multiple download-artifact matches."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid artifact root")
    entries = sorted(root.iterdir())
    if any(entry.is_symlink() for entry in entries):
        raise ValueError("Unexpected artifact link")
    if all(entry.is_dir() for entry in entries):
        return entries
    if all(entry.is_file() for entry in entries):
        return [root]
    raise ValueError("Mixed or unsafe artifact layout")


def regular_files(directory: Path) -> set[str]:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid artifact directory")
    names = set()
    for entry in directory.iterdir():
        if entry.is_symlink() or not entry.is_file() or entry.stat().st_nlink != 1:
            raise ValueError("Expected regular artifact files without links")
        names.add(entry.name)
    return names


def discover_bundles(root: Path, env: dict, *, full_preview: bool) -> list[Path]:
    # A flat download counts as one bundle. Stage enforces trusted membership.
    bundles = artifact_directories(root)
    prefix = "candidate" if full_preview else "release"
    for bundle in bundles:
        if "build.json" not in regular_files(bundle):
            raise ValueError("Missing bundle metadata")
        if bundle != root:
            device = json.loads((bundle / "build.json").read_bytes())["device"]
            if bundle.name != f"{prefix}-{device}-{env['GITHUB_RUN_ATTEMPT']}":
                raise ValueError("Unexpected bundle directory name")
    return bundles


def validate_bundle(directory: Path) -> tuple[dict, dict[str, str]]:
    files = regular_files(directory)
    if not {"build.json", "validation.json"} <= files:
        raise ValueError("Missing bundle metadata")
    record = json.loads((directory / "build.json").read_bytes())
    validation = json.loads((directory / "validation.json").read_bytes())
    if record.get("schema_version") != 2:
        raise ValueError("Expected version 2 build metadata")
    if validation.get("passed") is not True or not record["artifacts"]:
        raise ValueError("Missing successful validation")
    names = {"build.json", "manifest.txt", "diff.json", "validation.json"}
    types = set()
    for image in record["artifacts"]:
        name = image["filename"]
        if (
            not re.fullmatch(r"openwrt-[a-zA-Z0-9._-]+", name)
            or not name.startswith(record["image_prefix"] + "-")
            or name in names
            or image["type"] in types
            or image["type"] not in {"sysupgrade", "sdcard", "factory"}
        ):
            raise ValueError("Unexpected artifact name or type")
        names.add(name)
        types.add(image["type"])
    if "sysupgrade" not in types or files != names | {"sha256sums"}:
        raise ValueError("Incomplete or unexpected release files")
    hashes = {}
    for name in sorted(names | {"sha256sums"}):
        path = directory / name
        if not path.stat().st_size:
            raise ValueError(f"Invalid release file: {name}")
        with path.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    expected = "".join(f"{hashes[name]}  {name}\n" for name in sorted(names))
    if (directory / "sha256sums").read_text() != expected:
        raise ValueError("Release checksums do not match")
    for image in record["artifacts"]:
        name = image["filename"]
        if (
            hashes[name] != image["sha256"]
            or (directory / name).stat().st_size != image["size"]
        ):
            raise ValueError(f"Build record mismatch for {name}")
    return record, hashes


def check_contract(record: dict, trusted: dict) -> None:
    if record.get("external_packages", {}) != trusted.get("external_packages", {}):
        raise ValueError("External package provenance mismatch")
    if record["filesystem"] != trusted["firmware"]["filesystem"]:
        raise ValueError("Wrong filesystem")
    version = record["version"] + "-" if record["channel"] == "stable" else ""
    target = trusted["target"].replace("/", "-")
    if record["image_prefix"] != f"openwrt-{version}{target}-{trusted['profile']}":
        raise ValueError("Wrong image prefix")
    rules = {a["type"]: a for a in trusted["artifacts"]}
    actual = {a["type"]: a for a in record["artifacts"]}
    if actual.keys() - rules.keys() or len(actual) != len(record["artifacts"]):
        raise ValueError("Unexpected release artifact")
    for kind, rule in rules.items():
        if kind not in actual and not rule["required"]:
            continue
        image = actual.get(kind)
        if (
            not image
            or image.get("purposes") != rule["purposes"]
            or image["filename"] != record["image_prefix"] + rule["pattern"][1:]
        ):
            raise ValueError(f"Missing or inconsistent {kind} artifact")


def verify_member(record: dict, device: str, env: dict, *, candidate: bool) -> None:
    event = env.get("GITHUB_EVENT_NAME")
    config = resolve(Path.cwd())
    trusted = config.devices.get(device)
    if (
        not trusted
        or trusted["provisional"]
        or not trusted["build_enabled"]
        or trusted["firmware"]["channel"] != record.get("channel")
        or trusted["profile"] != record.get("profile")
        or trusted["target"] != record.get("target")
        or record.get("provisional") is not False
        or record.get("build_enabled") is not True
        or record.get("release_member") is not (not candidate)
        or record.get("migration") is not False
        or record.get("override") is not False
        or (record["channel"] == "snapshot" and record.get("version") != "SNAPSHOT")
        or not re.fullmatch("r[0-9]+-[a-f0-9]+", record.get("revision", ""))
        or not re.fullmatch("[0-9a-f]{64}", record.get("imagebuilder_sha256", ""))
        or env.get("FIRMWARE_CHECKS") != "success"
        or (
            record["channel"] == "stable"
            and record.get("version") != config.upstream.stable.version
        )
    ):
        raise ValueError("Publication denied by device policy or checks")
    if (
        env.get("REQUESTED_CHANNEL") != "configured"
        or not all(
            env.get(key) for key in ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")
        )
        or record["configured_channel"] != record["channel"]
        or record["device"] != device
        or record["trigger"] != event
        or record["git_sha"] != env.get("GITHUB_SHA")
        or record["run_id"] != env.get("GITHUB_RUN_ID")
        or record["run_attempt"] != env.get("GITHUB_RUN_ATTEMPT")
    ):
        raise ValueError("Publication denied for this event, channel or build identity")


def authorize(record: dict, device: str, env: dict) -> None:
    verify_member(record, device, env, candidate=False)
    event = env.get("GITHUB_EVENT_NAME")
    if (
        env.get("RELEASES_ENABLED") != "true"
        or env.get("GITHUB_REF") != "refs/heads/main"
        or event not in {"push", "workflow_dispatch"}
        or (event == "push" and record["channel"] != "stable")
        or (event == "workflow_dispatch" and env.get("PUBLISH_REQUESTED") != "true")
    ):
        raise ValueError("Publication denied for this event or channel")


def verify_builder(record: dict, config) -> None:
    stable = record["channel"] == "stable"
    version = record["version"] if stable else "snapshot"
    target = record["target"]
    key = f"{version}-{target.replace('/', '-')}"
    root = Path("work/pins")
    if root.parent.is_symlink():
        raise ValueError("Invalid pin workspace")
    pins = artifact_directories(root)
    known_pins = {
        f"pin-{builder_version}-{device['target'].replace('/', '-')}"
        for device in config.devices.values()
        for builder_version in (config.upstream.stable.version, "snapshot")
    }
    for path in pins:
        if path != root and path.name not in known_pins:
            raise ValueError("Unexpected pin directory name")
        if regular_files(path) != {"sha256sums", "sha256sums.sig", "profiles.json"}:
            raise ValueError("Missing or unexpected pin files")
    pin = root if pins == [root] else root / f"pin-{key}"
    if pin not in pins:
        raise ValueError("Missing required builder pin")
    index, _, archive, sums = target_index(
        pin, config.upstream, target, stable=stable, pinned=True
    )
    if (
        signed_digest(archive, sums) != record["imagebuilder_sha256"]
        or index["version_code"] != record["revision"]
        or index["profiles"].get(record["profile"], {}).get("image_prefix")
        != record["image_prefix"]
    ):
        raise ValueError("Candidate does not match the signed builder pin")


def stage(
    bundles: list[Path],
    directory: Path,
    env: dict,
    *,
    apply: bool,
    preview: str | None = None,
    full_preview: bool = False,
) -> dict:
    config = resolve(Path.cwd())
    if full_preview:
        if (
            preview is not None
            or apply
            or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("FULL_STABLE") != "true"
            or env.get("PUBLISH_REQUESTED") != "false"
            or env.get("REQUEST")
            or env.get("REQUESTED_CHANNEL") != "configured"
        ):
            raise ValueError("Full preview requires a candidate-only full stable dispatch")
        expected = eligible(config, "stable")
    elif preview is not None:
        if apply or not preview:
            raise ValueError("A candidate preview cannot publish")
        expected = [preview]
    elif (
        env.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and env.get("FULL_STABLE") != "true"
    ):
        device = env.get("REQUEST")
        if device not in eligible(config, "snapshot"):
            raise ValueError(
                "Publication denied for a partial stable or ineligible snapshot request"
            )
        expected = [device]
    else:
        expected = eligible(config, "stable")
    if any(directory.iterdir()):
        raise ValueError("Expected empty staging directory")
    if not expected and not bundles:
        return {"skipped": "empty stable set"}
    if len(expected) != len(bundles):
        raise ValueError("Missing or unexpected release members")
    devices = {}
    revisions = set()
    builders = {}
    for bundle in sorted(bundles):
        if not bundle.is_dir() or bundle.is_symlink():
            raise ValueError("Invalid bundle directory")
        record, hashes = validate_bundle(bundle)
        device = record["device"]
        if device not in expected or device in devices:
            raise ValueError("Duplicate or unexpected release member")
        if not preview:
            if full_preview:
                verify_member(record, device, env, candidate=True)
            else:
                authorize(record, device, env)
            verify_builder(record, config)
            revisions.add(record["revision"])
            checksum = record["imagebuilder_sha256"]
            if (
                len(revisions) > 1
                or builders.setdefault(record["target"], checksum) != checksum
            ):
                raise ValueError("Inconsistent upstream revisions or builders")
        check_contract(record, config.devices[device])
        metadata = {}
        images = {image["filename"] for image in record["artifacts"]}
        for name, checksum in hashes.items():
            if name == "sha256sums":
                continue
            final = name if name in images else f"{device}-{name}"
            path = directory / final
            if path.exists():
                raise ValueError(f"Asset name collision: {final}")
            shutil.copyfile(bundle / name, path)
            if digest(path) != checksum:
                raise ValueError("Staged asset changed")
            if name not in images:
                metadata[final] = {"sha256": checksum, "size": path.stat().st_size}
        devices[device] = {
            key: record[key]
            for key in ("profile", "revision", "target", "filesystem", "artifacts")
        }
        devices[device]["metadata"] = metadata
    if full_preview:
        tag = None
    else:
        tags = {t["name"] for t in list_pages("tags")}
        tags.update(r["tag_name"] for r in list_pages("releases"))
        tag = next_tag(record, tags)
    index = {
        "schema_version": 1,
        "tag": tag,
        "devices": devices,
        **{
            key: record[key]
            for key in ("git_sha", "run_id", "run_attempt", "version", "channel")
        },
    }
    (directory / "release.json").write_text(json.dumps(index, sort_keys=True, indent=2) + "\n")
    hashes = {path.name: digest(path) for path in sorted(directory.iterdir())}
    sums = directory / "sha256sums"
    sums.write_text("".join(f"{value}  {name}\n" for name, value in hashes.items()))
    hashes[sums.name] = digest(sums)
    if apply:
        upload(directory, hashes, tag, record)
    return {"tag": tag, "dry_run": not apply, "files": hashes, "index": index}


def publish(
    bundles: list[Path], env: dict, *, apply: bool = False, preview: str | None = None
) -> dict:
    with TemporaryDirectory() as directory:
        return stage(bundles, Path(directory), env, apply=apply, preview=preview)


def upload(directory: Path, hashes: dict, tag: str, record: dict) -> None:
    repo = "repos/{owner}/{repo}"
    sha = record["git_sha"]
    if json.loads(gh("api", f"{repo}/git/ref/heads/main"))["object"]["sha"] != sha:
        raise ValueError("The main branch advanced. Build the new head before publishing.")
    # Creation is atomic. A competing run cannot overwrite an existing ref.
    gh(
        "api",
        "-X",
        "POST",
        f"{repo}/git/refs",
        "-f",
        f"ref=refs/tags/{tag}",
        "-f",
        f"sha={sha}",
    )
    notes = f"OpenWrt {record['revision']} built from {sha}. Verify files with sha256sums."
    command = [
        "release",
        "create",
        tag,
        "--verify-tag",
        "--draft",
        "--title",
        tag,
        "--notes",
        notes,
    ]
    if record["channel"] == "snapshot":
        command.append("--prerelease")
    gh(*command, *(str(directory / name) for name in hashes))
    (draft,) = [r for r in list_pages("releases") if r["tag_name"] == tag and r["draft"]]
    remote = {asset["name"]: asset["digest"] for asset in draft["assets"]}
    if len(remote) != len(draft["assets"]) or remote != {
        name: f"sha256:{value}" for name, value in hashes.items()
    }:
        raise ValueError("Uploaded asset digest mismatch. Release left in draft.")
    for ref in ("heads/main", f"tags/{tag}"):
        if json.loads(gh("api", f"{repo}/git/ref/{ref}"))["object"]["sha"] != sha:
            raise ValueError(f"Changed ref {ref}. Release left in draft.")
    gh(
        "api",
        "-X",
        "PATCH",
        f"{repo}/releases/{draft['id']}",
        "-F",
        "draft=false",
        "-f",
        "make_latest=false" if record["channel"] == "snapshot" else "make_latest=true",
    )
