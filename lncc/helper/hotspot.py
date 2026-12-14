"""Wi-Fi access point lifecycle (hostapd + dnsmasq + firewall).

Runs only inside the privileged helper.  Hardware is inspected at runtime; if
the machine has no AP-capable wireless adapter the manager reports that
honestly instead of pretending the hotspot works.

Safety:
  * only the configured/auto-detected AP interface is touched
  * NetworkManager management is toggled at runtime and restored on stop
  * ip_forward is restored only if LNCC changed it
  * the dedicated `inet lncc` nft table is the only firewall state removed
"""

from __future__ import annotations

import fcntl
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import string
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..config import Config
from ..system import netinfo
from .nftables import FirewallManager, FirewallSync
from .runner import SubprocessRunner

PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*()-_=+"


class HotspotError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def generate_password(length: int = 20) -> str:
    """Cryptographically secure Wi-Fi password with all character classes."""
    length = max(8, min(63, int(length)))
    while True:
        candidate = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))
        if (any(c.islower() for c in candidate) and any(c.isupper() for c in candidate)
                and any(c.isdigit() for c in candidate)
                and any(c in "!@#$%^&*()-_=+" for c in candidate)):
            return candidate


def validate_psk(password: str) -> str:
    if not isinstance(password, str) or not 8 <= len(password) <= 63:
        raise HotspotError("invalid_password", "Wi-Fi password must be 8..63 characters")
    if any(ord(c) < 32 or ord(c) > 126 for c in password):
        raise HotspotError("invalid_password", "Wi-Fi password must be printable ASCII")
    return password


def qr_payload(ssid: str, password: str, security: str, hidden: bool = False) -> str:
    def esc(value: str) -> str:
        return re.sub(r"([\\;,:])", r"\\\1", value)
    wifi_type = "SAE" if security == "wpa3" else "WPA"
    return f"WIFI:T:{wifi_type};S:{esc(ssid)};P:{esc(password)};H:{'true' if hidden else 'false'};;"


@dataclass
class HotspotState:
    running: bool = False
    desired_running: bool = False
    interface: str | None = None
    upstream_interface: str | None = None
    ssid: str | None = None
    security: str | None = None
    channel: int | None = None
    started_at: int | None = None
    hostapd_pid: int | None = None
    dnsmasq_pid: int | None = None
    nm_managed_before: bool | None = None
    ip_forward_changed: bool = False
    address_added: bool = False
    saved_addresses: list[dict[str, Any]] = field(default_factory=list)
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HotspotState:
        fields = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in fields})


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _pid_cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


class HotspotManager:
    def __init__(
        self,
        config: Config,
        runner: SubprocessRunner | None = None,
        firewall: FirewallManager | None = None,
        *,
        state_dir: Path | None = None,
        runtime_dir: Path | None = None,
        hotspot_dir: Path | None = None,
        backup_dir: Path | None = None,
        interfaces_fn: Callable[[], list[netinfo.Interface]] = netinfo.interfaces,
        ap_caps_fn: Callable[[], list[netinfo.ApCapability]] = netinfo.ap_capabilities,
        which_fn: Callable[[str], str | None] = shutil.which,
        clock: Callable[[], float] = time.time,
    ):
        self.config = config
        self.runner = runner or SubprocessRunner()
        self.firewall = firewall or FirewallManager(self.runner)
        self.state_dir = Path(state_dir or config.paths.state_dir)
        self.runtime_dir = Path(runtime_dir or self.state_dir / "run")
        self.hotspot_dir = Path(hotspot_dir or config.paths.hotspot_dir)
        self.backup_dir = Path(backup_dir or config.paths.backup_dir)
        self.interfaces_fn = interfaces_fn
        self.ap_caps_fn = ap_caps_fn
        self.which = which_fn
        self.clock = clock
        self.state_file = self.state_dir / "hotspot.json"
        self.settings_file = self.hotspot_dir / "settings.json"
        self.psk_file = self.hotspot_dir / "psk"
        self.hostapd_conf = self.hotspot_dir / "hostapd.conf"
        self.dnsmasq_conf = self.hotspot_dir / "dnsmasq.conf"
        self.lease_file = self.state_dir / "dnsmasq.leases"
        self.hostapd_pidfile = self.runtime_dir / "hostapd.pid"
        self.dnsmasq_pidfile = self.runtime_dir / "dnsmasq.pid"
        self.lock_file = self.runtime_dir / "hotspot.lock"
        self.manual_hold = Path("/run/nm-lan-priority.hold")

    # ------------------------------------------------------------- utilities
    def _ensure_dirs(self) -> None:
        for path in (self.state_dir, self.runtime_dir, self.hotspot_dir, self.backup_dir):
            path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.hotspot_dir, 0o750)
            os.chmod(self.runtime_dir, 0o750)
        except OSError:
            pass

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self._ensure_dirs()
        with open(self.lock_file, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _read_json(self, path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_json(self, path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, mode)

    def _write_text(self, path: Path, text: str, mode: int = 0o600) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, mode)

    def load_state(self) -> HotspotState:
        return HotspotState.from_dict(self._read_json(self.state_file))

    def _save_state(self, state: HotspotState) -> None:
        self._write_json(self.state_file, state.to_dict(), 0o600)

    def _settings(self) -> dict[str, Any]:
        data = self._read_json(self.settings_file)
        return {
            "ssid": data.get("ssid", self.config.hotspot.ssid),
            "security": data.get("security", self.config.hotspot.security),
            "channel": int(data.get("channel", self.config.hotspot.channel)),
            "hidden": bool(data.get("hidden", self.config.hotspot.hidden)),
            "desired_running": bool(data.get("desired_running", False)),
        }

    def _save_settings(self, settings: dict[str, Any]) -> None:
        self._write_json(self.settings_file, {**settings, "updated_at": int(self.clock())}, 0o640)

    # ------------------------------------------------------------- detection
    def detect_ap_interface(self) -> str:
        ifaces = self.interfaces_fn()
        wifi = [i for i in ifaces if i.kind == "wifi" and i.name != "lo"]
        if not wifi:
            raise HotspotError(
                "no_wireless_adapter",
                "No Wi-Fi adapter was detected. A wireless adapter that supports AP mode "
                "is required to run a hotspot; this machine only has Ethernet.",
            )
        caps = self.ap_caps_fn()
        configured = self.config.hotspot.interface
        if configured != "auto":
            names = {i.name for i in wifi}
            if configured not in names:
                raise HotspotError("invalid_interface", f"{configured} is not a wireless interface on this machine")
            if not any(c.interface == configured and c.supports_ap for c in caps):
                raise HotspotError(
                    "ap_not_supported",
                    f"{configured} does not advertise AP mode support (or 'iw' is unavailable to verify it).",
                )
            return configured
        for iface in wifi:
            if any(c.interface == iface.name and c.supports_ap for c in caps):
                return iface.name
        if not self.which("iw"):
            raise HotspotError(
                "cannot_verify_ap",
                "A wireless adapter exists but 'iw' is not installed, so AP-mode support "
                "cannot be verified. Install 'iw' (pacman -S iw) and retry.",
            )
        raise HotspotError(
            "ap_not_supported",
            "The wireless adapter does not support AP mode. Use an adapter that supports "
            "master/AP mode, or use an external access point.",
        )

    def detect_upstream(self) -> str:
        configured = self.config.hotspot.upstream_interface
        if configured != "auto":
            return configured
        defaults = netinfo.default_route_interfaces()
        if not defaults:
            raise HotspotError("no_upstream", "No default route found - the server has no internet connection to share.")
        for name in defaults:
            if netinfo.iface_kind(name) != "vpn":
                return name
        return defaults[0]

    def _check_simultaneous(self, ap_iface: str, upstream: str) -> None:
        if netinfo.iface_kind(upstream) != "wifi":
            return
        caps = self.ap_caps_fn()
        ap_cap = next((c for c in caps if c.interface == ap_iface), None)
        if ap_cap and not ap_cap.supports_ap_sta:
            raise HotspotError(
                "single_adapter_no_ap_sta",
                "The upstream internet connection uses Wi-Fi on the same adapter and this "
                "adapter does not support simultaneous AP + station mode. A second Wi-Fi "
                "adapter (or Ethernet upstream) is required - one adapter cannot reliably "
                "receive internet and broadcast a hotspot at the same time.",
            )

    def availability(self) -> dict[str, Any]:
        try:
            ifaces = self.interfaces_fn()
            wifi = [i.name for i in ifaces if i.kind == "wifi"]
            caps = self.ap_caps_fn()
            ap_ifaces = [c.interface for c in caps if c.supports_ap]
            if not wifi:
                return {"available": False, "reason": "no_wireless_adapter",
                        "detail": "No Wi-Fi adapter detected; hotspot features need AP-capable hardware.",
                        "wifi_interfaces": [], "ap_capable": []}
            if not ap_ifaces:
                if not self.which("iw"):
                    return {"available": False, "reason": "cannot_verify_ap",
                            "detail": "Wireless hardware present but 'iw' is not installed, so AP-mode support cannot be verified.",
                            "wifi_interfaces": wifi, "ap_capable": []}
                return {"available": False, "reason": "ap_not_supported",
                        "detail": "Wireless hardware present but no AP-mode capability was advertised.",
                        "wifi_interfaces": wifi, "ap_capable": []}
            return {"available": True, "reason": None, "detail": "",
                    "wifi_interfaces": wifi, "ap_capable": ap_ifaces}
        except Exception as exc:  # never let detection break the dashboard
            return {"available": False, "reason": "detection_failed", "detail": str(exc),
                    "wifi_interfaces": [], "ap_capable": []}

    # ---------------------------------------------------------------- config
    def get_psk(self) -> str:
        self._ensure_dirs()
        psk = self._peek_psk()
        if psk:
            if not self.psk_file.exists():
                self._write_text(self.psk_file, psk + "\n", 0o600)
            return psk
        psk = generate_password(self.config.hotspot.password_length)
        self._write_text(self.psk_file, psk + "\n", 0o600)
        return psk

    def _peek_psk(self) -> str | None:
        try:
            psk = self.psk_file.read_text().strip()
            if psk:
                return psk
        except OSError:
            pass
        return self.config.hotspot.password or None

    def _address_cidr(self) -> str:
        prefix = ipaddress.ip_network(self.config.hotspot.subnet, strict=False).prefixlen
        return f"{self.config.hotspot.gateway}/{prefix}"

    def public_config(self) -> dict[str, Any]:
        nm = self.detect_nm_wifi()
        if nm and nm.get("mode") == "AP":
            psk = self._nm_psk(nm["connection"])
            return {
                "ssid": nm.get("ssid") or self._settings()["ssid"],
                "security": nm.get("security") or "wpa2",
                "channel": nm.get("channel") or 0,
                "hidden": False,
                "desired_running": True,
                "password_set": bool(psk),
                "password_length": len(psk or ""),
                "password_min_length": 8,
                "qr_available": True,
                "external": True,
                "nm_connection": nm["connection"],
            }
        settings = self._settings()
        psk = self._peek_psk()
        return {
            "ssid": settings["ssid"],
            "security": settings["security"],
            "channel": settings["channel"],
            "hidden": settings["hidden"],
            "desired_running": settings["desired_running"],
            "password_set": bool(psk),
            "password_length": len(psk) if psk else 0,
            "password_min_length": 8,
            "qr_available": True,
        }

    def _nm_psk(self, connection: str) -> str | None:
        """Read the PSK of an NM hotspot profile (helper runs as root).

        The value is only used to render a QR code; it is never logged or
        returned as plaintext by the API.
        """
        for key in ("802-11-wireless-security.psk", "802-11-wireless-security.sae-password"):
            res = self.runner.run(
                ["nmcli", "-s", "-g", key, "connection", "show", connection], timeout=5
            )
            if res.ok and res.stdout.strip():
                value = res.stdout.strip()
                if all(32 <= ord(c) <= 126 for c in value):
                    return value
        return None

    def qr_payload(self) -> dict[str, Any]:
        state = self.load_state()
        owns_radio = state.running and _pid_alive(state.hostapd_pid)
        if not owns_radio:
            nm = self.detect_nm_wifi()
            if nm and nm.get("mode") == "AP":
                psk = self._nm_psk(nm["connection"])
                if not psk:
                    raise HotspotError(
                        "psk_unavailable",
                        "Could not read the NetworkManager hotspot password for the QR code.",
                    )
                ssid = nm.get("ssid") or self._settings()["ssid"]
                security = nm.get("security") or "wpa2"
                return {"payload": qr_payload(ssid, psk, security, False),
                        "ssid": ssid, "security": security, "external": True}
        settings = self._settings()
        return {"payload": qr_payload(settings["ssid"], self.get_psk(), settings["security"], settings["hidden"]),
                "ssid": settings["ssid"], "security": settings["security"], "external": False}

    def configure(self, *, ssid: str | None = None, security: str | None = None,
                  channel: int | None = None, hidden: bool | None = None) -> dict[str, Any]:
        restart = False
        with self._lock():
            settings = self._settings()
            if ssid is not None:
                ssid = ssid.strip()
                if not 1 <= len(ssid) <= 32:
                    raise HotspotError("invalid_ssid", "SSID must be 1..32 characters")
                if ssid != settings["ssid"]:
                    settings["ssid"] = ssid
                    restart = True
            if security is not None:
                if security not in ("wpa2", "wpa3", "wpa2-wpa3"):
                    raise HotspotError("invalid_security", "security must be wpa2, wpa3 or wpa2-wpa3")
                if security != settings["security"]:
                    settings["security"] = security
                    restart = True
            if channel is not None:
                if not 0 <= int(channel) <= 196:
                    raise HotspotError("invalid_channel", "channel out of range")
                if int(channel) != settings["channel"]:
                    settings["channel"] = int(channel)
                    restart = True
            if hidden is not None and bool(hidden) != settings["hidden"]:
                settings["hidden"] = bool(hidden)
                restart = True
            self._save_settings(settings)
            state = self.load_state()
            result = self.public_config()
        # Restart outside the lock: stop()/start() acquire it themselves.
        if restart and state.running:
            self.stop()
            self.start()
        return result

    def set_password(self, password: str | None = None, length: int | None = None) -> dict[str, Any]:
        with self._lock():
            if password is None:
                password = generate_password(length if length is not None else self.config.hotspot.password_length)
            password = validate_psk(password)
            self._write_text(self.psk_file, password + "\n", 0o600)
            state = self.load_state()
            if state.running:
                self._restart_hostapd(state)
            return {**self.public_config(), "password": password}

    # ------------------------------------------------------------ generation
    def _hostapd_config(self, iface: str, settings: dict[str, Any], psk: str) -> str:
        channel = settings["channel"] or 6
        hw_mode = "a" if channel > 14 else "g"
        security = settings["security"]
        lines = [
            f"interface={iface}",
            "driver=nl80211",
            f"ssid={settings['ssid']}",
            f"hw_mode={hw_mode}",
            f"channel={channel}",
            "ieee80211n=1",
            "wmm_enabled=1",
            f"country_code={self.config.hotspot.country_code}",
            "ieee80211d=1",
            "auth_algs=1",
            "ignore_broadcast_ssid=" + ("1" if settings["hidden"] else "0"),
            f"ctrl_interface={self.runtime_dir / 'hostapd'}",
            "ctrl_interface_group=0",
        ]
        if security in ("wpa2", "wpa2-wpa3"):
            lines += ["wpa=2", f"wpa_passphrase={psk}", "wpa_key_mgmt=WPA-PSK", "rsn_pairwise=CCMP"]
        if security in ("wpa3", "wpa2-wpa3"):
            if security == "wpa3":
                lines += ["wpa=2", "wpa_key_mgmt=SAE", f"sae_password={psk}",
                          "ieee80211w=2"]
            else:
                lines += ["wpa_key_mgmt=WPA-PSK SAE", f"sae_password={psk}", "ieee80211w=1"]
        lines.append("")
        return "\n".join(lines)

    def _upstream_dns(self) -> list[str]:
        servers: list[str] = []
        try:
            for line in Path("/etc/resolv.conf").read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "nameserver":
                    server = parts[1]
                    if server not in servers:
                        servers.append(server)
        except OSError:
            pass
        return servers[:3] or ["1.1.1.1"]

    def _dnsmasq_config(self, iface: str) -> str:
        h = self.config.hotspot
        netmask = str(ipaddress.ip_network(h.subnet, strict=False).netmask)
        lines = [
            f"interface={iface}",
            "bind-dynamic",
            "domain-needed",
            "bogus-priv",
            "dhcp-authoritative",
            f"dhcp-range={h.dhcp_start},{h.dhcp_end},{netmask},{h.lease_time}",
            f"dhcp-option=3,{h.gateway}",
            f"dhcp-option=6,{h.gateway}",
            f"dhcp-leasefile={self.lease_file}",
            f"pid-file={self.dnsmasq_pidfile}",
            "no-hosts",
            "log-queries=no",
            "quiet-dhcp",
        ]
        for server in self._upstream_dns():
            lines.append(f"server={server}")
        lines.append("")
        return "\n".join(lines)

    # ---------------------------------------------------------------- start
    def start(self, *, bypass_active: bool = False) -> dict[str, Any]:
        with self._lock():
            state = self.load_state()
            if state.running and _pid_alive(state.hostapd_pid):
                settings = self._settings()
                settings["desired_running"] = True
                self._save_settings(settings)
                return self.status(include_secret=False)
            if state.hostapd_pid and not _pid_alive(state.hostapd_pid):
                # Clean up leftovers of an unclean shutdown before starting.
                self._rollback_start(state)
            nm_wifi = self.detect_nm_wifi()
            if nm_wifi and nm_wifi.get("mode") == "AP":
                raise HotspotError(
                    "external_ap_active",
                    f"NetworkManager is already running a Wi-Fi hotspot "
                    f"('{nm_wifi['connection']}' on {nm_wifi['interface']}). "
                    "LNCC will not fight it for the radio. Manage it from the KDE "
                    "network applet, or stop that connection first.",
                )
            if nm_wifi and nm_wifi.get("mode") == "client":
                raise HotspotError(
                    "nm_client_active",
                    f"NetworkManager is using {nm_wifi['interface']} as a Wi-Fi client "
                    f"('{nm_wifi['connection']}'). LNCC's hotspot cannot share the same radio. "
                    "Disconnect it in the KDE applet (or let the LAN-first dispatcher switch "
                    "modes) before starting LNCC's hotspot.",
                )
            if not self.which("hostapd"):
                raise HotspotError("missing_hostapd", "hostapd is not installed (pacman -S hostapd)")
            if not self.which("dnsmasq"):
                raise HotspotError("missing_dnsmasq", "dnsmasq is not installed (pacman -S dnsmasq)")
            self._ensure_dirs()
            iface = self.detect_ap_interface()
            upstream = self.detect_upstream()
            self._check_simultaneous(iface, upstream)
            rfkill = netinfo.rfkill_wifi_blocked()
            if rfkill:
                raise HotspotError(
                    "rfkill_blocked",
                    "Wi-Fi is blocked by rfkill. Run 'rfkill unblock wifi' (or use the hardware switch) and retry.",
                )

            settings = self._settings()
            settings["desired_running"] = True
            self._save_settings(settings)
            had_psk = self.psk_file_stat_ok()
            psk = self.get_psk()
            generated_password = None if had_psk or self.config.hotspot.password else psk

            backup = self._backup_configs()
            state = HotspotState(
                running=False, desired_running=True, interface=iface, upstream_interface=upstream,
                ssid=settings["ssid"], security=settings["security"], channel=settings["channel"] or 6,
                started_at=int(self.clock()),
            )
            try:
                state.saved_addresses = self._save_addresses(iface)
                state.nm_managed_before = self._nm_managed(iface)
                if state.nm_managed_before:
                    self.runner.run(["nmcli", "device", "set", iface, "managed", "no"], timeout=10)
                    time.sleep(0.5)
                self.runner.run(["ip", "link", "set", iface, "down"], timeout=5)
                self.runner.run(["ip", "addr", "flush", "dev", iface], timeout=5)
                prefix = ipaddress.ip_network(self.config.hotspot.subnet, strict=False).prefixlen
                res = self.runner.run(["ip", "addr", "add", f"{self.config.hotspot.gateway}/{prefix}", "dev", iface], timeout=5)
                if not res.ok:
                    raise HotspotError("ip_failed", f"could not assign hotspot address: {res.stderr.strip()}")
                state.address_added = True
                self.runner.run(["ip", "link", "set", iface, "up"], timeout=5)

                self._write_text(self.hostapd_conf, self._hostapd_config(iface, settings, psk), 0o600)
                self._write_text(self.dnsmasq_conf, self._dnsmasq_config(iface), 0o644)

                hp = self.runner.run(["hostapd", "-B", "-P", str(self.hostapd_pidfile), str(self.hostapd_conf)], timeout=20)
                if not hp.ok:
                    raise HotspotError("hostapd_failed", f"hostapd failed to start: {(hp.stderr or hp.stdout).strip()}")
                time.sleep(1.0)
                state.hostapd_pid = self._read_pid(self.hostapd_pidfile)
                if not _pid_alive(state.hostapd_pid):
                    raise HotspotError("hostapd_failed", "hostapd exited immediately; check 'journalctl -u lncc-helper' or run hostapd manually")

                dp = self.runner.run(["dnsmasq", f"--conf-file={self.dnsmasq_conf}"], timeout=15)
                if not dp.ok:
                    raise HotspotError("dnsmasq_failed", f"dnsmasq failed to start: {(dp.stderr or dp.stdout).strip()}")
                time.sleep(0.5)
                state.dnsmasq_pid = self._read_pid(self.dnsmasq_pidfile)
                if not _pid_alive(state.dnsmasq_pid):
                    raise HotspotError("dnsmasq_failed", "dnsmasq exited immediately")

                if netinfo.read_text("/proc/sys/net/ipv4/ip_forward", "0") != "1":
                    if self.runner.run(["sysctl", "-w", "net.ipv4.ip_forward=1"], timeout=5).ok:
                        state.ip_forward_changed = True
                state.running = True
                state.last_error = None
                self._save_state(state)
                self.apply_firewall(bypass_active=bypass_active)
            except Exception as exc:
                state.last_error = str(exc)
                self._save_state(state)
                self._rollback_start(state)
                failed = self._settings()
                failed["desired_running"] = False
                self._save_settings(failed)
                if isinstance(exc, HotspotError):
                    raise
                raise HotspotError("start_failed", str(exc)) from exc
            result = self.status(include_secret=False)
            if generated_password:
                result["generated_password"] = generated_password
            result["backup_dir"] = backup
            return result

    def psk_file_stat_ok(self) -> bool:
        try:
            return bool(self.psk_file.read_text().strip())
        except OSError:
            return False

    def _backup_configs(self) -> str | None:
        if not (self.hostapd_conf.exists() or self.dnsmasq_conf.exists() or self.settings_file.exists()):
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = self.backup_dir / stamp
        dest.mkdir(parents=True, exist_ok=True)
        for src in (self.hostapd_conf, self.dnsmasq_conf, self.settings_file, self.psk_file):
            if src.exists():
                shutil.copy2(src, dest / src.name)
        return str(dest)

    def _save_addresses(self, iface: str) -> list[dict[str, Any]]:
        data = netinfo.run_json(["ip", "-j", "addr", "show", "dev", iface])
        saved = []
        if isinstance(data, list):
            for item in data:
                for info in item.get("addr_info", []):
                    saved.append({"family": info.get("family"), "local": info.get("local"),
                                  "prefixlen": info.get("prefixlen"), "scope": info.get("scope")})
        return saved

    def _restore_addresses(self, iface: str, saved: list[dict[str, Any]]) -> None:
        for item in saved:
            local, prefix = item.get("local"), item.get("prefixlen")
            if not local or prefix is None:
                continue
            if local == self.config.hotspot.gateway:
                continue
            self.runner.run(["ip", "addr", "add", f"{local}/{prefix}", "dev", iface,
                             "scope", item.get("scope") or "global"], timeout=5)

    def _nm_managed(self, iface: str) -> bool:
        if not self.which("nmcli"):
            return False
        res = self.runner.run(["nmcli", "-t", "-f", "DEVICE,STATE", "device", "status"], timeout=10)
        if not res.ok:
            return False
        for line in res.stdout.splitlines():
            if ":" not in line:
                continue
            dev, state = line.split(":", 1)
            if dev == iface:
                return state != "unmanaged"
        return False

    def _read_pid(self, pidfile: Path) -> int | None:
        try:
            return int(pidfile.read_text().strip())
        except (OSError, ValueError):
            return None

    def _rollback_start(self, state: HotspotState) -> None:
        self._kill_pid(state.dnsmasq_pid, "dnsmasq")
        self._kill_pid(state.hostapd_pid, "hostapd")
        if state.interface:
            if state.address_added:
                self.runner.run(["ip", "addr", "del", self._address_cidr(), "dev", state.interface], timeout=5)
                self._restore_addresses(state.interface, state.saved_addresses)
            if state.nm_managed_before:
                self.runner.run(["nmcli", "device", "set", state.interface, "managed", "yes"], timeout=10)
        if state.ip_forward_changed:
            self.runner.run(["sysctl", "-w", "net.ipv4.ip_forward=0"], timeout=5)
        try:
            self.firewall.remove()
        except Exception:
            pass
        state.running = False
        self._save_state(state)

    def _kill_pid(self, pid: int | None, expected: str) -> None:
        if not pid or not _pid_alive(pid):
            return
        cmdline = _pid_cmdline(pid)
        if expected not in cmdline:
            return  # never kill an unrelated process
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if not _pid_alive(pid):
                return
            time.sleep(0.2)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    # ----------------------------------------------------------------- stop
    def stop(self) -> dict[str, Any]:
        with self._lock():
            state = self.load_state()
            settings = self._settings()
            settings["desired_running"] = False
            self._save_settings(settings)
            self._kill_pid(state.dnsmasq_pid, "dnsmasq")
            self._kill_pid(state.hostapd_pid, "hostapd")
            try:
                self.firewall.remove()
            except Exception as exc:
                state.last_error = f"firewall cleanup: {exc}"
            if state.interface:
                if state.address_added:
                    self.runner.run(["ip", "addr", "del", self._address_cidr(), "dev", state.interface], timeout=5)
                    self._restore_addresses(state.interface, state.saved_addresses)
                if state.nm_managed_before:
                    self.runner.run(["nmcli", "device", "set", state.interface, "managed", "yes"], timeout=10)
            if state.ip_forward_changed:
                self.runner.run(["sysctl", "-w", "net.ipv4.ip_forward=0"], timeout=5)
            state.running = False
            state.desired_running = False
            state.hostapd_pid = None
            state.dnsmasq_pid = None
            state.started_at = None
            self._save_state(state)
            return self.status(include_secret=False)

    def _restart_hostapd(self, state: HotspotState) -> None:
        self._kill_pid(state.hostapd_pid, "hostapd")
        settings = self._settings()
        psk = self.get_psk()
        self._write_text(self.hostapd_conf, self._hostapd_config(state.interface or "", settings, psk), 0o600)
        res = self.runner.run(["hostapd", "-B", "-P", str(self.hostapd_pidfile), str(self.hostapd_conf)], timeout=20)
        if not res.ok:
            raise HotspotError("hostapd_failed", f"hostapd restart failed: {(res.stderr or res.stdout).strip()}")
        time.sleep(1.0)
        state.hostapd_pid = self._read_pid(self.hostapd_pidfile)
        self._save_state(state)

    # ------------------------------------------------------------- firewall
    def apply_firewall(self, *, blocked_macs: list[str] | None = None,
                       allowed_macs: list[str] | None = None,
                       allowlist_enabled: bool = False,
                       accounting_ips: list[str] | None = None,
                       bypass_active: bool = False) -> dict[str, Any]:
        state = self.load_state()
        if not state.interface or not state.upstream_interface:
            raise HotspotError("not_running", "hotspot is not running")
        sync = FirewallSync(
            ap_iface=state.interface,
            upstream_iface=state.upstream_interface,
            subnet=self.config.hotspot.subnet,
            gateway=self.config.hotspot.gateway,
            blocked_macs=blocked_macs or [],
            allowed_macs=allowed_macs or [],
            allowlist_enabled=allowlist_enabled,
            accounting_ips=accounting_ips or [],
            bypass_active=bypass_active,
            dashboard_port=self.config.server.port,
        )
        return self.firewall.apply(sync)

    def snapshot_accounting(self) -> dict[str, Any]:
        counters = self.firewall.snapshot()
        up: dict[str, int] = {}
        down: dict[str, int] = {}
        blocked: dict[str, int] = {}
        allowlist_drops = 0
        for key, value in counters.items():
            if key.startswith("lncc:up:"):
                up[key.split(":", 2)[2]] = value
            elif key.startswith("lncc:down:"):
                down[key.split(":", 2)[2]] = value
            elif key.startswith("lncc:blocked:"):
                blocked[key.split(":", 2)[2]] = value
            elif key == "lncc:allowlist":
                allowlist_drops += value
        return {"up": up, "down": down, "blocked": blocked, "allowlist_drops": allowlist_drops}

    # ------------------------------------------------------- NetworkManager
    def _iw_channel(self, dev: str) -> tuple[int | None, int | None]:
        """Channel/frequency for an interface (AP mode omits it from `info`)."""
        for argv in (["iw", "dev", dev, "info"], ["iw", "dev"]):
            res = self.runner.run(argv, timeout=5)
            if not res.ok:
                continue
            if argv[-1] == "info":
                text = res.stdout
            else:
                block = re.search(rf"Interface {re.escape(dev)}\b(.*?)(?:\n\tInterface|\Z)",
                                  res.stdout, re.S)
                text = block.group(1) if block else ""
            m = re.search(r"channel\s+(\d+)\s+\((\d+) MHz\)", text)
            if m:
                return int(m.group(1)), int(m.group(2))
        return None, None

    def detect_nm_wifi(self) -> dict[str, Any] | None:
        """Describe the active NetworkManager Wi-Fi connection, if any.

        Read-only. Used so the dashboard can display an NM-managed hotspot
        instead of claiming it is stopped, and so LNCC refuses to fight
        NetworkManager for the same radio.
        """
        if not self.which("nmcli"):
            return None
        res = self.runner.run(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,CONNECTION", "device", "status"], timeout=5
        )
        if not res.ok:
            return None
        for line in res.stdout.splitlines():
            fields = re.split(r"(?<!\\):", line)
            if len(fields) < 3:
                continue
            dev, typ = fields[0], fields[1]
            conn = ":".join(fields[2:]).replace("\\:", ":")
            if typ != "wifi" or conn in ("", "--"):
                continue
            info: dict[str, Any] = {
                "interface": dev, "connection": conn, "mode": "unknown",
                "profile_mode": None,
                "ssid": None, "channel": None, "frequency_mhz": None,
                "clients": None, "security": None,
            }
            iw_type: str | None = None
            if self.which("iw"):
                iw_info = self.runner.run(["iw", "dev", dev, "info"], timeout=5)
                if iw_info.ok:
                    text = iw_info.stdout
                    if re.search(r"^\s*type AP\s*$", text, re.MULTILINE):
                        iw_type = "AP"
                    elif re.search(r"^\s*type managed\s*$", text, re.MULTILINE):
                        iw_type = "managed"
                    m = re.search(r"^\s*ssid (.+)$", text, re.MULTILINE)
                    if m:
                        info["ssid"] = m.group(1).strip()
            # The NM profile's mode is authoritative while an AP is still
            # being created (iw briefly reports "managed" during activation).
            pm = self.runner.run(
                ["nmcli", "-g", "802-11-wireless.mode", "connection", "show", conn], timeout=5
            )
            if pm.ok:
                info["profile_mode"] = pm.stdout.strip() or None
            if info["profile_mode"] == "ap" or iw_type == "AP":
                info["mode"] = "AP"
            elif iw_type == "managed" or info["profile_mode"] == "infrastructure":
                info["mode"] = "client"
            if self.which("iw"):
                info["channel"], info["frequency_mhz"] = self._iw_channel(dev)
                if info["channel"] is None:
                    ch = self.runner.run(
                        ["nmcli", "-g", "802-11-wireless.channel", "connection", "show", conn],
                        timeout=5,
                    )
                    if ch.ok:
                        try:
                            value = int(ch.stdout.strip())
                        except ValueError:
                            value = 0
                        if value > 0:
                            info["channel"] = value
                            info["frequency_mhz"] = (2412 + (value - 1) * 5) if value <= 14 else (5000 + value * 5)
                if info["mode"] == "AP":
                    dump = self.runner.run(["iw", "dev", dev, "station", "dump"], timeout=5)
                    if dump.ok:
                        info["clients"] = len(re.findall(r"^Station ", dump.stdout, re.MULTILINE))
            km = self.runner.run(
                ["nmcli", "-g", "802-11-wireless-security.key-mgmt", "connection", "show", conn],
                timeout=5,
            )
            if km.ok:
                mgmt = km.stdout.strip()
                info["security"] = {"wpa-psk": "wpa2", "sae": "wpa3"}.get(mgmt, mgmt or None)
            return info
        return None

    # ------------------------------------------------ NetworkManager control
    def _manual_hold(self, active: bool) -> bool:
        """Pause/resume the LAN-first dispatcher while the admin controls Wi-Fi."""
        try:
            if active:
                self.manual_hold.parent.mkdir(parents=True, exist_ok=True)
                self.manual_hold.touch()
            else:
                self.manual_hold.unlink(missing_ok=True)
        except OSError:
            return False
        return active

    def _nm_ap_profile(self) -> str | None:
        nm = self.detect_nm_wifi()
        if nm and nm.get("mode") == "AP":
            return nm["connection"]
        res = self.runner.run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], timeout=8)
        if not res.ok:
            return None
        for line in res.stdout.splitlines():
            name, _, typ = line.rpartition(":")
            if typ.strip() != "802-11-wireless" or not name:
                continue
            mode = self.runner.run(
                ["nmcli", "-g", "802-11-wireless.mode", "connection", "show", name], timeout=5
            )
            if mode.ok and mode.stdout.strip() == "ap":
                return name
        return None

    def _backup_nm_profile(self, profile: str) -> str | None:
        src = Path("/etc/NetworkManager/system-connections") / f"{profile}.nmconnection"
        if not src.is_file():
            return None
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        dest = self.backup_dir / f"nm-{profile}-{time.strftime('%Y%m%d-%H%M%S')}.nmconnection"
        shutil.copy2(src, dest)
        return str(dest)

    def _restore_nm_profile(self, profile: str, backup: str | None) -> None:
        if not backup:
            return
        dest = Path("/etc/NetworkManager/system-connections") / f"{profile}.nmconnection"
        try:
            shutil.copy2(backup, dest)
            os.chmod(dest, 0o600)
        except OSError:
            return
        self.runner.run(["nmcli", "connection", "reload"], timeout=10)

    def _nm_activate(self, profile: str) -> None:
        res = self.runner.run(["nmcli", "--wait", "60", "connection", "up", profile], timeout=75)
        if not res.ok:
            detail = (res.stderr or res.stdout).strip().splitlines()
            raise HotspotError("nm_activation_failed",
                               detail[-1] if detail else f"could not activate {profile}")

    def nm_start(self) -> dict[str, Any]:
        profile = self._nm_ap_profile()
        if profile is None:
            raise HotspotError(
                "no_nm_profile",
                "No NetworkManager hotspot profile exists. Create one once in the KDE applet "
                "(Wi-Fi → three dots → Create hotspot), then LNCC can manage it.",
            )
        nm = self.detect_nm_wifi()
        if nm and nm.get("mode") == "client":
            others = [i for i in netinfo.default_route_interfaces() if i != nm.get("interface")]
            if not others:
                raise HotspotError(
                    "no_upstream",
                    "The Wi-Fi adapter is your only internet connection. Switching it to hotspot "
                    "mode would disconnect the server. Connect Ethernet first.",
                )
            self.runner.run(["nmcli", "connection", "down", nm["connection"]], timeout=30)
            time.sleep(1)
        self._manual_hold(False)
        self._nm_activate(profile)
        return self.status()

    def nm_stop(self) -> dict[str, Any]:
        profile = self._nm_ap_profile()
        if profile is None:
            return self.status()
        self._manual_hold(True)
        res = self.runner.run(["nmcli", "connection", "down", profile], timeout=30)
        if not res.ok and "not an active connection" not in (res.stderr or "").lower():
            raise HotspotError("nm_stop_failed", (res.stderr or res.stdout).strip() or "could not stop hotspot")
        return self.status()

    def nm_set_password(self, password: str | None = None, length: int | None = None) -> dict[str, Any]:
        profile = self._nm_ap_profile()
        if profile is None:
            raise HotspotError("no_nm_profile", "No NetworkManager hotspot profile to change.")
        if password is None:
            password = generate_password(length if length is not None else self.config.hotspot.password_length)
        password = validate_psk(password)
        km = self.runner.run(
            ["nmcli", "-g", "802-11-wireless-security.key-mgmt", "connection", "show", profile], timeout=5
        )
        key_mgmt = (km.stdout.strip() if km.ok else "") or "wpa-psk"
        key = "802-11-wireless-security.sae-password" if key_mgmt == "sae" else "802-11-wireless-security.psk"
        backup = self._backup_nm_profile(profile)
        active = bool((self.detect_nm_wifi() or {}).get("mode") == "AP")
        modify = self.runner.run(["nmcli", "connection", "modify", profile, key, password], timeout=15)
        if not modify.ok:
            raise HotspotError("nm_modify_failed", (modify.stderr or modify.stdout).strip() or "nmcli modify failed")
        if active:
            try:
                self.runner.run(["nmcli", "connection", "down", profile], timeout=30)
                time.sleep(1)
                self._nm_activate(profile)
            except HotspotError:
                self._restore_nm_profile(profile, backup)
                self._nm_activate(profile) if active else None
                raise HotspotError(
                    "nm_password_failed",
                    "The adapter rejected the new Wi-Fi security settings; the previous profile was restored.",
                )
        return {**self.public_config(), "password": password, "backup": backup, "external": True}

    def nm_configure(self, *, ssid: str | None = None, security: str | None = None,
                     channel: int | None = None, hidden: bool | None = None) -> dict[str, Any]:
        profile = self._nm_ap_profile()
        if profile is None:
            raise HotspotError("no_nm_profile", "No NetworkManager hotspot profile to change.")
        changes: list[tuple[str, str]] = []
        if ssid is not None:
            ssid = ssid.strip()
            if not 1 <= len(ssid) <= 32:
                raise HotspotError("invalid_ssid", "SSID must be 1..32 characters")
            changes.append(("802-11-wireless.ssid", ssid))
        if channel is not None:
            if not 0 <= int(channel) <= 196:
                raise HotspotError("invalid_channel", "channel out of range")
            if int(channel) > 0:
                changes.append(("802-11-wireless.channel", str(int(channel))))
        if hidden is not None:
            changes.append(("802-11-wireless.hidden", "yes" if hidden else "no"))
        if security is not None:
            if security not in ("wpa2", "wpa3", "wpa2-wpa3"):
                raise HotspotError("invalid_security", "security must be wpa2, wpa3 or wpa2-wpa3")
            if security == "wpa2":
                changes += [("802-11-wireless-security.key-mgmt", "wpa-psk"),
                            ("802-11-wireless-security.pmf", "1")]
            elif security == "wpa3":
                changes += [("802-11-wireless-security.key-mgmt", "sae"),
                            ("802-11-wireless-security.pmf", "3")]
            else:
                changes += [("802-11-wireless-security.key-mgmt", "wpa-psk sae"),
                            ("802-11-wireless-security.pmf", "2")]
        if not changes:
            return self.public_config()
        backup = self._backup_nm_profile(profile)
        active = bool((self.detect_nm_wifi() or {}).get("mode") == "AP")
        for key, value in changes:
            res = self.runner.run(["nmcli", "connection", "modify", profile, key, value], timeout=15)
            if not res.ok:
                self._restore_nm_profile(profile, backup)
                raise HotspotError("nm_modify_failed",
                                   (res.stderr or res.stdout).strip() or f"could not set {key}")
        if active:
            try:
                self.runner.run(["nmcli", "connection", "down", profile], timeout=30)
                time.sleep(1)
                self._nm_activate(profile)
            except HotspotError as exc:
                self._restore_nm_profile(profile, backup)
                try:
                    self._nm_activate(profile)
                except HotspotError:
                    pass
                raise HotspotError(
                    "nm_settings_rejected",
                    f"The adapter rejected the new settings ({exc}); the previous profile was restored.",
                ) from exc
        return self.public_config()

    # --------------------------------------------------------- hotspot route
    ROUTE_MODE_FILE = Path("/etc/lncc/hotspot-route-mode")

    def _direct_mark(self) -> str:
        res = self.runner.run(["ip", "rule"], timeout=5)
        if res.ok:
            m = re.search(r"fwmark (0x[0-9a-fA-F]+)/\S+ goto", res.stdout)
            if m:
                return m.group(1)
        return "0x2024"

    def route_mode(self) -> dict[str, Any]:
        try:
            mode = self.ROUTE_MODE_FILE.read_text().strip()
        except OSError:
            mode = "vpn"
        if mode not in ("vpn", "direct"):
            mode = "vpn"
        applied = self.runner.run(["nft", "list", "table", "inet", "lncc_route"], timeout=5).ok
        tun = self.runner.run(["ip", "route", "show", "table", "2022"], timeout=5)
        vpn_path = "hiddify_desktop" if (tun.ok and "default" in tun.stdout) else "none"
        watchdog = self._read_json(self.VPN_STATE_FILE)
        return {"mode": mode, "applied": applied, "direct_mark": self._direct_mark(),
                "vpn_path": vpn_path,
                "auto_fallback": bool(watchdog.get("auto_fallback", False)),
                "vpn_healthy": watchdog.get("last_probe_ok")}

    def _apply_route_mode(self) -> None:
        info = self.route_mode()
        ap = None
        nm = self.detect_nm_wifi()
        if nm and nm.get("mode") == "AP":
            ap = nm.get("interface")
        if not ap:
            state = self.load_state()
            if state.running:
                ap = state.interface
        if not ap:
            return
        if info["mode"] == "direct" and info["applied"]:
            return
        if info["mode"] == "vpn" and not info["applied"]:
            return
        if info["mode"] == "direct":
            mark = info["direct_mark"]
            subnet = self.config.hotspot.subnet
            script = (
                "add table inet lncc_route\n"
                "delete table inet lncc_route\n"
                "table inet lncc_route {\n"
                "  chain prerouting {\n"
                "    type filter hook prerouting priority mangle - 2; policy accept;\n"
                f'    iifname "{ap}" ip saddr {subnet} ct mark set {mark} meta mark set {mark}\n'
                "  }\n"
                "}\n"
            )
            self.runner.run(["nft", "-f", "-"], input=script, timeout=15)
        else:
            self.runner.run(["nft", "delete", "table", "inet", "lncc_route"], timeout=10)

    def set_route_mode(self, mode: str, manual: bool = True) -> dict[str, Any]:
        if mode not in ("vpn", "direct"):
            raise HotspotError("invalid_mode", "mode must be 'vpn' or 'direct'")
        self.ROUTE_MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ROUTE_MODE_FILE.with_suffix(".tmp")
        tmp.write_text(mode + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.ROUTE_MODE_FILE)
        if manual:
            state = self._read_json(self.VPN_STATE_FILE)
            state.update({"auto_fallback": False, "fail": 0, "success": 0})
            self._write_json(self.VPN_STATE_FILE, state, 0o600)
        self._apply_route_mode()
        return self.route_mode()

    # ------------------------------------------------------- VPN watchdog
    VPN_STATE_FILE = Path("/var/lib/lncc/vpn-watchdog.json")

    def _proxy_mark(self) -> str | None:
        """Find the fwmark whose policy route points at a TUN device."""
        res = self.runner.run(["ip", "rule"], timeout=5)
        if not res.ok:
            return None
        for line in res.stdout.splitlines():
            m = re.search(r"fwmark (0x[0-9a-fA-F]+)/\S+ lookup (\d+)", line)
            if not m:
                continue
            mark, table = m.group(1), m.group(2)
            route = self.runner.run(["ip", "route", "show", "table", table], timeout=5)
            if route.ok and re.search(r"^default .* dev tun\d+", route.stdout, re.MULTILINE):
                return mark
        return None

    def _probe_vpn(self, mark: str, timeout: float = 5.0) -> bool:
        """Real HTTP 204/200 check through the VPN mark (root helper)."""
        try:
            ip = socket.gethostbyname("connectivitycheck.gstatic.com")
        except OSError:
            ip = "1.1.1.1"
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, int(mark, 16))
            sock.settimeout(timeout)
            sock.connect((ip, 80))
            sock.sendall(b"GET /generate_204 HTTP/1.1\r\n"
                         b"Host: connectivitycheck.gstatic.com\r\n"
                         b"User-Agent: LNCC-watchdog\r\nConnection: close\r\n\r\n")
            data = sock.recv(256)
            first = data.split(b"\r\n", 1)[0]
            return b" 204 " in first or b" 200 " in first
        except OSError:
            return False
        finally:
            sock.close()

    def _vpn_watchdog(self, probe: bool | None = None) -> dict[str, Any]:
        """Auto-fallback to direct when the VPN path is down, and back when healthy.

        Only touches the hotspot route mode; the host VPN is never changed.
        """
        nm = self.detect_nm_wifi()
        if not ((nm and nm.get("mode") == "AP") or self.load_state().running):
            return {"action": "skipped", "reason": "no_hotspot"}
        mark = self._proxy_mark()
        if not mark:
            return {"action": "skipped", "reason": "no_vpn_mark"}
        state = self._read_json(self.VPN_STATE_FILE)
        fail = int(state.get("fail", 0))
        success = int(state.get("success", 0))
        auto = bool(state.get("auto_fallback", False))
        mode = self.route_mode()["mode"]
        healthy = self._probe_vpn(mark) if probe is None else bool(probe)
        action = "none"
        if healthy:
            fail = 0
            if mode == "direct" and auto:
                success += 1
                if success >= 3:
                    self.set_route_mode("vpn", manual=False)
                    auto = False
                    success = 0
                    action = "restored_vpn"
        else:
            success = 0
            if mode == "vpn":
                fail += 1
                if fail >= 2:
                    self.set_route_mode("direct", manual=False)
                    auto = True
                    fail = 0
                    action = "fallback_direct"
        self._write_json(self.VPN_STATE_FILE, {
            "fail": fail, "success": success, "auto_fallback": auto,
            "last_probe_ok": healthy, "last_probe_at": int(self.clock()),
            "mark": mark,
        }, 0o600)
        return {"action": action, "healthy": healthy, "auto_fallback": auto, "mark": mark}

    # ---------------------------------------------------------------- status
    def status(self, include_secret: bool = False) -> dict[str, Any]:
        state = self.load_state()
        settings = self._settings()
        availability = self.availability()
        running = state.running and _pid_alive(state.hostapd_pid)
        nm_wifi = None if running else self.detect_nm_wifi()
        external_ap = nm_wifi if (nm_wifi and nm_wifi.get("mode") == "AP") else None
        clients = 0
        if running and state.interface and self.which("iw"):
            dump = self.runner.run(["iw", "dev", state.interface, "station", "dump"], timeout=5)
            if dump.ok:
                clients = len(re.findall(r"^Station ", dump.stdout, re.MULTILINE))
        channel, frequency = state.channel, None
        if running and state.interface and self.which("iw"):
            channel, frequency = self._iw_channel(state.interface)
        result = {
            "running": running,
            "desired_running": settings["desired_running"],
            "available": availability["available"],
            "availability_reason": availability["reason"],
            "availability_detail": availability["detail"],
            "wifi_interfaces": availability["wifi_interfaces"],
            "ap_capable": availability["ap_capable"],
            "interface": state.interface,
            "upstream_interface": state.upstream_interface,
            "ssid": settings["ssid"],
            "security": settings["security"],
            "channel": channel,
            "frequency_mhz": frequency,
            "hidden": settings["hidden"],
            "clients": clients,
            "started_at": state.started_at,
            "uptime_seconds": int(self.clock()) - state.started_at if running and state.started_at else None,
            "password_set": bool(self._peek_psk()),
            "password_length": len(self._peek_psk() or ""),
            "last_error": state.last_error,
            "external": False,
            "managed_by": "LNCC" if running else None,
            "nm_connection": (nm_wifi or {}).get("connection"),
            "nm_mode": (nm_wifi or {}).get("mode"),
        }
        if external_ap:
            defaults = netinfo.default_route_interfaces()
            result.update({
                "running": True,
                "external": True,
                "managed_by": "NetworkManager",
                "available": True,
                "availability_reason": None,
                "interface": external_ap["interface"],
                "upstream_interface": defaults[0] if defaults else None,
                "ssid": external_ap.get("ssid") or settings["ssid"],
                "security": external_ap.get("security"),
                "channel": external_ap.get("channel"),
                "frequency_mhz": external_ap.get("frequency_mhz"),
                "clients": external_ap.get("clients") or 0,
                "started_at": None,
                "uptime_seconds": None,
                "password_set": None,
                "password_length": None,
            })
        if include_secret and not external_ap:
            result["qr_payload"] = self.qr_payload()["payload"]
        return result

    def reconcile(self) -> dict[str, Any]:
        """Restart a desired hotspot after crash/reboot. Rate limited by caller."""
        self._apply_route_mode()
        try:
            watchdog = self._vpn_watchdog()
        except Exception as exc:
            watchdog = {"action": "error", "detail": str(exc)[:200]}
        state = self.load_state()
        settings = self._settings()
        if settings["desired_running"] and not (state.running and _pid_alive(state.hostapd_pid)):
            try:
                return {"action": "restarted", "watchdog": watchdog, **self.start()}
            except HotspotError as exc:
                return {"action": "failed", "watchdog": watchdog, "error": exc.code, "detail": str(exc)}
        return {"action": "none", "watchdog": watchdog, "running": state.running}
