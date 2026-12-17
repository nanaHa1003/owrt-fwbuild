import argparse
import json
import os
import subprocess
from pathlib import Path

from openwrt_builder.publication import publish, stage

parser = argparse.ArgumentParser(
    description="Verify and preview an aggregate release or one candidate."
)
parser.add_argument("directory", type=Path)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--preview-dir", type=Path, help="Stage full stable candidates offline")
mode.add_argument("--device", help="Preview a single candidate without publication")
mode.add_argument("--apply", action="store_true", help="Publish the current trusted build")
args = parser.parse_args()
if (args.apply or args.preview_dir) and subprocess.check_output(
    ["git", "rev-parse", "HEAD"], text=True
).strip() != os.environ["GITHUB_SHA"]:
    parser.error("Assembly requires checkout of the selected commit")
bundles = [args.directory] if args.device else list(args.directory.iterdir())
if args.preview_dir:
    args.preview_dir.mkdir()
    result = stage(bundles, args.preview_dir, dict(os.environ), apply=False, full_preview=True)
else:
    result = publish(bundles, dict(os.environ), apply=args.apply, preview=args.device)
print(json.dumps(result, sort_keys=True))
