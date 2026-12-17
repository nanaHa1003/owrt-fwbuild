"""Read trusted firmware release history and plan retention without changing GitHub."""

import hashlib
import json
import re
import subprocess
from collections import Counter

TAG = re.compile(
    r"(?:(?P<device>[a-z0-9][a-z0-9_-]*)/)?"
    r"(?P<base>v[0-9]{2}\.[0-9]{2}\.[0-9]+|snapshot-r[0-9]+-[a-f0-9]+)"
    r"-build\.(?P<number>[1-9][0-9]*)"
)
KEEP = {"stable": 5, "snapshot": 3}


def gh(*args: str) -> bytes:
    return subprocess.check_output(["gh", *args])


def list_pages(resource: str) -> list[dict]:
    pages = json.loads(
        gh("api", "--paginate", "--slurp", f"repos/{{owner}}/{{repo}}/{resource}?per_page=100")
    )
    return [item for page in pages for item in page]


def history(releases: list[dict]) -> list[dict]:
    trusted = []
    for release in releases:
        match = TAG.fullmatch(release["tag_name"])
        if not match or release["draft"] or release["author"]["login"] != "github-actions[bot]":
            continue
        channel = "stable" if match["base"].startswith("v") else "snapshot"
        if channel == "snapshot" and not match["device"]:
            continue
        if release["prerelease"] != (channel == "snapshot"):
            continue
        trusted.append(
            {
                "tag": match[0],
                "device": match["device"],
                "channel": channel,
                "published": release["published_at"],
                "id": release["id"],
                "assets": release["assets"],
            }
        )
    return sorted(trusted, key=lambda r: (r["published"], r["id"]), reverse=True)


def retention(releases: list[dict]) -> dict:
    seen = Counter()
    report = {"dry_run": True, "preserve_tags": True, "keep": [], "review": []}
    for item in history(releases):
        key = item["device"], item["channel"]
        if item["device"] and item["channel"] == "stable":
            report["keep"].append(item["tag"])
            continue
        seen[key] += 1
        group = "keep" if seen[key] <= KEEP[item["channel"]] else "review"
        report[group].append(item["tag"])
    return report


def tag_base(record: dict) -> str:
    if record["channel"] == "stable":
        base = "v" + record["version"]
    elif record["channel"] == "snapshot":
        base = "snapshot-" + record["revision"]
    else:
        raise ValueError("Unknown release channel")
    prefix = base if record["channel"] == "stable" else f"{record['device']}/{base}"
    if not TAG.fullmatch(prefix + "-build.1"):
        raise ValueError("Invalid device or upstream version for release tag")
    return prefix


def next_tag(record: dict, existing: set[str]) -> str:
    prefix = tag_base(record) + "-build."
    numbers = [
        int(tag.removeprefix(prefix))
        for tag in existing
        if tag.startswith(prefix) and TAG.fullmatch(tag)
    ]
    return prefix + str(max(numbers, default=0) + 1)


def read_asset(release: dict, name: str) -> bytes:
    (asset,) = [a for a in release["assets"] if a["name"] == name]
    data = gh(
        "api",
        "-H",
        "Accept: application/octet-stream",
        f"repos/{{owner}}/{{repo}}/releases/assets/{asset['id']}",
    )
    if asset.get("digest") != "sha256:" + hashlib.sha256(data).hexdigest():
        raise ValueError(f"Invalid baseline asset digest for {name}")
    return data


def baseline(device: str, channel: str) -> dict | None:
    for item in history(list_pages("releases")):
        if item["channel"] != channel or item["device"] not in (None, device):
            continue
        names = ["build.json", "manifest.txt"]
        if item["device"] is None or any(a["name"] == "release.json" for a in item["assets"]):
            index = json.loads(read_asset(item, "release.json"))
            if index["tag"] != item["tag"] or index["schema_version"] != 1:
                raise ValueError("Invalid release index")
            if device not in index["devices"]:
                continue
            metadata = index["devices"][device]["metadata"]
            names = [f"{device}-{name}" for name in names]
            files = [read_asset(item, name) for name in names]
            for name, data in zip(names, files, strict=True):
                if hashlib.sha256(data).hexdigest() != metadata[name]["sha256"]:
                    raise ValueError("Invalid indexed asset digest")
        else:
            files = [read_asset(item, name) for name in names]
        record = json.loads(files[0])
        prefix = tag_base(record)
        if item["device"] and channel == "stable":
            prefix = device + "/" + prefix
        if (
            not item["tag"].startswith(prefix + "-build.")
            or record["device"] != device
            or record["channel"] != channel
            or record["configured_channel"] != channel
        ):
            raise ValueError("Baseline metadata does not match release tag")
        return {
            "tag": item["tag"],
            "manifest": files[1].decode(),
            "artifacts": record["artifacts"],
            "external_packages": record.get("external_packages", {}),
        }
    return None
