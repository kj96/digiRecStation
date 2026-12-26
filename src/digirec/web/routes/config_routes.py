"""Configuration, audio parameters, storage validation, and recorder command routes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from digirec.config import (
    FILENAME_PREFIX_RE,
    FORMAT_POWER_LOSS_INFO,
    AppConfig,
    AudioActivityConfig,
    AudioQualityConfig,
    HeatmapConfig,
    LoggingConfig,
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
    filename_prefix: str | None = Field(default=None, min_length=1, max_length=32)
    organize_by_date_dir: bool | None = None
    auto_record_on_plugin: bool | None = None
    retention_min_free_mb: int | None = Field(default=None, ge=50, le=100000)
    retention_max_age_days: int | None = Field(default=None, ge=0, le=3650)
    clear_retention_max_age: bool = False
    auto_prune_oldest: bool | None = None
    backend_preference: Literal["auto", "alsa", "pipewire", "pulseaudio", "mock"] | None = None
    alsa_use_plughw: Literal["auto", "always", "never"] | None = None
    apply_mode: Literal["next_chunk", "immediate"] | None = None
    startup_delay_secs: float | None = Field(default=None, ge=0.0, le=30.0)
    device_poll_secs: float | None = Field(default=None, ge=0.5, le=30.0)
    retry_backoff_initial_secs: float | None = Field(default=None, ge=0.2, le=30.0)
    retry_backoff_max_secs: float | None = Field(default=None, ge=1.0, le=120.0)
    live_max_client_frames: int | None = Field(default=None, ge=4, le=200)
    apply_now: bool = False
    quality: AudioQualityConfig | None = None
    activity: AudioActivityConfig | None = None
    heatmap: HeatmapConfig | None = None
    logging: LoggingConfig | None = None

    # Optional LAN auth & dashboard runtime settings
    auth_enabled: bool | None = None
    auth_mode: Literal["password", "token", "both"] | None = None
    auth_username: str | None = Field(default=None, min_length=1, max_length=64)
    new_password: str | None = Field(default=None, min_length=6, max_length=128)
    rotate_api_token: bool = False
    session_ttl_hours: int | None = Field(default=None, ge=1, le=8760)
    allow_delete: bool | None = None
    default_page_size: int | None = Field(default=None, ge=10, le=200)
    sse_interval_secs: float | None = Field(default=None, ge=0.25, le=10.0)
    platform_cache_ttl_secs: float | None = Field(default=None, ge=5.0, le=300.0)
    bluetooth_scan_secs: int | None = Field(default=None, ge=2, le=20)

    @field_validator("filename_prefix")
    @classmethod
    def _validate_filename_prefix(cls, val: str | None) -> str | None:
        if val is None:
            return None
        cleaned = val.strip()
        if not FILENAME_PREFIX_RE.match(cleaned):
            raise ValueError(
                "filename_prefix must start with alphanumeric and contain only [A-Za-z0-9._-] (max 32 chars)"
            )
        return cleaned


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
    if payload.filename_prefix is not None:
        cfg.recorder.filename_prefix = payload.filename_prefix
    if payload.organize_by_date_dir is not None:
        cfg.recorder.organize_by_date_dir = payload.organize_by_date_dir
    if payload.auto_record_on_plugin is not None:
        cfg.recorder.auto_record_on_plugin = payload.auto_record_on_plugin
    if payload.retention_min_free_mb is not None:
        cfg.recorder.retention_min_free_mb = payload.retention_min_free_mb
    if payload.clear_retention_max_age or payload.retention_max_age_days == 0:
        cfg.recorder.retention_max_age_days = None
    elif payload.retention_max_age_days is not None:
        cfg.recorder.retention_max_age_days = payload.retention_max_age_days
    if payload.auto_prune_oldest is not None:
        cfg.recorder.auto_prune_oldest = payload.auto_prune_oldest
    if payload.backend_preference is not None:
        cfg.recorder.backend_preference = payload.backend_preference
    if payload.alsa_use_plughw is not None:
        cfg.recorder.alsa_use_plughw = payload.alsa_use_plughw
    if payload.apply_mode is not None:
        cfg.recorder.apply_mode = payload.apply_mode
    if payload.startup_delay_secs is not None:
        cfg.recorder.startup_delay_secs = payload.startup_delay_secs
    if payload.device_poll_secs is not None:
        cfg.recorder.device_poll_secs = payload.device_poll_secs
    if payload.retry_backoff_initial_secs is not None:
        cfg.recorder.retry_backoff_initial_secs = payload.retry_backoff_initial_secs
    if payload.retry_backoff_max_secs is not None:
        cfg.recorder.retry_backoff_max_secs = payload.retry_backoff_max_secs
    if cfg.recorder.retry_backoff_max_secs < cfg.recorder.retry_backoff_initial_secs:
        cfg.recorder.retry_backoff_max_secs = cfg.recorder.retry_backoff_initial_secs
    if payload.live_max_client_frames is not None:
        cfg.recorder.live_max_client_frames = payload.live_max_client_frames
    if payload.quality is not None:
        cfg.recorder.quality = payload.quality
    if payload.activity is not None:
        cfg.recorder.activity = payload.activity
    if payload.heatmap is not None:
        cfg.heatmap = payload.heatmap
    if payload.logging is not None:
        cfg.logging = payload.logging

    # Dashboard runtime & optional LAN authentication updates
    if payload.session_ttl_hours is not None:
        cfg.dashboard.session_ttl_hours = payload.session_ttl_hours
    if payload.allow_delete is not None:
        cfg.dashboard.allow_delete = payload.allow_delete
    if payload.default_page_size is not None:
        cfg.dashboard.default_page_size = payload.default_page_size
    if payload.sse_interval_secs is not None:
        cfg.dashboard.sse_interval_secs = payload.sse_interval_secs
    if payload.platform_cache_ttl_secs is not None:
        cfg.dashboard.platform_cache_ttl_secs = payload.platform_cache_ttl_secs
    if payload.bluetooth_scan_secs is not None:
        cfg.dashboard.bluetooth_scan_secs = payload.bluetooth_scan_secs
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
