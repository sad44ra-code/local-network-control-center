"""Hotspot management API (Wi-Fi AP, QR, credentials)."""

from __future__ import annotations

import io

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from ..webctx import api_error, ctx_of, helper_call, helper_or_error

router = APIRouter(prefix="/api/hotspot", tags=["hotspot"])

UNAVAILABLE = {"unavailable": True, "running": False, "available": False}


class HotspotSettings(BaseModel):
    ssid: str | None = Field(default=None, min_length=1, max_length=32)
    security: str | None = Field(default=None, pattern="^(wpa2|wpa3|wpa2-wpa3)$")
    channel: int | None = Field(default=None, ge=0, le=196)
    hidden: bool | None = None


class PasswordChange(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=63)
    length: int | None = Field(default=None, ge=8, le=63)


class RouteModeChange(BaseModel):
    mode: str = Field(pattern="^(vpn|direct)$")


@router.get("")
def hotspot_status(request: Request) -> dict:
    ctx = ctx_of(request)
    status = helper_call(ctx, "hotspot.status")
    if status is None:
        return {**UNAVAILABLE, "reason": "helper_offline"}
    config = helper_call(ctx, "hotspot.config") or {}
    return {**status, "config": config}


@router.post("/start")
def hotspot_start(request: Request) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "hotspot.start", timeout=120)
    ctx.db.add_event("hotspot_start", "Hotspot started", actor="admin")
    return result


@router.post("/stop")
def hotspot_stop(request: Request) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "hotspot.stop", timeout=120)
    ctx.db.add_event("hotspot_stop", "Hotspot stopped", actor="admin")
    return result


@router.post("/configure")
def hotspot_configure(request: Request, body: HotspotSettings) -> dict:
    ctx = ctx_of(request)
    params = body.model_dump(exclude_none=True)
    if not params:
        raise api_error(400, "no_fields", "nothing to change")
    result = helper_or_error(ctx, "hotspot.configure", timeout=180, **params)
    ctx.db.add_event("hotspot_configure", f"Hotspot settings changed: {', '.join(sorted(params))}", actor="admin")
    return result


@router.post("/password")
def hotspot_password(request: Request, body: PasswordChange) -> dict:
    ctx = ctx_of(request)
    if body.password is None and body.length is None:
        raise api_error(400, "no_fields", "provide a password or a length for generation")
    params: dict = {}
    if body.password is not None:
        params["password"] = body.password
    if body.length is not None:
        params["length"] = body.length
    result = helper_or_error(ctx, "hotspot.set_password", timeout=180, **params)
    # The plaintext password is returned exactly once to the local admin UI.
    ctx.db.add_event("hotspot_password", "Hotspot Wi-Fi password changed", actor="admin")
    return result


@router.get("/qr")
def hotspot_qr(request: Request) -> Response:
    import qrcode
    import qrcode.image.svg

    ctx = ctx_of(request)
    data = helper_call(ctx, "hotspot.qr")
    if not data or not data.get("payload"):
        raise api_error(503, "qr_unavailable",
                        "QR code needs the privileged helper and a configured hotspot password.")
    image = qrcode.make(data["payload"], image_factory=qrcode.image.svg.SvgPathImage)
    buffer = io.BytesIO()
    image.save(buffer)
    return Response(content=buffer.getvalue(), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store, private"})


@router.get("/route-mode")
def route_mode(request: Request) -> dict:
    ctx = ctx_of(request)
    data = helper_call(ctx, "hotspot.route_mode")
    if data is None:
        return {"unavailable": True, "mode": "vpn", "applied": False, "vpn_path": "none"}
    return data


@router.post("/route-mode")
def set_route_mode(request: Request, body: RouteModeChange) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "hotspot.set_route_mode", mode=body.mode)
    ctx.db.add_event("hotspot_route_mode", f"Hotspot route mode set to {body.mode}", actor="admin")
    return result


@router.post("/resume-auto")
def resume_auto(request: Request) -> dict:
    ctx = ctx_of(request)
    result = helper_or_error(ctx, "hotspot.resume_auto")
    ctx.db.add_event("hotspot_resume_auto", "Automatic LAN/Wi-Fi switching resumed", actor="admin")
    return result
