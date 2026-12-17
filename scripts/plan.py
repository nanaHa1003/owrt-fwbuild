import argparse
import json
import os
from pathlib import Path

from openwrt_builder.planning import plan

parser = argparse.ArgumentParser(description="Print an offline build plan as JSON.")
parser.add_argument("--root", type=Path, default=Path.cwd())
parser.add_argument("--stable-targets", type=Path, help="Local stable targets directory")
parser.add_argument("--verify-update", action="store_true", help="Check stable updates online")
selection = parser.add_mutually_exclusive_group()
selection.add_argument("--base", type=Path, help="Previous repository checkout")
selection.add_argument("--device", help="Manually select one device")
parser.add_argument(
    "--channel", choices=["configured", "snapshot", "stable"], default="configured"
)
selection.add_argument("--full-stable", action="store_true")
args = parser.parse_args()
try:
    result = plan(
        args.root,
        base=args.base,
        full_stable=args.full_stable,
        main=os.getenv("GITHUB_REF") == "refs/heads/main",
        enabled=os.getenv("ENABLED") == "true",
        publish=os.getenv("PUBLISH") == "true",
        event=os.getenv("GITHUB_EVENT_NAME", "local"),
        verify_update=args.verify_update,
        stable_targets=args.stable_targets,
        device=args.device,
        channel=None if args.channel == "configured" else args.channel,
    )
except (OSError, ValueError) as exc:
    parser.error(str(exc))
print(json.dumps(result, sort_keys=True))
