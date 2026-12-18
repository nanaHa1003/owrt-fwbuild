import json
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError

from .comparison import compare
from .config import resolve
from .diagnostics import BuildRequestError, PublicDiagnosticNote, ValidationFailure
from .external import check_external, stage_external
from .fit import validate_media
from .inventory import check_capabilities, check_root
from .models import Channel, ResolvedDevice, Upstream
from .upstream import apply_abi_fix, digest, extract_builder, fetch
from .validation import collect

# Report only known descriptions. Tool output and exception messages may include
# paths, configuration values or command arguments unsuitable for an artifact.
VALIDATION_ERRORS = {
    "builder": "Could not verify or prepare the selected ImageBuilder.",
    "overlays": "Could not verify and stage overlay files.",
    "external_inputs": "Could not resolve or verify external inputs.",
    "image": "ImageBuilder failed to produce a candidate.",
    "collection": "Could not collect a valid manifest and required images.",
    "root_discovery": "Expected one prepared target filesystem.",
    "capabilities": "Installed packages failed capability checks.",
    "external": "External package or executable verification failed.",
    "inventory": "Installed commands or service defaults failed validation.",
    "media": "Firmware media failed integrity or layout checks.",
    "comparison": "Could not compare the candidate with its baseline.",
}


def validation_error(stage: str, exc: Exception) -> str:
    if isinstance(exc, HTTPError):
        return f"{VALIDATION_ERRORS[stage]} HTTP {exc.code:d}."
    if isinstance(exc, ValidationFailure):
        return exc.diagnostic.value
    return VALIDATION_ERRORS[stage]


@dataclass(frozen=True)
class BuildContext:
    checkout: Path
    device: str
    channel: Channel
    baseline: Path
    run_id: str
    attempt: str
    git_sha: str
    trigger: str
    release_member: bool
    migration: bool
    override: bool
    reason: str = ""

    @property
    def destination(self) -> Path:
        return self.checkout / "dist" / self.device / f"{self.run_id}-{self.attempt}"


def stage_files(root: Path, dest: Path, device: str, inputs: ResolvedDevice) -> None:
    layers = ["common", *(f"features/{f}" for f in inputs.features), f"devices/{device}"]
    dest.mkdir()
    for name, metadata in inputs.overlays.items():
        source = next(
            root / layer / name for layer in layers if (root / layer / name).is_file()
        )
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if digest(target) != metadata.sha256:
            raise ValueError(f"Overlay changed during build: {name}")
        target.chmod(metadata.mode)


def prepare_builder(
    checkout: Path, work: Path, upstream: Upstream, inputs: ResolvedDevice
) -> tuple[Path, dict]:
    archive, metadata = fetch((checkout / "work").resolve(), upstream, inputs)
    builder = extract_builder(archive, work / "builder")
    apply_abi_fix(builder, metadata)
    info = subprocess.check_output(["make", "info"], cwd=builder, text=True)
    if inputs.profile + ":" not in info.splitlines():
        raise ValueError("ImageBuilder did not list the configured profile")
    if f'Current Revision: "{metadata["revision"]}"' not in info.splitlines():
        raise ValueError("ImageBuilder revision mismatch")
    return builder, metadata


def make_image(
    builder: Path, output: Path, files: Path, inputs: ResolvedDevice, extra: list[str]
) -> None:
    subprocess.run(
        [
            "make",
            "image",
            f"PROFILE={inputs.profile}",
            f"PACKAGES={' '.join(inputs.packages + extra)}",
            f"FILES={files}",
            "DISABLED_SERVICES=" + " ".join(inputs.services.disabled),
            f"BIN_DIR={output}",
        ],
        cwd=builder,
        check=True,
    )


def report_failure(dest: Path, stage: str, exc: Exception) -> None:
    failure = {"passed": False, "stage": stage, "error": validation_error(stage, exc)}
    print(f"{stage}: {failure['error']}", file=sys.stderr)
    if stage == "external_inputs" and isinstance(exc, HTTPError):
        for note in getattr(exc, "__notes__", ()):
            if isinstance(note, PublicDiagnosticNote):
                print(note, file=sys.stderr)
    try:
        (dest / "validation.json").write_text(json.dumps(failure) + "\n")
    except OSError:
        exc.add_note("Could not save the validation failure report.")
        print("Could not save the validation failure report.", file=sys.stderr)


def build(context: BuildContext, *, token: str | None = None) -> None:
    previous = json.loads(context.baseline.read_bytes())
    config = resolve(context.checkout)
    inputs = config.build_inputs(
        context.device, context.channel, manual=context.trigger == "workflow_dispatch"
    )
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise BuildRequestError("ImageBuilder requires Linux x86_64")
    dest = context.destination
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        dest.mkdir(parents=True)
        stage = "builder"
        try:
            builder, metadata = prepare_builder(context.checkout, work, config.upstream, inputs)
            stage = "overlays"
            files = work / "files"
            stage_files(context.checkout / "overlays", files, context.device, inputs)
            pins = {
                name: pin.model_dump(mode="json")
                for name, pin in inputs.external_packages.items()
            }
            stage = "external_inputs"
            extra = stage_external(pins, builder, files, metadata["architecture"], token=token)
            stage = "image"
            output = work / "output"
            make_image(builder, output, files, inputs, extra)
            stage = "collection"
            generated = sorted(file.name for file in output.iterdir() if file.is_file())
            print(json.dumps({"generated_files": generated}), flush=True)
            artifacts, installed = collect(output, dest, inputs, metadata)
            stage = "root_discovery"
            (root,) = builder.glob("build_dir/target-*/root-" + inputs.target.split("/")[0])
            if root.is_symlink() or not root.is_dir():
                raise ValueError("Invalid prepared target root")
            stage = "capabilities"
            check_capabilities(installed, inputs.validation)
            stage = "external"
            check_external(pins, builder, root, installed, inputs.firmware.filesystem)
            stage = "inventory"
            inventory = check_root(root, inputs.services, inputs.validation)
            stage = "media"
            media = validate_media(inputs.profile, dest, artifacts)
            stage = "comparison"
            changes = compare(
                previous, installed, artifacts, builder / "staging_dir/host/bin/apk", pins
            )
        except Exception as exc:
            report_failure(dest, stage, exc)
            raise
        record = {
            "schema_version": 2,
            "device": context.device,
            "target": inputs.target,
            "profile": inputs.profile,
            "filesystem": inputs.firmware.filesystem,
            "generated_files": generated,
            "inventory": inventory,
            "external_packages": pins,
            "provisional": inputs.provisional,
            "build_enabled": inputs.build_enabled,
            "release_member": context.release_member,
            "migration": context.migration,
            "override": context.override,
            "channel": context.channel,
            "configured_channel": config.resolved_devices[context.device].firmware.channel,
            **metadata,
            "git_sha": context.git_sha,
            "run_id": context.run_id,
            "run_attempt": context.attempt,
            "reason": context.reason,
            "trigger": context.trigger,
            "timestamp": datetime.now(UTC).isoformat(),
            "artifacts": artifacts,
        }
        write_bundle(dest, record, changes, media)


def write_bundle(dest: Path, record: dict, changes: dict, media: list[str]) -> None:
    summary = json.dumps(record, indent=2, sort_keys=True)
    print(summary)
    (dest / "build.json").write_text(summary + "\n")
    validation = {
        "passed": True,
        "verified": [
            "upstream_signature",
            "input_checksums",
            "profile",
            "revision",
            "package_changes",
            "installed_capabilities",
            *[f"external:{name}" for name in record["external_packages"]],
            "required_artifacts",
            *media,
        ],
        "hardware_tested": False,
    }
    for name, data in (("diff.json", changes), ("validation.json", validation)):
        (dest / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    checksums = "".join(f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir()))
    (dest / "sha256sums").write_text(checksums)
