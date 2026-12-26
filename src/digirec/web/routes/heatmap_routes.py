"""GitHub-style monthwise, day-by-24h, and hourly recording heatmap API endpoints."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import datetime, timedelta
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status

from digirec.audio.activity import analyze_wav_activity
from digirec.audio.integrity import inspect_audio_file, read_recording_metadata
from digirec.config import AudioActivityConfig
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
        end_dt = max(start_dt + timedelta(seconds=1), mtime_dt)
    else:
        end_dt = start_dt + timedelta(seconds=duration)

    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(seconds=1)
    return start_dt, end_dt


def _intensity_level(seconds: float, thresholds_mins: list[int] | tuple[int, int, int]) -> int:
    if seconds <= 0:
        return 0
    mins = seconds / 60.0
    t1, t2, t3 = thresholds_mins[0], thresholds_mins[1], thresholds_mins[2]
    if mins <= float(t1):
        return 1
    if mins <= float(t2):
        return 2
    if mins <= float(t3):
        return 3
    return 4


def _day_intensity_level(
    seconds: float, thresholds_mins: list[int] | tuple[int, int, int] = (60, 240, 600)
) -> int:
    return _intensity_level(seconds, thresholds_mins)


def _hour_intensity_level(
    seconds: float, thresholds_mins: list[int] | tuple[int, int, int] = (15, 30, 45)
) -> int:
    return _intensity_level(seconds, thresholds_mins)


def _needs_activity_analysis(sidecar: dict[str, Any], act_cfg: AudioActivityConfig) -> bool:
    if "silence_spans" not in sidecar or "no_audio_spans" not in sidecar:
        return True
    if float(sidecar.get("silence_min_duration_secs", -1)) != float(act_cfg.silence_min_duration_secs):
        return True
    if float(sidecar.get("silence_threshold_db", 999)) != float(act_cfg.silence_threshold_db):
        return True
    if float(sidecar.get("no_audio_timeout_secs", -1)) != float(act_cfg.no_audio_timeout_secs):
        return True
    if float(sidecar.get("dead_signal_threshold_db", 999)) != float(act_cfg.dead_signal_threshold_db):
        return True
    if int(sidecar.get("dead_peak_lsb_threshold", 4)) != int(act_cfg.dead_peak_lsb_threshold):
        return True
    if float(sidecar.get("break_grace_secs", 0.6)) != float(act_cfg.break_grace_secs):
        return True
    return False


def _scan_recording_windows(
    storage_root: Path,
    active_file: str | None = None,
    *,
    active_status: dict[str, Any] | None = None,
    act_cfg: AudioActivityConfig | None = None,
    auto_analyze_date: str | None = None,
    auto_analyze_all: bool = False,
) -> list[dict[str, Any]]:
    """Safely scan storage_root recursively for recording spans, silence spans, and no-audio spans."""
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
            is_active = bool(active_real and str(real_file) == active_real)
            if info.integrity == "empty_stub" and not is_active:
                continue

            start_dt, end_dt = _resolve_recording_window(real_file, info, st.st_mtime)
            if is_active:
                now_local = datetime.now()
                if now_local > end_dt:
                    end_dt = now_local

            sidecar = read_recording_metadata(real_file)
            if is_active and active_status:
                live_sil = active_status.get("live_silence_spans") or []
                live_unavail = active_status.get("live_no_audio_spans") or []
                sidecar["silence_spans"] = live_sil
                sidecar["no_audio_spans"] = live_unavail
                sidecar["silence_total_secs"] = round(sum(float(x.get("duration_secs", 0)) for x in live_sil), 2)
                sidecar["no_audio_total_secs"] = round(sum(float(x.get("duration_secs", 0)) for x in live_unavail), 2)
            elif (
                act_cfg is not None
                and not is_active
                and real_file.suffix.lower() == ".wav"
                and (auto_analyze_all or (auto_analyze_date and start_dt.strftime("%Y-%m-%d") == auto_analyze_date))
                and _needs_activity_analysis(sidecar, act_cfg)
            ):
                analyzed = analyze_wav_activity(
                    real_file,
                    silence_min_duration_secs=act_cfg.silence_min_duration_secs,
                    silence_threshold_db=act_cfg.silence_threshold_db,
                    no_audio_timeout_secs=act_cfg.no_audio_timeout_secs,
                    dead_signal_threshold_db=act_cfg.dead_signal_threshold_db,
                    dead_peak_lsb_threshold=act_cfg.dead_peak_lsb_threshold,
                    break_grace_secs=act_cfg.break_grace_secs,
                    cache_to_sidecar=True,
                )
                if analyzed:
                    sidecar.update(analyzed)

            silence_spans_abs: list[tuple[datetime, datetime]] = []
            for sp in sidecar.get("silence_spans") or []:
                s_off = float(sp.get("start_secs", 0.0))
                e_off = float(sp.get("end_secs", 0.0))
                if e_off > s_off:
                    silence_spans_abs.append(
                        (start_dt + timedelta(seconds=s_off), start_dt + timedelta(seconds=e_off))
                    )

            unavail_spans_abs: list[tuple[datetime, datetime, str]] = []
            for sp in sidecar.get("no_audio_spans") or []:
                s_off = float(sp.get("start_secs", 0.0))
                e_off = float(sp.get("end_secs", 0.0))
                if e_off > s_off:
                    unavail_spans_abs.append(
                        (
                            start_dt + timedelta(seconds=s_off),
                            start_dt + timedelta(seconds=e_off),
                            str(sp.get("reason", "Audio unavailable")),
                        )
                    )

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
                    "silence_spans_abs": silence_spans_abs,
                    "unavail_spans_abs": unavail_spans_abs,
                    "silence_total_secs": float(sidecar.get("silence_total_secs", 0.0)),
                    "no_audio_total_secs": float(sidecar.get("no_audio_total_secs", 0.0)),
                }
            )
    return records


def _iter_hour_slices(start_dt: datetime, end_dt: datetime):
    cursor = start_dt.replace(minute=0, second=0, microsecond=0)
    while cursor < end_dt:
        bucket_end = cursor + timedelta(hours=1)
        ov_start = max(start_dt, cursor)
        ov_end = min(end_dt, bucket_end)
        overlap = (ov_end - ov_start).total_seconds()
        if overlap > 0:
            yield cursor.strftime("%Y-%m-%d"), cursor.hour, overlap
        cursor = bucket_end


@router.post("/analyze")
async def analyze_all_recordings(request: Request) -> dict[str, Any]:
    """Scan all existing WAV files to populate silence and dead-mic heatmap spans."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(
        Path(cfg.recorder.storage_dir),
        rec_status.get("current_file"),
        active_status=rec_status,
        act_cfg=cfg.recorder.activity,
        auto_analyze_all=True,
    )
    silence_files = sum(1 for r in records if r["silence_total_secs"] > 0)
    unavail_files = sum(1 for r in records if r["no_audio_total_secs"] > 0)
    return {
        "ok": True,
        "analyzed_files": len(records),
        "files_with_silence": silence_files,
        "files_with_unavailable": unavail_files,
    }


@router.get("/year")
async def get_year_heatmap(
    request: Request,
    year: int | None = Query(default=None, ge=1970, le=2100),
) -> dict[str, Any]:
    """Return 12-month GitHub-style daily heatmap data including silence & unavailable markers."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(
        Path(cfg.recorder.storage_dir),
        rec_status.get("current_file"),
        active_status=rec_status,
    )

    years_found = {datetime.now().year}
    day_secs: dict[str, float] = defaultdict(float)
    day_sil_secs: dict[str, float] = defaultdict(float)
    day_unavail_secs: dict[str, float] = defaultdict(float)
    day_files: dict[str, set[str]] = defaultdict(set)

    for rec in records:
        years_found.add(rec["start_dt"].year)
        years_found.add(rec["end_dt"].year)
        for date_str, _hr, ov in _iter_hour_slices(rec["start_dt"], rec["end_dt"]):
            day_secs[date_str] += ov
            day_files[date_str].add(rec["rel_path"])
        for s_start, s_end in rec["silence_spans_abs"]:
            for date_str, _hr, ov in _iter_hour_slices(s_start, s_end):
                day_sil_secs[date_str] += ov
        for u_start, u_end, _reason in rec["unavail_spans_abs"]:
            for date_str, _hr, ov in _iter_hour_slices(u_start, u_end):
                day_unavail_secs[date_str] += ov

    target_year = year if year is not None else max(years_found)
    years_found.add(target_year)
    months_payload: list[dict[str, Any]] = []
    year_total_secs = 0.0
    year_active_days = 0
    year_chunks_seen: set[str] = set()

    for m in range(1, 13):
        first_wd_mon0, days_in_month = calendar.monthrange(target_year, m)
        first_sunday_offset = (first_wd_mon0 + 1) % 7
        days_list: list[dict[str, Any]] = []
        month_secs = 0.0
        month_active_days = 0
        month_chunks: set[str] = set()

        for d in range(1, days_in_month + 1):
            date_str = f"{target_year:04d}-{m:02d}-{d:02d}"
            secs = round(day_secs.get(date_str, 0.0), 1)
            sil_secs = round(day_sil_secs.get(date_str, 0.0), 1)
            unavail_secs = round(day_unavail_secs.get(date_str, 0.0), 1)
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
                    "silence_seconds": sil_secs,
                    "silence_minutes": round(sil_secs / 60.0, 1),
                    "has_silence": sil_secs > 0,
                    "all_silence": secs > 0 and sil_secs >= (secs * 0.95),
                    "no_audio_seconds": unavail_secs,
                    "has_unavailable": unavail_secs > 0,
                    "chunks": len(files_set),
                    "level": _day_intensity_level(secs, cfg.heatmap.day_level_thresholds_mins),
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
        "silence_min_duration_secs": cfg.recorder.activity.silence_min_duration_secs,
        "months": months_payload,
    }


@router.get("/month")
async def get_month_heatmap(
    request: Request,
    year: int = Query(..., ge=1970, le=2100),
    month: int = Query(..., ge=1, le=12),
) -> dict[str, Any]:
    """Return a Day x 24-Hour heatmap matrix with silence & dead-mic availability markers."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    records = _scan_recording_windows(
        Path(cfg.recorder.storage_dir),
        rec_status.get("current_file"),
        active_status=rec_status,
    )

    _, days_in_month = calendar.monthrange(year, month)
    month_prefix = f"{year:04d}-{month:02d}-"

    hour_secs: dict[tuple[str, int], float] = defaultdict(float)
    hour_sil_secs: dict[tuple[str, int], float] = defaultdict(float)
    hour_unavail_secs: dict[tuple[str, int], float] = defaultdict(float)
    hour_files: dict[tuple[str, int], set[str]] = defaultdict(set)

    for rec in records:
        for date_str, hr, ov in _iter_hour_slices(rec["start_dt"], rec["end_dt"]):
            if date_str.startswith(month_prefix):
                hour_secs[(date_str, hr)] += ov
                hour_files[(date_str, hr)].add(rec["rel_path"])
        for s_start, s_end in rec["silence_spans_abs"]:
            for date_str, hr, ov in _iter_hour_slices(s_start, s_end):
                if date_str.startswith(month_prefix):
                    hour_sil_secs[(date_str, hr)] += ov
        for u_start, u_end, _reason in rec["unavail_spans_abs"]:
            for date_str, hr, ov in _iter_hour_slices(u_start, u_end):
                if date_str.startswith(month_prefix):
                    hour_unavail_secs[(date_str, hr)] += ov

    days_payload: list[dict[str, Any]] = []
    month_total_secs = 0.0
    month_active_days = 0
    month_chunks: set[str] = set()

    for d in range(1, days_in_month + 1):
        dt = datetime(year, month, d)
        date_str = dt.strftime("%Y-%m-%d")
        day_total = 0.0
        day_sil_total = 0.0
        day_unavail_total = 0.0
        day_chunks: set[str] = set()
        hours_list: list[dict[str, Any]] = []

        for hr in range(24):
            secs = round(hour_secs.get((date_str, hr), 0.0), 1)
            sil_s = round(hour_sil_secs.get((date_str, hr), 0.0), 1)
            unavail_s = round(hour_unavail_secs.get((date_str, hr), 0.0), 1)
            fset = hour_files.get((date_str, hr), set())
            day_total += secs
            day_sil_total += sil_s
            day_unavail_total += unavail_s
            day_chunks.update(fset)
            hours_list.append(
                {
                    "hour": hr,
                    "seconds": secs,
                    "minutes": round(secs / 60.0, 1),
                    "silence_seconds": sil_s,
                    "silence_minutes": round(sil_s / 60.0, 1),
                    "has_silence": sil_s > 0,
                    "all_silence": secs > 0 and sil_s >= (secs * 0.95),
                    "no_audio_seconds": unavail_s,
                    "has_unavailable": unavail_s > 0,
                    "chunks": len(fset),
                    "level": _hour_intensity_level(secs, cfg.heatmap.hour_level_thresholds_mins),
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
                "silence_seconds": round(day_sil_total, 1),
                "has_silence": day_sil_total > 0,
                "all_silence": day_total > 0 and day_sil_total >= (day_total * 0.95),
                "no_audio_seconds": round(day_unavail_total, 1),
                "has_unavailable": day_unavail_total > 0,
                "chunks": len(day_chunks),
                "level": _day_intensity_level(day_total, cfg.heatmap.day_level_thresholds_mins),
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
        "silence_min_duration_secs": cfg.recorder.activity.silence_min_duration_secs,
        "days": days_payload,
    }


@router.get("/day")
async def get_day_heatmap(
    request: Request,
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    auto_analyze: bool | None = Query(default=None),
) -> dict[str, Any]:
    """Return 24-hour breakdown, silence spans, and matching recording files for a day."""
    try:
        target_day = datetime.strptime(date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid date") from exc

    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    rec_status = svc.read_recorder_status(cfg)
    should_analyze = (
        cfg.heatmap.auto_analyze_on_day_click if auto_analyze is None else auto_analyze
    )
    records = _scan_recording_windows(
        Path(cfg.recorder.storage_dir),
        rec_status.get("current_file"),
        active_status=rec_status,
        act_cfg=cfg.recorder.activity,
        auto_analyze_date=date if should_analyze else None,
    )

    hour_secs: dict[int, float] = defaultdict(float)
    hour_sil_secs: dict[int, float] = defaultdict(float)
    hour_unavail_secs: dict[int, float] = defaultdict(float)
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
                        "silence_total_secs": rec["silence_total_secs"],
                        "no_audio_total_secs": rec["no_audio_total_secs"],
                        "has_silence": rec["silence_total_secs"] > 0,
                        "has_unavailable": rec["no_audio_total_secs"] > 0,
                        "start_time": rec["start_dt"].strftime("%H:%M:%S"),
                        "end_time": rec["end_dt"].strftime("%H:%M:%S"),
                    }
                )
        for s_start, s_end in rec["silence_spans_abs"]:
            for date_str, hr, ov in _iter_hour_slices(s_start, s_end):
                if date_str == date:
                    hour_sil_secs[hr] += ov
        for u_start, u_end, _reason in rec["unavail_spans_abs"]:
            for date_str, hr, ov in _iter_hour_slices(u_start, u_end):
                if date_str == date:
                    hour_unavail_secs[hr] += ov

    hours_payload: list[dict[str, Any]] = []
    day_total = 0.0
    day_sil_total = 0.0
    day_unavail_total = 0.0
    for hr in range(24):
        secs = round(hour_secs.get(hr, 0.0), 1)
        sil_s = round(hour_sil_secs.get(hr, 0.0), 1)
        unavail_s = round(hour_unavail_secs.get(hr, 0.0), 1)
        day_total += secs
        day_sil_total += sil_s
        day_unavail_total += unavail_s
        hours_payload.append(
            {
                "hour": hr,
                "label": f"{hr:02d}:00 - {(hr + 1) % 24:02d}:00",
                "seconds": secs,
                "minutes": round(secs / 60.0, 1),
                "silence_seconds": sil_s,
                "silence_minutes": round(sil_s / 60.0, 1),
                "has_silence": sil_s > 0,
                "all_silence": secs > 0 and sil_s >= (secs * 0.95),
                "no_audio_seconds": unavail_s,
                "has_unavailable": unavail_s > 0,
                "level": _hour_intensity_level(secs, cfg.heatmap.hour_level_thresholds_mins),
                "files": hour_files.get(hr, []),
            }
        )

    return {
        "date": date,
        "weekday": target_day.strftime("%A"),
        "total_seconds": round(day_total, 1),
        "total_hours": round(day_total / 3600.0, 2),
        "silence_seconds": round(day_sil_total, 1),
        "no_audio_seconds": round(day_unavail_total, 1),
        "total_chunks": len(day_chunks),
        "silence_min_duration_secs": cfg.recorder.activity.silence_min_duration_secs,
        "hours": hours_payload,
    }
