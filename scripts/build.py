import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError

from openwrt_builder.comparison import compare
from openwrt_builder.config import resolve
from openwrt_builder.external import check_external, stage_external
from openwrt_builder.fit import validate_media
from openwrt_builder.inventory import check_capabilities, check_root
from openwrt_builder.models import Channel, Services, Validation
from openwrt_builder.upstream import apply_abi_fix, digest, extract_builder, fetch
from openwrt_builder.validation import collect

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
    if isinstance(exc, ValueError):
        for prefix in (
            "Invalid manifest entry",
            "Duplicate manifest package",
            "Missing required package",
            "Forbidden package present",
            "Missing image capabilities",
            "Missing installed command",
            "Missing or unexpectedly enabled service",
            "Malformed FIT or missing",
            "Invalid FIT reference",
            "Invalid FIT image type",
            "Unexpected default FIT configuration",
            "Invalid SD GPT header or bounds",
            "Truncated or corrupt GPT partition table",
        ):
            if str(exc).startswith(prefix):
                if prefix == "Malformed FIT or missing":
                    return "Malformed FIT or missing node or property."
                return prefix + "."
    return VALIDATION_ERRORS[stage]


def stage_files(root: Path, dest: Path, device: str, inputs: dict) -> None:
    layers = ["common", *(f"features/{f}" for f in inputs["features"]), f"devices/{device}"]
    dest.mkdir()
    for name, metadata in inputs["overlays"].items():
        source = next(
            root / layer / name for layer in layers if (root / layer / name).is_file()
        )
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if digest(target) != metadata["sha256"]:
            raise ValueError(f"Overlay changed during build: {name}")
        target.chmod(metadata["mode"])


def build(device: str, channel: Channel, baseline: Path) -> None:
    # Remove the workflow credential before starting any builder subprocess.
    token = os.environ.pop("RELEASE_METADATA_TOKEN", None)
    previous = json.loads(baseline.read_bytes())
    config = resolve(Path.cwd())
    inputs = config.build_inputs(
        device, channel, manual=os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    )
    services = Services.model_validate(inputs["services"])
    validation_policy = Validation.model_validate(inputs["validation"])
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("ImageBuilder requires Linux x86_64")
    run_id = os.environ["GITHUB_RUN_ID"]
    build_id = f"{run_id}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    dest = Path("dist") / device / build_id
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        dest.mkdir(parents=True)
        stage = "builder"
        try:
            archive, metadata = fetch(Path("work").resolve(), config.upstream, inputs)
            builder = extract_builder(archive, work / "builder")
            apply_abi_fix(builder, metadata)
            info = subprocess.check_output(["make", "info"], cwd=builder, text=True)
            if inputs["profile"] + ":" not in info.splitlines():
                raise ValueError("ImageBuilder did not list the configured profile")
            if f'Current Revision: "{metadata["revision"]}"' not in info.splitlines():
                raise ValueError("ImageBuilder revision mismatch")
            stage = "overlays"
            files = work / "files"
            stage_files(Path("overlays"), files, device, inputs)
            pins = inputs["external_packages"]
            stage = "external_inputs"
            extra = stage_external(pins, builder, files, metadata["architecture"], token=token)
            stage = "image"
            output = work / "output"
            subprocess.run(
                [
                    "make",
                    "image",
                    f"PROFILE={inputs['profile']}",
                    f"PACKAGES={' '.join(inputs['packages'] + extra)}",
                    f"FILES={files}",
                    "DISABLED_SERVICES=" + " ".join(services.disabled),
                    f"BIN_DIR={output}",
                ],
                cwd=builder,
                check=True,
            )
            stage = "collection"
            generated = sorted(file.name for file in output.iterdir() if file.is_file())
            print(json.dumps({"generated_files": generated}), flush=True)
            artifacts, installed = collect(output, dest, inputs, metadata)
            stage = "root_discovery"
            (root,) = builder.glob("build_dir/target-*/root-" + inputs["target"].split("/")[0])
            if root.is_symlink() or not root.is_dir():
                raise ValueError("Invalid prepared target root")
            stage = "capabilities"
            check_capabilities(installed, validation_policy)
            stage = "external"
            check_external(pins, builder, root, installed, inputs["firmware"]["filesystem"])
            stage = "inventory"
            inventory = check_root(root, services, validation_policy)
            stage = "media"
            media = validate_media(inputs["profile"], dest, artifacts)
            stage = "comparison"
            changes = compare(
                previous, installed, artifacts, builder / "staging_dir/host/bin/apk", pins
            )
        except Exception as exc:
            failure = {"passed": False, "stage": stage, "error": validation_error(stage, exc)}
            try:
                (dest / "validation.json").write_text(json.dumps(failure) + "\n")
            except OSError:
                exc.add_note("Could not save the validation failure report.")
            raise
        record = {
            "schema_version": 2,
            "device": device,
            "target": inputs["target"],
            "profile": inputs["profile"],
            "filesystem": inputs["firmware"]["filesystem"],
            "generated_files": generated,
            "inventory": inventory,
            "external_packages": pins,
            "provisional": inputs["provisional"],
            "build_enabled": inputs["build_enabled"],
            "release_member": os.environ["RELEASE_MEMBER"] == "true",
            "migration": os.environ["MIGRATION"] == "true",
            "override": os.environ["REQUESTED_CHANNEL"] != "configured",
            "channel": channel,
            "configured_channel": config.devices[device]["firmware"]["channel"],
            **metadata,
            "git_sha": os.environ["GITHUB_SHA"],
            "run_id": run_id,
            "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
            "reason": os.environ.get("BUILD_REASON", ""),
            "trigger": os.environ["GITHUB_EVENT_NAME"],
            "timestamp": datetime.now(UTC).isoformat(),
            "artifacts": artifacts,
        }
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
                *[f"external:{name}" for name in pins],
                "required_artifacts",
                *media,
            ],
            "hardware_tested": False,
        }
        for name, data in (("diff.json", changes), ("validation.json", validation)):
            (dest / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        checksums = "".join(f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir()))
        (dest / "sha256sums").write_text(checksums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build one configured test image on Linux.")
    parser.add_argument("--device", required=True)
    parser.add_argument("--channel", choices=["stable", "snapshot"], required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    build(args.device, args.channel, args.baseline)
