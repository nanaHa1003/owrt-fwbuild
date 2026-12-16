import json
import shutil
from pathlib import Path

from .upstream import digest


def validate_packages(manifest: str, changes: list[str]) -> None:
    installed = {line.split()[0] for line in manifest.splitlines() if line.strip()}
    if not installed:
        raise ValueError("Empty package manifest")
    for entry in changes:
        if entry.startswith("-"):
            if entry[1:] in installed:
                raise ValueError(f"Forbidden package present: {entry[1:]}")
        elif entry not in installed:
            raise ValueError(f"Missing required package: {entry}")


def collect(output: Path, dest: Path, inputs: dict, metadata: dict) -> list[dict]:
    prefix = metadata["image_prefix"]
    if Path(prefix).name != prefix or not prefix.endswith("-" + inputs["profile"]):
        raise ValueError("Invalid image prefix")
    manifests = list(output.glob(f"{prefix}*.manifest"))
    if len(manifests) != 1:
        raise ValueError("Expected one package manifest")
    validate_packages(manifests[0].read_text(), inputs["packages"])
    shutil.copyfile(manifests[0], dest / "manifest.txt")
    overview = output / "profiles.json"
    if overview.exists():
        info = json.loads(overview.read_bytes())
        if (
            info["target"] != inputs["target"]
            or info["version_code"] != metadata["revision"]
            or info["profiles"][inputs["profile"]]["image_prefix"] != prefix
        ):
            raise ValueError("Generated profile metadata mismatch")
    artifacts = []
    for rule in inputs["artifacts"]:
        matches = list(output.glob(prefix + rule["pattern"][1:]))
        if not matches and not rule["required"]:
            continue
        if len(matches) != 1:
            raise ValueError(f"Expected one {rule['type']} image for {prefix}")
        image = matches[0]
        if image.is_symlink() or not image.is_file() or not image.stat().st_size:
            raise ValueError(f"Invalid or empty image: {image.name}")
        shutil.copyfile(image, dest / image.name)
        artifacts.append(
            {
                "type": rule["type"],
                "filename": image.name,
                "size": image.stat().st_size,
                "sha256": digest(image),
            }
        )
    if not any(item["type"] == "sysupgrade" for item in artifacts):
        raise ValueError("Missing sysupgrade image")
    return artifacts
