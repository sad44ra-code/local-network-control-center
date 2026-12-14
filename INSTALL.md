# Installation Guide

LNCC targets **Arch Linux** with **KDE Plasma**, but the backend runs on any
Linux with systemd. This guide covers the automated installer, the manual
route, Hiddify, hotspot hardware, modem bridging, rollback and uninstall.

> Read [`docs/SYSTEM-INSPECTION.md`](SYSTEM-INSPECTION.md) for the findings on
> the machine this project was developed on. The hotspot cannot run there: it
> has no Wi-Fi adapter. The dashboard and monitoring do run.

---

## 1. Requirements

### Software (installed by `scripts/install.sh`)

| Package | Purpose | Arch | Debian/Ubuntu | Fedora |
|---|---|---|---|---|
| `python` (3.11+) | backend | `python` | `python3` | `python3` |
| `hostapd`, `dnsmasq`, `iw` | Wi-Fi AP + DHCP/DNS | same | same | same |
| `nftables`, `iproute2` | firewall, addresses, routing | `nftables`, `iproute2` | `nftables`, `iproute2` | `nftables`, `iproute` |
| NetworkManager | existing network management (never reconfigured permanently) | `networkmanager` | `network-manager` | `NetworkManager` |
| `hwdata` | IEEE OUI vendor database | `hwdata` | `hwdata` | `hwdata` |
| desktop helpers | launcher and notifications | `xdg-utils`, `libnotify` | `xdg-utils`, `libnotify-bin` | `xdg-utils`, `libnotify` |
| Python web libraries | `fastapi`, `uvicorn`, `jinja2`, `qrcode`, `multipart` | in `/opt/lncc/venv` from PyPI | same | same |

`scripts/install.sh` detects `pacman`, `apt-get` or `dnf` and installs the right
names automatically. Arch Linux is the tested target; on other systemd
distributions the backend works, but the desktop menu entry and KDE-specific
polish may differ. Windows and macOS are not supported: LNCC reads Linux
kernel interfaces (`/sys`, `/proc`, `iw`) and runs systemd services.

### Hardware

- **Ethernet** upstream: works out of the box.
- **Wi-Fi hotspot:** a wireless adapter whose nl80211 capabilities advertise
  **AP mode**. Verify with:
  ```bash
  iw list | grep -A 10 "Supported interface modes"
  ```
- **Upstream Wi-Fi + hotspot simultaneously:** the adapter must advertise a
  valid combination containing both `AP` and `managed`, e.g.
  `#{ AP, managed } <= 2`. Otherwise use a **second** adapter. LNCC checks
  `iw phy <phy> info` and refuses to start rather than producing a broken AP.
- **Old ADSL modem as Wi-Fi AP:** possible on many models (see §6), but it is
  a manual modem-side change.

---

## 2. Automated install

Run as your desktop user (the script uses `sudo` for system steps):

```bash
cd local-network-control-center
./scripts/install.sh
```

This works on Arch Linux and Arch-based distributions, and on Debian/Ubuntu or
Fedora (the script switches to `apt-get` or `dnf` for the system packages). On **Omarchy**
(Arch + Hyprland) the same commands apply; Omarchy uses NetworkManager, so use
`nmtui` / `omarchy network` instead of the KDE applet for Wi-Fi profiles.

Useful flags:

```bash
./scripts/install.sh --yes              # non-interactive package install
./scripts/install.sh --no-start         # install units without starting them
./scripts/install.sh --enable-linger    # keep dashboard running without login
./scripts/install.sh --dry-run          # print every action without doing it
```

What it does:

1. Backs up any existing LNCC config/units/desktop files to
   `/var/backups/lncc-<timestamp>/`.
2. Copies the project to `/opt/lncc` and creates `/opt/lncc/venv`.
3. Writes `/etc/lncc/lncc.toml` (mode 0640) with your UID in
   `helper.allowed_uids` and your group in `helper.socket_group`.
4. Creates `/var/lib/lncc` for the database and helper state.
5. Installs and enables `lncc-helper.service` (system, root) and
   `lncc-web.service` (user unit).
6. Installs the KDE launcher and icon.
7. Starts both services and waits for `http://127.0.0.1:8787/healthz`.

Open the dashboard:

```bash
lncc-open
# or
systemctl --user start lncc-web.service
xdg-open http://127.0.0.1:8787/
```

### AppImage alternative

`LNCC-<version>-x86_64.AppImage` is a single-file installer + launcher:

```bash
chmod +x LNCC-1.2.0-x86_64.AppImage
./LNCC-1.2.0-x86_64.AppImage
```

It installs LNCC on first run (terminal or polkit) and later just opens the
dashboard. See [docs/APPIMAGE.md](docs/APPIMAGE.md) - it is not a fully
portable app because LNCC needs a privileged helper.

---

## 3. Manual install

```bash
# 1. Packages
sudo pacman -S --needed python hostapd dnsmasq iw nftables iproute2 \
  networkmanager hwdata xdg-utils libnotify

# 2. App + venv
sudo install -d /opt/lncc
sudo cp -a . /opt/lncc/            # from the project directory
sudo python3 -m venv /opt/lncc/venv
sudo /opt/lncc/venv/bin/pip install /opt/lncc
sudo ln -sf /opt/lncc/venv/bin/lncc /usr/local/bin/lncc
sudo install -m755 bin/lncc-open /usr/local/bin/lncc-open
sudo install -m755 bin/lncc-admin /usr/local/bin/lncc-admin

# 3. Configuration
sudo install -d -m750 -o root -g "$(id -gn)" /etc/lncc
sudo install -m640 -o root -g "$(id -gn)" config/lncc.example.toml /etc/lncc/lncc.toml
sudoedit /etc/lncc/lncc.toml       # set allowed_uids=[$(id -u)], socket_group="$(id -gn)"

# 4. Data directory
sudo install -d -m750 -o "$USER" -g "$(id -gn)" /var/lib/lncc

# 5. Helper (root) + web (your user)
sudo install -m644 systemd/lncc-helper.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lncc-helper.service
install -d ~/.config/systemd/user
install -m644 systemd/lncc-web.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lncc-web.service

# 6. Desktop shortcut
sudo install -m644 desktop/lncc.desktop /usr/share/applications/
sudo install -m644 assets/lncc.svg /usr/share/icons/hicolor/scalable/apps/lncc.svg
update-desktop-database ~/.local/share/applications 2>/dev/null || true
```

Verify:

```bash
lncc status
systemctl --user status lncc-web.service
curl -fsS http://127.0.0.1:8787/healthz
```

---

## 4. Hiddify on Arch Linux

LNCC integrates with a **Hiddify CLI/core** instance that it starts itself.
It never stops or reconfigures your Hiddify desktop app.

### 4.1 Desktop app (normal use)

```bash
# Download the current AppImage from the official releases page:
# https://github.com/hiddify/hiddify-app/releases
cd ~/Downloads
chmod +x Hiddify-Linux-x64.AppImage
./Hiddify-Linux-x64.AppImage
# optional KDE integration:
./Hiddify-Linux-x64.AppImage --appimage-extract
./squashfs-root/AppRun        # or install the generated .desktop file
```

Search for distro packages (names change over time):

```bash
paru -Ss hiddify
yay -Ss hiddify
```

Only use packages from sources you trust.

### 4.2 CLI for Bypass Mode

The Hiddify AppImage bundles `HiddifyCli`. Extract it once:

```bash
sudo mkdir -p /opt/hiddify-cli
cd /tmp
/opt/Hiddify.AppImage --appimage-extract      # or your AppImage path
sudo cp -a squashfs-root/. /opt/hiddify-cli/
sudo ln -sf /opt/hiddify-cli/HiddifyCli /usr/local/bin/HiddifyCli
HiddifyCli --help
```

Then point LNCC at it if it is not in `PATH`:

```toml
[hiddify]
cli_path = "/usr/local/bin/HiddifyCli"
subscription_url = "https://your-subscription.example/sub"
```

**Port conflict:** the Hiddify desktop app and the CLI both want local port
`17078`. LNCC detects this and refuses to start Bypass Mode; it will not close
the app for you. Close Hiddify manually (or use a CLI build with configurable
ports), then retry.

### 4.3 Using Bypass Mode

1. Connect the server to the internet (Ethernet or Wi-Fi).
2. Start the hotspot on **Hotspot**.
3. Put your subscription URL or a config file in `/etc/lncc/lncc.toml`.
4. Open **Bypass Mode** → *Start*. LNCC downloads the subscription, tests
   every candidate through Hiddify, picks the lowest-latency working config,
   starts `HiddifyCli run --router`, and marks hotspot traffic for the tunnel.
5. *Stop* kills **only LNCC's Hiddify process** and restores normal NAT.

The Hiddify CLI is run as root by the helper, in an isolated work directory
(`/etc/lncc/hiddify`), with its own ports (`12345` mixed / `16756` web by
default). Config contents and the subscription URL are never logged.

---

## 5. NetworkManager, Docker and existing VPNs

- LNCC never edits your NetworkManager connection profiles. When a hotspot
  starts it sets the AP interface to `managed no` **at runtime** and restores
  it on stop/reboot.
- Docker installs a FORWARD policy of `drop`. When Docker is detected LNCC adds
  exactly two commented ACCEPT rules in Docker's `DOCKER-USER` chain (normal
  mode) and removes only those rules on stop. It never flushes Docker tables.
  In Bypass Mode Hiddify must own forwarding; this is documented because a
  Docker FORWARD policy can interfere with VPN router modes.
- Existing VPN clients (v2rayN, sing-box, xray, Hiddify desktop) are detected
  but never modified. LNCC's default route is never changed.

---

## 6. Old ADSL modem as a bridge / access point

> LNCC **never** changes modem settings automatically. The following is manual.

Inspection of this machine's modem (`http://192.168.1.1`) shows a TP-Link web
UI (`WebServer/1.0 UPnP/1.0`, 2015 firmware generation). Typical steps:

1. Connect a laptop directly to the modem over Ethernet.
2. Log in to `http://192.168.1.1` (credentials are on the modem label).
3. Find **WAN / Internet setup** and switch from PPPoE/ADSL routing to
   **Bridge mode** (or "RFC1483 Bridged"). This avoids double NAT.
4. Disable the modem's **DHCP server** if the LNCC server will provide DHCP,
   or keep it only if you use the modem purely as an AP with the server in
   another subnet.
5. For Wi-Fi AP use: set a LAN IP outside the server's DHCP pool (e.g.
   `192.168.1.2`), disable DHCP, connect modem LAN ↔ server LAN.
6. Reboot the modem and verify with `ip route` and `nmcli device status`.

Exact menu names differ per TP-Link model. If the modem is also your DSL
uplink, do not bridge the WAN unless your server performs PPPoE.

---

## 7. Remote access (optional)

The dashboard is HTTP on loopback. For remote administration use an SSH
tunnel instead of exposing it:

```bash
ssh -L 8787:127.0.0.1:8787 user@server
# then open http://127.0.0.1:8787/ on your laptop
```

If you must bind to a LAN address, set an admin password and an explicit
management CIDR first:

```toml
[server]
bind = "0.0.0.0"
admin_password_hash = "..."   # sudo lncc set-password
allowed_management_cidrs = ["192.168.1.0/24"]
```

Use a TLS reverse proxy for any non-loopback access.

---

## 8. Update, rollback and uninstall

Update from a new source tree:

```bash
./scripts/install.sh          # files are backed up first
```

Rollback manually:

```bash
sudo systemctl stop lncc-helper.service
systemctl --user stop lncc-web.service
sudo cp -a /var/backups/lncc-<timestamp>/etc/lncc/lncc.toml /etc/lncc/
# restore units/desktop files from the same backup directory, then:
sudo systemctl daemon-reload && systemctl --user daemon-reload
```

Uninstall (keeps config and history):

```bash
./scripts/uninstall.sh
```

Uninstall and delete configuration/database:

```bash
./scripts/uninstall.sh --purge
```

---

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `403` on every page | You are not on loopback and no management CIDR matches. |
| `helper: not running` | `systemctl status lncc-helper`; `journalctl -u lncc-helper -f` |
| Hotspot unavailable | No AP-capable Wi-Fi adapter; run `iw list`. |
| Hotspot will not start | `rfkill list`; `nmcli device status`; `journalctl -u lncc-helper -n 100` |
| Bypass refuses to start | Hiddify port conflict (`ss -tlnp \| grep 17078`), missing CLI, no subscription. |
| No per-device traffic | Only clients routed by this machine (hotspot) are visible; switched LAN devices are not. |
| Docker breaks forwarding | Keep the LNCC `DOCKER-USER` rules; never flush that chain. |
| Dashboard not reachable after reboot | `systemctl --user status lncc-web`; enable lingering for headless use. |

Logs (no secrets are logged):

```bash
journalctl -u lncc-helper -f
journalctl --user -u lncc-web -f
```
