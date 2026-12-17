"""Inspect the R4 Pro 4E upgrade FIT and the separate SD disk image."""

import gzip
import subprocess
from pathlib import Path

BASE = "mt7988a-bananapi-bpi-r4-pro"
BOARD = BASE + "-4e"
OVERLAYS = (BOARD + "-wan-phy", BOARD + "-wan-sfp", BASE + "-cn13", BASE + "-cn14")


def read_fit(image: Path, node: str, prop: str) -> str:
    result = subprocess.run(
        ["fdtget", "-t", "s", image, node, prop], capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError(f"Malformed FIT or missing {node}/{prop}: {result.stderr.strip()}")
    return result.stdout.strip()


def validate_fit(image: Path) -> None:
    base = "config-" + BOARD
    if read_fit(image, "/configurations", "default") != base:
        raise ValueError("Unexpected default FIT configuration")
    for config, prop, kind in [
        (base, "kernel", "kernel"),
        (base, "loadables", "filesystem"),
        (base, "fdt", "flat_dt"),
        *((overlay, "fdt", "flat_dt") for overlay in OVERLAYS),
    ]:
        ref = read_fit(image, "/configurations/" + config, prop)
        if not ref or "/" in ref or (config in OVERLAYS and ref != "fdt-" + config):
            raise ValueError(f"Invalid FIT reference in {config}: {ref}")
        if read_fit(image, "/images/" + ref, "type") != kind:
            raise ValueError(f"Invalid FIT image type for {ref}")


def validate_media(profile: str, dest: Path, artifacts: list[dict]) -> list[str]:
    if profile != "bananapi_bpi-r4-pro-4e":
        return []
    files = {item["type"]: dest / item["filename"] for item in artifacts}
    if not {"sysupgrade", "sdcard"} <= files.keys():
        raise ValueError("Missing R4 Pro FIT or SD image")
    validate_fit(files["sysupgrade"])
    with gzip.open(files["sdcard"]) as disk:
        if disk.read(520)[512:] != b"EFI PART":
            raise ValueError("Missing SD GPT header")
        while disk.read(1024 * 1024):
            pass  # Verify the gzip trailer without buffering the disk.
    return ["fit_references", "sd_gpt_and_gzip"]
