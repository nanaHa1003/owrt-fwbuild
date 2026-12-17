"""Verify a single workflow artifact before reserving a new release tag."""

import hashlib
import json
import re
from pathlib import Path

from .config import resolve
from .releases import gh, list_pages, next_tag


def validate_bundle(directory: Path) -> tuple[dict, dict[str, str]]:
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
    if "sysupgrade" not in types or {p.name for p in directory.iterdir()} != names | {
        "sha256sums"
    }:
        raise ValueError("Incomplete or unexpected release files")
    hashes = {}
    for name in sorted(names | {"sha256sums"}):
        path = directory / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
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
    if record["filesystem"] != trusted["firmware"]["filesystem"]:
        raise ValueError("Wrong filesystem")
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


def authorize(record: dict, device: str, env: dict) -> None:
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
        or record.get("migration") is not False
        or record.get("override") is not False
        or env.get("FIRMWARE_CHECKS") != "success"
        or (
            record["channel"] == "stable"
            and record.get("version") != config.upstream.stable.version
        )
    ):
        raise ValueError("Publication denied by device policy or checks")
    if (
        env.get("RELEASES_ENABLED") != "true"
        or env.get("GITHUB_REF") != "refs/heads/main"
        or event not in {"push", "workflow_dispatch"}
        or (event == "push" and record["channel"] != "stable")
        or (event == "workflow_dispatch" and env.get("PUBLISH_REQUESTED") != "true")
        or env.get("REQUESTED_CHANNEL") != "configured"
        or record["configured_channel"] != record["channel"]
        or record["device"] != device
        or record["trigger"] != event
        or record["git_sha"] != env.get("GITHUB_SHA")
        or record["run_id"] != env.get("GITHUB_RUN_ID")
        or record["run_attempt"] != env.get("GITHUB_RUN_ATTEMPT")
    ):
        raise ValueError("Publication denied for this event, channel or build identity")


def publish(directory: Path, device: str, env: dict, *, apply: bool = False) -> dict:
    record, hashes = validate_bundle(directory)
    if record["device"] != device:
        raise ValueError("Candidate belongs to a different device")
    if apply:
        authorize(record, device, env)
    check_contract(record, resolve(Path.cwd()).devices[device])
    tags = {t["name"] for t in list_pages("tags")}
    tags.update(r["tag_name"] for r in list_pages("releases"))
    tag = next_tag(record, tags)
    result = {"tag": tag, "dry_run": not apply, "files": hashes}
    if not apply:
        return result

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
    if remote != {name: f"sha256:{value}" for name, value in hashes.items()}:
        raise ValueError("Uploaded asset digest mismatch. Release left in draft.")
    gh(
        "api",
        "-X",
        "PATCH",
        f"{repo}/releases/{draft['id']}",
        "-F",
        "draft=false",
        "-f",
        "make_latest=false",
    )
    return result
