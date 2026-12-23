"""GitHub-style monthwise, day-by-24h, and hourly recording heatmap API endpoints."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import datetime, timedelta
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status

from digirec.audio.integrity import inspect_audio_file
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api/heatmap", tags=["heatmap"])

_AUDIO_EXTENSIONS = {".wav", ".flac", ".mp3", ".opus", ".ogg"}


def _to_local_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def _resolve_recording_window(file_path: Path, info: Any, mtime_epoch: float) -> tuple[datetime, datetime]:
    """Determine local (start_dt, end_dt) for a recording file cleanly."""
    duration = float(info.duration_secs) if info.duration_secs and info.duration_secs > 0 else 0.0
    start_dt: datetime | None = None

    if info.started_at:
        try:
            parsed = datetime.fromisoformat(str(info.started_at))
            start_dt = _to_local_naive(parsed)
        except ValueError:
            start_dt = None

    mtime_dt = datetime.fromtimestamp(mtime_epoch)
    if start_dt is None:
        start_dt = mtime_dt - timedelta(seconds=duration) if duration > 0 else mtime_dt

    if duration <= 0:
        # At least show presence in the starting bucket when duration isn't cached yet
        end_dt = max(start_dt + timedelta(seconds=1), mtime_dt)
    else:
        end_dt = start_dt + timedelta(seconds=duration)

    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(seconds=1)
    return start_dt, end_dt


def _day_intensity_level(seconds: float) -> int:
    """Map total seconds recorded in a day to GitHub-style intensity level 0..4."""
    if seconds <= 0:
        return 0
    mins = seconds / 60.0
    if mins <= 60.0:
        return 1
    if mins <= 240.0:
        return 2
    if mins <= 600.0:
        return 3
    return 4


def _hour_intensity_level(seconds: float) -> int:
    """Map seconds recorded inside one 60-min hour bucket to level 0..4."""
    if seconds <= 0:
        return 0
    mins = seconds / 60.0
    if mins <= 15.0:
        return 1
    if mins <= 30.0:
        return 2
    if mins <= 45.0:
        return 3
    return 4


def _scan_recording_windows(storage_root: Path, active_file: str | None = None) -> list[dict[str, Any]]:
    """Safely scan storage_root recursively (respecting realpath jailing) for recording time spans."""
    if not storage_root.exists() or not storage_root.is_dir():
        return []

    root_real = Path(os.path.realpath(storage_root))
    active_real = os.path.realpath(active_file) if active_file else None
    records: list[dict[str, Any]] = []

    for dirpath, dirnames, filenames in os.walk(root_real, followlinks=False):
        dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".")]
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            fpath = cur_dir / fname
            if fpath.suffix.lower() not in _AUDIO_EXTENSIONS:
                continue
            real_file = Path(os.path.realpath(fpath))
            if not real_file.is_relative_to(root_real) or not real_file.is_file():
                continue

            st = real_file.stat()
            info = inspect_audio_file(real_file, use_ffprobe=False)
            if info.integrity == "empty_stub" and str(real_file) != active_real:
                continue

            start_dt, end_dt = _resolve_recording_window(real_file, info, st.st_mtime)
            if active_real and str(real_file) == active_real:
                now_local = datetime.now()
                if now_local > end_dt:
                    end_dt = now_local

            rel_path = str(real_file.relative_to(root_real))
            records.append(
                {
                    "rel_path": rel_path,
                    "filename": info.filename,
                    "format": info.format,
                    "integrity": info.integrity,
                    "size_bytes": info.size_bytes,
                    "duration_secs": round((end_dt - start_dt).total_seconds(), 2),
                    "start_dt": start_dt,
                    "end_dt": end_dt,
                }
            )
    return records


def _iter_hour_slices(start_dt: datetime, end_dt: datetime):
    """Yield (date_str, hour_int, overlap_seconds) across each local hour crossed."""
    cursor = start_dt.replace(minute=0, second=0, microsecond=0)
    while cursor < end_dt:
        bucket_end = cursor + timedelta(hours=1)
        ov_start = max(start_dt, cursor)
        ov_end = min(end_dt, bucket_end)
        overlap = (ov_end - ov_start).total_seconds()
        if overlap > 0:
            yield cursor.strftime("%Y-%m-%d"), cursor.hour, overlap
        cursor = bucket_end


@router.get("/year")
async def get_year_heatmap(
    request: Request,
    year: int | None = Query(default=None, ge=1970, le=2100),
) -> dict[str, Any]:
    """Return 12-month GitHub-style daily heatmap data for the selected year."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(Path(cfg.recorder.storage_dir), rec_status.get("current_file"))

    years_found = {datetime.now().year}
    day_secs: dict[str, float] = defaultdict(float)
    day_files: dict[str, set[str]] = defaultdict(set)

    for rec in records:
        years_found.add(rec["start_dt"].year)
        years_found.add(rec["end_dt"].year)
        for date_str, _hr, ov in _iter_hour_slices(rec["start_dt"], rec["end_dt"]):
            day_secs[date_str] += ov
            day_files[date_str].add(rec["rel_path"])

    target_year = year if year is not None else max(years_found)
    years_found.add(target_year)
    months_payload: list[dict[str, Any]] = []
    year_total_secs = 0.0
    year_active_days = 0
    year_chunks_seen: set[str] = set()

    for m in range(1, 13):
        first_wd_mon0, days_in_month = calendar.monthrange(target_year, m)
        # Sunday-first column offset (0=Sun..6=Sat) matching GitHub calendar grids
        first_sunday_offset = (first_wd_mon0 + 1) % 7
        days_list: list[dict[str, Any]] = []
        month_secs = 0.0
        month_active_days = 0
        month_chunks: set[str] = set()

        for d in range(1, days_in_month + 1):
            date_str = f"{target_year:04d}-{m:02d}-{d:02d}"
            secs = round(day_secs.get(date_str, 0.0), 1)
            files_set = day_files.get(date_str, set())
            if secs > 0:
                month_active_days += 1
                year_active_days += 1
            month_secs += secs
            month_chunks.update(files_set)
            year_chunks_seen.update(files_set)
            days_list.append(
                {
                    "day": d,
                    "date": date_str,
                    "seconds": secs,
                    "minutes": round(secs / 60.0, 1),
                    "chunks": len(files_set),
                    "level": _day_intensity_level(secs),
                }
            )

        year_total_secs += month_secs
        months_payload.append(
            {
                "month": m,
                "name": calendar.month_name[m],
                "short_name": calendar.month_abbr[m],
                "days_in_month": days_in_month,
                "first_weekday_sunday0": first_sunday_offset,
                "total_seconds": round(month_secs, 1),
                "total_hours": round(month_secs / 3600.0, 2),
                "total_chunks": len(month_chunks),
                "active_days": month_active_days,
                "days": days_list,
            }
        )

    return {
        "year": target_year,
        "available_years": sorted(years_found, reverse=True),
        "total_seconds": round(year_total_secs, 1),
        "total_hours": round(year_total_secs / 3600.0, 2),
        "total_chunks": len(year_chunks_seen),
        "active_days": year_active_days,
        "months": months_payload,
    }


@router.get("/month")
async def get_month_heatmap(
    request: Request,
    year: int = Query(..., ge=1970, le=2100),
    month: int = Query(..., ge=1, le=12),
) -> dict[str, Any]:
    """Return a Day x 24-Hour heatmap matrix for a specific month."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(Path(cfg.recorder.storage_dir), rec_status.get("current_file"))

    _, days_in_month = calendar.monthrange(year, month)
    month_prefix = f"{year:04d}-{month:02d}-"

    hour_secs: dict[tuple[str, int], float] = defaultdict(float)
    hour_files: dict[tuple[str, int], set[str]] = defaultdict(set)

    for rec in records:
        for date_str, hr, ov in _iter_hour_slices(rec["start_dt"], rec["end_dt"]):
            if date_str.startswith(month_prefix):
                hour_secs[(date_str, hr)] += ov
                hour_files[(date_str, hr)].add(rec["rel_path"])

    days_payload: list[dict[str, Any]] = []
    month_total_secs = 0.0
    month_active_days = 0
    month_chunks: set[str] = set()

    for d in range(1, days_in_month + 1):
        dt = datetime(year, month, d)
        date_str = dt.strftime("%Y-%m-%d")
        day_total = 0.0
        day_chunks: set[str] = set()
        hours_list: list[dict[str, Any]] = []

        for hr in range(24):
            secs = round(hour_secs.get((date_str, hr), 0.0), 1)
            fset = hour_files.get((date_str, hr), set())
            day_total += secs
            day_chunks.update(fset)
            hours_list.append(
                {
                    "hour": hr,
                    "seconds": secs,
                    "minutes": round(secs / 60.0, 1),
                    "chunks": len(fset),
                    "level": _hour_intensity_level(secs),
                }
            )

        if day_total > 0:
            month_active_days += 1
        month_total_secs += day_total
        month_chunks.update(day_chunks)
        days_payload.append(
            {
                "day": d,
                "date": date_str,
                "weekday": dt.strftime("%a"),
                "total_seconds": round(day_total, 1),
                "total_hours": round(day_total / 3600.0, 2),
                "chunks": len(day_chunks),
                "level": _day_intensity_level(day_total),
                "hours": hours_list,
            }
        )

    return {
        "year": year,
        "month": month,
        "month_name": calendar.month_name[month],
        "days_in_month": days_in_month,
        "total_seconds": round(month_total_secs, 1),
        "total_hours": round(month_total_secs / 3600.0, 2),
        "total_chunks": len(month_chunks),
        "active_days": month_active_days,
        "days": days_payload,
    }


@router.get("/day")
async def get_day_heatmap(
    request: Request,
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
) -> dict[str, Any]:
    """Return 24-hour breakdown and matching recording files for a single day."""
    try:
        target_day = datetime.strptime(date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid date") from exc

    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(Path(cfg.recorder.storage_dir), rec_status.get("current_file"))

    hour_secs: dict[int, float] = defaultdict(float)
    hour_files: dict[int, list[dict[str, Any]]] = defaultdict(list)
    day_chunks: set[str] = set()

    for rec in records:
        for date_str, hr, ov in _iter_hour_slices(rec["start_dt"], rec["end_dt"]):
            if date_str == date:
                hour_secs[hr] += ov
                day_chunks.add(rec["rel_path"])
                hour_files[hr].append(
                    {
                        "rel_path": rec["rel_path"],
                        "filename": rec["filename"],
                        "format": rec["format"],
                        "integrity": rec["integrity"],
                        "size_bytes": rec["size_bytes"],
                        "duration_secs": rec["duration_secs"],
                        "overlap_secs": round(ov, 1),
                        "start_time": rec["start_dt"].strftime("%H:%M:%S"),
                        "end_time": rec["end_dt"].strftime("%H:%M:%S"),
                    }
                )

    hours_payload: list[dict[str, Any]] = []
    day_total = 0.0
    for hr in range(24):
        secs = round(hour_secs.get(hr, 0.0), 1)
        day_total += secs
        hours_payload.append(
            {
                "hour": hr,
                "label": f"{hr:02d}:00 - {(hr + 1) % 24:02d}:00",
                "seconds": secs,
                "minutes": round(secs / 60.0, 1),
                "level": _hour_intensity_level(secs),
                "files": hour_files.get(hr, []),
            }
        )

    return {
        "date": date,
        "weekday": target_day.strftime("%A"),
        "total_seconds": round(day_total, 1),
        "total_hours": round(day_total / 3600.0, 2),
        "total_chunks": len(day_chunks),
        "hours": hours_payload,
    }
