# OpenWrt firmware planning

Validate public ImageBuilder inputs and plan builds offline. This repository
does not yet download ImageBuilder, build firmware, or deploy images.

## Setup and checks

From the repository root on Linux or macOS with Python 3.15 or later, run

```sh
python3.15 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
python scripts/generate_schemas.py --check
python scripts/validate_config.py
python -m pytest
```

After editing models, run `python scripts/generate_schemas.py` and review
the generated files in `schemas/`. Use `layer.schema.json` for both common
and feature files. The validator also checks cross-file constraints and
prints resolved inputs as JSON. Errors go to stderr and exit nonzero.

## Plan builds

```sh
python scripts/plan.py
python scripts/plan.py --base ../previous-checkout
python scripts/plan.py --device bpi-r4-pro-4e
python scripts/plan.py --device gl-mt6000 --channel snapshot
```

The first command selects all stable devices. For comparisons, point
`--base` at a complete previous checkout with valid configuration. Both
scripts accept `--root` for the current checkout. The planner compares
resolved inputs including feature references, file hashes and modes.
Changes to Python files in `src/` or `scripts/`, or to `pyproject.toml`,
affect all devices. Documentation alone leaves `matrix.include` empty.

Use the JSON `matrix` for GitHub Actions, skipping downstream jobs when
`include` is empty. Inspect `reasons` and `manual_snapshots` for exclusions.
Only `--device` can select a snapshot. Manual selection uses the configured
channel unless overridden for testing. It never edits the YAML.

For an optional profile check, place official release files under
`.cache/targets/<target>/<subtarget>/profiles.json` for every target and run
`python scripts/plan.py --stable-targets .cache/targets`. Missing files,
version or target mismatches, and unsupported stable selections fail.
Without indexes, `stable_support` is `unchecked`. Profile presence alone
cannot establish image compatibility or package availability.

## Configure a device

Add a YAML 1.2 file under `config/devices/<id>.yaml` using an existing
device as a template. Use lowercase letters, digits, underscores and
hyphens, starting with a letter or digit. Set the stable version once in
`config/upstream.yaml`. Keep all credentials and private settings out of Git.

- Combine `config/common.yaml`, referenced `config/features/<name>.yaml`
  files and device packages. Use `packages: [htop, -ppp]` to add and remove
  packages relative to upstream defaults. Changes are sorted and deduplicated.
  Adding and removing the same name fails.
- Put optional public files under `overlays/common/`, `overlays/features/<name>/`
  or `overlays/devices/<id>/` relative to the firmware root. For example,
  `overlays/common/etc/example` maps to `/etc/example`. Only regular files
  and directories are allowed. Duplicate files must match in bytes and mode.
- All four examples are provisional test inputs. Verify the profile against
  upstream metadata, ImageBuilder and the board before use. Confirm TR3000
  revision, flash and U-Boot layout, and Rock Pi E revision, boot medium
  and filesystem. The R4 Pro 4E SD card artifact is for recovery.
