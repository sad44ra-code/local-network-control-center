# RTL8188EUS AP-mode driver report (verified 2026-12-12)

This documents the real state of the USB Wi-Fi adapter on this machine.
Nothing here is assumed: every claim was checked with `iw`, `nmcli`, `dkms`,
`modinfo`, `dmesg` or the kernel source tree.

## Summary

| Question | Result |
|---|---|
| AP mode available? | **Yes** – `iw phy` lists `AP`, and NetworkManager runs an active AP |
| Driver | `8188eu` DKMS, Realtek vendor driver v5.3.9_28540.20180627 |
| Source | `SimplyCEO/rtl8188eus` (GitLab), commit `5fa6e1cd94dc2f59cc2a81dca3d23d3b98c440a5` (2026-12-11) |
| Kernel | `7.3.7-arch1-1`, header package installed |
| DKMS | `8188eu/5.3.9, 7.3.7-arch1-1, x86_64: installed` |
| STA + AP concurrently? | **No** – "interface combinations are not supported"; `CONFIG_CONCURRENT_MODE` disabled |
| Hotspot | Active via NetworkManager, WPA2-PSK/CCMP, `Svdra-Hotspot` |
| Reboot tested? | **No** (rebooting was out of scope); persistence configuration is inspected |

## Hardware

- USB ID `0bda:8179`, Realtek RTL8188EUS, product string
  "RTL8188EUS 802.11n Wireless Network Adapter".
- Interface `wlp0s20u1`, phy0, MAC `78:98:e8:xx:xx:xx`.
- Firmware `rtlwifi/rtl8188eufw.bin.zst` is provided by
  `linux-firmware-realtek`.

## Why the mainline driver did not do AP

The in-kernel `rtl8xxxu` driver advertised only:

```
Supported interface modes:
     * managed
     * monitor
```

`rtl8xxxu` was therefore blacklisted in favour of the vendor-derived driver.
The original module was **not removed** – only blacklisted, and explicit
`modprobe rtl8xxxu` still works for recovery.

## Installed driver

Source tree: `/usr/src/8188eu-5.3.9` (installed outside pacman).
Module: `/lib/modules/7.3.7-arch1-1/updates/dkms/8188eu.ko.zst`.
Module aliases include `usb:v0BDAp8179d*`, so it binds this exact adapter.

`iw phy phy0 info` now reports:

```
Supported interface modes:
     * IBSS
     * managed
     * AP
     * monitor
     * P2P-client
     * P2P-GO
```

`iw dev` shows the interface in `type AP` with SSID `Svdra-Hotspot`.

## Build

The DKMS build log for kernel `7.3.7-arch1-1` ends with `# exit code: 0`.
The kernel taints itself with `O` (out-of-tree) and `E` (unsigned module),
which is expected for an unsigned vendor driver. No kernel source patch was
applied by LNCC.

## Concurrency: AP xor STA (single radio)

`iw list` reports:

```
software interface modes (can always be added):
     * monitor
interface combinations are not supported
```

and `/usr/src/8188eu-5.3.9/include/autoconf.h` has
`//#define CONFIG_CONCURRENT_MODE` commented out. The radio can run a hotspot
**or** a client connection, not both at the same time. Switching works:

- AP -> client: `nmcli connection down Hotspot; nmcli connection up Svdra`
- client -> AP: `nmcli connection up Hotspot`

After a raw `modprobe -r 8188eu && modprobe 8188eu`, `wpa_supplicant` can fail to
initialize the interface. Restarting `wpa_supplicant` and `NetworkManager`
recovered it (verified). Avoid manual module reloads unless needed.

## NetworkManager hotspot

Profile `Hotspot` (`/etc/NetworkManager/system-connections/Hotspot.nmconnection`):

- SSID `Svdra-Hotspot`, mode `ap`, band `bg`, channel 1
- WPA2-PSK, RSN/CCMP, PMF disabled
- IPv4 method `shared` → address `10.42.0.1/24`
- dnsmasq listens on `10.42.0.1:53` and `0.0.0.0:67`,
  DHCP range `10.42.0.10–10.42.0.254`
- NAT is in the dedicated nft table `ip nm-shared-wlp0s20u1`:
  `ip saddr 10.42.0.0/24 ip daddr != 10.42.0.0/24 masquerade`
- Internet source is the current default route, i.e. Ethernet when connected.

WPA3/SAE is **not verified** and likely unsupported by this vendor driver;
WPA2-AES is the conservative, working choice.

## Ethernet-first / Wi-Fi-fallback dispatcher

`/etc/NetworkManager/dispatcher.d/50-lan-priority` (root, executable)
implements the single-radio policy:

- Ethernet has internet → stop Wi-Fi client, start `Hotspot`.
- Ethernet lost → stop `Hotspot`, connect `Svdra` as Wi-Fi client.
- Manual override: `touch /run/nm-lan-priority.hold`.

Its log confirms real transitions, e.g.
"Ethernet unavailable; activating Wi-Fi client (Svdra)" and
"Ethernet confirmed working; activating hotspot (Hotspot)".

## Persistence

- `8188eu` loads at boot via `/etc/modules-load.d/8188eu.conf`.
- `rtl8xxxu` and `r8188eu` are blacklisted in `/etc/modprobe.d/8188eu.conf`.
- DKMS has `AUTOINSTALL=yes`; pacman DKMS hooks rebuild it on kernel upgrades.
- NetworkManager profiles and the dispatcher script are on disk.
- The `Hotspot` profile has `autoconnect=no` on purpose: the dispatcher decides,
  so the AP never blocks Wi-Fi client fallback at boot.
- Self-healing: `lncc-lan-priority.timer` re-runs the dispatcher logic every
  90 seconds (`/usr/local/bin/lncc-lan-priority-tick`). This recovers the
  hotspot if a Wi-Fi activation attempt fails and leaves the radio
  disconnected.
- Only one hotspot profile should exist. Creating a second AP profile (for
  example `sadra-hotspot` from the KDE applet) while `Hotspot` is active can
  make the supplicant time out; use the existing `Hotspot` profile or the KDE
  applet's edit action instead of creating another one.

## Known limitations

1. `netdev->dev_addr` kernel WARNING when the AP interface is opened/unregistered
   (driver bug in the vendor code). It does not prevent operation, but the kernel
   is tainted and the stack trace appears in `dmesg`.
2. No STA+AP concurrency (hardware/driver limitation).
3. WPA3/PMF not verified.
4. Driver is maintained outside the Arch repositories; kernel API changes may
   break future builds. Recovery to `rtl8xxxu` is always available.
5. NetworkManager's shared dnsmasq logs a non-fatal PID-file `CAP_CHOWN` message.

## Recovery to the mainline driver

```bash
# Keep the failover script out of the way while testing.
sudo touch /run/nm-lan-priority.hold
sudo nmcli connection down Hotspot 2>/dev/null || true

# Switch back to the in-kernel client driver.
sudo modprobe -r 8188eu
sudo modprobe rtl8xxxu
sudo systemctl restart wpa_supplicant NetworkManager

# Make the change permanent (optional):
sudo rm -f /etc/modprobe.d/8188eu.conf /etc/modules-load.d/8188eu.conf
sudo dkms remove 8188eu/5.3.9 --all
sudo rm -rf /usr/src/8188eu-5.3.9
sudo rm -f /run/nm-lan-priority.hold
```

Reinstalling the AP driver (from the verified repository):

```bash
git clone --depth 1 https://gitlab.com/SimplyCEO/rtl8188eus.git
cd rtl8188eus
sudo sh dkms-install.sh
sudo modprobe -r rtl8xxxu && sudo modprobe 8188eu
```
