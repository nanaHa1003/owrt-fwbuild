"""Exercise the actual build error path with small, offline ImageBuilder outputs."""

import json
import subprocess
from pathlib import Path
from urllib.error import HTTPError

import pytest
from ruamel.yaml import YAML

from openwrt_builder import publication
from scripts import build


@pytest.mark.parametrize(
    ("stage", "hook"),
    [
        ("builder", "fetch"),
        ("overlays", "stage_files"),
        ("external_inputs", "stage_external"),
        ("image", "run"),
        ("collection", "collect"),
        ("root_discovery", None),
        ("capabilities", "check_capabilities"),
        ("external", "check_external"),
        ("inventory", "check_root"),
        ("media", "validate_media"),
        ("comparison", "compare"),
    ],
)
def test_failure_diagnostics(root, monkeypatch, stage, hook):
    device = "gl-mt6000"
    baseline = root / "baseline.json"
    baseline.write_text("null")
    builder = root / "builder"
    output_root = builder / "build_dir/target-test/root-test"
    if stage != "root_discovery":
        (output_root / "etc/init.d").mkdir(parents=True)
    builder.mkdir(exist_ok=True)
    (builder / ".config").touch()
    monkeypatch.chdir(root)
    monkeypatch.setattr(build.platform, "system", lambda: "Linux")
    monkeypatch.setattr(build.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("GITHUB_RUN_ID", "47")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    profile = "test_gl-mt6000"
    prefix = "openwrt-" + profile
    metadata = {"image_prefix": prefix, "revision": "r1-abc", "architecture": "test"}
    monkeypatch.setattr(build, "fetch", lambda *args: (None, metadata))
    monkeypatch.setattr(build, "extract_builder", lambda *args: builder)
    monkeypatch.setattr(build, "apply_abi_fix", lambda *args: None)
    monkeypatch.setattr(
        build.subprocess,
        "check_output",
        lambda *a, **k: f'{profile}:\nCurrent Revision: "r1-abc"',
    )

    def image(args, **kwargs):
        output = Path(args[-1].removeprefix("BIN_DIR="))
        output.mkdir()
        (output / f"{prefix}.manifest").write_text("luci - 1\nhtop - 1\n")
        (output / f"{prefix}-squashfs-sysupgrade.bin").write_bytes(b"fixture")

    monkeypatch.setattr(build.subprocess, "run", image)
    original = (
        subprocess.CalledProcessError(1, "sensitive details")
        if stage == "external"
        else ValueError("sensitive details")
    )

    if stage == "external_inputs":
        original = HTTPError("https://example.org", 403, "sensitive details", {}, None)

    def fail(*args, **kwargs):
        raise original

    if hook:
        monkeypatch.setattr(build.subprocess if hook == "run" else build, hook, fail)
    with pytest.raises((ValueError, subprocess.CalledProcessError, HTTPError)) as caught:
        build.build(device, "stable", baseline)
    if hook:
        assert caught.value is original
    dest = root / "dist/gl-mt6000/47-3"
    report = json.loads((dest / "validation.json").read_text())
    assert report["passed"] is False and report["stage"] == stage
    assert report["error"] and "sensitive" not in json.dumps(report)
    if stage == "external_inputs":
        assert "HTTP 403" in report["error"]
    assert not (dest / "sha256sums").exists()
    with pytest.raises(ValueError):
        publication.validate_bundle(dest)


def test_diagnostics_upload_path():
    workflow = YAML(typ="safe", pure=True).load(Path(".github/workflows/build.yml"))
    job = workflow["jobs"]["candidate"]
    assert job["env"]["BUNDLE"] == (
        "dist/${{ matrix.device }}/${{ github.run_id }}-${{ github.run_attempt }}"
    )
    uploads = [s for s in job["steps"] if "actions/upload-artifact@" in s.get("uses", "")]
    normal, diagnostics = uploads
    assert "if" not in normal
    assert diagnostics["if"] == "failure()"
    assert diagnostics["with"]["path"] == "${{ env.BUNDLE }}/validation.json"
    assert diagnostics["with"]["name"].startswith("diagnostics-")


@pytest.mark.parametrize(
    "message",
    ["Invalid FIT reference in sensitive", "Malformed FIT or missing sensitive"],
)
def test_media_error_preserves_category_only(message):
    reason = build.validation_error("media", ValueError(message))
    assert "FIT" in reason and "sensitive" not in reason
