# Architecture

```
┌──────────────────────────── browser (local) ────────────────────────────┐
│  Jinja2 shell + vanilla JS modules (EN/FA, RTL)                           │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ HTTP 127.0.0.1:8787 (session + CSRF)
┌───────────────────────────────▼──────────────────────────────────────────┐
│  lncc-web.service (unprivileged user)                                     │
│  FastAPI ── API routers ── SQLite (history/alerts/policy)                │
│      │            │                                                      │
│      │       Monitor thread (2 s samples, 10 s persistence)              │
│      │            └── /proc/net/dev, ip -j, iw, OUI, DHCP leases         │
│      │                                                                   │
│      └── HelperClient ── Unix socket /run/lncc/helper.sock (0660)         │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ newline-delimited JSON, fixed allowlist
┌───────────────────────────────▼──────────────────────────────────────────┐
│  lncc-helper.service (root, SO_PEERCRED uid check)                       │
│  Operations ── HotspotManager (hostapd/dnsmasq/ip/nmcli/sysctl)          │
│             ── FirewallManager (dedicated nft table + DOCKER-USER)        │
│             ── HiddifyManager (HiddifyCli, isolated workdir/ports)        │
└──────────────────────────────────────────────────────────────────────────┘
                                │
              NetworkManager · nftables · hostapd · dnsmasq · Hiddify
```

## Components

| Path | Role |
|---|---|
| `lncc/main.py` | FastAPI factory, middleware, pages, login |
| `lncc/api/*.py` | JSON endpoints grouped by domain |
| `lncc/services/monitor.py` | background sampling, accounting, alert engine |
| `lncc/services/devices.py` | neighbor/lease/station merging |
| `lncc/services/oui.py` | IEEE OUI vendor lookup from hwdata |
| `lncc/system/netinfo.py` | read-only system introspection |
| `lncc/system/metrics.py` | byte-rate computation, formatting |
| `lncc/helper/server.py` | privileged Unix-socket daemon |
| `lncc/helper/ops.py` | allowlisted operations and parameter validation |
| `lncc/helper/hotspot.py` | AP lifecycle, credentials, persistence |
| `lncc/helper/hiddify.py` | subscription, candidate testing, tunnel process |
| `lncc/helper/nftables.py` | isolated firewall table generation |
| `lncc/web/` | templates, CSS, JS, i18n |

## Data sources (all real)

- Interface counters: `/proc/net/dev`
- Link/address/route/neighbor state: `ip -j …`
- Wireless capabilities and link: `iw phy`, `iw dev … link/info/station dump`
- Firewall counters: `nft -j list table inet lncc`
- DHCP leases: dnsmasq lease file
- Vendor: `/usr/share/hwdata/oui.txt`
- Reachability: TCP connect (no ICMP privileges required)

Nothing is simulated. When a value is not exposed by the network it is returned
as `null` and rendered as `—` / "unavailable".

## Privilege model

The web application runs as a normal user. It cannot execute commands. The
helper is the only root component and exposes a dictionary of operations
(`ping`, `hotspot.*`, `nft.*`, `wifi.stations`, `bypass.*`, `system.info`).

- `SO_PEERCRED` verifies the connecting UID against `helper.allowed_uids`.
- Parameters are validated: interface names by regex, MACs by strict format,
  IPs with `ipaddress` and membership in the hotspot subnet, passwords by
  length/printability, SSID by length.
- Commands are argv arrays executed without a shell (`subprocess.run`).
- nftables rules are built server-side from validated values; user input is
  never interpolated into a ruleset.
- Responses are size-limited JSON; the helper logs operation names and error
  codes, never parameters or secrets.
- Concurrency is capped (8 connections) and the socket is mode 0660.

## Hotspot lifecycle

1. Detect AP-capable Wi-Fi (`iw phy`), upstream default route and rfkill state.
2. Refuse if upstream is Wi-Fi on the same phy without AP+station support.
3. Back up generated configs; remember NetworkManager management state and
   current addresses.
4. Set the AP interface unmanaged **at runtime**, assign the gateway address.
5. Write `hostapd.conf` (0600) and `dnsmasq.conf`; start both daemons.
6. Enable IPv4 forwarding only if it was off (remember to restore).
7. Apply the `inet lncc` nft table (NAT, filtering, accounting) and the
   narrowly scoped Docker accept rules.
8. Persist state to `/var/lib/lncc/hotspot.json`.
9. On stop/crash/reboot: kill only LNCC's PIDs after verifying their cmdline,
   restore NM management, addresses and `ip_forward`, remove only LNCC's
   firewall state.

`hotspot.reconcile` restarts a desired hotspot after crashes; settings and the
PSK survive reboots.

## Bypass Mode flow

1. Refuse early if the Hiddify desktop app occupies ports `17078`/`6756`.
2. Download the subscription (mode 0600), split plain/base64 share links into
   candidate files (bounded count/size). On activation the subscription is
   refreshed when the last selection is older than 6 hours; the dashboard's
   refresh button forces it immediately.
3. For each candidate: start an isolated `HiddifyCli` (own `HOME`/XDG dirs and
   ports), wait for the mixed proxy port, run a real HTTP health check through
   it, measure latency, kill **only that child process group**.
4. Select the lowest-latency working candidate.
5. Start `HiddifyCli run --router` as root, verify health.
6. Re-apply the LNCC firewall in bypass mode: no hotspot→upstream NAT or broad
   accept; Hiddify owns forwarding. Return-path accept stays.
7. Stop: terminate the tracked Hiddify child, then re-apply normal NAT.
   The user's own Hiddify app is never touched.

## Firewall design

- One dedicated table `inet lncc`: forward/input base chains, accounting
  chains, optional NAT chain, per-MAC block counters, optional allowlist.
- No other nft table is flushed or edited. Docker's `DOCKER-USER` chain is
  Docker's documented extension point; LNCC adds/removes only rules tagged
  `lncc:hotspot` and only for the AP interface.
- Bypass mode removes the broad accept and masquerade so the tunnel can own
  the path; this is the one area where host firewall layout (Docker) can
  interfere, which is documented and surfaced by health checks.

## Persistence

SQLite (WAL) at `/var/lib/lncc/lncc.db`:

- `devices` – identity + admin metadata (trusted/blocked/allowed/label/notes)
- `traffic_minute`, `traffic_daily` – aggregates by interface/device
- `alerts`, `events`, `network_events` – security and audit history
- `counter_state` – last nft/interface counters for delta accounting
- `settings` – thresholds, allowlist mode, upstream-since, config hash

Raw data is kept 30 days, daily rollups 365 days (configurable). No payload,
credential or browsing data is ever stored.

## Frontend

Server-rendered Jinja shells with small vanilla JS modules per page. No build
step, no CDN, no external fonts – it works fully offline. The dark design
system lives in `web/static/css/app.css`. English and Persian dictionaries in
`web/i18n/`, injected once into the page; `dir=rtl` is set in Persian and the
layout uses logical CSS properties.

## Tests

`pytest` covers config validation, scrypt/session/CSRF, nft script generation
and injection rejection, counter parsing, hotspot detection and credential
storage, Hiddify subscription parsing and conflict refusal, database
aggregation, rate computation, helper operation validation and the HTTP API
(pages, RTL, auth, CSRF, non-local rejection, thresholds). Hardware-dependent
end-to-end paths are unit-tested with fakes and documented as unverifiable on
machines without the required hardware.
