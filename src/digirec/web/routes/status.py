"""System status, health metrics, estimated remaining hours, and SSE stream routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from digirec import __version__
from digirec.config import AppConfig
from digirec.platform import read_system_metrics
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api", tags=["status"])


def estimate_remaining_hours(disk_free_bytes: int, cfg: AppConfig) -> float | None:
    """Estimate remaining recording hours from disk space and audio format settings."""
    if disk_free_bytes <= 0:
        return 0.0
    reserve_bytes = cfg.recorder.retention_min_free_mb * 1024 * 1024
    usable = max(0, disk_free_bytes - reserve_bytes)
    q = cfg.recorder.quality
    if q.audio_format == "wav":
        bytes_per_sec = q.sample_rate * q.channels * (q.bit_depth // 8)
    elif q.audio_format == "flac":
        # Typical speech FLAC ~55% of uncompressed PCM
        bytes_per_sec = max(1, int(q.sample_rate * q.channels * (q.bit_depth // 8) * 0.55))
    else:
        bytes_per_sec = max(1, (q.bitrate_kbps * 1000) // 8)
    return round(usable / float(bytes_per_sec * 3600), 1)


def _build_status_payload(
    svc: DashboardServices, cfg: AppConfig | None = None
) -> dict[str, Any]:
    resolved_cfg = cfg or svc.get_config()
    rec = svc.read_recorder_status(resolved_cfg)
    sys_metrics = read_system_metrics(resolved_cfg.recorder.storage_dir)
    sys_metrics["estimated_remaining_hours"] = estimate_remaining_hours(
        sys_metrics["disk_free_bytes"], resolved_cfg
    )
    sys_metrics["retention_min_free_mb"] = resolved_cfg.recorder.retention_min_free_mb
    plat = svc.get_platform(resolved_cfg.dashboard.platform_cache_ttl_secs).to_dict()
    return {
        "version": __version__,
        "recorder": rec,
        "system": sys_metrics,
        "platform": plat,
    }


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec = svc.read_recorder_status(cfg)
    return {
        "status": "ok",
        "version": __version__,
        "recorder_state": rec.get("state", "unknown"),
        "heartbeat_stale": rec.get("heartbeat_stale", False),
    }


@router.get("/status")
async def get_status(request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    return _build_status_payload(svc)


@router.get("/status/stream")
async def status_sse_stream(request: Request) -> StreamingResponse:
    """Server-Sent Events stream for real-time status & VU level updates."""
    svc: DashboardServices = request.app.state.services

    async def event_gen():
        while True:
            if await request.is_disconnected():
                break
            cfg = svc.get_config()
            payload = _build_status_payload(svc, cfg=cfg)
            yield f"data: {json.dumps(payload)}\n\n"
            await asyncio.sleep(max(0.25, float(cfg.dashboard.sse_interval_secs)))

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
