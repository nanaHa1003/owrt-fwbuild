import json
import shutil
from pathlib import Path

from .comparison import packages
from .diagnostics import Diagnostic, ValidationFailure
from .models import ResolvedDevice
from .upstream import digest


def validate_packages(manifest: str, changes: list[str]) -> dict[str, str]:
    installed = packages(manifest)
    for entry in changes:
        if entry.startswith("-"):
            if entry[1:] in installed:
                raise ValidationFailure(
                    Diagnostic.FORBIDDEN_PACKAGE, f"Forbidden package present: {entry[1:]}"
                )
        elif entry not in installed:
            raise ValidationFailure(
                Diagnostic.REQUIRED_PACKAGE, f"Missing required package: {entry}"
            )
    return installed


def collect(
    output: Path, dest: Path, inputs: ResolvedDevice, metadata: dict
) -> tuple[list[dict], dict[str, str]]:
    prefix = metadata["image_prefix"]
    if Path(prefix).name != prefix or not prefix.endswith("-" + inputs.profile):
        raise ValueError("Invalid image prefix")
    manifests = list(output.glob(f"{prefix}*.manifest"))
    if manifests != [output / f"{prefix}.manifest"] or manifests[0].is_symlink():
        raise ValueError("Expected one package manifest")
    raw = manifests[0].read_bytes()
    installed = validate_packages(raw.decode(), inputs.packages)
    (dest / "manifest.txt").write_bytes(raw)
    overview = output / "profiles.json"
    if inputs.target == "rockchip/armv8" and not overview.is_file():
        raise ValueError("Missing generated Rockchip profile metadata")
    if overview.exists():
        info = json.loads(overview.read_bytes())
        if (
            info.get("target") != inputs.target
            or inputs.profile not in info.get("profiles", {})
            or info["version_code"] != metadata["revision"]
            or info["profiles"][inputs.profile]["image_prefix"] != prefix
        ):
            raise ValueError("Generated profile metadata mismatch")
    artifacts = []
    for rule in inputs.artifacts:
        matches = list(output.glob(prefix + rule.pattern[1:]))
        if not matches and not rule.required:
            continue
        if len(matches) != 1:
            raise ValueError(f"Expected one {rule.type} image for {prefix}")
        image = matches[0]
        if image.is_symlink() or not image.is_file() or not image.stat().st_size:
            raise ValueError(f"Invalid or empty image: {image.name}")
        if overview.exists():
            entries = [
                item
                for item in info["profiles"][inputs.profile]["images"]
                if item["name"] == image.name
            ]
            if len(entries) != 1:
                raise ValueError(f"Missing or ambiguous metadata for {image.name}")
            entry = entries[0]
            sd = rule.type == "sdcard"
            if (
                entry["type"] != ("sdcard.img.gz" if sd else rule.type)
                or entry.get("filesystem") != (None if sd else inputs.firmware.filesystem)
                or entry["size"] != image.stat().st_size
                or entry["sha256"] != digest(image)
            ):
                raise ValueError(f"Image metadata mismatch for {image.name}")
        shutil.copyfile(image, dest / image.name)
        artifacts.append(
            {
                "type": rule.type,
                "purposes": rule.purposes,
                "filename": image.name,
                "size": image.stat().st_size,
                "sha256": digest(image),
            }
        )
    if not any(item["type"] == "sysupgrade" for item in artifacts):
        raise ValueError("Missing sysupgrade image")
    return artifacts, installed
