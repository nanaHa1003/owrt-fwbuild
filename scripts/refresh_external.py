"""Inspect one release and optionally replace its complete external pin."""

import argparse
import json
import re
from pathlib import Path

from ruamel.yaml import YAML

from openwrt_builder.external import resolve_asset
from openwrt_builder.models import External

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("provider", choices=["luci-theme-argon", "upx"])
parser.add_argument("tag", help="Exact upstream tag including v")
parser.add_argument("--write", action="store_true", help="Replace the reviewed pin")
args = parser.parse_args()
path = Path("config/external") / (args.provider + ".yaml")
yaml = YAML()
doc = yaml.load(path)
# Validate the previous asset even on a Renovate branch with a tag-only edit.
match = re.search(r"-(\d+\.\d+\.\d+)-", doc["asset"])
if not match or doc["tag"] not in {args.tag, "v" + match[1]}:
    parser.error("Expected an existing pin or matching tag-only proposal")
prior = External.model_validate({**doc, "tag": "v" + match[1]}).root
if prior.repository.split("/")[1] != args.provider:
    parser.error("Unexpected upstream repository")
current, _ = resolve_asset(prior, args.tag)
if current.tag == prior.tag and prior != current:
    parser.error("An existing release changed. Investigate before replacing the pin.")
print(json.dumps(current.model_dump(), sort_keys=True, indent=2))
if args.write and current.model_dump() != doc:
    doc.update(current.model_dump())
    if current.kind == "executable":
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        doc["mode"] = DoubleQuotedScalarString(current.mode)
    temporary = path.with_suffix(".tmp")
    yaml.dump(doc, temporary)
    temporary.replace(path)
