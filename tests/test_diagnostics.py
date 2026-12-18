"""Exercise the actual build error path with small, offline ImageBuilder outputs."""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError

import pytest
from ruamel.yaml import YAML

from openwrt_builder import build, publication
from openwrt_builder.diagnostics import Diagnostic, PublicDiagnosticNote, ValidationFailure
from scripts import build as cli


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
        ("inventory", "verify_inventory"),
        ("inventory", "overlay_failure"),
        ("media", "validate_media"),
        ("comparison", "compare"),
        ("success", None),
    ],
)
def test_build_entry_point(root, monkeypatch, capsys, stage, hook):
    device = "gl-mt6000"
    baseline = root / "baseline.json"
    baseline.write_text("null")
    with (root / "config/common.yaml").open("a") as stream:
        stream.write("\nservices:\n  disabled: [lldpd]\n")
    builder = root / "builder"
    output_root = builder / "build_dir/target-test/root-test"
    if stage != "root_discovery":
        (output_root / "etc/init.d").mkdir(parents=True)
        script = output_root / "etc/init.d/lldpd"
        script.write_text("#!/bin/sh /etc/rc.common\n")
        script.chmod(0o755)
    builder.mkdir(exist_ok=True)
    (builder / ".config").touch()
    if hook == "overlay_failure":
        overlay = root / "overlays/common/etc/sensitive-test"
        overlay.parent.mkdir(parents=True)
        overlay.write_text("sensitive test fixture")
    monkeypatch.chdir(root)
    monkeypatch.setattr(build.platform, "system", lambda: "Linux")
    monkeypatch.setattr(build.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("RELEASE_METADATA_TOKEN", "test-only")
    monkeypatch.setenv("GITHUB_RUN_ID", "47")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("RELEASE_MEMBER", "false")
    monkeypatch.setenv("MIGRATION", "false")
    monkeypatch.setenv("REQUESTED_CHANNEL", "configured")
    monkeypatch.setenv("BUILD_REASON", "Offline test")
    monkeypatch.setattr(
        sys,
        "argv",
        ["build.py", "--device", device, "--channel", "stable", "--baseline", str(baseline)],
    )
    profile = "test_gl-mt6000"
    prefix = "openwrt-" + profile
    metadata = {
        "image_prefix": prefix,
        "revision": "r1-abc",
        "architecture": "test",
        "version": "25.12.6",
        "imagebuilder_sha256": "b" * 64,
    }
    monkeypatch.setattr(build, "fetch", lambda *args: (None, metadata))
    monkeypatch.setattr(build, "extract_builder", lambda *args: builder)
    monkeypatch.setattr(build, "apply_abi_fix", lambda *args: None)

    def info(*args, **kwargs):
        assert "RELEASE_METADATA_TOKEN" not in os.environ
        return f'{profile}:\nCurrent Revision: "r1-abc"'

    monkeypatch.setattr(build.subprocess, "check_output", info)

    def image(args, **kwargs):
        assert "RELEASE_METADATA_TOKEN" not in os.environ
        assert "DISABLED_SERVICES=lldpd" in args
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
        original.add_note(PublicDiagnosticNote("X-RateLimit-Remaining: 0"))
        original.add_note("sensitive note")

    def fail(*args, **kwargs):
        if stage == "external_inputs":
            assert kwargs["token"] == "test-only"
        raise original

    if hook and hook != "overlay_failure":
        monkeypatch.setattr(build.subprocess if hook == "run" else build, hook, fail)
    raised = []

    def observe(context, *, token):
        try:
            build.build(context, token=token)
        except Exception as exc:
            raised.append(exc)
            raise

    monkeypatch.setattr(cli, "build", observe)
    assert cli.main() == (0 if stage == "success" else 1)
    output, errors = capsys.readouterr()
    assert "sensitive" not in output + errors
    assert "test-only" not in output + errors
    assert "RELEASE_METADATA_TOKEN" not in os.environ
    dest = root / "dist/gl-mt6000/47-3"
    if stage == "success":
        record, hashes = publication.validate_bundle(dest)
        assert len(hashes) == 6
        assert datetime.fromisoformat(record.pop("timestamp")).utcoffset() is not None
        filename = f"{prefix}-squashfs-sysupgrade.bin"
        assert record == {
            "schema_version": 2,
            "device": device,
            "target": "test/target",
            "profile": profile,
            "filesystem": "squashfs",
            "generated_files": [filename, f"{prefix}.manifest"],
            "inventory": {"commands": [], "disabled_services": ["lldpd"]},
            "external_packages": {},
            "provisional": True,
            "build_enabled": True,
            "release_member": False,
            "migration": False,
            "override": False,
            "channel": "stable",
            "configured_channel": "stable",
            **metadata,
            "git_sha": "a" * 40,
            "run_id": "47",
            "run_attempt": "3",
            "reason": "Offline test",
            "trigger": "pull_request",
            "artifacts": [
                {
                    "type": "sysupgrade",
                    "purposes": ["upgrade"],
                    "filename": filename,
                    "size": 7,
                    "sha256": hashes[filename],
                },
            ],
        }
        assert json.loads((dest / "diff.json").read_text()) == {"baseline": None}
        return
    if hook and hook != "overlay_failure":
        assert raised == [original]
    report = json.loads((dest / "validation.json").read_text())
    assert report["passed"] is False and report["stage"] == stage
    assert report["error"] and "sensitive" not in json.dumps(report)
    if hook == "overlay_failure":
        assert report["error"] == "Installed overlay verification failed."
    if stage == "external_inputs":
        assert "HTTP 403" in report["error"]
        assert "X-RateLimit-Remaining: 0" in errors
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


@pytest.mark.parametrize("diagnostic", [Diagnostic.FIT_REFERENCE, Diagnostic.FIT_PROPERTY])
def test_media_error_uses_typed_category(diagnostic):
    error = ValidationFailure(diagnostic, "sensitive details")
    assert build.validation_error("media", error) == diagnostic.value
    assert build.validation_error(
        "media", ValueError("Invalid FIT reference in sensitive")
    ) == ("Firmware media failed integrity or layout checks.")
