# Contributing to LNCC

Thanks for wanting to improve Local Network Control Center!

## Ground rules

- **Privacy first.** No packet capture, payload inspection, TLS interception,
  browser fingerprinting or tracking. Device data must come from what the
  network genuinely exposes.
- **No fabricated data.** If the system cannot provide a value, show
  "unavailable" - never a simulated number.
- **Least privilege.** The web app must stay unprivileged. New root operations
  belong in `lncc/helper/ops.py` with strict parameter validation.
- **Never log secrets.** PSKs, subscription URLs, tokens and password hashes
  must not appear in logs, errors or API responses.

## Development setup

```bash
git clone https://github.com/YOUR_USERNAME/local-network-control-center.git
cd local-network-control-center
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
```

Run the dashboard locally:

```bash
cp config/lncc.example.toml config/lncc.toml
# edit paths (use ./var/... instead of /var/...) and helper.socket_group
./scripts/dev-open.sh
```

The privileged helper is optional for UI work. Start it manually when needed:

```bash
sudo LNCC_CONFIG=$PWD/config/lncc.toml .venv/bin/python -m lncc.helper.server
```

## Tests

Every change to logic should come with a test. Hardware-dependent code
(hotspot, Hiddify) must be tested with fakes (`FakeRunner`, stub managers), never
by changing the real network in CI.

```bash
.venv/bin/python -m pytest -q
```

## Translations

UI strings live in `lncc/web/i18n/en.json` and `fa.json`. Keep both files in
sync, and keep technical terms (SSID, MAC, DHCP, VPN, nftables, Hiddify) in
English inside the Persian text where that is how people say them.

Persian text must remain valid in RTL layout; the CSS uses logical properties.

## Pull requests

1. Fork the repository and create a branch (`feat/...`, `fix/...`).
2. Keep changes focused and documented.
3. Add tests and update `CHANGELOG.md` under `[Unreleased]`.
4. Run the full test suite.
5. Open a PR using the template and describe the real behavior you verified.

## Reporting bugs

Use the GitHub issue template. Include:

- Arch/Omarchy/KDE version and kernel (`uname -r`)
- LNCC version
- What you expected vs what happened
- Relevant output of `journalctl -u lncc-helper -n 100` (redact sensitive data)
- Network hardware (`iw dev`, `nmcli device status`)

Security issues: **do not open a public issue**. See [SECURITY.md](../SECURITY.md).
