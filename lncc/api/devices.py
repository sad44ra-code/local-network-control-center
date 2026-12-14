"""Device inventory, metadata and access-control endpoints."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..config import normalize_mac
from ..db import local_day_start
from ..webctx import api_error, ctx_of, sync_firewall_now

router = APIRouter(prefix="/api/devices", tags=["devices"])


class DeviceUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=1000)
    hostname: str | None = Field(default=None, max_length=255)
    trusted: bool | None = None
    blocked: bool | None = None
    allowed: bool | None = None


def _mac(value: str) -> str:
    try:
        return normalize_mac(value)
    except ValueError as exc:
        raise api_error(400, "invalid_mac", str(exc)) from exc


def _live_device(request: Request, mac: str) -> dict[str, Any] | None:
    for device in ctx_of(request).monitor.snapshot().get("devices", []):
        if device.get("mac") == mac:
            return device
    return None


@router.get("")
def list_devices(request: Request, q: str = "", state: str = "all", flag: str = "all") -> dict:
    ctx = ctx_of(request)
    devices = ctx.monitor.snapshot().get("devices", [])
    query = q.strip().lower()
    filtered = []
    for device in devices:
        if query:
            haystack = " ".join(str(device.get(k) or "") for k in
                                ("mac", "ip", "hostname", "vendor", "label", "notes")).lower()
            if query not in haystack:
                continue
        if state == "online" and not device.get("online"):
            continue
        if state == "offline" and device.get("online"):
            continue
        if flag == "blocked" and not device.get("blocked"):
            continue
        if flag == "trusted" and not device.get("trusted"):
            continue
        if flag == "unknown" and device.get("trusted"):
            continue
        if flag == "allowed" and not device.get("allowed"):
            continue
        filtered.append(device)
    counts = {
        "total": len(devices),
        "online": sum(1 for d in devices if d.get("online")),
        "blocked": sum(1 for d in devices if d.get("blocked")),
        "trusted": sum(1 for d in devices if d.get("trusted")),
    }
    return {"devices": filtered, "counts": counts}


@router.get("/{mac_address}")
def device_detail(request: Request, mac_address: str) -> dict:
    ctx = ctx_of(request)
    mac = _mac(mac_address)
    stored = ctx.db.get_device(mac)
    if stored is None:
        raise api_error(404, "not_found", "device not found")
    live = _live_device(request, mac)
    midnight = local_day_start()
    usage = ctx.db.connection().execute(
        "SELECT COALESCE(SUM(rx_bytes),0), COALESCE(SUM(tx_bytes),0) FROM traffic_minute "
        "WHERE scope='device' AND key=? AND bucket >= ?", (mac, midnight)
    ).fetchone()
    events = [e for e in ctx.db.recent_events(200) if (e.get("meta") or {}).get("mac") == mac][:30]
    return {
        "device": {**stored, **(live or {})},
        "usage_today": {"rx_bytes": int(usage[0]), "tx_bytes": int(usage[1])},
        "events": events,
    }


@router.patch("/{mac_address}")
def update_device(request: Request, mac_address: str, body: DeviceUpdate) -> dict:
    ctx = ctx_of(request)
    mac = _mac(mac_address)
    if ctx.db.get_device(mac) is None:
        raise api_error(404, "not_found", "device not found")
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise api_error(400, "no_fields", "no fields to update")
    if fields.get("blocked") is True:
        fields["allowed"] = False
    if fields.get("allowed") is True:
        fields["blocked"] = False
    ctx.db.update_device(mac, **fields)
    ctx.db.add_event("device_updated", f"Device {mac} policy/metadata updated: {', '.join(sorted(fields))}",
                     actor="admin", meta={"mac": mac, "fields": sorted(fields)})
    firewall = sync_firewall_now(ctx)
    return {"ok": True, "device": ctx.db.get_device(mac), "firewall": firewall}


@router.get("/{mac_address}/history")
def device_history(request: Request, mac_address: str, hours: int = 24, bucket: int = 300) -> dict:
    ctx = ctx_of(request)
    mac = _mac(mac_address)
    hours = max(1, min(hours, 24 * 365))
    bucket = max(60, min(bucket, 86400))
    since = int(time.time()) - hours * 3600
    series = ctx.db.timeseries("device", mac, since, bucket_seconds=bucket)
    events = [e for e in ctx.db.recent_events(200) if (e.get("meta") or {}).get("mac") == mac][:50]
    return {"mac": mac, "hours": hours, "bucket_seconds": bucket, "series": series, "events": events}
