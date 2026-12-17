import hashlib
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML, YAMLError

from .models import ID_PATTERN, Channel, Device, Layer, Model, Upstream


def load[T: Model](path: Path, model: type[T], *, legacy: bool = False) -> T:
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        data = yaml.load(path.read_text(encoding="utf-8"))
        if yaml.version and tuple(yaml.version) != (1, 2):
            raise ValueError("Expected YAML 1.2")
        if legacy and model is Device and isinstance(data, dict):
            for rule in data.get("artifacts", []):
                if isinstance(rule, dict):
                    rule.setdefault(
                        "purposes", ["recovery" if rule.get("type") == "sdcard" else "upgrade"]
                    )
        return model.model_validate(data)
    except (YAMLError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def definitions[T: Layer](
    directory: Path, model: type[T], *, legacy: bool = False
) -> dict[str, T]:
    result = {}
    for path in sorted(directory.glob("*.yaml")):
        if not re.fullmatch(ID_PATTERN, path.stem):
            raise ValueError(f"Invalid identifier: {path.name}")
        result[path.stem] = load(path, model, legacy=legacy)
    return result


def merge_packages(*layers: Layer) -> list[str]:
    changes = {}
    for layer in layers:
        for entry in layer.packages:
            name = entry.removeprefix("-")
            if changes.setdefault(name, entry) != entry:
                raise ValueError(f"Conflicting package changes: {name}")
    return sorted(changes.values())


def discover(root: Path, layers: set[str]) -> dict[str, dict]:
    files = {layer: {} for layer in layers}

    def visit(path: Path) -> None:
        mode = path.lstat().st_mode
        relative = path.relative_to(root)
        if "\\" in path.name or not path.name.isprintable() or stat.S_ISLNK(mode):
            raise ValueError(f"Unsafe overlay path: {relative}")
        if stat.S_ISDIR(mode):
            for child in sorted(path.iterdir()):
                visit(child)
            return
        if not stat.S_ISREG(mode):
            raise ValueError(f"Unsafe overlay file: {relative}")
        depth = 1 if relative.parts[0] == "common" else 2
        layer = "/".join(relative.parts[:depth])
        if layer not in files or len(relative.parts) <= depth:
            raise ValueError(f"Unknown overlay destination: {relative}")
        destination = "/".join(relative.parts[depth:])
        files[layer][destination] = {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "mode": stat.S_IMODE(mode),
        }

    if root.exists() or root.is_symlink():
        if not root.is_dir() or root.is_symlink():
            raise ValueError("Unsafe overlay path: overlays")
        visit(root)
    return files


def merge_overlays(*layers: dict) -> dict:
    merged = {}
    for layer in layers:
        for path, metadata in layer.items():
            if merged.setdefault(path, metadata) != metadata:
                raise ValueError(f"Conflicting overlay file: {path}")
    for path in merged:
        if any(str(parent) in merged for parent in Path(path).parents):
            raise ValueError(f"Overlay file blocks directory: {path}")
    return merged


@dataclass
class Configuration:
    upstream: Upstream
    devices: dict[str, dict]

    def build_inputs(self, device: str, channel: Channel, *, manual: bool) -> dict:
        if device not in self.devices:
            raise ValueError(f"Unknown device: {device}")
        configured = self.devices[device]
        if not configured["build_enabled"]:
            raise ValueError(f"Builds disabled for {device}")
        if channel == "snapshot" and not manual:
            raise ValueError("Snapshot builds require manual dispatch")
        return {**configured, "firmware": {**configured["firmware"], "channel": channel}}


def resolve(root: Path, *, legacy: bool = False) -> Configuration:
    config = root / "config"
    upstream = load(config / "upstream.yaml", Upstream)
    common = load(config / "common.yaml", Layer)
    features = definitions(config / "features", Layer)
    devices = definitions(config / "devices", Device, legacy=legacy)
    if not devices:
        raise ValueError("Expected at least one device")
    merge_packages(common)
    for feature in features.values():
        merge_packages(feature)
    layers = {"common"} | {f"features/{key}" for key in features}
    overlays = discover(root / "overlays", layers | {f"devices/{key}" for key in devices})
    resolved = {}
    for key, device in devices.items():
        names = sorted(set(device.features))
        unknown = set(names) - features.keys()
        if unknown:
            raise ValueError(f"{key}: Undefined features: {sorted(unknown)}")
        paths = ["common", *(f"features/{name}" for name in names), f"devices/{key}"]
        try:
            resolved[key] = {
                **device.model_dump(),
                "features": names,
                "packages": merge_packages(common, *(features[n] for n in names), device),
                "overlays": merge_overlays(*(overlays[path] for path in paths)),
            }
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
    return Configuration(upstream, resolved)


def eligible(config: Configuration, channel: Channel) -> list[str]:
    return sorted(
        key
        for key, item in config.devices.items()
        if item["build_enabled"]
        and not item["provisional"]
        and item["firmware"]["channel"] == channel
    )
