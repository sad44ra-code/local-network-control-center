# Optional NetworkManager integration

These files are the integration used when the Wi-Fi hotspot is managed by
**NetworkManager** (instead of LNCC's own hostapd path) and the machine also
runs **Docker**.

They are optional and are **not** installed by `scripts/install.sh`.

| File | Installed to | Purpose |
|---|---|---|
| `50-lan-priority` | `/etc/NetworkManager/dispatcher.d/` | Ethernet-first, Wi-Fi-fallback, Ethernet-gated hotspot (single radio) |
| `60-lncc-hotspot-forward` | `/etc/NetworkManager/dispatcher.d/` | Re-applies Docker forwarding rules immediately on AP/upstream changes |
| `lncc-hotspot-forward` | `/usr/local/bin/` | Scoped `DOCKER-USER` accepts for hotspot ↔ upstream only |
| `lncc-lan-priority-tick` | `/usr/local/bin/` | Periodic reconciliation entry point |
| `lncc-lan-priority.service` / `.timer` | `/etc/systemd/system/` | Self-healing every 90 s |

## Why the Docker rules are needed

Docker sets the `FORWARD` policy to `drop`. Without scoped accepts in
`DOCKER-USER`, hotspot clients associate and get DHCP but have **no internet**.
The rules only match the AP interface and the upstream interface, are tagged
`lncc:nm-hotspot`, and are removed by `lncc-hotspot-forward remove`.

## Install

```bash
sudo install -m755 50-lan-priority 60-lncc-hotspot-forward /etc/NetworkManager/dispatcher.d/
sudo install -m755 lncc-hotspot-forward lncc-lan-priority-tick /usr/local/bin/
sudo install -m644 lncc-lan-priority.service lncc-lan-priority.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lncc-lan-priority.timer
```

Adjust the interface names (`wlp0s20u1`, `enp3s0`) and the Wi-Fi profiles
(`Svdra`, `Hotspot`) inside the scripts for your machine.

Manual override while testing:

```bash
sudo touch /run/nm-lan-priority.hold     # pause automatic switching
sudo rm /run/nm-lan-priority.hold        # resume
sudo lncc-hotspot-forward status         # show the Docker rules and counters
```
