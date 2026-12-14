"""Shared web application context and rendering helpers."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates

from .config import Config
from .db import Database, iso
from .helper.client import HelperClient, HelperError
from .i18n import I18n
from .security import LoginRateLimiter, SessionSigner
from .services.monitor import Monitor
from .services.oui import OuiDatabase
from .system.metrics import format_bytes, format_duration, format_rate

WEB_ROOT = Path(__file__).resolve().parent / "web"
TEMPLATE_DIR = WEB_ROOT / "templates"
STATIC_DIR = WEB_ROOT / "static"
I18N_DIR = WEB_ROOT / "i18n"
# Changes on every process start so browsers never keep stale JS/CSS after an
# upgrade or restart. Static responses are also served with Cache-Control:
# no-cache, so they revalidate instead of being used blindly.
ASSET_VERSION = str(int(time.time()))


@dataclass
class AppContext:
    config: Config
    db: Database
    monitor: Monitor
    helper: HelperClient
    oui: OuiDatabase
    signer: SessionSigner
    limiter: LoginRateLimiter
    i18n: I18n
    templates: Jinja2Templates


def build_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
    env = templates.env
    env.filters["bytes"] = format_bytes
    env.filters["rate"] = format_rate
    env.filters["duration"] = format_duration
    env.filters["datetime"] = lambda ts: iso(int(ts)) if ts else "—"
    env.filters["timeago"] = time_ago
    env.globals["now"] = lambda: int(time.time())
    return templates


def time_ago(ts: float | None, lang: str = "en") -> str:
    if not ts:
        return "—"
    seconds = max(0, int(time.time() - float(ts)))
    if seconds < 60:
        return "just now" if lang == "en" else "همین حالا"
    if seconds < 3600:
        n = seconds // 60
        return (f"{n} min ago" if lang == "en" else f"{n} دقیقه پیش")
    if seconds < 86400:
        n = seconds // 3600
        return (f"{n} h ago" if lang == "en" else f"{n} ساعت پیش")
    n = seconds // 86400
    return (f"{n} d ago" if lang == "en" else f"{n} روز پیش")


def get_lang(request: Request, ctx: AppContext) -> str:
    query = request.query_params.get("lang")
    if query in ("en", "fa"):
        return query
    cookie = request.cookies.get("lncc_lang")
    if cookie in ("en", "fa"):
        return cookie
    return ctx.config.server.default_language


NAV_ITEMS = [
    {"key": "nav_dashboard", "path": "/", "icon": "grid", "page": "dashboard"},
    {"key": "nav_devices", "path": "/devices", "icon": "devices", "page": "devices"},
    {"key": "nav_hotspot", "path": "/hotspot", "icon": "wifi", "page": "hotspot"},
    {"key": "nav_bypass", "path": "/bypass", "icon": "shield", "page": "bypass"},
    {"key": "nav_security", "path": "/security", "icon": "alert", "page": "security"},
    {"key": "nav_settings", "path": "/settings", "icon": "settings", "page": "settings"},
]


def render(request: Request, ctx: AppContext, template: str, *,
           page: str = "", status_code: int = 200, **context: Any):
    lang = get_lang(request, ctx)
    session = getattr(request.state, "session", None) or {}
    csrf = session.get("csrf", "")
    payload = {
        "request": request,
        "lang": lang,
        "dir": ctx.i18n.direction(lang),
        "t": lambda key: ctx.i18n.t(lang, key),
        "translations_data": ctx.i18n.translations(lang),
        "page": page,
        "nav_items": NAV_ITEMS,
        "app_version": __import__("lncc").__version__,
        "asset_version": ASSET_VERSION,
        "csrf_token": csrf,
        "admin_password_required": bool(ctx.config.server.admin_password_hash),
        "logged_in": session.get("sub") == "admin",
        "helper_running": ctx.helper.available(),
        **context,
    }
    return ctx.templates.TemplateResponse(
        request=request, name=template, context=payload, status_code=status_code
    )


def helper_call(ctx: AppContext, op: str, *, timeout: float | None = None, **params: Any) -> Any:
    """Call the helper for read-only data; returns None when unavailable."""
    try:
        return ctx.helper.call(op, timeout=timeout, **params)
    except HelperError:
        return None


def helper_or_error(ctx: AppContext, op: str, *, timeout: float | None = None, **params: Any) -> Any:
    """Call the helper for a mutating action; raises a clean HTTP error."""
    try:
        return ctx.helper.call(op, timeout=timeout, **params)
    except HelperError as exc:
        code = getattr(exc, "code", "helper_error")
        raise HTTPException(status_code=503, detail={"code": code, "message": str(exc)}) from exc


def sync_firewall_now(ctx: AppContext) -> dict[str, Any]:
    """Reconcile nftables immediately after a device policy change."""
    hotspot = helper_call(ctx, "hotspot.status") or {}
    if not hotspot.get("running"):
        return {"applied": False, "reason": "hotspot_not_running"}
    devices = ctx.db.list_devices()
    bypass = helper_call(ctx, "bypass.status") or {}
    payload = {
        "blocked_macs": [d["mac"] for d in devices if d.get("blocked")],
        "allowed_macs": [d["mac"] for d in devices if d.get("allowed")],
        "allowlist_enabled": ctx.db.get_setting("security.allowlist_mode", "0") == "1",
        "bypass_active": bool(bypass.get("running")),
        "accounting_ips": [],
    }
    return helper_call(ctx, "nft.sync", timeout=20, **payload) or {"applied": False}


def api_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def ctx_of(request: Request) -> AppContext:
    return request.app.state.ctx
