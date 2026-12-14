"""Settings, usage history and health endpoints."""

from __future__ import annotations

import time

from fastapi import APIRouter, Request

from ..webctx import ctx_of, helper_call

router = APIRouter(tags=["settings"])

PERIODS = {"day": 1, "week": 7, "month": 30, "year": 365}


@router.get("/api/settings")
def settings(request: Request) -> dict:
    ctx = ctx_of(request)
    helper_info = helper_call(ctx, "system.info")
    return {
        "config": ctx.config.redacted(),
        "version": __import__("lncc").__version__,
        "database": ctx.db.stats(),
        "helper": {
            "available": ctx.helper.available(),
            "system": helper_info,
        },
        "paths": {
            "db": str(ctx.config.paths.db_path),
            "helper_socket": str(ctx.config.paths.helper_socket),
            "state": str(ctx.config.paths.state_dir),
        },
        "bind": {"address": ctx.config.server.bind, "port": ctx.config.server.port},
        "admin_password_configured": bool(ctx.config.server.admin_password_hash),
        "retention": {
            "raw_days": ctx.config.monitoring.raw_retention_days,
            "daily_days": ctx.config.monitoring.daily_retention_days,
        },
    }


@router.get("/api/usage")
def usage(request: Request, period: str = "day", scope: str = "iface",
          key: str | None = None, bucket: int = 3600) -> dict:
    ctx = ctx_of(request)
    days = PERIODS.get(period, 1)
    since = int(time.time()) - days * 86400
    series = ctx.db.timeseries(scope, key, since, bucket_seconds=bucket)
    totals = ctx.db.usage_since(since, scope=scope if scope in ("iface", "device") else None)
    return {"period": period, "scope": scope, "key": key, "series": series, "totals": totals}


@router.get("/api/top-consumers")
def top_consumers(request: Request, days: int = 1, limit: int = 10) -> dict:
    ctx = ctx_of(request)
    since = int(time.time()) - max(1, min(days, 365)) * 86400
    rows = ctx.db.top_consumers(since, limit=max(1, min(limit, 50)))
    devices = {d["mac"]: d for d in ctx.db.list_devices()}
    for row in rows:
        device = devices.get(row["mac"]) or {}
        row["label"] = device.get("label") or device.get("hostname")
        row["vendor"] = device.get("vendor")
    return {"consumers": rows, "since": since}


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "service": "lncc", "time": int(time.time())}
