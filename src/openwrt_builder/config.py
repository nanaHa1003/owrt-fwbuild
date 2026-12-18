import hashlib
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML, YAMLError

from .diagnostics import BuildRequestError
from .models import (
    ID_PATTERN,
    Channel,
    Device,
    External,
    Layer,
    Model,
    ResolvedDevice,
    Upstream,
)
from .policy import legacy_policy, merge_policy


def load[T: Model | External](path: Path, model: type[T], *, legacy: bool = False) -> T:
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


def definitions[T: Layer | External](
    directory: Path, model: type[T], *, legacy: bool = False
) -> dict[str, T]:
    result = {}
    for path in sorted(directory.glob("*.yaml")):
        if not re.fullmatch(ID_PATTERN, path.stem):
            raise ValueError(f"Invalid identifier: {path.name}")
        if path.stem in result:
            raise ValueError(f"Duplicate definition: {path.stem}")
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
    resolved_devices: dict[str, ResolvedDevice]

    @property
    def devices(self) -> dict[str, dict]:
        """Serialize the existing plan, configuration and publication record inputs."""
        return {
            key: device.model_dump(mode="json") for key, device in self.resolved_devices.items()
        }

    def build_inputs(self, device: str, channel: Channel, *, manual: bool) -> ResolvedDevice:
        if device not in self.resolved_devices:
            raise BuildRequestError(f"Unknown device: {device}")
        configured = self.resolved_devices[device]
        if not configured.build_enabled:
            raise BuildRequestError(f"Builds disabled for {device}")
        if channel == "snapshot" and not manual:
            raise BuildRequestError("Snapshot builds require manual dispatch")
        return configured.model_copy(
            update={"firmware": configured.firmware.model_copy(update={"channel": channel})}
        )


def resolve(root: Path, *, legacy: bool = False) -> Configuration:
    config = root / "config"
    upstream = load(config / "upstream.yaml", Upstream)
    common = load(config / "common.yaml", Layer)
    providers = definitions(config / "external", External)
    for key, pin in providers.items():
        if key != pin.root.repository.split("/")[1]:
            raise ValueError(f"External provider ID mismatch: {key}")
    features = definitions(config / "features", Layer)
    devices = definitions(config / "devices", Device, legacy=legacy)
    if not devices:
        raise ValueError("Expected at least one device")
    all_layers = [common, *features.values(), *devices.values()]
    # A modern base can intentionally have no policy declarations. Only infer
    # package-based policy for checkouts from before the migration.
    infer_policy = (
        legacy
        and not (root / "src/openwrt_builder/policy.py").is_file()
        and not any(layer.model_fields_set & {"services", "validation"} for layer in all_layers)
    )
    for layer in all_layers:
        missing = set(layer.external_packages) - providers.keys()
        if missing:
            raise ValueError(f"Unknown external providers: {sorted(missing)}")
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
            active = [common, *(features[n] for n in names), device]
            selected = sorted({name for layer in active for name in layer.external_packages})
            official = merge_packages(*active)
            services, validation = merge_policy(
                [legacy_policy(official)] if infer_policy else active
            )
            conflicts = {pkg.lstrip("-") for pkg in official}.intersection(selected)
            if conflicts:
                raise ValueError(f"Conflicting package origins: {sorted(conflicts)}")
            files = merge_overlays(*(overlays[path] for path in paths))
            for name in selected:
                pin = providers[name].root
                reserved = (
                    ["usr/bin/upx"]
                    if pin.kind == "executable"
                    else [
                        "etc/uci-defaults/30_luci-theme-argon",
                        "etc/uci-defaults/09-argon-preserve",
                        "etc/uci-defaults/99-argon-default",
                        "www/luci-static/argon",
                    ]
                )
                for dest in reserved:
                    if any(
                        path == dest
                        or path.startswith(dest + "/")
                        or dest.startswith(path + "/")
                        for path in files
                    ):
                        raise ValueError(f"External overlay collision: {dest}")
            resolved[key] = ResolvedDevice.model_validate(
                device.model_dump()
                | {
                    "features": names,
                    "packages": official,
                    "services": services,
                    "validation": validation,
                    "external_packages": {name: providers[name].root for name in selected},
                    "overlays": files,
                }
            )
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
