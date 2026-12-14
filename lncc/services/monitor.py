"""Background monitor: samples the real system, persists history, raises alerts.

Runs in a dedicated thread inside the web process.  It never captures packet
payloads: only interface/device byte counters, neighbor state and metadata that
the network already exposes.
"""

from __future__ import annotations

import hashlib
import json
import statistics
import threading
import time
from datetime import UTC, datetime
from typing import Any

from ..config import Config
from ..db import Database, local_day_start, utc_day, utc_now
from ..helper.client import HelperClient, HelperError
from ..services.devices import collect_live
from ..services.oui import OuiDatabase
from ..system import netinfo
from ..system.metrics import RateTracker, SpeedHistory, format_bytes

HELPER_TIMEOUT = 8.0


class Monitor(threading.Thread):
    def __init__(self, config: Config, db: Database, helper: HelperClient, oui: OuiDatabase):
        super().__init__(name="lncc-monitor", daemon=True)
        self.config = config
        self.db = db
        self.helper = helper
        self.oui = oui
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._live: dict[str, Any] = {
            "started_at": utc_now(), "updated_at": None,
            "interfaces": [], "upstream": None, "rates": {}, "iface_counters": {},
            "total_rx_bytes": 0, "total_tx_bytes": 0,
            "latency_ms": None, "internet_ok": False,
            "online_devices": 0, "devices": [], "speed_history": [],
            "network_since": None, "hotspot": {"unavailable": True},
            "bypass": {"unavailable": True}, "helper_available": False,
            "system_uptime_seconds": int(netinfo.system_uptime_seconds()),
            "wireless": {"adapters": [], "ap_capable": []},
        }
        self._rate = RateTracker()
        self._history = SpeedHistory(config.monitoring.speed_history_points)
        self._iface_prev: dict[str, dict[str, Any]] = {}
        self._device_rates: dict[str, dict[str, float]] = {}
        self._online_prev: dict[str, bool] = {}
        self._online_since: dict[str, float] = {}
        self._snapshot_prev: dict[str, Any] | None = None
        self._snapshot_ts: float | None = None
        self._blocked_prev: dict[str, int] = {}
        self._allowlist_prev = 0
        self._interfaces_cache: tuple[float, list[netinfo.Interface]] | None = None
        self._devices_cache: tuple[float, list[dict[str, Any]]] = None
        self._stations_cache: dict[str, dict[str, Any]] = {}
        self._hotspot: dict[str, Any] = {"unavailable": True}
        self._bypass: dict[str, Any] = {"unavailable": True}
        self._leases: list[dict[str, Any]] = []
        self._helper_ok = False
        self._latency: tuple[float, float | None] | None = None
        self._last_sync_fingerprint: str | None = None
        self._last_sync_ts = 0.0
        self._last_helper_poll = 0.0
        self._last_iface_persist = 0.0
        self._internet_fail_since: float | None = None
        self._last_reconcile = 0.0
        self._last_prune = 0.0
        self._last_alert_check = 0.0
        self._last_config_hash = 0.0
        self._rate_window: list[float] = []
        self._load_persisted_state()

    # ------------------------------------------------------------- lifecycle
    def _load_persisted_state(self) -> None:
        snap = self.db.get_counter_state("nft:snapshot")
        if snap:
            self._snapshot_prev = snap.get("values")
            self._snapshot_ts = snap.get("ts")
        iface = self.db.get_counter_state("iface:counters")
        if iface:
            self._iface_prev = iface
        blocked = self.db.get_counter_state("nft:blocked")
        if blocked:
            self._blocked_prev = {k: int(v) for k, v in blocked.items()}
        upstream = self.db.get_setting("network.upstream")
        if upstream:
            try:
                data = json.loads(upstream)
                self._live["network_since"] = data.get("since")
            except json.JSONDecodeError:
                pass

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._live, default=str))

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        interval = self.config.monitoring.sample_interval_seconds
        next_sample = time.monotonic()
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self._tick()
            except Exception as exc:  # keep the monitor alive; record for debugging
                self._record_internal_error(exc)
            next_sample += interval
            sleep_for = max(0.2, next_sample - time.monotonic())
            if self._stop.wait(sleep_for):
                break
            if time.monotonic() - started > interval * 5:
                next_sample = time.monotonic()

    def _record_internal_error(self, exc: Exception) -> None:
        try:
            self.db.add_network_event("monitor_error", f"{type(exc).__name__}: {exc}"[:500])
        except Exception:
            pass

    def _tick(self) -> None:
        now = time.monotonic()
        wall = utc_now()

        # Fast: interface byte counters (~every tick).
        counters = netinfo.read_counters()
        pairs = {name: (c.rx_bytes, c.tx_bytes) for name, c in counters.items()}
        rates = self._rate.update(pairs, now)

        # Slower: interface metadata.
        if self._interfaces_cache is None or now - self._interfaces_cache[0] >= 5:
            self._interfaces_cache = (now, netinfo.interfaces())
        interfaces = self._interfaces_cache[1]
        defaults = [i for i in interfaces if i.is_default]
        upstream_iface = defaults[0].name if defaults else (interfaces[0].name if interfaces else None)
        upstream_rate = rates.get(upstream_iface or "", {"rx_bps": 0.0, "tx_bps": 0.0})

        if self._latency is None or now - self._latency[0] >= 10:
            self._latency = (now, netinfo.tcp_latency_ms())
        internet_ok = self._latency[1] is not None
        if internet_ok:
            self._internet_fail_since = None
        elif self._internet_fail_since is None:
            self._internet_fail_since = now
        elif now - self._internet_fail_since > 60:
            self._alert("internet_down", "critical", "Internet connectivity lost",
                        "TCP connectivity checks to the upstream internet have been failing for over a minute.",
                        metric="tcp_connect", dedupe="internet-down", within=900)

        # Helper-backed state.
        helper_ok = self.helper.available()
        if helper_ok and (now - self._last_helper_poll >= 15):
            self._last_helper_poll = now
            self._poll_helper(now)
        else:
            helper_ok = self._helper_ok

        # Devices.
        if self._devices_cache is None or now - self._devices_cache[0] >= 5:
            devices = self._collect_devices()
            self._devices_cache = (now, devices)
        devices = self._devices_cache[1]
        online = sum(1 for d in devices if d["online"])

        # Network uptime: reset on reboot or upstream interface change.
        network_since = self._live.get("network_since")
        boot_reset = False
        current_boot = netinfo.boot_id()
        if self.db.get_setting("network.boot_id") != current_boot:
            self.db.set_setting("network.boot_id", current_boot)
            self.db.set_setting("network.upstream", json.dumps({"iface": upstream_iface, "since": wall}))
            self.db.add_network_event("boot", "Network monitor started after system boot")
            boot_reset = True
        if boot_reset:
            network_since = wall
            self._live["network_since"] = wall
        stored_upstream = self.db.get_setting("network.upstream")
        stored_iface = None
        if stored_upstream:
            try:
                stored_iface = json.loads(stored_upstream).get("iface")
            except json.JSONDecodeError:
                stored_iface = None
        if upstream_iface and stored_iface != upstream_iface:
            network_since = wall
            self.db.set_setting("network.upstream", json.dumps({"iface": upstream_iface, "since": wall}))
            self.db.add_network_event("upstream_changed", f"default route interface: {stored_iface or 'none'} -> {upstream_iface}")
            if stored_iface:
                self._alert("upstream_changed", "warning",
                            "Upstream connection changed",
                            f"Default route moved from {stored_iface} to {upstream_iface}.",
                            metric="default_interface", dedupe="upstream-change", within=300)
        elif network_since is None:
            network_since = wall

        total_rx = 0
        total_tx = 0
        for name, c in counters.items():
            iface = next((i for i in interfaces if i.name == name), None)
            if iface is None or iface.kind in ("bridge", "loopback", "virtual"):
                continue
            total_rx += c.rx_bytes
            total_tx += c.tx_bytes
        upstream_counters = counters.get(upstream_iface or "")

        self._history.add(wall, upstream_rate["rx_bps"], upstream_rate["tx_bps"])
        if now - self._last_iface_persist >= self.config.monitoring.persist_interval_seconds:
            self._last_iface_persist = now
            if upstream_iface:
                # Only the upstream interface: VPN TUN and AP interfaces carry
                # the same packets and would double-count usage.
                self._persist_interface_delta(upstream_iface, counters.get(upstream_iface), wall)
            else:
                for iface in interfaces:
                    if iface.kind in ("ethernet", "wifi"):
                        self._persist_interface_delta(iface.name, counters.get(iface.name), wall)

        with self._lock:
            self._live.update({
                "updated_at": wall,
                "interfaces": [i.as_dict() for i in interfaces],
                "upstream": self._upstream_dict(upstream_iface, interfaces),
                "rates": rates,
                "iface_counters": {name: {"rx_bytes": c.rx_bytes, "tx_bytes": c.tx_bytes}
                                   for name, c in counters.items()},
                "total_rx_bytes": upstream_counters.rx_bytes if upstream_counters else total_rx,
                "total_tx_bytes": upstream_counters.tx_bytes if upstream_counters else total_tx,
                "latency_ms": self._latency[1],
                "internet_ok": internet_ok,
                "online_devices": online,
                "devices": devices,
                "speed_history": self._history.series(),
                "network_since": network_since,
                "hotspot": self._hotspot,
                "bypass": self._bypass,
                "helper_available": helper_ok,
                "system_uptime_seconds": int(netinfo.system_uptime_seconds()),
                "wireless": {
                    "adapters": [i.name for i in interfaces if i.kind == "wifi"],
                    "ap_capable": [c.interface for c in netinfo.ap_capabilities() if c.supports_ap],
                },
            })

        # Accounting snapshot + firewall reconciliation (slower).
        if helper_ok and now - self._last_sync_ts >= 12:
            self._reconcile_firewall(now)
        if helper_ok and now - self._last_reconcile >= 60:
            self._last_reconcile = now
            self._reconcile_hotspot()
        if now - self._last_alert_check >= 20:
            self._last_alert_check = now
            self._check_alerts(upstream_rate, devices)
        if now - self._last_config_hash >= 30:
            self._last_config_hash = now
            self._check_config_change(interfaces, upstream_iface)
        if now - self._last_prune >= 3600:
            self._last_prune = now
            self._prune()

    # ------------------------------------------------------------- helper I/O
    def _helper(self, op: str, timeout: float = HELPER_TIMEOUT, **params: Any) -> Any:
        try:
            data = self.helper.call(op, timeout=timeout, **params)
            self._helper_ok = True
            return data
        except HelperError:
            self._helper_ok = False
            return None

    def _poll_helper(self, now: float) -> None:
        hotspot = self._helper("hotspot.status")
        if hotspot is not None:
            self._hotspot = hotspot
        bypass = self._helper("bypass.status")
        if bypass is not None:
            self._bypass = bypass
        if self._hotspot.get("running"):
            stations = self._helper("wifi.stations")
            self._stations_cache = stations or {}
            self._leases = self._helper("dhcp.leases") or []
        else:
            self._stations_cache = {}
            self._leases = []

    # ---------------------------------------------------------------- devices
    def _collect_devices(self) -> list[dict[str, Any]]:
        lease_paths = ["/var/lib/lncc/dnsmasq.leases", "/var/lib/misc/dnsmasq.leases"]
        devices = collect_live(
            self.db, self.oui,
            stations={self._hotspot.get("interface"): self._stations_cache}
            if self._hotspot.get("interface") and self._stations_cache else {},
            lease_paths=lease_paths,
            leases=self._leases,
            device_counters={},
        )
        ip_to_mac = {}
        for lease in self._leases:
            if lease.get("ip"):
                ip_to_mac[lease["ip"]] = lease["mac"]
        for device in devices:
            if device.get("ip"):
                ip_to_mac.setdefault(device["ip"], device["mac"])
        self._ip_to_mac = ip_to_mac
        for device in devices:
            mac = device["mac"]
            rates = self._device_rates.get(mac, {}) if device.get("online") else {}
            if self._snapshot_ts is not None and time.monotonic() - self._snapshot_ts > 30:
                rates = {}
            device["rx_bps"] = rates.get("rx_bps")
            device["tx_bps"] = rates.get("tx_bps")
            ip = device.get("ip")
            if ip and self._snapshot_prev:
                device["rx_bytes"] = self._snapshot_prev.get("down", {}).get(ip)
                device["tx_bytes"] = self._snapshot_prev.get("up", {}).get(ip)
            device["blocked_attempts"] = self._blocked_prev.get(mac, 0)
            if device.get("newly_discovered") and self.config.monitoring.new_device_alerts:
                self._alert("new_device", "warning", "New device discovered",
                            f"{mac} appeared at {device.get('ip') or 'unknown IP'} "
                            f"({device.get('vendor') or 'unknown vendor'}). Review it in Devices.",
                            mac=mac, metric="discovered", dedupe=f"new-device:{mac}", within=86400)
            was_online = self._online_prev.get(mac, False)
            if device["online"] and not was_online:
                self._online_since[mac] = time.monotonic()
                self.db.add_event("device_online", f"Device {mac} connected",
                                  meta={"mac": mac, "ip": device.get("ip")})
            elif not device["online"] and was_online:
                self.db.add_event("device_offline", f"Device {mac} disconnected",
                                  meta={"mac": mac, "ip": device.get("ip")})
                self._online_since.pop(mac, None)
            self._online_prev[mac] = bool(device["online"])
        return devices

    def _upstream_dict(self, iface_name: str | None,
                       interfaces: list[netinfo.Interface]) -> dict[str, Any] | None:
        if not iface_name:
            return None
        iface = next((i for i in interfaces if i.name == iface_name), None)
        if iface is None:
            return {"name": iface_name}
        data = iface.as_dict()
        data["gateway"] = netinfo.default_gateway()
        return data

    # ------------------------------------------------------------- accounting
    def _persist_interface_delta(self, name: str, counters: netinfo.IfaceCounters | None,
                                wall: int) -> None:
        if counters is None:
            return
        prev = self._iface_prev.get(name)
        if prev:
            drx = counters.rx_bytes - int(prev.get("rx", 0))
            dtx = counters.tx_bytes - int(prev.get("tx", 0))
            if drx < 0 or dtx < 0:
                drx, dtx = counters.rx_bytes, counters.tx_bytes
            self.db.add_traffic_minute("iface", name, drx, dtx, bucket=wall // 60 * 60)
        self._iface_prev[name] = {"rx": counters.rx_bytes, "tx": counters.tx_bytes}
        self.db.set_counter_state("iface:counters", self._iface_prev)

    def _accounting_ips(self) -> list[str]:
        subnet = self.config.hotspot.subnet
        import ipaddress
        net = ipaddress.ip_network(subnet, strict=False)
        ips = set()
        for lease in self._leases:
            try:
                if ipaddress.ip_address(lease["ip"]) in net:
                    ips.add(lease["ip"])
            except ValueError:
                continue
        for device in self._devices_cache[1] if self._devices_cache else []:
            ip = device.get("ip")
            try:
                if ip and ipaddress.ip_address(ip) in net:
                    ips.add(ip)
            except ValueError:
                continue
        return sorted(ips, key=lambda s: int(ipaddress.ip_address(s)))

    def _reconcile_firewall(self, now: float) -> None:
        if not self._hotspot.get("running"):
            return
        devices = self.db.list_devices()
        blocked = [d["mac"] for d in devices if d.get("blocked")]
        allowed = [d["mac"] for d in devices if d.get("allowed")]
        allowlist = self.db.get_setting("security.allowlist_mode", "0") == "1"
        accounting = self._accounting_ips()
        bypass_active = bool(self._bypass.get("running"))
        payload = {
            "blocked_macs": blocked, "allowed_macs": allowed,
            "allowlist_enabled": allowlist, "accounting_ips": accounting,
            "bypass_active": bypass_active,
        }
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        snapshot = self._helper("nft.snapshot")
        if snapshot is not None:
            self._process_snapshot(snapshot, now)
        if fingerprint == self._last_sync_fingerprint and now - self._last_sync_ts < 330:
            return
        result = self._helper("nft.sync", timeout=20, **payload)
        if result is not None:
            self._last_sync_fingerprint = fingerprint
            self._last_sync_ts = now

    def _process_snapshot(self, snapshot: dict[str, Any], now: float) -> None:
        up = {k: int(v) for k, v in (snapshot.get("up") or {}).items()}
        down = {k: int(v) for k, v in (snapshot.get("down") or {}).items()}
        blocked = {k: int(v) for k, v in (snapshot.get("blocked") or {}).items()}
        allowlist_drops = int(snapshot.get("allowlist_drops") or 0)
        prev = self._snapshot_prev or {}
        prev_up = prev.get("up", {})
        prev_down = prev.get("down", {})
        prev_ts = self._snapshot_ts or now
        elapsed = max(0.5, now - prev_ts)
        ip_to_mac = getattr(self, "_ip_to_mac", {})
        for ip in set(up) | set(down):
            cur_up, cur_down = up.get(ip, 0), down.get(ip, 0)
            old_up, old_down = int(prev_up.get(ip, 0)), int(prev_down.get(ip, 0))
            d_up = cur_up - old_up if cur_up >= old_up else cur_up
            d_down = cur_down - old_down if cur_down >= old_down else cur_down
            mac = ip_to_mac.get(ip)
            if mac and (d_up > 0 or d_down > 0):
                self.db.add_traffic_minute("device", mac, d_down, d_up)
                entry = self._device_rates.setdefault(mac, {"rx_bps": 0.0, "tx_bps": 0.0})
                entry["rx_bps"] = d_down / elapsed
                entry["tx_bps"] = d_up / elapsed
        self._snapshot_prev = {"up": up, "down": down}
        self._snapshot_ts = now
        self.db.set_counter_state("nft:snapshot", {"values": self._snapshot_prev, "ts": now})
        for mac, value in blocked.items():
            old = self._blocked_prev.get(mac, 0)
            delta = value - old if value >= old else value
            if delta > 0:
                self._alert("blocked_attempt", "warning", "Blocked connection attempt",
                            f"{delta} byte(s) from blocked device {mac} were dropped by the firewall.",
                            mac=mac, metric="blocked_bytes", value=float(delta), dedupe=f"blocked:{mac}", within=600)
        self._blocked_prev = blocked
        self.db.set_counter_state("nft:blocked", blocked)
        if allowlist_drops > self._allowlist_prev:
            delta = allowlist_drops - self._allowlist_prev
            self._alert("allowlist_block", "info", "Device rejected by allowlist",
                        f"{delta} byte(s) from non-allowlisted devices were dropped.",
                        metric="allowlist_dropped_bytes", value=float(delta),
                        dedupe="allowlist-drops", within=600)
        self._allowlist_prev = allowlist_drops

    # ---------------------------------------------------------------- alerts
    def _threshold(self, key: str, default: float) -> float:
        raw = self.db.get_setting(f"monitor.{key}")
        try:
            return float(raw) if raw is not None else default
        except ValueError:
            return default

    def _alert(self, kind: str, severity: str, title: str, detail: str, *,
               mac: str | None = None, metric: str | None = None,
               value: float | None = None, threshold: float | None = None,
               dedupe: str | None = None, within: int = 3600) -> None:
        key = dedupe or f"{kind}:{mac or 'global'}"
        if self.db.has_recent_alert(key, within):
            return
        self.db.add_alert(kind=kind, severity=severity, title=title, detail=detail,
                          mac=mac, metric=metric, value=value, threshold=threshold,
                          dedupe_key=key)

    def _check_alerts(self, upstream_rate: dict[str, float],
                      devices: list[dict[str, Any]]) -> None:
        m = self.config.monitoring
        down_limit = self._threshold("download_alert_mbps", m.download_alert_mbps) * 1_000_000 / 8
        up_limit = self._threshold("upload_alert_mbps", m.upload_alert_mbps) * 1_000_000 / 8
        rx, tx = upstream_rate.get("rx_bps", 0), upstream_rate.get("tx_bps", 0)
        if rx > down_limit:
            self._alert("download_spike", "warning", "High download rate",
                        f"Download reached {format_bytes(rx)}/s (threshold {format_bytes(down_limit)}/s).",
                        metric="download_bps", value=rx, threshold=down_limit, dedupe="rate:download", within=900)
        if tx > up_limit:
            self._alert("upload_spike", "warning", "High upload rate",
                        f"Upload reached {format_bytes(tx)}/s (threshold {format_bytes(up_limit)}/s).",
                        metric="upload_bps", value=tx, threshold=up_limit, dedupe="rate:upload", within=900)
        # Relative spike detection over the last ~4 minutes of samples.
        self._rate_window.append(rx)
        if len(self._rate_window) > 120:
            self._rate_window.pop(0)
        if len(self._rate_window) >= 30:
            median = statistics.median(self._rate_window[:-1] or [0])
            if median > 0 and rx > median * 6 and rx > 500_000:
                self._alert("traffic_spike", "warning", "Unusual download spike",
                            f"Current download {format_bytes(rx)}/s is over 6x the recent median "
                            f"({format_bytes(median)}/s).", metric="download_bps", value=rx,
                            threshold=median * 6, dedupe="spike:download", within=600)
        # Per-device daily limits and upload-heavy activity.
        midnight = local_day_start()
        limit_bytes = self._threshold("device_daily_limit_gb", m.device_daily_limit_gb) * 1_000_000_000
        for device in devices:
            mac = device["mac"]
            usage = self.db.connection().execute(
                "SELECT COALESCE(SUM(rx_bytes),0), COALESCE(SUM(tx_bytes),0) FROM traffic_minute "
                "WHERE scope='device' AND key=? AND bucket >= ?", (mac, midnight)
            ).fetchone()
            rx_d, tx_d = int(usage[0]), int(usage[1])
            if rx_d + tx_d > limit_bytes:
                self._alert("device_quota", "warning", "Device exceeded daily bandwidth limit",
                            f"{device.get('label') or device.get('hostname') or mac} used "
                            f"{format_bytes(rx_d + tx_d)} today (limit {format_bytes(limit_bytes)}).",
                            mac=mac, metric="daily_total_bytes", value=float(rx_d + tx_d),
                            threshold=limit_bytes, dedupe=f"quota:{mac}:{utc_day()}", within=86400)
            if tx_d > 500_000_000 and tx_d > 2 * max(rx_d, 1):
                self._alert("upload_heavy", "info", "Device with unusually high upload",
                            f"{device.get('label') or device.get('hostname') or mac} uploaded "
                            f"{format_bytes(tx_d)} vs {format_bytes(rx_d)} downloaded today.",
                            mac=mac, metric="daily_upload_bytes", value=float(tx_d),
                            dedupe=f"upload-heavy:{mac}:{utc_day()}", within=86400)

    def _check_config_change(self, interfaces: list[netinfo.Interface],
                            upstream_iface: str | None) -> None:
        summary = {
            "interfaces": sorted([{"name": i.name, "mac": i.mac, "addresses": i.addresses,
                                   "state": i.operstate} for i in interfaces], key=lambda d: d["name"]),
            "upstream": upstream_iface,
            "gateway": netinfo.default_gateway(),
        }
        digest = hashlib.sha256(json.dumps(summary, sort_keys=True).encode()).hexdigest()
        previous = self.db.get_setting("network.config_hash")
        previous_summary = self.db.get_setting("network.config_summary")
        if previous and previous != digest and self.config.monitoring.config_change_alerts:
            detail = "Network configuration changed."
            if previous_summary:
                try:
                    old = json.loads(previous_summary)
                    old_names = {i["name"]: i for i in old.get("interfaces", [])}
                    new_names = {i["name"]: i for i in summary["interfaces"]}
                    changes = []
                    for name in sorted(set(old_names) | set(new_names)):
                        if name not in old_names:
                            changes.append(f"+ {name}")
                        elif name not in new_names:
                            changes.append(f"- {name}")
                        elif old_names[name] != new_names[name]:
                            changes.append(f"~ {name}")
                    if old.get("upstream") != summary.get("upstream"):
                        changes.append(f"upstream {old.get('upstream')} -> {summary.get('upstream')}")
                    if changes:
                        detail = "Network configuration changed: " + ", ".join(changes[:8])
                except json.JSONDecodeError:
                    pass
            self._alert("config_change", "warning", "Network configuration changed", detail,
                        metric="config_hash", dedupe="config-change", within=600)
            self.db.add_network_event("config_changed", detail)
        self.db.set_setting("network.config_hash", digest)
        self.db.set_setting("network.config_summary", json.dumps(summary))

    def _reconcile_hotspot(self) -> None:
        if not self._hotspot.get("running") and self._hotspot.get("desired_running"):
            result = self._helper("hotspot.reconcile", timeout=120)
            if result and result.get("action") == "failed":
                self._alert("hotspot_recovery_failed", "warning", "Hotspot could not be restarted",
                            f"{result.get('error')}: {result.get('detail')}",
                            dedupe="hotspot-recovery", within=1800)

    def _prune(self) -> None:
        m = self.config.monitoring
        raw_cutoff = utc_now() - m.raw_retention_days * 86400
        self.db.rollup_daily(raw_cutoff)
        day_cutoff = (datetime.now(UTC).timestamp() - m.daily_retention_days * 86400)
        self.db.prune(raw_cutoff, datetime.fromtimestamp(day_cutoff, tz=UTC).strftime("%Y-%m-%d"))
