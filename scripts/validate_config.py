import argparse
import json
from pathlib import Path

from openwrt_builder.config import resolve

parser = argparse.ArgumentParser(description="Validate and print resolved inputs as JSON.")
parser.add_argument("--root", type=Path, default=Path.cwd())
args = parser.parse_args()
try:
    config = resolve(args.root)
except (OSError, ValueError) as exc:
    parser.error(str(exc))
print(
    json.dumps(
        {"upstream": config.upstream.model_dump(), "devices": config.devices}, sort_keys=True
    )
)
