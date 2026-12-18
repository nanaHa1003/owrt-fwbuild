"""Resolve or recheck the signed pin for one planned builder."""

import argparse
from pathlib import Path

from openwrt_builder.config import resolve
from openwrt_builder.upstream import ensure_archive, signed_digest, target_index

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--target", required=True)
parser.add_argument("--channel", choices=["stable", "snapshot"], required=True)
parser.add_argument("--mode", choices=["pin", "read", "download"], required=True)
args = parser.parse_args()
config = resolve(Path.cwd())
if args.target not in {item.target for item in config.resolved_devices.values()}:
    parser.error("Unknown target")
pin = Path("work/pin")
pin.mkdir(parents=True, exist_ok=True)
index, url, archive, sums = target_index(
    pin,
    config.upstream,
    args.target,
    stable=args.channel == "stable",
    pinned=args.mode != "pin",
)
if args.mode == "download":
    ensure_archive(url, Path("work/archive") / archive.name, sums)
print(f"digest={signed_digest(archive, sums)}")
