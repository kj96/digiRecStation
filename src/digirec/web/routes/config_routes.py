"""Configuration, audio parameters, storage validation, and recorder command routes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from digirec.config import (
    FORMAT_POWER_LOSS_INFO,
    AppConfig,
    AudioActivityConfig,
    AudioQualityConfig,
    hash_password,
)
from digirec.platform import read_system_metrics
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api", tags=["config"])


class ConfigUpdateRequest(BaseModel):
    max_duration_mins: int | None = Field(default=None, ge=1, le=1440)
    heartbeat_secs: int | None = Field(default=None, ge=1, le=300)
    storage_dir: str | None = Field(default=None, min_length=1, max_length=512)
    create_storage_dir: bool = True
    auto_record_on_plugin: bool | None = None
    retention_min_free_mb: int | None = Field(default=None, ge=50, le=100000)
    auto_prune_oldest: bool | None = None
    backend_preference: Literal["auto", "alsa", "pipewire", "pulseaudio", "mock"] | None = None
    apply_mode: Literal["next_chunk", "immediate"] | None = None
    apply_now: bool = False
    quality: AudioQualityConfig | None = None
    activity: AudioActivityConfig | None = None

    # Optional LAN auth settings
    auth_enabled: bool | None = None
    auth_mode: Literal["password", "token", "both"] | None = None
    auth_username: str | None = Field(default=None, min_length=1, max_length=64)
    new_password: str | None = Field(default=None, min_length=6, max_length=128)
    rotate_api_token: bool = False


class RecorderCommandRequest(BaseModel):
    action: Literal["rollover_now", "reload_config", "reprobe"]


def _sanitize_config_for_api(cfg: AppConfig) -> dict[str, Any]:
    raw = cfg.model_dump(mode="json")
    dash = raw["dashboard"]
    has_password = bool(dash.pop("auth_password_hash", ""))
    dash.pop("session_secret", None)
    dash["has_password"] = has_password
    return {
        "config": raw,
        "format_info": FORMAT_POWER_LOSS_INFO,
        "storage_metrics": read_system_metrics(cfg.recorder.storage_dir),
    }


@router.get("/config")
async def get_config(request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    return _sanitize_config_for_api(svc.get_config())


@router.put("/config")
async def update_config(payload: ConfigUpdateRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()

    if payload.storage_dir is not None:
        raw_dir = payload.storage_dir.strip()
        if "\x00" in raw_dir:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid storage_dir")
        target = Path(raw_dir)
        if not target.is_absolute():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="storage_dir must be an absolute path",
            )
        if not target.exists():
            if payload.create_storage_dir:
                try:
                    target.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot create storage directory {target}: {exc}",
                    )
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Storage directory does not exist: {target}",
                )
        if not target.is_dir() or not os.access(target, os.W_OK):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Storage directory is not writable: {target}",
            )
        cfg.recorder.storage_dir = str(target)

    if payload.max_duration_mins is not None:
        cfg.recorder.max_duration_mins = payload.max_duration_mins
    if payload.heartbeat_secs is not None:
        cfg.recorder.heartbeat_secs = payload.heartbeat_secs
    if payload.auto_record_on_plugin is not None:
        cfg.recorder.auto_record_on_plugin = payload.auto_record_on_plugin
    if payload.retention_min_free_mb is not None:
        cfg.recorder.retention_min_free_mb = payload.retention_min_free_mb
    if payload.auto_prune_oldest is not None:
        cfg.recorder.auto_prune_oldest = payload.auto_prune_oldest
    if payload.backend_preference is not None:
        cfg.recorder.backend_preference = payload.backend_preference
    if payload.apply_mode is not None:
        cfg.recorder.apply_mode = payload.apply_mode
    if payload.quality is not None:
        cfg.recorder.quality = payload.quality
    if payload.activity is not None:
        cfg.recorder.activity = payload.activity

    # Optional LAN authentication updates
    if payload.auth_username is not None:
        cfg.dashboard.auth_username = payload.auth_username.strip()
    if payload.new_password is not None:
        cfg.dashboard.auth_password_hash = hash_password(payload.new_password)
    if payload.auth_mode is not None:
        cfg.dashboard.auth_mode = payload.auth_mode
    if payload.rotate_api_token:
        import secrets

        cfg.dashboard.api_token = secrets.token_urlsafe(24)
    if payload.auth_enabled is not None:
        if (
            payload.auth_enabled
            and cfg.dashboard.auth_mode in ("password", "both")
            and not cfg.dashboard.auth_password_hash
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Set a password (at least 6 characters) before enabling password authentication.",
            )
        cfg.dashboard.auth_enabled = payload.auth_enabled

    svc.save_config(cfg)
    action = "rollover_now" if payload.apply_now else "reload_config"
    cmd_res = svc.send_recorder_command(cfg, action)
    result = _sanitize_config_for_api(cfg)
    result["applied"] = cmd_res
    return result


@router.post("/recorder/command")
async def recorder_command(payload: RecorderCommandRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    return svc.send_recorder_command(cfg, payload.action)
