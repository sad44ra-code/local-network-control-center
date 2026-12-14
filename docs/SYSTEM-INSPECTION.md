# System Inspection

Real, read-only inspection of the machine this project was developed on.
Date: **2026-12-11**. Nothing in this document was assumed or simulated.

> This is an environment report, not a requirement. LNCC re-inspects every
> machine at runtime.

## Platform

| Item | Value |
|---|---|
| OS | Arch Linux (rolling) |
| Kernel | 7.3.7-arch1-1 (x86_64) |
| Desktop | KDE Plasma, Wayland session |
| Python | 3.14.10 |
| Browser | Chromium available |
| Network tooling present | `ip`, `nmcli`, `nft`, `sqlite3`, `qrencode` |
| Network tooling missing initially | `iw`, `hostapd`, `dnsmasq`, `ethtool` |

## Interfaces and connectivity

| Interface | Type | Notes |
|---|---|---|
| `enp3s0` | Ethernet | Realtek RTL8111/8168/8211/8411 (driver `r8169`), link 100 Mb/s, DHCP address in `192.168.1.0/24`, default route |
| `lo` | Loopback | — |
| `docker0` | Docker bridge | down |
| `br-7f0d3b8e6394` | Docker bridge | 172.18.0.0/16 |
| `veth…` | Container veth | attached to the Docker bridge |
| `singbox_tun` | VPN TUN | created by the user's v2rayN/sing-box setup; DNS default route |

- **Default gateway:** `192.168.1.1` (the ADSL modem).
- **Network manager:** `NetworkManager.service` active; `systemd-networkd.service`
  also active (both present, NetworkManager manages `enp3s0`).
- **DNS:** systemd-resolved stub at `127.0.0.53`.
- **IPv4 forwarding:** already `1` (LNCC records the original value and never
  blindly overwrites it).
- **SSH:** `sshd` listening on port 22. All inspection was read-only; no route,
  address, firewall or connection profile was modified.

## Wi-Fi hardware

- `/sys/class/ieee80211/` is **empty**: there is no wireless PHY.
- `iw dev` reports nothing (and `iw` was not installed initially).
- `rfkill` lists no wireless device.
- **Conclusion: no Wi-Fi adapter exists.** The machine cannot broadcast a
  hotspot by itself. Required hardware: an adapter supporting **AP mode**; if
  upstream internet is Wi-Fi, a second adapter or an AP+station capable one.

## Firewall

- `iptables-nft` tables are managed by Docker (`nat`, `filter`), with Docker's
  `FORWARD` policy set to `drop` and a `DOCKER-USER` chain present.
- Reading the nft ruleset requires root. LNCC therefore confines itself to a
  dedicated `inet lncc` table and adds only tagged rules to `DOCKER-USER`.
- No LNCC changes were made to the host firewall during inspection.

## Existing services that must not be disturbed

- **Hiddify desktop app** (AppImage) running as the desktop user, with its
  core service on `127.0.0.1:18021` and app port `17078`.
- **v2rayN / sing-box / xray** processes, including the `singbox_tun` interface
  and local proxies. These belong to the user and are never touched.
- Docker bridges and an unrelated Python service on port 8443.
- Ports 80/443 have existing listeners; LNCC uses `127.0.0.1:8787`.

## Old ADSL modem

- Web UI: `http://192.168.1.1/` → redirect to `login_security.html`.
- Server header: `WebServer/1.0 UPnP/1.0`; page copyright **TP-Link 2015**.
- Exact model could not be identified without logging in, and no credentials
  were guessed or used.
- It can likely be used as a bridge or plain AP, but that requires manual
  changes on the modem (see INSTALL.md §6). LNCC never reconfigures it.

## Update 2026-12-12: USB Wi-Fi adapter connected

A USB Wi-Fi adapter appeared after the inspection above:

| Item | Value |
|---|---|
| Interface | `wlp0s20u1` (USB, phy0) |
| USB ID / driver | `0bda:8179` / `rtl8xxxu` (Realtek) |
| Current role | Wi-Fi **client** (upstream, SSID "HomeWiFi", DHCP in 192.168.1.0/24) |
| Supported interface modes | `managed`, `monitor` – **no AP** |
| Valid AP+STA combinations | none advertised |
| Hotspot | still **unavailable**: this adapter cannot act as an access point |

`iw phy phy0 info` is the authoritative check. Being able to connect to Wi-Fi
(client mode) is a different capability from broadcasting Wi-Fi (AP mode).
An AP-capable adapter is required for the hotspot; if the upstream stays on
Wi-Fi, a second adapter (or a chipset advertising simultaneous AP+managed) is
required.

## Update 2026-12-12 (later): AP-capable alternative driver installed

The `8188eu` DKMS driver (`SimplyCEO/rtl8188eus`, commit
`5fa6e1cd94dc2f59cc2a81dca3d23d3b98c440a5`, v5.3.9) was installed and loaded
for kernel 7.3.7-arch1-1. The adapter now advertises **AP** mode and a
NetworkManager hotspot is active (`Svdra-Hotspot`, WPA2-AES). The mainline
`rtl8xxxu` driver is blacklisted but still installed for recovery.

`iw list` also reports "interface combinations are not supported", so the
single radio runs either AP or client, never both. A NetworkManager dispatcher
handles Ethernet-first / Wi-Fi-fallback switching. Full details and recovery:
[`RTL8188EUS-AP-DRIVER.md`](RTL8188EUS-AP-DRIVER.md).

## What this means for LNCC on this machine

| Feature | Status |
|---|---|
| Dashboard, live speeds, interfaces, latency | fully functional |
| Device discovery, OUI, history, alerts | fully functional |
| Helper privilege separation, nft generation | functional |
| Hotspot (AP) | **working** via NetworkManager with the 8188eu driver |
| Bypass Mode end-to-end | **not verified** – no concurrent AP+STA; Hiddify desktop occupies its default port |
| QR code / password generation | functional (payload is real) |

The code paths for hotspot and bypass are implemented and unit-tested with
fakes; they cannot be honestly end-to-end verified on this hardware.
