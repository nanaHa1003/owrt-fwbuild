import argparse
import json
import os
import subprocess
from pathlib import Path

from openwrt_builder.publication import publish

parser = argparse.ArgumentParser(
    description="Verify and preview an aggregate release or one candidate."
)
parser.add_argument("directory", type=Path)
parser.add_argument("--device", help="Preview a single candidate without publication")
parser.add_argument("--apply", action="store_true", help="Publish the current trusted build")
args = parser.parse_args()
if (
    args.apply
    and subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    != os.environ["GITHUB_SHA"]
):
    parser.error("Publication requires checkout of the selected commit")
bundles = [args.directory] if args.device else list(args.directory.iterdir())
print(
    json.dumps(
        publish(bundles, dict(os.environ), apply=args.apply, preview=args.device),
        sort_keys=True,
    )
)
