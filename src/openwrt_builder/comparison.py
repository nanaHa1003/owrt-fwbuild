import re
import subprocess
from pathlib import Path

from .diagnostics import Diagnostic, ValidationFailure


def packages(manifest: str) -> dict[str, str]:
    result = {}
    if not manifest:
        raise ValueError("Empty package manifest")
    for number, line in enumerate(manifest.splitlines(), 1):
        match = re.fullmatch(r"(\S+) - (\S+)", line)
        if not match:
            raise ValidationFailure(
                Diagnostic.MANIFEST_ENTRY, f"Invalid manifest entry at line {number}"
            )
        name, version = match.groups()
        if name in result:
            raise ValidationFailure(
                Diagnostic.MANIFEST_DUPLICATE, f"Duplicate manifest package: {name}"
            )
        result[name] = version
    return result


def compare(
    previous: dict | None,
    manifest: str | dict[str, str],
    artifacts: list[dict],
    apk: Path,
    external_packages: dict | None = None,
) -> dict:
    new = packages(manifest) if isinstance(manifest, str) else manifest
    if not new:
        raise ValueError("Empty package manifest")
    if previous is None:
        return {"baseline": None}
    old = packages(previous["manifest"])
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
    old_pins = previous.get("external_packages", {})
    new_pins = external_packages or {}
    return {
        "external_packages": {
            name: {"before": old_pins.get(name), "after": new_pins.get(name)}
            for name in sorted(old_pins.keys() | new_pins.keys())
            if old_pins.get(name) != new_pins.get(name)
        },
        "purposes": uses,
        "baseline": previous["tag"],
        "packages": changes,
        "image_bytes": sizes,
    }
