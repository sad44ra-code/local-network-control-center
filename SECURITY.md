# Security

## Threat model

LNCC is a **local** administration tool for a single-operator home network.

In scope:

- Malicious web content in another browser tab trying to drive LNCC (CSRF).
- A local unprivileged process trying to abuse the privileged helper.
- Command injection through SSID, hostname, notes, MAC/IP lists or API input.
- Accidental exposure of the dashboard beyond loopback.
- Secret leakage into logs, the database or the Git repository.
- An attacker on the hotspot/LAN trying to reach the dashboard or other clients.

Out of scope (documented honestly):

- An attacker with root on the server.
- Compromised browsers or malicious extensions.
- Full anonymity against a network observer; bypass mode is only as good as the
  Hiddify/VPN configuration.
- MAC-based access control bypass by randomized MAC addresses.

## Controls

### Network exposure

- Default bind: `127.0.0.1` only.
- Non-loopback bind is **refused** unless an admin password hash is set.
- Even then, clients must match `server.allowed_management_cidrs`; loopback is
  always allowed.
- `X-Forwarded-For` is not trusted (`proxy_headers=False`).
- For remote use, prefer an SSH tunnel. Any non-loopback HTTP exposure should
  sit behind a TLS reverse proxy.

### Authentication and sessions

- Optional single admin password, hashed with scrypt (N=32768, r=8, p=1,
  128 MiB maxmem, random 16-byte salt, constant-time compare).
- HMAC-SHA256 signed stateless session cookie (`HttpOnly`, `SameSite=Strict`,
  expiry). The signing secret is generated with 32 random bytes, mode 0600.
- Login rate limiting per client IP.
- No default password; no password is ever logged.

### CSRF

- Mutating API requests require `X-CSRF-Token` matching the session token.
- The login form uses a double-submit cookie token.
- Same-origin checks are applied when the browser sends an `Origin` header.

### Command execution

- The web process never spawns commands.
- The helper executes argv arrays without a shell.
- Interface names, MAC addresses, IPs, SSIDs and passwords are validated before
  use. nftables rules are generated from validated values, never concatenated
  from raw input.
- Hiddify/other binaries are only started from configured absolute paths or
  `PATH` lookup; no user-supplied command is executed.

### Privilege separation

- `lncc-web.service` runs as the desktop user with `NoNewPrivileges`,
  `ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp`.
- `lncc-helper.service` is the only root component; it exposes an allowlist of
  operations over a Unix socket, checks peer UID via `SO_PEERCRED`, limits
  concurrency and caps message size.

### Firewall isolation

- All LNCC rules live in the dedicated `inet lncc` table.
- Docker's `DOCKER-USER` chain receives only two tagged ACCEPT rules for the AP
  interface, removed on stop. Other tables/chains are never flushed.
- Blocking is enforced by nftables and (on the AP) complemented by hostapd
  station visibility. **MAC blocking is not 100% reliable** because modern
  phones can randomize MAC addresses; the UI states this explicitly.

### Privacy

- No packet capture, no payload inspection, no TLS interception, no proxy
  certificates, no browser fingerprinting, canvas tricks, battery or location
  APIs.
- Only counters and metadata the network already exposes are stored.
- Hostname resolution is limited to DHCP leases and bounded reverse DNS.
- Optional captive portal details from devices are not implemented by default.
- No telemetry, analytics or external asset loading in the UI.

### Secrets

- Hotspot PSK: `/etc/lncc/hotspot/psk` (0600, root).
- Hiddify subscription/config: `/etc/lncc/hiddify` (0700, mode 0600 files).
- Session secret: `/var/lib/lncc/session-secret` (0600).
- Admin password hash: `/etc/lncc/lncc.toml` (0640 root:socket-group).
- `.gitignore` excludes local config, databases, logs and secrets.
- Logs contain operation names and error codes only.

## Known limitations

- The dashboard is HTTP on loopback; there is no built-in TLS. Remote use must
  go through SSH or a TLS proxy.
- The helper is root and can run hostapd/dnsmasq/Hiddify; its safety relies on
  the allowlist and validators, which are unit-tested but cannot replace a full
  review of those third-party daemons.
- Hiddify CLI and the desktop app both use hardcoded local ports in some builds;
  LNCC refuses to start on conflict instead of killing the app.
- Docker's FORWARD policy can interfere with router-mode VPNs; LNCC minimizes
  but cannot eliminate that interaction.
- Wi-Fi hardware support depends on drivers and regulatory settings.
- MAC allowlisting is bypassable by MAC spoofing. Use WPA3/WPA2 passwords as the
  primary access control.

## Hardening checklist

- [ ] Set an admin password if the dashboard is ever reachable beyond loopback.
- [ ] Keep `bind = "127.0.0.1"` unless you have a specific need.
- [ ] Restrict `allowed_management_cidrs` to a trusted network.
- [ ] Use WPA2/WPA3 with a strong generated PSK; rotate it if shared.
- [ ] Review unknown devices and mark trusted ones.
- [ ] Keep Arch, hostapd, dnsmasq, Hiddify and the kernel updated.
- [ ] Back up `/etc/lncc` and `/var/lib/lncc/lncc.db` before upgrades.
- [ ] Never commit `config/lncc.toml`.

## Reporting a vulnerability

Open a private security advisory in the repository (or contact the maintainer
directly) with reproduction steps and affected versions. Please do not publish
exploit details before a fix is available.
