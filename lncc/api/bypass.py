"""Filtering Bypass Mode (Hiddify) API."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..webctx import ctx_of, helper_call, helper_or_error

router = APIRouter(prefix="/api/bypass", tags=["bypass"])


class BypassStart(BaseModel):
    refresh: bool = False


@router.get("")
def bypass_status(request: Request) -> dict:
    ctx = ctx_of(request)
    status = helper_call(ctx, "bypass.status")
    if status is None:
        return {"unavailable": True, "running": False, "connected": False, "reason": "helper_offline"}
    hotspot = helper_call(ctx, "hotspot.status") or {}
    return {**status, "hotspot_running": bool(hotspot.get("running")),
            "hotspot_available": bool(hotspot.get("available"))}


@router.post("/start")
def bypass_start(request: Request, body: BypassStart) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "bypass.start", timeout=300, refresh=body.refresh)
    ctx.db.add_event("bypass_start", "Filtering Bypass Mode started", actor="admin",
                     meta={"config": result.get("selected_config") if isinstance(result, dict) else None})
    return result


@router.post("/stop")
def bypass_stop(request: Request) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "bypass.stop", timeout=60)
    ctx.db.add_event("bypass_stop", "Filtering Bypass Mode stopped", actor="admin")
    return result


@router.post("/refresh")
def bypass_refresh(request: Request) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "bypass.refresh", timeout=300)
    ctx.db.add_event("bypass_refresh", "Hiddify subscription refreshed and configs re-tested", actor="admin")
    return result
