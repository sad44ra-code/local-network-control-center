"""FastAPI application factory: pages, login, middleware and API wiring."""

from __future__ import annotations

import hmac
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import bypass as bypass_api
from .api import dashboard as dashboard_api
from .api import devices as devices_api
from .api import hotspot as hotspot_api
from .api import security as security_api
from .api import settings as settings_api
from .config import Config
from .db import Database
from .helper.client import HelperClient
from .i18n import I18n
from .security import (
    CSRF_HEADER,
    SECURITY_HEADERS,
    SESSION_COOKIE,
    LoginRateLimiter,
    SessionSigner,
    client_allowed,
    load_or_create_secret,
    verify_password,
)
from .services.monitor import Monitor
from .services.oui import OuiDatabase
from .webctx import (
    I18N_DIR,
    STATIC_DIR,
    AppContext,
    build_templates,
    get_lang,
    render,
)

LOGIN_CSRF_COOKIE = "lncc_login_csrf"
LANG_COOKIE = "lncc_lang"
PUBLIC_PREFIXES = ("/static/",)
PUBLIC_PATHS = {"/login", "/healthz", "/favicon.ico"}


def _cookie(response, name: str, value: str, *, max_age: int, http_only: bool = True) -> None:
    response.set_cookie(name, value, max_age=max_age, httponly=http_only,
                        samesite="strict", path="/", secure=False)


def _csrf_valid(session: dict | None, token: str | None) -> bool:
    if not session or not token:
        return False
    expected = session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(expected, token)


def _form_csrf_token(form) -> str | None:
    token = form.get("csrf_token") if form is not None else None
    return token if isinstance(token, str) else None


def create_app(config: Config | None = None, *, start_monitor: bool = True) -> FastAPI:
    config = config or Config.load()
    state_dir = Path(config.paths.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    Path(config.paths.db_path).parent.mkdir(parents=True, exist_ok=True)

    db = Database(config.paths.db_path)
    helper = HelperClient(config.paths.helper_socket)
    oui = OuiDatabase(config.paths.oui_file)
    signer = SessionSigner(
        load_or_create_secret(state_dir / "session-secret"),
        max_age_seconds=config.server.session_hours * 3600,
    )
    limiter = LoginRateLimiter(config.server.login_max_attempts, config.server.login_window_seconds)
    i18n = I18n(I18N_DIR)
    monitor = Monitor(config, db, helper, oui)

    ctx = AppContext(config=config, db=db, monitor=monitor, helper=helper, oui=oui,
                     signer=signer, limiter=limiter, i18n=i18n, templates=build_templates())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_monitor:
            monitor.start()
        try:
            yield
        finally:
            if start_monitor:
                monitor.stop()
                monitor.join(timeout=5)

    app = FastAPI(title="Local Network Control Center", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.ctx = ctx
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # --------------------------------------------------------------- access
    @app.middleware("http")
    async def access_control(request: Request, call_next):
        client_ip = request.client.host if request.client else "127.0.0.1"
        if not client_allowed(client_ip, config.server.bind, config.server.allowed_management_cidrs):
            return JSONResponse(
                {"detail": {"code": "forbidden",
                            "message": "This dashboard only accepts local or authorized management connections."}},
                status_code=403,
            )
        path = request.url.path
        is_api = path.startswith("/api/")
        session = signer.verify(request.cookies.get(SESSION_COOKIE))
        new_session_cookie: str | None = None
        if session is None:
            token, _ = signer.issue(language=get_lang(request, ctx))
            session = signer.verify(token) or {}
            new_session_cookie = token
        request.state.session = session

        password_required = bool(config.server.admin_password_hash)
        public = path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
        authenticated = (not password_required) or session.get("sub") == "admin"

        login_csrf = request.cookies.get(LOGIN_CSRF_COOKIE)
        set_login_csrf: str | None = None
        if path == "/login" and request.method == "GET":
            if not login_csrf:
                login_csrf = secrets.token_urlsafe(32)
                set_login_csrf = login_csrf
            request.state.login_csrf = login_csrf

        if not public and not authenticated:
            if is_api:
                return JSONResponse({"detail": {"code": "auth_required", "message": "Sign in required"}},
                                    status_code=401)
            target = path + (("?" + request.url.query) if request.url.query else "")
            return RedirectResponse(f"/login?next={quote(target)}", status_code=303)

        # CSRF for authenticated mutating requests.
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and path != "/login":
            origin = request.headers.get("origin")
            if origin:
                if urlparse(origin).netloc != request.headers.get("host", ""):
                    return JSONResponse({"detail": {"code": "csrf", "message": "Cross-origin request rejected"}},
                                        status_code=403)
            token = request.headers.get(CSRF_HEADER)
            if not token:
                content_type = request.headers.get("content-type", "")
                if "form-urlencoded" in content_type or "multipart/form-data" in content_type:
                    form = await request.form()
                    token = _form_csrf_token(form)
            if not _csrf_valid(session, token):
                return JSONResponse({"detail": {"code": "csrf", "message": "Invalid or missing CSRF token"}},
                                    status_code=403)

        response = await call_next(request)
        if new_session_cookie and request.method == "GET":
            _cookie(response, SESSION_COOKIE, new_session_cookie, max_age=config.server.session_hours * 3600)
        if set_login_csrf:
            _cookie(response, LOGIN_CSRF_COOKIE, set_login_csrf, max_age=600, http_only=False)
        lang_param = request.query_params.get("lang")
        if lang_param in ("en", "fa"):
            _cookie(response, LANG_COOKIE, lang_param, max_age=365 * 86400)
        return response

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        else:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # --------------------------------------------------------------- routers
    for module in (dashboard_api, devices_api, hotspot_api, bypass_api, security_api, settings_api):
        app.include_router(module.router)

    # ----------------------------------------------------------------- pages
    @app.get("/")
    def page_dashboard(request: Request):
        return render(request, ctx, "dashboard.html", page="dashboard")

    @app.get("/devices")
    def page_devices(request: Request):
        return render(request, ctx, "devices.html", page="devices")

    @app.get("/hotspot")
    def page_hotspot(request: Request):
        return render(request, ctx, "hotspot.html", page="hotspot")

    @app.get("/bypass")
    def page_bypass(request: Request):
        return render(request, ctx, "bypass.html", page="bypass")

    @app.get("/security")
    def page_security(request: Request):
        return render(request, ctx, "security.html", page="security")

    @app.get("/settings")
    def page_settings(request: Request):
        return render(request, ctx, "settings.html", page="settings")

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    # ----------------------------------------------------------------- login
    @app.get("/login")
    def login_page(request: Request):
        if not config.server.admin_password_hash:
            return RedirectResponse("/", status_code=303)
        if (request.state.session or {}).get("sub") == "admin":
            return RedirectResponse("/", status_code=303)
        return render(request, ctx, "login.html", page="login",
                      csrf_token=request.state.login_csrf, error=None,
                      next=request.query_params.get("next", "/"))

    @app.post("/login")
    async def login_submit(request: Request):
        if not config.server.admin_password_hash:
            return RedirectResponse("/", status_code=303)
        form = await request.form()
        password = form.get("password")
        next_url = form.get("next") or "/"
        login_token = form.get("csrf_token")
        login_cookie = request.cookies.get(LOGIN_CSRF_COOKIE)
        if (not isinstance(login_token, str) or not login_cookie
                or not hmac.compare_digest(login_cookie, login_token)):
            return JSONResponse({"detail": {"code": "csrf", "message": "Invalid login CSRF token"}},
                                status_code=403)
        if not isinstance(next_url, str) or not next_url.startswith("/") or next_url.startswith("//"):
            next_url = "/"
        client_ip = request.client.host if request.client else "127.0.0.1"
        if limiter.blocked(client_ip):
            return render(request, ctx, "login.html", page="login", status_code=429,
                          csrf_token=request.state.login_csrf if hasattr(request.state, "login_csrf")
                          else request.cookies.get(LOGIN_CSRF_COOKIE),
                          error=ctx.i18n.t(get_lang(request, ctx), "too_many_attempts"), next=next_url)
        if not isinstance(password, str) or not verify_password(password, config.server.admin_password_hash):
            limiter.failure(client_ip)
            return render(request, ctx, "login.html", page="login", status_code=401,
                          csrf_token=request.cookies.get(LOGIN_CSRF_COOKIE),
                          error=ctx.i18n.t(get_lang(request, ctx), "invalid_password"), next=next_url)
        limiter.reset(client_ip)
        token, _ = signer.issue(sub="admin", language=get_lang(request, ctx))
        response = RedirectResponse(next_url, status_code=303)
        _cookie(response, SESSION_COOKIE, token, max_age=config.server.session_hours * 3600)
        response.delete_cookie(LOGIN_CSRF_COOKIE, path="/")
        return response

    @app.post("/logout")
    def logout(request: Request):
        response = RedirectResponse("/login" if config.server.admin_password_hash else "/", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    return app
