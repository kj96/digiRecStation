"""FastAPI application factory, auth/CSRF middleware, and HTML views."""

from __future__ import annotations

from pathlib import Path
import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from digirec import __version__
from digirec.config import resolve_config_path
from digirec.logging_setup import correlation_id_var, new_correlation_id
from digirec.web.routes import (
    auth_routes,
    config_routes,
    devices_routes,
    files_routes,
    heatmap_routes,
    live_routes,
    status as status_routes,
)
from digirec.web.security import (
    CSRF_COOKIE_NAME,
    is_authenticated,
    verify_csrf_if_mutating,
)
from digirec.web.state import DashboardServices

_PKG_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _PKG_DIR / "templates"
_STATIC_DIR = _PKG_DIR / "static"

_PUBLIC_PATHS = {
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/login",
}


def _compute_asset_tag() -> str:
    """Compute a short cache-busting tag from static JS/CSS mtimes."""
    tags: list[int] = []
    for name in ("app.js", "styles.css"):
        p = _STATIC_DIR / name
        if p.exists():
            tags.append(int(p.stat().st_mtime))
    return f"{__version__}-{max(tags) if tags else 0}"


def create_app(
    config_path: Path | str | None = None,
    *,
    mock_mode: bool | None = None,
    services: DashboardServices | None = None,
) -> FastAPI:
    """Create configured FastAPI app for digiRecStation dashboard."""
    import os

    app = FastAPI(title="digiRecStation", version=__version__)
    resolved_cfg = resolve_config_path(config_path)
    resolved_mock = (os.environ.get("DIGIREC_MOCK") == "1") if mock_mode is None else mock_mode
    app.state.services = services or DashboardServices(config_path=resolved_cfg, mock_mode=resolved_mock)

    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    app.state.templates = templates
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.middleware("http")
    async def security_and_correlation_middleware(request: Request, call_next):
        cid = new_correlation_id("api")
        tok = correlation_id_var.set(cid)
        try:
            svc: DashboardServices = request.app.state.services
            cfg = svc.get_config()
            path = request.url.path

            is_static = path.startswith("/static/")
            is_public = path in _PUBLIC_PATHS or is_static

            if not is_public and not is_authenticated(request, cfg):
                if path.startswith("/api/"):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Authentication required"},
                    )
                return RedirectResponse(url="/login", status_code=303)

            if path.startswith("/api/"):
                try:
                    verify_csrf_if_mutating(request, cfg)
                except HTTPException as exc:
                    return JSONResponse(
                        status_code=exc.status_code,
                        content={"detail": exc.detail},
                    )

            response = await call_next(request)
            response.headers["X-Correlation-ID"] = cid
            if is_static:
                response.headers.setdefault("Cache-Control", "no-cache")
            return response
        finally:
            correlation_id_var.reset(tok)

    @app.get("/", response_class=HTMLResponse)
    async def index_page(request: Request):
        svc: DashboardServices = request.app.state.services
        cfg = svc.get_config()
        csrf_token = request.cookies.get(CSRF_COOKIE_NAME) or secrets.token_urlsafe(24)
        resp = templates.TemplateResponse(
            request,
            "index.html",
            {
                "version": __version__,
                "asset_tag": _compute_asset_tag(),
                "csrf_token": csrf_token,
                "auth_enabled": cfg.dashboard.auth_enabled,
                "username": cfg.dashboard.auth_username,
            },
        )
        resp.headers["Cache-Control"] = "no-store"
        resp.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_token,
            httponly=False,
            samesite="lax",
        )
        return resp

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        svc: DashboardServices = request.app.state.services
        cfg = svc.get_config()
        if not cfg.dashboard.auth_enabled or is_authenticated(request, cfg):
            return RedirectResponse(url="/", status_code=303)
        csrf_token = request.cookies.get(CSRF_COOKIE_NAME) or secrets.token_urlsafe(24)
        resp = templates.TemplateResponse(
            request,
            "login.html",
            {
                "version": __version__,
                "asset_tag": _compute_asset_tag(),
                "csrf_token": csrf_token,
            },
        )
        resp.headers["Cache-Control"] = "no-store"
        resp.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_token,
            httponly=False,
            samesite="lax",
        )
        return resp

    app.include_router(auth_routes.router)
    app.include_router(status_routes.router)
    app.include_router(config_routes.router)
    app.include_router(devices_routes.router)
    app.include_router(files_routes.router)
    app.include_router(heatmap_routes.router)
    app.include_router(live_routes.router)

    return app
