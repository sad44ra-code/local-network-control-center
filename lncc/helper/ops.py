"""Allowlisted privileged operations exposed by the LNCC helper.

Every parameter is validated before use.  Operations never accept shell
snippets, arbitrary command names or free-form paths from the client.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
from collections.abc import Callable
from typing import Any

from .. import __version__
from ..config import Config, normalize_mac
from ..services.devices import parse_station_dump
from ..system import netinfo
from .hiddify import HiddifyError, HiddifyManager
from .hotspot import HotspotError, HotspotManager, validate_psk
from .nftables import FirewallError, FirewallManager
from .runner import CommandError, SubprocessRunner


class OpError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _require_str(params: dict[str, Any], name: str, *, maxlen: int = 256,
                 allow_empty: bool = False) -> str:
    value = params.get(name)
    if not isinstance(value, str):
        raise OpError("invalid_params", f"{name} must be a string")
    if len(value) > maxlen:
        raise OpError("invalid_params", f"{name} is too long")
    if not allow_empty and not value.strip():
        raise OpError("invalid_params", f"{name} must not be empty")
    return value


def _optional_int(params: dict[str, Any], name: str, minimum: int, maximum: int) -> int | None:
    if name not in params or params[name] is None:
        return None
    value = params[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise OpError("invalid_params", f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise OpError("invalid_params", f"{name} must be between {minimum} and {maximum}")
    return value


def _mac_list(params: dict[str, Any], name: str, limit: int = 128) -> list[str]:
    raw = params.get(name, [])
    if not isinstance(raw, list) or len(raw) > limit:
        raise OpError("invalid_params", f"{name} must be a list of at most {limit} MACs")
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise OpError("invalid_params", f"{name} entries must be strings")
        try:
            out.append(normalize_mac(item))
        except ValueError as exc:
            raise OpError("invalid_params", str(exc)) from exc
    return out


def _ip_list(params: dict[str, Any], name: str, subnet: str, limit: int = 254) -> list[str]:
    raw = params.get(name, [])
    if not isinstance(raw, list) or len(raw) > limit:
        raise OpError("invalid_params", f"{name} must be a list of at most {limit} IPs")
    net = ipaddress.ip_network(subnet, strict=False)
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise OpError("invalid_params", f"{name} entries must be strings")
        try:
            ip = ipaddress.ip_address(item)
        except ValueError as exc:
            raise OpError("invalid_params", str(exc)) from exc
        if ip.version != 4 or ip not in net:
            raise OpError("invalid_params", f"{ip} is not inside {subnet}")
        out.append(str(ip))
    return out


class Operations:
    def __init__(self, config: Config, *, runner: SubprocessRunner | None = None,
                 hotspot: HotspotManager | None = None,
                 hiddify: HiddifyManager | None = None):
        self.config = config
        self.runner = runner or SubprocessRunner()
        self.firewall = FirewallManager(self.runner)
        socket_parent = config.paths.helper_socket_path.parent
        runtime_dir = socket_parent if str(socket_parent).startswith("/run") else config.paths.state_dir + "/run"
        self.hotspot = hotspot or HotspotManager(
            config, self.runner, self.firewall,
            state_dir=config.paths.state_dir, runtime_dir=runtime_dir,
        )
        self.hiddify = hiddify or HiddifyManager(
            config, self.runner,
            state_dir=config.paths.state_dir, runtime_dir=runtime_dir,
        )
        self._ops: dict[str, Callable[[dict[str, Any]], Any]] = {
            "ping": self.ping,
            "system.info": self.system_info,
            "hotspot.status": self.hotspot_status,
            "hotspot.config": self.hotspot_config,
            "hotspot.configure": self.hotspot_configure,
            "hotspot.start": self.hotspot_start,
            "hotspot.stop": self.hotspot_stop,
            "hotspot.set_password": self.hotspot_set_password,
            "hotspot.qr": self.hotspot_qr,
            "hotspot.reconcile": self.hotspot_reconcile,
            "hotspot.route_mode": self.hotspot_route_mode,
            "hotspot.set_route_mode": self.hotspot_set_route_mode,
            "hotspot.resume_auto": self.hotspot_resume_auto,
            "nft.sync": self.nft_sync,
            "nft.snapshot": self.nft_snapshot,
            "wifi.stations": self.wifi_stations,
            "dhcp.leases": self.dhcp_leases,
            "bypass.status": self.bypass_status,
            "bypass.start": self.bypass_start,
            "bypass.stop": self.bypass_stop,
            "bypass.refresh": self.bypass_refresh,
        }

    def dispatch(self, op: str, params: dict[str, Any]) -> Any:
        handler = self._ops.get(op)
        if handler is None:
            raise OpError("unknown_op", f"unknown operation: {op}")
        if not isinstance(params, dict):
            raise OpError("invalid_params", "params must be an object")
        try:
            return handler(params)
        except OpError:
            raise
        except HotspotError as exc:
            raise OpError(exc.code, str(exc)) from exc
        except HiddifyError as exc:
            raise OpError(exc.code, str(exc)) from exc
        except FirewallError as exc:
            raise OpError("firewall_error", str(exc)) from exc
        except CommandError as exc:
            raise OpError("command_failed", str(exc)) from exc

    # ----------------------------------------------------------------- basic
    def ping(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"pong": True, "version": __version__, "euid": os.geteuid()}

    def system_info(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "version": __version__,
            "euid": os.geteuid(),
            "uptime_seconds": int(netinfo.system_uptime_seconds()),
            "ip_forward": netinfo.ip_forward_enabled(),
            "tools": {name: bool(shutil.which(name)) for name in
                      ("nft", "iptables", "hostapd", "dnsmasq", "iw", "nmcli", "rfkill")},
            "wireless_phys": netinfo.wireless_phys(),
            "ap_capabilities": [c.__dict__ for c in netinfo.ap_capabilities()],
            "hiddify": self.hiddify.detect(use_cache=False),
            "hotspot_availability": self.hotspot.availability(),
        }

    # --------------------------------------------------------------- hotspot
    def _nm_ap_active(self) -> bool:
        nm = self.hotspot.detect_nm_wifi()
        return bool(nm and nm.get("mode") == "AP")

    def _prefer_nm(self) -> bool:
        if self._nm_ap_active():
            return True
        return bool(self.hotspot._nm_ap_profile()) and not self.hotspot.load_state().running

    def hotspot_status(self, params: dict[str, Any]) -> dict[str, Any]:
        status = self.hotspot.status()
        try:
            status["route"] = self.hotspot.route_mode()
        except Exception:
            status["route"] = None
        status["manual_hold"] = self.hotspot.manual_hold.exists()
        return status

    def hotspot_config(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.hotspot.public_config()

    def hotspot_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        kwargs = {
            "ssid": _require_str(params, "ssid", maxlen=32) if "ssid" in params else None,
            "security": _require_str(params, "security", maxlen=16) if "security" in params else None,
            "channel": _optional_int(params, "channel", 0, 196),
            "hidden": params.get("hidden") if isinstance(params.get("hidden"), bool) else None,
        }
        if self._prefer_nm():
            return self.hotspot.nm_configure(**kwargs)
        return self.hotspot.configure(**kwargs)

    def hotspot_start(self, params: dict[str, Any]) -> dict[str, Any]:
        bypass_active = bool(self.hiddify.load_state().running)
        if self._nm_ap_active():
            return self.hotspot.status()
        nm = self.hotspot.detect_nm_wifi()
        if nm and nm.get("mode") == "client":
            return self.hotspot.nm_start()
        if self.hotspot.load_state().running:
            return self.hotspot.status()
        if self.hotspot._nm_ap_profile():
            return self.hotspot.nm_start()
        return self.hotspot.start(bypass_active=bypass_active)

    def hotspot_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.hiddify.load_state().running:
            self.hiddify.stop()
        if self._nm_ap_active():
            return self.hotspot.nm_stop()
        return self.hotspot.stop()

    def hotspot_set_password(self, params: dict[str, Any]) -> dict[str, Any]:
        password = params.get("password")
        if password is not None:
            if not isinstance(password, str):
                raise OpError("invalid_params", "password must be a string")
            password = validate_psk(password)
        length = _optional_int(params, "length", 8, 63)
        if self._prefer_nm():
            return self.hotspot.nm_set_password(password, length)
        return self.hotspot.set_password(password, length)

    def hotspot_qr(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.hotspot.qr_payload()

    def hotspot_reconcile(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.hotspot.reconcile()

    def hotspot_route_mode(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.hotspot.route_mode()

    def hotspot_set_route_mode(self, params: dict[str, Any]) -> dict[str, Any]:
        mode = _require_str(params, "mode", maxlen=10)
        return self.hotspot.set_route_mode(mode)

    def hotspot_resume_auto(self, params: dict[str, Any]) -> dict[str, Any]:
        self.hotspot._manual_hold(False)
        return {"manual_hold": False}

    # -------------------------------------------------------------- firewall
    def nft_sync(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.hotspot.load_state()
        if not state.running:
            return {"applied": False, "reason": "hotspot_not_running"}
        blocked = _mac_list(params, "blocked_macs")
        allowed = _mac_list(params, "allowed_macs")
        allowlist_enabled = params.get("allowlist_enabled", False)
        if not isinstance(allowlist_enabled, bool):
            raise OpError("invalid_params", "allowlist_enabled must be a boolean")
        accounting = _ip_list(params, "accounting_ips", self.config.hotspot.subnet)
        bypass_active = params.get("bypass_active", False)
        if not isinstance(bypass_active, bool):
            raise OpError("invalid_params", "bypass_active must be a boolean")
        self.hotspot.apply_firewall(
            blocked_macs=blocked, allowed_macs=allowed, allowlist_enabled=allowlist_enabled,
            accounting_ips=accounting, bypass_active=bypass_active,
        )
        return {"applied": True}

    def nft_snapshot(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.hotspot.load_state()
        if not state.running:
            return {"up": {}, "down": {}, "blocked": {}, "allowlist_drops": 0}
        return self.hotspot.snapshot_accounting()

    def wifi_stations(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.hotspot.load_state()
        iface = state.interface if state.running else None
        if not iface:
            nm = self.hotspot.detect_nm_wifi()
            if nm and nm.get("mode") == "AP":
                iface = nm.get("interface")
        if not iface:
            return {}
        res = self.runner.run(["iw", "dev", iface, "station", "dump"], timeout=5)
        if not res.ok:
            return {}
        return parse_station_dump(res.stdout)

    def dhcp_leases(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        from ..services.devices import dhcp_leases as read_leases
        return read_leases([str(self.hotspot.lease_file),
                            "/var/lib/NetworkManager/dnsmasq-*.leases"])

    # ---------------------------------------------------------------- bypass
    def bypass_status(self, params: dict[str, Any]) -> dict[str, Any]:
        data = self.hiddify.status()
        data["effective_mode"] = ("lncc" if data.get("running")
                                  else "desktop_external" if data.get("desktop_tunnel_active")
                                  else "none")
        return data

    def bypass_start(self, params: dict[str, Any]) -> dict[str, Any]:
        refresh = params.get("refresh", False)
        if not isinstance(refresh, bool):
            raise OpError("invalid_params", "refresh must be a boolean")
        hotspot_status = self.hotspot.status()
        if not hotspot_status.get("running"):
            try:
                self.hotspot_start({})
            except HotspotError as exc:
                raise OpError(
                    "hotspot_unavailable",
                    f"Bypass mode needs a running hotspot first: {exc}",
                ) from exc
        try:
            result = self.hiddify.start(refresh=refresh)
        except HiddifyError as exc:
            # The Hiddify desktop app already owns a working tunnel. LNCC
            # cannot control it, but it can route hotspot clients into it.
            if exc.code in ("hiddify_cli_missing", "hiddify_port_conflict") \
                    and self.hiddify.detect(use_cache=False).get("desktop_tunnel_active"):
                route = self.hotspot.set_route_mode("vpn")
                data = self.hiddify.status()
                return {**data, "effective_mode": "desktop_external", "route": route,
                        "note": "Using the Hiddify desktop tunnel for hotspot traffic. "
                                "The app itself is not controlled by LNCC."}
            raise
        try:
            self.hotspot.set_route_mode("vpn")
            self.nft_sync({"bypass_active": True, "blocked_macs": params.get("blocked_macs", []),
                           "allowed_macs": params.get("allowed_macs", []),
                           "allowlist_enabled": params.get("allowlist_enabled", False),
                           "accounting_ips": params.get("accounting_ips", [])})
        except Exception:
            # Keep Hiddify running only if routing could be applied? Safer to stop.
            self.hiddify.stop()
            try:
                self.nft_sync({"bypass_active": False,
                               "blocked_macs": params.get("blocked_macs", []),
                               "allowed_macs": params.get("allowed_macs", []),
                               "allowlist_enabled": params.get("allowlist_enabled", False),
                               "accounting_ips": params.get("accounting_ips", [])})
            except Exception:
                pass
            raise
        return {**result, "effective_mode": "lncc"}

    def bypass_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.hiddify.load_state()
        desktop = self.hiddify.detect(use_cache=False).get("desktop_tunnel_active")
        if not state.running and desktop:
            # Disconnect hotspot clients from the VPN without touching the
            # desktop app (the host keeps its own tunnel).
            route = self.hotspot.set_route_mode("direct")
            data = self.hiddify.status()
            return {**data, "effective_mode": "hotspot_direct", "route": route}
        result = self.hiddify.stop()
        if self.hotspot.status().get("running"):
            self.nft_sync({"bypass_active": False})
        return {**result, "effective_mode": "none"}

    def bypass_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.hiddify.select_best(refresh=True)
