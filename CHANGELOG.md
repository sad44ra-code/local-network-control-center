# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/), versioning: SemVer.

## [1.2.0] - 2026-12-13

### Added

- Full hotspot control from the dashboard for NetworkManager-managed APs:
  start/stop, SSID, security, channel, hidden flag, and password changes
  (manual or cryptographically generated), with confirmations for client
  disconnection.
- Manual override of the LAN-first dispatcher (`/run/nm-lan-priority.hold`)
  with a "resume automatic switching" action.
- Hotspot VPN route switch (`vpn` / `direct`) that only affects hotspot
  clients; the host's own VPN is never touched.
- Filtering Bypass Mode now recognizes a running Hiddify desktop tunnel and
  routes hotspot clients through it instead of demanding a separate
  `HiddifyCli` instance. The desktop app itself is still never controlled.
- QR codes for NetworkManager-managed hotspots.
- GitHub publishing kit: CI workflow, Dependabot, issue/PR templates,
  CONTRIBUTING, Code of Conduct, screenshots guide and a bilingual
  `GITHUB-PUBLISHING.md`.
- Single-file AppImage installer/launcher (`packaging/appimage/`,
  `scripts/build-appimage.sh`, `docs/APPIMAGE.md`) for Arch-based systems.
- VPN watchdog with automatic fallback: if the VPN path stops answering, the
  hotspot route switches to direct until the tunnel is healthy again
  (hysteresis: 2 failures / 3 successes), with state shown in the UI.
- NetworkManager dispatcher hook that re-applies the scoped Docker forwarding
  rules immediately when the AP or upstream interface changes, instead of
  waiting for the periodic timer.
- Optional NetworkManager integration files under `contrib/networkmanager/`
  (LAN-first switching, Docker forwarding, self-healing timer).

### Fixed

- Hotspot clients could lose internet after a hotspot restart or reboot
  because the Docker `FORWARD` accept rules were re-applied late (or not at
  all). They are now restored synchronously and persist across restarts.

### Changed

- Hotspot settings (SSID, channel, security) are read from the live
  NetworkManager profile when it owns the radio.
- Bypass status distinguishes `lncc`, `desktop_external` and `none` modes.

### Verified

- 86 automated tests pass.
- Real API calls confirmed the desktop-tunnel bypass start/stop and the
  hotspot route switch (nft table created/removed) on the reference machine.

## [1.1.0] - 2026-12-12

### Added

- Detection of NetworkManager-managed Wi-Fi hotspots as an external AP,
  including SSID, channel, client count and upstream interface.
- QR codes for NetworkManager-managed hotspots: the privileged helper reads the
  NM PSK and renders it into a QR without returning the password as plaintext.
- Versioned static assets (`?v=<startup>`) and explicit `no-store`/`no-cache`
  headers so a browser can never keep a stale dashboard after an upgrade.
- Periodic LAN-first reconciliation (`lncc-lan-priority.timer`) that recovers
  the hotspot after a failed Wi-Fi activation.
- Scoped Docker `FORWARD` compatibility rules for the NetworkManager hotspot
  (hotspot ↔ Ethernet only), persisted by the reconciliation timer.
- RTL8188EUS AP-mode driver report and system-inspection addendum.

### Fixed

- A pending AP activation was misreported as "Wi-Fi in client mode".
- The hotspot page disabled the QR button for NetworkManager hotspots.
- The hotspot could stay down after creating a second AP profile by mistake.
- Hotspot clients had no internet when Docker's `FORWARD` policy was `drop`.

### Verified

- 80 automated tests pass.
- Real hotspot clients (Samsung S23 FE, POCO M4 Pro) obtained DHCP leases and
  passed HTTP connectivity checks through the hotspot after the Docker fix.
- RTL8188EUS AP mode confirmed via `iw phy` with the `8188eu` DKMS driver;
  simultaneous STA+AP is not supported by the hardware/driver.

## [1.0.0] - 2026-12-11

### Added

- Local FastAPI dashboard with a premium dark UI, English/Persian i18n and full
  RTL layout.
- Real system introspection: interfaces, addresses, default route, link speed,
  latency, uptime, wireless signal/channel when available.
- Device inventory from neighbor tables, DHCP leases and Wi-Fi station dumps,
  with IEEE OUI vendor lookup and randomized-MAC detection.
- Device access control: block/unblock, trusted/unknown tags, allowlist mode,
  labels, notes, search, detail view and history.
- SQLite bandwidth accounting (interface and per-device minute aggregates,
  daily rollups), top consumers and configurable alert thresholds.
- Security center with new-device, blocked-attempt, traffic-spike, upload-heavy,
  quota, internet-down, upstream-change and config-change alerts.
- Wi-Fi hotspot management via hostapd + dnsmasq + nftables: start/stop,
  SSID/security/channel editing, WPA2/WPA3, secure password generation, QR code,
  client count, persistence and crash reconciliation.
- Filtering Bypass Mode (IranHotspotGuard) driving Hiddify CLI: subscription
  update, per-config latency/health testing, fastest-config selection, router
  tunnel mode and clean routing restore.
- Privileged helper daemon with a fixed operation allowlist, peer-UID checks and
  strict parameter validation; the web app runs unprivileged.
- Isolated nftables table plus narrowly scoped Docker `DOCKER-USER` rules.
- systemd units (root helper + user web service), KDE desktop launcher with
  duplicate-instance protection and stop/restart actions.
- Installer/uninstaller scripts with backups and dry-run, packaging script,
  example configurations, bilingual README, INSTALL, ARCHITECTURE, SECURITY docs.
- Test suite (80 tests) for critical backend, helper, firewall, database,
  security and API behavior.

### Verified on this machine

- Dashboard, API, device discovery, interface counters, latency, SQLite
  history, alerts, helper IPC and nftables rule generation.
- Honest unavailability reporting: no Wi-Fi adapter, no AP mode.

### Known limitations

- Hotspot and end-to-end bypass routing could not be exercised on the
  development machine (no Wi-Fi adapter; Hiddify desktop app occupies its
  default ports). Logic is unit-tested with fakes.
- MAC-based blocking is not reliable against randomized MACs.
- The dashboard is HTTP on loopback; remote access requires SSH or a TLS proxy.
