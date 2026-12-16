import argparse
import json

from openwrt_builder.releases import baseline

parser = argparse.ArgumentParser(description="Read the latest matching firmware baseline.")
parser.add_argument("--device", required=True)
parser.add_argument("--channel", choices=["stable", "snapshot"], required=True)
args = parser.parse_args()
print(json.dumps(baseline(args.device, args.channel)))
