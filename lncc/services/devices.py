"""Real device discovery from neighbor tables, DHCP leases and Wi-Fi stations.

Only data the network genuinely exposes is used.  No browser fingerprinting,
canvas tricks, OS guessing or location tracking is implemented.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..config import normalize_mac
from ..db import Database, utc_now
from ..system.netinfo import iface_kind, run_json
from .oui import OuiDatabase

DEFAULT_LEASE_FILES = (
    "/var/lib/lncc/dnsmasq.leases",
    "/var/lib/misc/dnsmasq.leases",
    "/var/lib/NetworkManager/dnsmasq-*.leases",
)

_ONLINE_STATES = {"REACHABLE", "DELAY", "PROBE", "PERMANENT"}


def neighbor_table() -> list[dict[str, Any]]:
    data = run_json(["ip", "-j", "neigh", "show"])
    if not data:
        return []
    entries = []
    for item in data:
        mac = item.get("lladdr")
        ip = item.get("dst")
        if not mac or not ip:
            continue
        try:
            mac = normalize_mac(mac)
        except ValueError:
            continue
        raw_state = item.get("state")
        if isinstance(raw_state, list):
            states = [str(s).upper() for s in raw_state]
        else:
            states = [str(raw_state or "").upper()]
        entries.append({
            "mac": mac,
            "ip": ip,
            "iface": item.get("dev"),
            "state": ",".join(s for s in states if s) or "NONE",
            "states": states,
            "family": "ipv6" if ":" in ip else "ipv4",
        })
    return entries


def dhcp_leases(paths: Iterable[str] = DEFAULT_LEASE_FILES) -> list[dict[str, Any]]:
    leases: list[dict[str, Any]] = []
    for pattern in paths:
        for path in sorted(Path("/").glob(pattern.lstrip("/"))):
            try:
                lines = path.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                parts = line.split()
                if len(parts) < 4:
                    continue
                try:
                    expiry = int(parts[0])
                    mac = normalize_mac(parts[1])
                except (ValueError, IndexError):
                    continue
                ip = parts[2]
                hostname = parts[3] if parts[3] != "*" else None
                if ip == "0.0.0.0":
                    continue
                leases.append({
                    "mac": mac, "ip": ip, "hostname": hostname,
                    "expires_at": expiry, "active": expiry == 0 or expiry > time.time(),
                    "source": str(path),
                })
    return leases


def parse_station_dump(text: str) -> dict[str, dict[str, Any]]:
    """Parse `iw dev <if> station dump` output into per-MAC dictionaries."""
    stations: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"Station ([0-9a-fA-F:]{17})", line)
        if m:
            try:
                mac = normalize_mac(m.group(1))
            except ValueError:
                current = None
                continue
            current = {}
            stations[mac] = current
            continue
        if current is None or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if key == "signal":
            m2 = re.match(r"(-?\d+)", value)
            if m2:
                current["signal_dbm"] = int(m2.group(1))
        elif key == "connected time":
            m2 = re.match(r"(\d+)", value)
            if m2:
                current["connected_seconds"] = int(m2.group(1))
        elif key == "rx bytes":
            m2 = re.match(r"(\d+)", value)
            if m2:
                current["rx_bytes"] = int(m2.group(1))
        elif key == "tx bytes":
            m2 = re.match(r"(\d+)", value)
            if m2:
                current["tx_bytes"] = int(m2.group(1))
        elif key == "tx bitrate":
            current["link_speed"] = value
        elif key == "rx bitrate":
            current.setdefault("link_speed", value)
    return stations


def station_dump(iface: str) -> dict[str, dict[str, Any]]:
    try:
        proc = subprocess.run(["iw", "dev", iface, "station", "dump"],
                              capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    return parse_station_dump(proc.stdout)


_hostname_cache: dict[str, tuple[float, str | None]] = {}
_HOSTNAME_TTL = 300.0


def reverse_hostname(ip: str, timeout: float = 1.0) -> str | None:
    now = time.monotonic()
    cached = _hostname_cache.get(ip)
    if cached and now - cached[0] < _HOSTNAME_TTL:
        return cached[1]
    name: str | None = None
    try:
        proc = subprocess.run(["getent", "hosts", ip], capture_output=True, text=True,
                              timeout=timeout, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            fields = proc.stdout.split()
            if len(fields) >= 2:
                name = fields[1]
    except (OSError, subprocess.TimeoutExpired):
        name = None
    _hostname_cache[ip] = (now, name)
    return name


def collect_live(
    db: Database,
    oui: OuiDatabase,
    *,
    stations: dict[str, dict[str, dict[str, Any]]] | None = None,
    lease_paths: Iterable[str] = DEFAULT_LEASE_FILES,
    leases: list[dict[str, Any]] | None = None,
    resolve_names: bool = True,
    device_counters: dict[str, dict[str, int]] | None = None,
) -> list[dict[str, Any]]:
    """Merge live sources with persisted metadata. All fields are real or null."""
    stations = stations or {}
    counters = device_counters or {}
    leases = leases if leases is not None else dhcp_leases(lease_paths)
    lease_by_mac = {lease["mac"]: lease for lease in leases if lease["active"]}
    station_by_mac: dict[str, dict[str, Any]] = {}
    station_iface: dict[str, str] = {}
    for iface, dump in stations.items():
        for mac, data in dump.items():
            station_by_mac[mac] = data
            station_iface[mac] = iface

    seen: dict[str, dict[str, Any]] = {}
    for entry in neighbor_table():
        mac = entry["mac"]
        if mac == "00:00:00:00:00:00" or mac in seen:
            continue
        iface = entry.get("iface") or ""
        # Only inventory LAN/AP-facing neighbors; bridge/loopback entries are
        # local containers or host addresses, not home-network devices.
        if iface and iface_kind(iface) in ("bridge", "loopback"):
            continue
        seen[mac] = {
            "mac": mac,
            "ip": entry["ip"],
            "iface": iface,
            "connection_type": iface_kind(iface) if iface else "unknown",
            "online": any(s in _ONLINE_STATES for s in entry["states"]) or mac in station_by_mac,
            "neighbor_state": entry["state"],
        }
    for mac, lease in lease_by_mac.items():
        if mac in seen:
            seen[mac].setdefault("ip", lease["ip"])
            continue
        seen[mac] = {
            "mac": mac, "ip": lease["ip"], "iface": None,
            "connection_type": "wifi" if station_by_mac else "lease",
            "online": mac in station_by_mac, "neighbor_state": None,
        }
    for mac, station in station_by_mac.items():
        item = seen.setdefault(mac, {
            "mac": mac, "ip": None, "iface": station_iface.get(mac),
            "connection_type": "wifi", "online": True, "neighbor_state": None,
        })
        item["online"] = True
        item.update({k: v for k, v in station.items() if k not in ("rx_bytes", "tx_bytes")})
        item["session_rx_bytes"] = station.get("rx_bytes")
        item["session_tx_bytes"] = station.get("tx_bytes")

    out: list[dict[str, Any]] = []
    for mac, live in seen.items():
        lease = lease_by_mac.get(mac)
        hostname = lease.get("hostname") if lease else None
        ip = live.get("ip") or (lease.get("ip") if lease else None)
        if not hostname and ip and resolve_names:
            hostname = reverse_hostname(ip)
        vendor = oui.describe(mac)
        newly = db.upsert_device(
            mac, ip=ip, hostname=hostname, vendor=vendor,
            connection_type=live.get("connection_type"),
            signal=live.get("signal_dbm"),
        )
        stored = db.get_device(mac) or {}
        counter = counters.get(mac, {})
        out.append({
            "mac": mac,
            "newly_discovered": newly,
            "ip": ip,
            "hostname": hostname,
            "vendor": vendor,
            "connection_type": live.get("connection_type"),
            "iface": live.get("iface"),
            "online": bool(live.get("online")),
            "neighbor_state": live.get("neighbor_state"),
            "first_seen": stored.get("first_seen"),
            "last_seen": stored.get("last_seen"),
            "connected_seconds": live.get("connected_seconds"),
            "signal_dbm": live.get("signal_dbm"),
            "link_speed": live.get("link_speed"),
            "session_rx_bytes": live.get("session_rx_bytes"),
            "session_tx_bytes": live.get("session_tx_bytes"),
            "rx_bytes": counter.get("rx_bytes"),
            "tx_bytes": counter.get("tx_bytes"),
            "trusted": bool(stored.get("trusted")),
            "blocked": bool(stored.get("blocked")),
            "allowed": bool(stored.get("allowed")),
            "label": stored.get("label") or "",
            "notes": stored.get("notes") or "",
        })
    out.sort(key=lambda d: (not d["online"], d.get("ip") or "~", d["mac"]))
    return out


def mark_seen(db: Database, mac: str) -> None:
    db.upsert_device(mac, ip=None)
    db.connection().execute("UPDATE devices SET last_seen=? WHERE mac=?", (utc_now(), mac))
