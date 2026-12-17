import argparse
import json
from pathlib import Path

from openwrt_builder.models import Device, External, Layer, Upstream

parser = argparse.ArgumentParser(description="Generate JSON Schema files for YAML inputs.")
parser.add_argument("--check", action="store_true", help="Fail on missing or stale schemas")
args = parser.parse_args()
directory = Path("schemas")
if not args.check:
    directory.mkdir(exist_ok=True)
for model in (Device, External, Layer, Upstream):
    path = directory / f"{model.__name__.lower()}.schema.json"
    content = json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"
    if args.check:
        if not path.is_file() or path.read_text() != content:
            parser.error(f"Regenerate {path} with python scripts/generate_schemas.py")
    else:
        path.write_text(content)
