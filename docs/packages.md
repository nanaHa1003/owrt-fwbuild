# Package inventory and verification

Use the Python environment in the [README](../README.md) from the repository root.
To see the exact requests before ImageBuilder adds profile defaults and dependencies, run

```sh
python scripts/validate_config.py | jq '.devices | map_values({packages, external_packages})'
```

## Official packages

Every device uses [common](../config/common.yaml), [monitoring](../config/features/monitoring.yaml)
and [netbird](../config/features/netbird.yaml). The 29 shared requests include LuCI HTTPS,
the OpenSSH SFTP helper for Dropbear, Bash, nano, tmux, local network and hardware
diagnostic tools, LLDP and NetBird. The login shell stays unchanged. Dropbear
remains the SSH daemon. There is no monitoring backend.

| Profile | Additional [features](../config/features) | Official additions | Explicit removal |
| --- | --- | ---: | --- |
| GL-MT6000 | wifi-full, mmc | 32 | wpad-basic-mbedtls, iw |
| Cudy TR3000 256 MB | wifi-full, travel-router, usb-tethering, usb-storage, wireguard, traffic-accounting | 49 | wpad-basic-mbedtls, iw |
| BPi R4 Pro 4E | core-router, nvme, usb-storage, zram, mmc, wireguard, traffic-accounting, sqm, wol | 49 | None |
| ROCK Pi E | mmc, wireguard, wol | 33 | None |

Counts exclude the two external inputs and count shared requests only once.
R4 Pro keeps upstream radio defaults and one upgrade ITB. Snapshots remain manual.
The two TR3000 units share one image. Roles are assigned privately.

Use the candidate's `manifest.txt` for installed APK versions. CI checks requested
additions and removals, LuCI components, Bootstrap, the ABI-suffixed mbedTLS stream
provider, apk-mbedtls, PPPoE including kmod-pppoe, firewall4, netifd, DHCP, DNS,
IPv6 and WireGuard. The [25.12.6 kernel defaults](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/generic/config-6.12)
set `CONFIG_VLAN_8021Q=y` and `CONFIG_BRIDGE_VLAN_FILTERING=y`. Neither Filogic
nor Rockchip armv8 overrides them. Full Wi-Fi uses one wpad-mbedtls with matching
hostapd-common and the MediaTek driver. CI also checks the installed `iw`
command and requires the `iw-full` APK in place of the reduced `iw` provider.
OpenSSL dependencies can coexist with the mbedTLS packages.

## First boot and upgrades

- **LuCI** defaults to Argon on a clean installation. Bootstrap stays available
  in LuCI under System → System → Language and Style. The two UCI defaults in
  [argon.py](../src/openwrt_builder/argon.py) register Argon before its
  package defaults on a settings-preserving upgrade and set the clean default
  after theme installation. The upgrade guard uses the restored
  [10_disable_services file](https://github.com/openwrt/openwrt/blob/v25.12.6/package/base-files/files/sbin/sysupgrade).
  OpenWrt [removes applied scripts after the loop](https://github.com/openwrt/openwrt/blob/v25.12.6/package/base-files/files/etc/init.d/boot).
  A custom restore without that marker can be treated as a clean install.
- **LLDP, lm-sensors, NetBird, Travelmate, Avahi, usbmuxd, nlbwmon and SQM** are disabled where installed
  using ImageBuilder's `DISABLED_SERVICES`. CI checks their startup links and
  Travelmate's disabled setting. The USB hook starts usbmuxd only when enabled.
  Leave LLDP off on untrusted links. There is no cross-VLAN mDNS reflection,
  NetBird enrollment, DNS override, routing policy or forwarding rule here.
- **Sensors** remain available through the `sensors` command. Thermal control
  stays with the kernel.
- **SQM** retains the upstream sample queue with CAKE and `piece_of_cake.qos`.
  CI requires the shipped queues to be disabled. Upstream interface hotplug
  requires an enabled startup service before starting a queue on an interface
  up event. Its interface down handling only stops queues. Configure interfaces
  and rates privately and test under load. Hardware offload settings are unchanged.
- **WireGuard**, where requested directly, supplies `wg` and the LuCI protocol
  UI. It has no configured tunnel and is independent of NetBird.
- On settings-preserving upgrades from these images, the shared keep.d file
  retains existing S and K startup links for the disabled services named above.
  It can name a service absent from the installed profile. This
  list records which operator choices to retain, independently of fresh image
  startup defaults. ZRAM follows the upstream startup policy. The NetBird
  feature separately retains device state in `/root/.config/netbird/`. Existing
  installations without these entries may need private provisioning again.
  Keep backups private and enroll each device separately.
- **ZRAM** keeps upstream automatic startup on R4 Pro. CI requires kmod-zram
  and the startup link. The [upstream init script](https://github.com/openwrt/openwrt/blob/main/package/system/zram-swap/files/zram.init)
  requests LZO when supported. The reviewed snapshot module included LZO and
  LZO-RLE. Only a running kernel can confirm the available algorithms and the
  active one in brackets via `cat /sys/block/zram0/comp_algorithm`. No zstd
  requirement, disk swap, partitioning or formatting is configured.

### Travel unit only

Use a USB data cable with the router as host and a phone providing a data
connection. Enable tethering on Android (RNDIS, CDC Ethernet or NCM) or Personal
Hotspot on iPhone (ipheth). Private provisioning must enable usbmuxd for iPhone.
Unlock the phone, accept Trust and pair with `idevicepair pair` on the router
if needed. Keep `/etc/lockdown` private. CI checks for `idevicepair` and `lsusb`.
Their presence does not establish that a particular phone can connect.

Travelmate manages Wi-Fi uplinks. Windmill must identify the USB network
interface on every connection and reconnection and bind a separate DHCP client
to the WAN firewall zone on the travel unit. Interface names can change.
Leave priorities and captive portal policy private. The shared image adds no
WAN client, NAT, DHCP server, automatic failover or modem stack. Private
provisioning must apply the home AP role before connecting it to a live network.

## Installed overlays

The build verifies the staging digest, sets the configured mode and then checks
that each resolved overlay is a regular file in the prepared target root with
the expected SHA256 and mode. It rejects symbolic links in the path. For
SquashFS, it also extracts the named files from the builder's filesystem payload
and checks them independently before accepting the candidate. These layers are
recorded in `build.json` under `inventory.overlay_checks`. The payload check
applies to SquashFS. Final media checks and artifact digests are recorded
separately. No overlay transformation exceptions are configured.

The common overlay adds the [Ghostty terminal definition](terminfo/README.md)
for SSH clients that send `TERM=xterm-ghostty`. The terminal database entry
is checked in the prepared root and SquashFS payload along with the service
retention rules and feature overlays.

## Configure service policy and image checks

Common, feature and device layers can declare `services.disabled`,
`services.enabled` and `validation`. Repeated entries collapse into one
requirement. Conflicting service states fail configuration validation.
Each feature owns its requirements, so removing it removes the requirements
that only that feature declares. Explicit package additions and removals
still use `packages`.

- `services.disabled` sets ImageBuilder's `DISABLED_SERVICES` and verifies
  the generated startup links. Changing the resolved list is an image change.
- `services.enabled` verifies that an upstream startup link exists.
  `validation.required_packages`, `validation.required_commands` and
  `validation.checks` also affect candidate verification. These fields
  alone do not select a stable release.
- The full wpad check verifies one provider with matching hostapd-common.
  The MT6000 and TR3000 device layers separately require the MT7915 driver.

When comparing a pre-migration checkout, the planner reconstructs the old
package-based requirements for the base. The policy module is an image input
because it resolves the actual disabled-service list. Changes confined to
the inventory inspection module now affect validation only.

## External inputs

Use `external_packages: [luci-theme-argon, upx]` in a common, feature or device
layer. Omit the field for official-only inputs. Each ID resolves to exactly one
[typed catalog entry](../config/external). Official requests, removals and overlay
files must not conflict with the selected providers. Only consumers of a changed
pin are affected in a PR. Normal stable release and snapshot rules still apply.

- [Argon v3.2.2 source](https://github.com/jerrykuku/luci-theme-argon/tree/v3.2.2)
  and [license](licenses/argon-LICENSE). The APK declares Apache-2.0 and MIT.
  The verified noarch APK v3 goes into ImageBuilder's local package index.
  Upstream signature checking stays enabled. CI verifies the local index,
  theme version, dependencies and installed theme files. Settings are integrated.
  No separate plugin, translation package or IPK is selected.
- [UPX v5.3.1 source](https://github.com/upx/upx/tree/v5.3.1),
  [GPL v2 or later](licenses/upx-COPYING) and [special exception](licenses/upx-LICENSE).
  The only staged archive member is the static Linux AArch64 command at
  `/usr/bin/upx` with mode `0755`. It has no APK owner. Update it by rebuilding
  the firmware. No installed programs are compressed. CI checks the executable
  digest in the prepared root and generated SquashFS. PRs changing an active
  UPX pin also check `--version` in an isolated ARM64 container.

Inspect `build.json` for exact origins, tags, assets, installation methods,
destinations and SHA256 values including the extracted command. With a release
baseline, `diff.json` includes changed pins alongside the manifest comparison.

### Review a Renovate proposal

Renovate tracks stable GitHub release tags with automerge disabled. A tag-only
change intentionally fails validation. From the repository root, substitute the
proposed stable tag in the appropriate read-only command.

```sh
python scripts/refresh_external.py luci-theme-argon v3.2.2
python scripts/refresh_external.py upx v5.3.1
```

Check the upstream [Argon releases](https://github.com/jerrykuku/luci-theme-argon/releases)
or [UPX releases](https://github.com/upx/upx/releases) independently of the PR.
Review source changes, license terms, package scripts, permissions, asset names
and digests. Run the inspection from trusted code. The script queries the exact
release, requires one matching asset and compares downloaded bytes with GitHub's
size and SHA256. This checks GitHub provenance without authenticating the author
independently. Stop on missing evidence, changed bytes for an existing tag or
unexpected dependencies.

After review, repeat the command with `--write` to update the complete pin.
Review `git diff -- config/external`, rerun configuration validation and tests,
and inspect hosted candidates. Builds repeat verification and fail on unresolved
pins. Local inspection needs no credentials. Hosted jobs use the existing
read-only workflow token for GitHub release metadata to avoid shared anonymous
rate limits. Redirects, asset downloads and ImageBuilder receive no token.

For a GitHub metadata HTTP 403 or 429, inspect the failing step for the repository,
tag, authentication mode and available numeric quota headers. A 403 alone does
not establish a rate limit. If `X-RateLimit-Remaining` is zero, wait until after
`X-RateLimit-Reset` (UTC epoch seconds). Honor `Retry-After` in seconds. For a
confirmed secondary limit without timing information, wait at least one minute.
Follow [GitHub's retry guidance](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
before rerunning all jobs for a fresh set of pins.
