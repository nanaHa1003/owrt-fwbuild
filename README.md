# OpenWrt firmware builds

Validate public ImageBuilder inputs and plan builds offline. GitHub Actions
builds candidates and publishes verified firmware from `main` when the
repository variable `RELEASES_ENABLED` is `true`. Deployment stays outside
this repository.

The stable release set contains GL-MT6000, Cudy TR3000 256 MB and ROCK Pi E.
The two TR3000 units use one image. BPi R4 Pro 4E uses a manually triggered
snapshot and can be published separately as a prerelease. See
[Publication policy](#publication-policy) for release triggers.

See the [package inventory](docs/packages.md) for Package Plan v2, startup
behavior, external update instructions and the Ghostty terminal definition.
Clean installs use Argon by default with Bootstrap available as a fallback.
Settings-preserving upgrades retain the administrator's theme.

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
exercise candidates. The plan's `pyproject` field explains whether parsed
TOML changes affect runtime dependencies, Python compatibility or build
requirements. Development extras, Ruff, pytest and descriptive changes alone
run CI without preparing builders. Unclassified changes trigger validation.
Publishing, cleanup and test edits use fixture checks. Documentation alone
leaves `matrix.include` empty.

Source responsibilities are listed in
[`impact.py`](src/openwrt_builder/impact.py). The planner checks paths in both
checkouts, including removals and the source and destination of moves. When
changes have different effects, the highest impact wins. New Python paths
default to candidate validation, and the test suite requires an explicit
classification for each repository source file.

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
- Use `external_packages` for separately verified inputs. See
  [the catalog](config/external) and `schemas/external.schema.json`. Review a
  proposed update with `python scripts/refresh_external.py upx v5.3.1` before
  using `--write`.
- Put optional public files under `overlays/common/`, `overlays/features/<name>/`
  or `overlays/devices/<id>/` relative to the firmware root. For example,
  `overlays/common/etc/example` maps to `/etc/example`. Only regular files
  and directories are allowed. Duplicate files must match in bytes and mode.

### Check hardware before installation

Check the exact board, storage and bootloader before installing any firmware.
On a running OpenWrt device, use these read-only commands from any directory.
Keep the output private.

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
| ROCK Pi E | The maintainer confirmed v1.2.1. Match it to `radxa_rock-pi-e` and confirm the intended boot medium. |
| R4 Pro 4E | Use PHY WAN with the shared sysupgrade ITB. |

Compare the exact profile key, `supported_devices` and `images` in the selected
release's `profiles.json`. For example, the 25.12.6
[Filogic index](https://downloads.openwrt.org/releases/25.12.6/targets/mediatek/filogic/profiles.json)
lists `cudy_tr3000-v1` and `cudy_tr3000-256mb-v1` with different sysupgrade
binaries. The `cudy_tr3000-v1-ubootmod` profile uses an ITB. The
[Rockchip index](https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/profiles.json)
lists both ext4 and squashfs images for each Rock Pi E variant.

The selected TR3000 profile expects `cudy,tr3000-256mb-v1` or `R103`.
The standard V1 lists `cudy,tr3000-v1` and `R47`. The
[Filogic image definitions](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/mediatek/image/filogic.mk)
give these profiles different image size limits. On Rock Pi E, check
`radxa,rock-pi-e` versus `radxa,rock-pi-e-v3` against the physical board.
Both [Rockchip profiles](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/rockchip/image/armv8.mk)
use RK3328. A running image can report its own device tree, so confirm
the printed board revision as well.

For a new device or a profile change, review the profile, filesystem and
artifact patterns together. Give incompatible variants separate IDs. Run
validation and planning before opening a PR, then review the candidate and
the runner's ImageBuilder profile check. Use `provisional: true` for
candidate-only evaluation and explicitly set it to `false` when approving
that profile for publication. Confirm board and partition details before
deployment.

## Hosted test candidates

The **Firmware candidates** workflow uploads `plan.json` and runs a separate
job for each selected device. Use **Actions → Firmware candidates → Run workflow**
with `bpi-r4-pro-4e` for a manual snapshot or `gl-mt6000` for stable. Keep
`channel` set to `configured` unless testing an override. The build record
keeps both channels. Set `build_enabled: false` to validate a profile without
building it, for example while investigating a new board. The default is true.
`provisional` controls publication eligibility independently of build selection.

Each Linux job checks the official usign signature on `sha256sums` against
[OpenWrt's build key](https://github.com/openwrt/keyring/blob/master/usign/b5043e70f9a75cde),
then verifies the profile index and ImageBuilder archive. A changed signing
key needs independent review. If snapshot inputs rotate, rerun all jobs to
obtain fresh signed inputs. Snapshot package feeds remain mutable.

Download PR candidates within three days and other candidates within 14 days.
In the extracted directory containing `build.json`, run
`sha256sum -c sha256sums` on Linux. Inspect
the revision, commit, image digests and `manifest.txt`. Treat PR artifacts
as untrusted test output. Static checks cannot verify boot or flash layout.

### Retry and recovery

In **Actions → Firmware candidates**, open the failed run and inspect the
first failing step. For a transient failure, choose **Re-run all jobs**.
Each attempt needs its own signed metadata, for example
`pin-25.12.6-mediatek-filogic-2` for attempt 2. Retrying a candidate alone
increments the attempt without rerunning preparation, so that pin may be
missing even with a warm archive cache. Never substitute an earlier pin.
For a signature, profile, manifest or image mismatch, stop and investigate
the inputs. Never bypass these checks. If publication failed, rerun the
whole workflow so the candidate and publisher share the same attempt.

The main branch checks affected stable candidates after merge. An eligible
stable image change rebuilds the complete stable release set. Verify the
exact candidate or release you intend to use and keep a known-good copy
privately with its manifest, checksums and a separate configuration backup.

Use only the matching sysupgrade artifact for routine upgrade evaluation.
On the target OpenWrt device, replace the example file name in
`sysupgrade -T /tmp/firmware.bin` with the actual image name to check
compatibility without flashing. Stop on failure. Success
does not verify boot, retained settings or network access. Keep a tested
recovery path before changing storage. The R4 Pro 4E SD card image is for
installation and recovery. Changing between eMMC and microSD requires manual
intervention. Do not assume automatic rollback.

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

The hosted Renovate app opens update PRs. `renovate.json` tracks final OpenWrt
GitHub releases separately from Python and GitHub Actions updates. Keep the
quoted `version` directly below `stable:` in `config/upstream.yaml`.
Automatic merging is disabled.

On a stable version change, PR planning checks the official `stable_version`,
verifies signed checksums for target metadata and requires an ImageBuilder
checksum for each target. Each enabled stable job verifies its archive before
use. Downgrades, unknown stable releases and incomplete uploads fail. For
incomplete uploads, rerun all jobs after the official files appear.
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

A device preview verifies a candidate and suggests a tag. It cannot publish.
Stable tags such as `v25.12.6-build.1` advance per upstream version across
all eligible devices. Snapshot prereleases retain the device namespace,
for example `bpi-r4-pro-4e/snapshot-r39419-5e5b4b3dbe-build.1`, and never
become Latest. Read `release.json` (schema version 1) to select a profile,
revision and file by purpose. Metadata files such as `gl-mt6000-build.json`
carry device prefixes. Check `sha256sums` against the final filenames.

Each candidate contains the images listed in `build.json`, the installed
`manifest.txt`, `validation.json`, `diff.json` and `sha256sums`. Baselines
use the newest matching bot release including older device-specific stable
tags. An absent device falls back to older entries. Corrupt metadata fails
the build. Both manifests require unique `name - version` lines. The first
build also validates the entire manifest before reporting a null baseline. Inspect package
changes and image sizes because feeds can change between builds.

If builder preparation, image creation or validation fails, inspect the Actions artifact
`diagnostics-<device>-<attempt>`. Its `validation.json` records the failed
stage and a sanitized reason. The original error still fails the job.
Incomplete files are not uploaded as candidates or release members.
Failures before the build script starts, including a failed preparation job,
can occur before this report exists.

### Publication policy

Publishing is enabled in this repository through the GitHub Actions variable
`RELEASES_ENABLED=true`. All four configured profiles are enabled and
non-provisional. The fixed `firmware-checks` job requires CI and the required
builds on the same commit. Optional stable migration failures are reported
separately. Pull requests produce candidates only.

- A push to main with publication enabled and an eligible stable image
  change rebuilds all enabled, non-provisional stable profiles. Affected
  provisional devices still get incremental checks. Validation-only edits
  cannot initiate a release. See `release` in the plan for the trigger,
  incremental devices, expected members and exclusions.
- A first promotion (changing only `provisional` to false) or an artifact
  rule change selects the affected candidate without triggering publication.
  To publish the first aggregate stable release after promotion, use
  **Actions → Firmware candidates → Run workflow** on `main`. Leave `device`
  blank, select `full_stable`, keep `channel` at `configured` and select
  `publish`. Expect one release with fresh builds for all three stable
  profiles. An empty eligible set skips publication.
- To publish a snapshot prerelease, dispatch the same workflow on `main`
  with `device=bpi-r4-pro-4e`, `channel=configured`, `full_stable` unchecked
  and `publish` selected. Leave `publish` unchecked for a snapshot candidate.
  Single-device stable builds and channel overrides are candidate-only.

### Preview the complete stable set

In **Actions → Firmware candidates → Run workflow**, select main, leave
`device` blank, select `full_stable`, keep `channel` at `configured` and
leave `publish` unchecked. This works with publication disabled. Inspect
`release.preview_members` in the plan. A legitimately empty set skips the
build and preview with a summary. A missing expected member fails the run.

After checks pass, the read-only preview verifies the current attempt's
candidate bundles and signed pins. Download `stable-preview-<attempt>`
for `release.json` (null tag), device-prefixed metadata and `sha256sums`.
To check the complete inventory on Linux, copy only the named images from
the same attempt's candidate artifacts into the extracted preview directory
and run `sha256sum -c sha256sums` there. The preview omits duplicate firmware
uploads. Its build records retain `release_member: false`. Publication always
requires a fresh full build. Never edit flags or checksums.

Preview and publication inspect the firmware and signed pin downloads
independently. A single match extracts directly into its download directory.
Multiple matches retain their artifact directories. Two profiles may share
one flat pin. Mixed layouts, links and incomplete bundles fail validation.
Keep each download intact and never combine files from different devices.

Only the serialized publishing job has write access. It rechecks the
configuration and main HEAD, requires one complete set from this run and
attempt, reserves a fresh tag and verifies draft asset digests before making
the release public. After asset verification it reads main HEAD and the
reserved tag again. A failed lookup or changed target leaves the draft
unpublished. GitHub processes these reads and the final publication request
separately, so a ref can still move between them.
A failed upload may leave a tag or draft. Inspect the
failure and rerun **all jobs** to refresh pins and rebuild every member.
Earlier candidates and tags are never reused. Review source distribution
obligations and access to main before promoting a device.

### Preview retention

**Actions → Preview firmware retention** keeps the newest five aggregate
stable releases and three snapshot prereleases per device in its preview.
It preserves historical device-specific stable releases and performs no
deletions.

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
base and WAN PHY, WAN SFP, CN13 and CN14 FIT references. It separately checks
the primary SD GPT, production FIT and gzip stream. Package Plan v2 passed
these checks on snapshot `r39455-b46cd5b9d4`. Confirm boot selection and
compatibility on the target hardware before installation.

See [ImageBuilder downloads](docs/imagebuilder.md) for sharing and measurement.

See [R4 Pro boot media and WAN selection](docs/r4-pro-wan.md) for the PHY WAN selection and upstream defaults.
