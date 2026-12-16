import argparse
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from openwrt_builder.config import resolve
from openwrt_builder.upstream import digest, fetch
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


def build(device: str) -> None:
    config = resolve(Path.cwd())
    if device not in config.devices:
        raise ValueError(f"Unknown device: {device}")
    inputs = config.devices[device]
    channel = inputs["firmware"]["channel"]
    if channel == "snapshot" and os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        raise ValueError("Snapshot builds require manual dispatch")
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("ImageBuilder requires Linux x86_64")
    run_id = os.environ["GITHUB_RUN_ID"]
    build_id = f"{run_id}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    dest = Path("dist") / device / build_id
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        archive, metadata = fetch(work, config.upstream, inputs)
        with tarfile.open(archive) as bundle:
            bundle.extractall(work / "builder", filter="data")
        (builder,) = (work / "builder").iterdir()
        info = subprocess.check_output(["make", "info"], cwd=builder, text=True)
        if inputs["profile"] + ":" not in info.splitlines():
            raise ValueError("ImageBuilder did not list the configured profile")
        if f'Current Revision: "{metadata["revision"]}"' not in info.splitlines():
            raise ValueError("ImageBuilder revision mismatch")
        files = work / "files"
        stage_files(Path("overlays"), files, device, inputs)
        output = work / "output"
        subprocess.run(
            [
                "make",
                "image",
                f"PROFILE={inputs['profile']}",
                f"PACKAGES={' '.join(inputs['packages'])}",
                f"ROOTFS_FILESYSTEM={inputs['firmware']['filesystem']}",
                f"FILES={files}",
                f"BIN_DIR={output}",
            ],
            cwd=builder,
            check=True,
        )
        dest.mkdir(parents=True)
        artifacts = collect(output, dest, inputs, metadata)
        record = {
            "schema_version": 1,
            "device": device,
            "target": inputs["target"],
            "profile": inputs["profile"],
            "provisional": inputs["provisional"],
            "channel": channel,
            **metadata,
            "git_sha": os.environ["GITHUB_SHA"],
            "run_id": run_id,
            "trigger": os.environ["GITHUB_EVENT_NAME"],
            "timestamp": datetime.now(UTC).isoformat(),
            "artifacts": artifacts,
        }
        summary = json.dumps(record, indent=2, sort_keys=True)
        print(summary)
        (dest / "build.json").write_text(summary + "\n")
        checksums = "".join(f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir()))
        (dest / "sha256sums").write_text(checksums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build one configured test image on Linux.")
    parser.add_argument("--device", required=True)
    build(parser.parse_args().device)
