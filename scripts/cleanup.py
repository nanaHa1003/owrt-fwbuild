import argparse
import json

from openwrt_builder.releases import list_pages, retention

parser = argparse.ArgumentParser(description="Preview release retention without deleting data.")
parser.parse_args()
print(json.dumps(retention(list_pages("releases")), indent=2))
