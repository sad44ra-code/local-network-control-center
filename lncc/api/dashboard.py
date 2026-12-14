"""Dashboard and live-metric API endpoints."""

from __future__ import annotations

import time

from fastapi import APIRouter, Request

from ..db import local_day_start
from ..webctx import ctx_of

router = APIRouter(prefix="/api", tags=["dashboard"])


def _midnight() -> int:
    return local_day_start()


@router.get("/dashboard")
def dashboard(request: Request) -> dict:
    ctx = ctx_of(request)
    live = ctx.monitor.snapshot()
    now = int(time.time())
    usage_today = ctx.db.usage_since(_midnight(), scope="iface")
    devices = live.get("devices", [])
    summary = {
        "online": sum(1 for d in devices if d.get("online")),
        "total": len(devices),
        "blocked": sum(1 for d in devices if d.get("blocked")),
        "trusted": sum(1 for d in devices if d.get("trusted")),
        "unknown": sum(1 for d in devices if not d.get("trusted")),
        "allowlisted": sum(1 for d in devices if d.get("allowed")),
    }
    upstream = live.get("upstream")
    return {
        "generated_at": now,
        "network": {
            "internet_ok": live.get("internet_ok"),
            "latency_ms": live.get("latency_ms"),
            "upstream": upstream,
            "uptime_seconds": (now - live["network_since"]) if live.get("network_since") else None,
            "system_uptime_seconds": live.get("system_uptime_seconds"),
        },
        "interfaces": live.get("interfaces", []),
        "wireless": live.get("wireless", {}),
        "rates": live.get("rates", {}),
        "totals": {
            "rx_bytes": live.get("total_rx_bytes"),
            "tx_bytes": live.get("total_tx_bytes"),
            "today": usage_today,
        },
        "devices": summary,
        "speed_history": live.get("speed_history", []),
        "hotspot": live.get("hotspot", {}),
        "bypass": live.get("bypass", {}),
        "helper_available": live.get("helper_available", False),
        "alerts": ctx.db.recent_alerts(limit=5),
        "top_consumers": ctx.db.top_consumers(_midnight(), limit=5),
        "updated_at": live.get("updated_at"),
    }


@router.get("/traffic/live")
def traffic_live(request: Request) -> dict:
    ctx = ctx_of(request)
    live = ctx.monitor.snapshot()
    upstream = live.get("upstream") or {}
    name = upstream.get("name") or ""
    rate = (live.get("rates") or {}).get(name, {"rx_bps": 0.0, "tx_bps": 0.0})
    return {
        "ts": int(time.time()),
        "upstream": name,
        "rx_bps": rate.get("rx_bps", 0.0),
        "tx_bps": rate.get("tx_bps", 0.0),
        "total_rx_bytes": live.get("total_rx_bytes"),
        "total_tx_bytes": live.get("total_tx_bytes"),
        "internet_ok": live.get("internet_ok"),
        "latency_ms": live.get("latency_ms"),
        "history": live.get("speed_history", []),
        "helper_available": live.get("helper_available", False),
    }


@router.get("/interfaces")
def interfaces(request: Request) -> dict:
    live = ctx_of(request).monitor.snapshot()
    return {
        "interfaces": live.get("interfaces", []),
        "upstream": live.get("upstream"),
        "wireless": live.get("wireless", {}),
    }
