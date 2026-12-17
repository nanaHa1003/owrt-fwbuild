# OpenWrt firmware builds

Validate public ImageBuilder inputs and plan builds offline. GitHub Actions
builds test candidates. Release publishing is disabled by default.
Deployment stays outside this repository.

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

The first command selects all enabled stable devices. For comparisons, point
`--base` at a complete previous checkout with valid configuration. Both
scripts accept `--root` for the current checkout. The planner compares
resolved inputs including feature references, file hashes and modes.
ImageBuilder code, configuration resolution and build dependencies affect
all devices. Validation, uncertain Python changes and build workflow edits
exercise candidates. Publishing, cleanup and test edits use fixture checks. Documentation alone leaves `matrix.include` empty.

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
  Adding and removing the same name fails. For example, common
  `packages: [luci]`, feature `packages: [htop]` and device
  `packages: [htop, -ppp]` resolve to `[-ppp, htop, luci]`. Both the feature
  and the device requested htop, so dropping just one request retains it.
  These examples are not a production inventory.
- Put optional public files under `overlays/common/`, `overlays/features/<name>/`
  or `overlays/devices/<id>/` relative to the firmware root. For example,
  `overlays/common/etc/example` maps to `/etc/example`. Only regular files
  and directories are allowed. Duplicate files must match in bytes and mode.

### Verify hardware before enabling a device

All four examples are provisional. On a running OpenWrt device, use these
read-only commands from any directory. Keep the output private.

```sh
ubus call system board | jsonfilter -e '@.model' -e '@.board_name' -e '@.rootfs_type'
tr '\000' '\n' < /proc/device-tree/compatible
cat /proc/mtd
awk '$2 == "/" || $2 == "/rom" || $2 == "/overlay" {print $1, $2, $3}' /proc/mounts
```

Check the printed model, board name, compatible strings and filesystem.
MTD partition sizes do not establish total flash capacity. A missing MTD
table on a block device or an overlay mount can leave the boot medium
unresolved. Check the board label, storage and bootloader history directly.

| Device | Evidence to verify |
| --- | --- |
| GL-MT6000 | Match the board to `glinet_gl-mt6000` and confirm the installed flash layout. |
| TR3000 | Verify each unit has 256 MB of flash, the R103 identifier and the stock partition layout. |
| Rock Pi E | Confirm the board revision, SoC, boot medium and filesystem. RAM size alone cannot identify the board. |
| R4 Pro 4E | Confirm storage and boot selection. Validate PHY and SFP WAN separately on hardware. |

Compare the exact profile key, `supported_devices` and `images` in the selected
release's `profiles.json`. For example, the 25.12.6
[Filogic index](https://downloads.openwrt.org/releases/25.12.6/targets/mediatek/filogic/profiles.json)
lists `cudy_tr3000-v1` and `cudy_tr3000-256mb-v1` with different sysupgrade
binaries. The `cudy_tr3000-v1-ubootmod` profile uses an ITB. The
[Rockchip index](https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/profiles.json)
lists both ext4 and squashfs images for each Rock Pi E variant.

The provisional TR3000 profile expects `cudy,tr3000-256mb-v1` or `R103`.
The standard V1 lists `cudy,tr3000-v1` and `R47`. The
[Filogic image definitions](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/mediatek/image/filogic.mk)
give these profiles different image size limits. On Rock Pi E, check
`radxa,rock-pi-e` versus `radxa,rock-pi-e-v3` against the physical board.
Both [Rockchip profiles](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/rockchip/image/armv8.mk)
use RK3328. A running image can report its own device tree, so confirm
the printed board revision as well.

All four profiles are enabled for provisional candidate checks. The maintainer
identified ROCK Pi E v1.2.1 and confirmed 256 MB flash for both TR3000 units.
Build one TR3000 candidate. Defer board and partition checks to deployment.
Give incompatible variants separate IDs.
Once confirmed, update the profile, filesystem and artifact pattern together,
enable the device in its YAML file, and run validation and planning before
opening a PR. Review the candidate and the runner's ImageBuilder profile
check. With publishing enabled, merging an enabled stable profile can
only publish once hardware eligibility has been reviewed and `provisional`
is explicitly false.

## Hosted test candidates

The **Firmware candidates** workflow uploads `plan.json` and runs a separate
job for each selected device. Use **Actions → Firmware candidates → Run workflow**
with `bpi-r4-pro-4e` for a manual snapshot or `gl-mt6000` for stable. Keep
`channel` set to `configured` unless testing an override. The build record
keeps both channels. Set `build_enabled: false` to validate a profile without
building it, for example while investigating a new board. The default is true.
`provisional` records hardware uncertainty independently of build selection.

Each Linux job checks the official usign signature on `sha256sums` against
[OpenWrt's build key](https://github.com/openwrt/keyring/blob/master/usign/b5043e70f9a75cde),
then verifies the profile index and ImageBuilder archive. A changed signing
key needs independent review. If snapshot inputs rotate, retry the entire
job with fresh inputs. Snapshot package feeds remain mutable.

Download PR candidates within three days and other candidates within 14 days.
In the extracted directory containing `build.json`, run
`sha256sum -c sha256sums` on Linux. Inspect
the revision, commit, image digests and `manifest.txt`. Treat PR artifacts
as untrusted test output. Static checks cannot verify boot or flash layout.

### Retry and recovery

In **Actions → Firmware candidates**, open the failed run and inspect the
first failing step. Retry transient download failures from a fresh job.
For a signature, profile, manifest or image mismatch, stop and investigate
the inputs. Never bypass these checks. If publication failed, rerun the
whole workflow so the candidate and publisher share the same attempt.

The main branch rebuilds affected stable devices after merge. Even identical package
lists do not guarantee identical image bytes. Verify the exact candidate
or release you intend to use and keep a known-good copy privately with
its manifest, checksums and a separate configuration backup.

Use only the matching sysupgrade artifact for routine upgrade evaluation.
On the target OpenWrt device, replace the example file name in
`sysupgrade -T /tmp/firmware.bin` with the actual image name to check
compatibility without flashing. Stop on failure. Success
does not verify boot, retained settings or network access. Keep a tested
recovery path before changing storage. The R4 Pro 4E SD card image is for
recovery. Changing between eMMC and microSD requires manual intervention.
Do not assume automatic rollback.

Rockchip 25.12.6 enables both ext4 and SquashFS. The ImageBuilder Makefile
does not consume `ROOTFS_FILESYSTEM`. The runner logs generated names and
collects the exact profile and filesystem match from `profiles.json`, checking
its size and hash. Change the artifact pattern together with the filesystem.

For 25.12.6 only, the build applies the
[upstream APK tag parsing fix](https://github.com/openwrt/openwrt/commit/2781973f34246c3ec4a06977e5f974c200c397b4)
to the verified temporary Makefile. It requires an exact match and records the fix.
Remove this workaround when retiring 25.12.6. The offline regression test
uses Make with synthetic tag data and requires no ImageBuilder.

## Stable updates

The hosted Renovate app needs repository access before it can open PRs.
`renovate.json` tracks final OpenWrt GitHub releases separately from Python
and GitHub Actions updates. Keep the quoted `version` directly below
`stable:` in `config/upstream.yaml`. Automatic merging is disabled.

On a stable version change, PR planning checks the official `stable_version`,
verifies signed checksums for target metadata and requires an ImageBuilder
checksum for each target. Each enabled stable job verifies its archive before
use. Downgrades, unknown stable releases and incomplete uploads fail. For
incomplete uploads, rerun the failed jobs after the official files appear.
To reproduce the online metadata check without building firmware, run

```sh
python scripts/plan.py --base ../previous-checkout --verify-update
```

If a snapshot profile appears in stable for the first time, its separate
stable test job reports failures without blocking regular stable jobs.
Review the plan summary, manifest and hardware results before changing
`firmware.channel` in a separate PR. Retain a known-good snapshot privately.

To check Renovate locally, use the Renovate CLI with a compatible Node.js
runtime in a disposable Git checkout. Set an earlier stable patch in that
checkout, commit the fixture locally and run the commands below. Provide a
GitHub read token through `RENOVATE_GITHUB_COM_TOKEN` for release lookups.
Keep tokens and debug logs out of Git.

```sh
renovate-config-validator --strict --no-global renovate.json
LOG_LEVEL=debug renovate --platform=local --dry-run=lookup
```

Check the `openwrt/openwrt` entry for the expected `currentValue` and
`newValue` without a leading `v`. A skipped lookup does not verify an update.

## Releases

With GitHub CLI authenticated, use these read-only commands in the repository
root after activating the virtual environment. Replace `./candidate` with the
directory containing the downloaded build record.

```sh
python scripts/baseline.py --device gl-mt6000 --channel stable
python scripts/publish.py ./candidate --device gl-mt6000
python scripts/cleanup.py
```

The preview checks the complete bundle and proposes a tag. Stable tags look
like `gl-mt6000/v25.12.6-build.1`. Snapshot prereleases use tags such as
`bpi-r4-pro-4e/snapshot-r39419-5e5b4b3dbe-build.1`. Numbers advance per
device and upstream version or revision. Select downloads by device, channel
and image type. A repository-wide latest release cannot identify the device.

Each bundle contains the images listed in `build.json`, the installed
`manifest.txt`, `validation.json`, `diff.json` and `sha256sums`. The first
comparison reports a null baseline. Later jobs compare package versions
using ImageBuilder's APK tool and report image sizes against the newest
matching release published by `github-actions[bot]`. Baseline asset digests
must match GitHub's metadata. Package feeds can change between builds even
when the upstream version stays fixed.

### Enable publishing

Review source distribution obligations, branch access and tag permissions
before enabling releases. Anyone able to push to main can change what gets
published. The workflow checks the branch name and current commit without
requiring branch protection. Provisional images are candidate-only. The fixed `firmware-checks` job
requires same-commit CI and successful required builds even with releases disabled.

In **Settings → Secrets and variables → Actions → Variables**, set the
repository variable `RELEASES_ENABLED` to `true` to enable both paths below.
Remove it to disable future publication.

- Pushes to main rebuild affected stable devices at the merged commit.
  Pull requests and migration tests never publish.
- Under **Actions → Firmware candidates → Run workflow**, choose main, a
  device and the configured channel. Select `publish` explicitly. A channel
  override is test-only. The optional reason becomes public build metadata.

Only the publish job has write access. It verifies the same run and attempt,
reserves a new tag, uploads verified files to a draft and checks the uploaded
digests before publishing. A failed upload may leave a tag or draft. Inspect
the failed run and draft before retrying. Rerun the entire workflow to create
a fresh candidate. Existing tags are never moved or reused.

### Preview retention

Run **Actions → Preview firmware retention** to list older releases for
review. The policy keeps the newest five stable and three snapshot releases
per device. This workflow only reads GitHub. It never removes releases or
tags. Confirm private backups of deployed and recovery images before any
future deletion.

## Image selection

Build metadata version 2 records the filesystem, generated names and explicit
artifact purposes. Each physical file is listed once. Version 1 releases
remain comparison baselines, never publication inputs.

| Profile | Upgrade | Installation and recovery |
| --- | --- | --- |
| GL-MT6000 | SquashFS sysupgrade BIN | Factory BIN for the OpenWrt U-Boot path only. Do not infer compatibility with the vendor web UI. |
| TR3000 256 MB V1 | Matching layout sysupgrade BIN | Unconfirmed. No stock installer is offered. |
| ROCK Pi E v1.2.1 | Selected SquashFS disk image | The same IMG.GZ also serves as installation and recovery media. |
| R4 Pro 4E | One shared sysupgrade ITB | SD IMG.GZ for installation and recovery. Boot components are excluded from routine upgrades. |

The [original MT6000 support commit](https://lists.infradead.org/pipermail/lede-commits/2023-December/019756.html)
identifies the factory path. Confirm the installed bootloader independently.
The factory artifact does not authorize changing boot components.

R4 Pro 4E validation uses `fdtget` from device-tree-compiler to follow the
base and WAN PHY, WAN SFP, CN13 and CN14 FIT references observed at
`r39419-5e5b4b3dbe`. It checks the SD GPT signature and gzip stream separately.
Neither check establishes boot selection or hardware compatibility.

See [ImageBuilder downloads](docs/imagebuilder.md) for sharing and measurement.
