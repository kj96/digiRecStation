"""Optional LAN authentication endpoints (session cookie + API token)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from digirec.config import verify_password
from digirec.web.security import (
    SESSION_COOKIE_NAME,
    is_authenticated,
    sign_session_token,
)
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(default="admin", min_length=1, max_length=64)
    password: str | None = Field(default=None, max_length=256)
    token: str | None = Field(default=None, max_length=256)


@router.get("/me")
async def auth_status(request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    return {
        "auth_enabled": cfg.dashboard.auth_enabled,
        "auth_mode": cfg.dashboard.auth_mode,
        "authenticated": is_authenticated(request, cfg),
        "username": cfg.dashboard.auth_username if cfg.dashboard.auth_enabled else "local",
    }


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    dash = cfg.dashboard

    if not dash.auth_enabled:
        return {"ok": True, "auth_enabled": False}

    ok = False
    if payload.token and dash.api_token and hmac.compare_digest(payload.token.strip(), dash.api_token):
        ok = True
    elif (
        payload.password
        and hmac.compare_digest(payload.username.strip(), dash.auth_username)
        and verify_password(payload.password, dash.auth_password_hash)
    ):
        ok = True

    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    ttl_hours = max(1, int(dash.session_ttl_hours))
    signed = sign_session_token(dash.auth_username, dash.session_secret, ttl_hours=ttl_hours)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=signed,
        httponly=True,
        samesite="lax",
        max_age=ttl_hours * 3600,
    )
    return {"ok": True, "username": dash.auth_username}


@router.post("/logout")
async def logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}
