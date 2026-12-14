"""Real system network introspection (Linux, read-only).

Everything here reads the live system: sysfs, /proc and iproute2 JSON output.
No value is simulated.  When a capability is absent (for example no wireless
adapter) the functions return an empty value and callers must display
"unavailable" rather than inventing data.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SYS_NET = Path("/sys/class/net")


def run_json(argv: list[str], timeout: float = 5.0) -> Any:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def run(argv: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def read_text(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def is_wireless(name: str) -> bool:
    return (SYS_NET / name / "wireless").exists() or (SYS_NET / name / "phy80211").exists()


def iface_kind(name: str) -> str:
    if name == "lo":
        return "loopback"
    if is_wireless(name):
        return "wifi"
    if (SYS_NET / name / "bridge").exists():
        return "bridge"
    if name.startswith(("tun", "tap", "wg", "singbox", "vpn")):
        return "vpn"
    if (SYS_NET / name / "device").exists():
        return "ethernet"
    if (SYS_NET / name / "tun_flags").exists():
        return "vpn"
    return "virtual"


@dataclass
class Interface:
    name: str
    kind: str
    mac: str
    operstate: str
    mtu: int
    speed_mbps: int | None
    addresses: list[str] = field(default_factory=list)
    is_default: bool = False
    ssid: str | None = None
    channel: int | None = None
    frequency_mhz: int | None = None
    signal_dbm: int | None = None
    link_quality: int | None = None
    tx_bitrate: str | None = None
    driver: str | None = None

    @property
    def is_up(self) -> bool:
        return self.operstate.lower() in ("up", "unknown")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "kind": self.kind, "mac": self.mac,
            "operstate": self.operstate, "mtu": self.mtu,
            "speed_mbps": self.speed_mbps, "addresses": self.addresses,
            "is_default": self.is_default, "ssid": self.ssid,
            "channel": self.channel, "frequency_mhz": self.frequency_mhz,
            "signal_dbm": self.signal_dbm, "link_quality": self.link_quality,
            "tx_bitrate": self.tx_bitrate, "driver": self.driver,
        }


def _addresses() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    data = run_json(["ip", "-j", "addr", "show"])
    if data is None:
        return out
    for item in data:
        name = item.get("ifname")
        if not name:
            continue
        addrs = []
        for info in item.get("addr_info", []):
            local = info.get("local")
            if not local:
                continue
            prefix = info.get("prefixlen")
            if info.get("family") == "inet" or info.get("family") == "inet6" and info.get("scope") != "link":
                addrs.append(f"{local}/{prefix}" if prefix is not None else local)
        out[name] = addrs
    return out


def default_route_interfaces(include_ipv6: bool = False) -> list[str]:
    names: list[str] = []
    for argv in (["ip", "-j", "route", "show", "default"],
                 ["ip", "-j", "-6", "route", "show", "default"]):
        if argv[2] == "-6" and not include_ipv6:
            continue
        data = run_json(argv)
        if not data:
            continue
        for route in data:
            dev = route.get("dev")
            if dev and dev not in names:
                names.append(dev)
    return names


def default_gateway() -> str | None:
    data = run_json(["ip", "-j", "route", "show", "default"])
    if data:
        for route in data:
            gw = route.get("gateway")
            if gw:
                return gw
    return None


def wifi_link(name: str) -> dict[str, Any]:
    """Return SSID/channel/signal for a wireless interface, using iw if present."""
    info: dict[str, Any] = {}
    if not shutil.which("iw"):
        return info
    res = run(["iw", "dev", name, "link"])
    if res and res.returncode == 0:
        text = res.stdout
        m = re.search(r"SSID:\s*(.+)", text)
        if m:
            info["ssid"] = m.group(1).strip()
        m = re.search(r"freq:\s*(\d+)", text)
        if m:
            info["frequency_mhz"] = int(m.group(1))
        m = re.search(r"signal:\s*(-?\d+)", text)
        if m:
            info["signal_dbm"] = int(m.group(1))
        m = re.search(r"tx bitrate:\s*(.+)", text)
        if m:
            info["tx_bitrate"] = m.group(1).strip()
    res = run(["iw", "dev", name, "info"])
    if res and res.returncode == 0:
        m = re.search(r"channel\s+(\d+)", res.stdout)
        if m:
            info["channel"] = int(m.group(1))
    if "frequency_mhz" in info:
        freq = info["frequency_mhz"]
        if freq == 2484:
            info.setdefault("channel", 14)
        elif 2412 <= freq <= 2472:
            info.setdefault("channel", (freq - 2407) // 5)
        elif 5000 <= freq <= 5925:
            info.setdefault("channel", (freq - 5000) // 5)
    return info


def interfaces() -> list[Interface]:
    defaults = set(default_route_interfaces())
    addrs = _addresses()
    result: list[Interface] = []
    try:
        names = sorted(p.name for p in SYS_NET.iterdir())
    except OSError:
        return result
    for name in names:
        base = SYS_NET / name
        kind = iface_kind(name)
        speed_raw = read_text(base / "speed")
        try:
            speed = int(speed_raw) if speed_raw and int(speed_raw) > 0 else None
        except ValueError:
            speed = None
        driver = None
        dev_link = base / "device" / "driver"
        if dev_link.exists():
            driver = os.path.basename(os.path.realpath(dev_link))
        iface = Interface(
            name=name, kind=kind, mac=read_text(base / "address"),
            operstate=read_text(base / "operstate", "unknown"),
            mtu=int(read_text(base / "mtu", "0") or 0), speed_mbps=speed,
            addresses=addrs.get(name, []), is_default=name in defaults,
            driver=driver,
        )
        if kind == "wifi":
            info = wifi_link(name)
            iface.ssid = info.get("ssid")
            iface.channel = info.get("channel")
            iface.frequency_mhz = info.get("frequency_mhz")
            iface.signal_dbm = info.get("signal_dbm")
            iface.tx_bitrate = info.get("tx_bitrate")
            if iface.signal_dbm is not None:
                # Rough 0..100 indicator derived from dBm; clearly a derived value.
                iface.link_quality = max(0, min(100, 2 * (iface.signal_dbm + 100)))
        result.append(iface)
    return result


# ----------------------------------------------------------- AP capabilities
def wireless_phys() -> list[str]:
    try:
        return sorted(p.name for p in Path("/sys/class/ieee80211").iterdir())
    except OSError:
        return []


@dataclass
class ApCapability:
    phy: str
    interface: str
    supports_ap: bool
    supports_ap_sta: bool
    detail: str = ""


def ap_capabilities() -> list[ApCapability]:
    """Inspect nl80211 capabilities via `iw phy`. Empty when no Wi-Fi hardware."""
    caps: list[ApCapability] = []
    if not shutil.which("iw"):
        return caps
    iface_by_phy: dict[str, list[str]] = {}
    data = run(["iw", "dev"])
    if data and data.returncode == 0:
        current_phy = None
        for line in data.stdout.splitlines():
            m = re.match(r"phy#(\d+)", line.strip())
            if m:
                current_phy = f"phy{m.group(1)}"
            m = re.match(r"Interface (\S+)", line.strip())
            if m and current_phy:
                iface_by_phy.setdefault(current_phy, []).append(m.group(1))
    for phy in wireless_phys():
        res = run(["iw", "phy", phy, "info"], timeout=8)
        text = res.stdout if res and res.returncode == 0 else ""
        supports_ap = bool(re.search(r"^\s*\*\s*AP\s*$", text, re.MULTILINE))
        supports_ap_sta = False
        for line in text.splitlines():
            if "#{" in line and "AP" in line and "managed" in line:
                # Example: #{ AP, mesh point } <= 1, #{ managed } <= 1
                ap_limit = re.search(r"AP[^}]*}\s*<=\s*(\d+)", line)
                sta_limit = re.search(r"managed[^}]*}\s*<=\s*(\d+)", line)
                if ap_limit and sta_limit and int(ap_limit.group(1)) >= 1 and int(sta_limit.group(1)) >= 1:
                    supports_ap_sta = True
        for iface in iface_by_phy.get(phy, []) or ["(none)"]:
            caps.append(ApCapability(
                phy=phy, interface=iface, supports_ap=supports_ap,
                supports_ap_sta=supports_ap_sta,
                detail="AP mode supported" if supports_ap else "AP mode not advertised",
            ))
    return caps


def rfkill_wifi_blocked() -> bool | None:
    if not shutil.which("rfkill"):
        return None
    res = run(["rfkill", "list", "wifi"])
    if not res or res.returncode != 0:
        return None
    return "Soft blocked: yes" in res.stdout or "Hard blocked: yes" in res.stdout


# ------------------------------------------------------------ /proc counters
@dataclass
class IfaceCounters:
    rx_bytes: int = 0
    tx_bytes: int = 0
    rx_packets: int = 0
    tx_packets: int = 0
    rx_errors: int = 0
    tx_errors: int = 0
    rx_dropped: int = 0
    tx_dropped: int = 0


def read_counters() -> dict[str, IfaceCounters]:
    out: dict[str, IfaceCounters] = {}
    try:
        lines = Path("/proc/net/dev").read_text().splitlines()[2:]
    except OSError:
        return out
    for line in lines:
        if ":" not in line:
            continue
        name, data = line.split(":", 1)
        fields = data.split()
        if len(fields) < 16:
            continue
        out[name.strip()] = IfaceCounters(
            rx_bytes=int(fields[0]), rx_packets=int(fields[1]), rx_errors=int(fields[2]),
            rx_dropped=int(fields[3]), tx_bytes=int(fields[8]), tx_packets=int(fields[9]),
            tx_errors=int(fields[10]), tx_dropped=int(fields[11]),
        )
    return out


def system_uptime_seconds() -> float:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def boot_time() -> int:
    return int(time.time() - system_uptime_seconds())


# ------------------------------------------------------------ reachability
def tcp_latency_ms(host: str = "1.1.1.1", port: int = 443, timeout: float = 2.0) -> float | None:
    """Measure real TCP connect latency without requiring ICMP privileges."""
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return round((time.monotonic() - start) * 1000, 1)
    except OSError:
        return None


def hostname() -> str:
    return socket.gethostname()


def kernel_version() -> str:
    return read_text("/proc/sys/kernel/osrelease", "unknown")


def boot_id() -> str:
    return read_text("/proc/sys/kernel/random/boot_id", "unknown")


def ip_forward_enabled() -> bool:
    return read_text("/proc/sys/net/ipv4/ip_forward", "0") == "1"
