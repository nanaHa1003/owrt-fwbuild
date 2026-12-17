import subprocess
from pathlib import Path


def packages(manifest: str) -> dict[str, str]:
    result = {}
    for line in manifest.splitlines():
        name, version = line.split(" - ", 1)
        if name in result or not name or not version:
            raise ValueError(f"Invalid manifest entry for {name}")
        result[name] = version
    return result


def compare(previous: dict | None, manifest: str, artifacts: list[dict], apk: Path) -> dict:
    if previous is None:
        return {"baseline": None}
    old = packages(previous["manifest"])
    new = packages(manifest)
    changes = {
        "added": {k: new[k] for k in sorted(new.keys() - old.keys())},
        "removed": {k: old[k] for k in sorted(old.keys() - new.keys())},
        "upgraded": {},
        "downgraded": {},
        "equivalent": {},
    }
    for name in sorted(old.keys() & new.keys()):
        if old[name] == new[name]:
            continue
        relation = subprocess.check_output(
            [apk, "version", "-t", old[name], new[name]], text=True
        ).strip()
        category = {"<": "upgraded", ">": "downgraded", "=": "equivalent"}[relation]
        changes[category][name] = {"before": old[name], "after": new[name]}
    before = {item["type"]: item["size"] for item in previous["artifacts"]}
    after = {item["type"]: item["size"] for item in artifacts}
    uses = {item["type"]: item.get("purposes", []) for item in artifacts}
    sizes = {
        kind: {"before": before.get(kind), "after": after.get(kind)}
        for kind in sorted(before.keys() | after.keys())
    }
    return {
        "purposes": uses,
        "baseline": previous["tag"],
        "packages": changes,
        "image_bytes": sizes,
    }
