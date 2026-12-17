import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import zlib
from datetime import UTC, datetime
from pathlib import Path

from openwrt_builder.comparison import compare
from openwrt_builder.config import resolve
from openwrt_builder.external import check_external, stage_external
from openwrt_builder.fit import validate_media
from openwrt_builder.inventory import check_capabilities, check_root, disabled_services
from openwrt_builder.models import Channel
from openwrt_builder.upstream import apply_abi_fix, digest, extract_builder, fetch
from openwrt_builder.validation import collect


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
    previous = json.loads(baseline.read_bytes())
    config = resolve(Path.cwd())
    inputs = config.build_inputs(
        device, channel, manual=os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    )
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("ImageBuilder requires Linux x86_64")
    run_id = os.environ["GITHUB_RUN_ID"]
    build_id = f"{run_id}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    dest = Path("dist") / device / build_id
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        archive, metadata = fetch(Path("work").resolve(), config.upstream, inputs)
        builder = extract_builder(archive, work / "builder")
        apply_abi_fix(builder, metadata)
        info = subprocess.check_output(["make", "info"], cwd=builder, text=True)
        if inputs["profile"] + ":" not in info.splitlines():
            raise ValueError("ImageBuilder did not list the configured profile")
        if f'Current Revision: "{metadata["revision"]}"' not in info.splitlines():
            raise ValueError("ImageBuilder revision mismatch")
        files = work / "files"
        stage_files(Path("overlays"), files, device, inputs)
        pins = inputs["external_packages"]
        extra = stage_external(pins, builder, files, metadata["architecture"])
        output = work / "output"
        subprocess.run(
            [
                "make",
                "image",
                f"PROFILE={inputs['profile']}",
                f"PACKAGES={' '.join(inputs['packages'] + extra)}",
                f"FILES={files}",
                "DISABLED_SERVICES=" + " ".join(disabled_services(inputs["packages"])),
                f"BIN_DIR={output}",
            ],
            cwd=builder,
            check=True,
        )
        generated = sorted(file.name for file in output.iterdir() if file.is_file())
        print(json.dumps({"generated_files": generated}), flush=True)
        dest.mkdir(parents=True)
        artifacts, installed = collect(output, dest, inputs, metadata)
        (root,) = builder.glob("build_dir/target-*/root-" + inputs["target"].split("/")[0])
        check_capabilities(installed, inputs["packages"])
        check_external(pins, builder, root, installed, inputs["firmware"]["filesystem"])
        inventory = check_root(root, inputs["packages"])
        try:
            media = validate_media(inputs["profile"], dest, artifacts)
        except (ValueError, OSError, EOFError, zlib.error) as exc:
            (dest / "validation.json").write_text(
                json.dumps({"passed": False, "error": str(exc)})
            )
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
        changes = compare(
            previous,
            installed,
            artifacts,
            builder / "staging_dir/host/bin/apk",
            pins,
        )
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
