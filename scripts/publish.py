import argparse
import json
import os
from pathlib import Path

from openwrt_builder.publication import publish

parser = argparse.ArgumentParser(description="Verify and preview one GitHub firmware release.")
parser.add_argument("directory", type=Path)
parser.add_argument("--device", required=True)
parser.add_argument("--apply", action="store_true", help="Publish the current trusted build")
args = parser.parse_args()
print(json.dumps(publish(args.directory, args.device, dict(os.environ), apply=args.apply)))
