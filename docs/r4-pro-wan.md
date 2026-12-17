# R4 Pro 4E WAN selection

This deployment uses PHY WAN (`mt7988a-bananapi-bpi-r4-pro-4e-wan-phy`).
Keep one shared sysupgrade ITB. At snapshot `r39419-5e5b4b3dbe`, the
[Filogic recipe](https://github.com/openwrt/openwrt/blob/5e5b4b3dbeaef80b9eddaf3079f7b99f0d2a605f/target/linux/mediatek/image/filogic.mk#L837-L891)
includes both WAN options. The archived
[manual candidate](https://github.com/nanaHa1003/owrt-fwbuild/actions/runs/49748826750)
contains configurations for both WAN overlays and CN13 and CN14. Each
references a corresponding flat device tree image. The base configuration
is `config-mt7988a-bananapi-bpi-r4-pro-4e`. U-Boot selects overlays before
Linux starts. Renaming the ITB cannot change that selection.

## SD integrity checks

The archived image declares a larger disk than the compressed payload
expands to. Its final `production` partition begins at LBA 131072. The
remaining 19,136,516 bytes match the upgrade ITB before the
[fwtool trailer and metadata](https://github.com/openwrt/fwtool/blob/master/fwtool.c).
These measurements explain the check. They are not fixed offsets or sizes
in the validator.

The validator checks the primary GPT header and entry array CRCs, 512-byte
sector layout, nonoverlapping usable ranges and the production payload
against the same build's FIT. It reads through the gzip trailer. The final
partition can extend past the file, but its entire FIT must be present.
This does not validate a backup GPT, authenticate internal boot components
or establish that the medium boots. Revisit the check if the upstream
recipe changes its partition layout or FIT packaging.

## Boot media

The [U-Boot patch](https://github.com/openwrt/openwrt/blob/5e5b4b3dbeaef80b9eddaf3079f7b99f0d2a605f/package/boot/uboot-mediatek/patches/473-add-bpi-r4-pro-4e.patch#L490-L675)
defines separate environments. Each compiled `bootconf_extra` appends CN13,
CN14 and `mt7988a-bananapi-bpi-r4-pro-4e-wan-sfp`, in that order.

| Environment | Production path | Default evidence |
| --- | --- | --- |
| SD (`sdmmc`) | `sdmmc_read_production` with `bootconf_sd` | Lines 554 and 576 |
| SPI NAND (`snand`) | `ubi_read_production` with `bootconf_emmc` | Lines 621 and 648 |
| eMMC | `emmc_read_production` with `bootconf_emmc` | Lines 495 and 520 |

The SD recipe includes GPT, SD BL2 and BL31/U-Boot, NAND and eMMC boot
payloads and an eMMC partition table. Recovery depends on initramfs and
production on SquashFS. The SD menu offers installation to NAND including
boot components, recovery, production and payloads for a later eMMC install.
The NAND menu offers installation to eMMC. Booting SD alone does not request
these menu actions. They can replace storage contents and interrupt access.
No such action is part of this project. The actual environment, boot straps,
recovery contents, installation behavior and link operation remain untested.
Recheck sources at each snapshot revision.

## First-boot options

- **PHY on first kernel boot.** A deliberate pre-boot selection can use
  existing U-Boot if supported. An unattended factory default would require
  customized boot environments or installation provisioning for every
  relevant medium. Apply only to fresh installations. Preserve explicit SFP
  choices, storage and other overlay tokens. No Linux reboot loop is needed.
- **Initialize once and reboot.** Stock boot components may suffice only
  with a verified writable environment and a reliable way to recognize
  an opted-in fresh installation. The first kernel still uses the previous
  selection. A future initializer would have to preserve explicit SFP and
  all unrelated overlays, verify the exact WAN token and read back a
  successful change, persist a completion marker before a single reboot,
  and stop on errors or ambiguity. A saved SFP value alone does not prove
  intent. Upgrades and repeated runs must never trigger another reboot.

The build preserves the upstream boot components and both WAN overlays.
It does not write the boot environment or schedule a reboot.
