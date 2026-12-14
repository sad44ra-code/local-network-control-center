"""Security center API: alerts, events, thresholds and allowlist mode."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..webctx import api_error, ctx_of, sync_firewall_now

router = APIRouter(prefix="/api/security", tags=["security"])


class Thresholds(BaseModel):
    download_alert_mbps: float | None = Field(default=None, ge=0.1, le=1_000_000)
    upload_alert_mbps: float | None = Field(default=None, ge=0.1, le=1_000_000)
    device_daily_limit_gb: float | None = Field(default=None, ge=0.1, le=1_000_000)
    allowlist_mode: bool | None = None


@router.get("/alerts")
def alerts(request: Request, limit: int = 100, unacknowledged_only: bool = False) -> dict:
    ctx = ctx_of(request)
    rows = ctx.db.recent_alerts(limit=max(1, min(limit, 500)),
                               include_acknowledged=not unacknowledged_only)
    labels = {d["mac"]: d for d in ctx.db.list_devices()}
    for row in rows:
        device = labels.get(row.get("mac") or "")
        row["device_label"] = (device or {}).get("label") or (device or {}).get("hostname")
    return {"alerts": rows}


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(request: Request, alert_id: int) -> dict:
    ctx = ctx_of(request)
    if not ctx.db.acknowledge_alert(alert_id):
        raise api_error(404, "not_found", "alert not found")
    return {"ok": True}


@router.get("/events")
def events(request: Request, limit: int = 100) -> dict:
    ctx = ctx_of(request)
    return {
        "events": ctx.db.recent_events(limit=max(1, min(limit, 300))),
        "network_events": ctx.db.recent_network_events(limit=50),
    }


@router.get("/thresholds")
def get_thresholds(request: Request) -> dict:
    ctx = ctx_of(request)
    config = ctx.config.monitoring

    def value(key: str, default: float) -> float:
        raw = ctx.db.get_setting(f"monitor.{key}")
        try:
            return float(raw) if raw is not None else default
        except ValueError:
            return default

    return {
        "download_alert_mbps": value("download_alert_mbps", config.download_alert_mbps),
        "upload_alert_mbps": value("upload_alert_mbps", config.upload_alert_mbps),
        "device_daily_limit_gb": value("device_daily_limit_gb", config.device_daily_limit_gb),
        "allowlist_mode": ctx.db.get_setting("security.allowlist_mode", "0") == "1",
    }


@router.post("/thresholds")
def set_thresholds(request: Request, body: Thresholds) -> dict:
    ctx = ctx_of(request)
    fields = body.model_dump(exclude_none=True)
    for key in ("download_alert_mbps", "upload_alert_mbps", "device_daily_limit_gb"):
        if key in fields:
            ctx.db.set_setting(f"monitor.{key}", str(fields[key]))
    if "allowlist_mode" in fields:
        ctx.db.set_setting("security.allowlist_mode", "1" if fields["allowlist_mode"] else "0")
        ctx.db.add_event("allowlist_mode",
                         f"Allowlist-only mode {'enabled' if fields['allowlist_mode'] else 'disabled'}",
                         actor="admin")
        sync_firewall_now(ctx)
    return get_thresholds(request)
