"""Path-jailed recording browser, HTTP Range (206) streaming, repair, and delete routes."""

from __future__ import annotations

from datetime import datetime
import mimetypes
import os
from pathlib import Path
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from digirec.audio.integrity import inspect_audio_file, repair_wav_header
from digirec.web.security import resolve_safe_recording_path
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api/files", tags=["files"])

_AUDIO_EXTENSIONS = {".wav", ".flac", ".mp3", ".opus", ".ogg"}
_MEDIA_TYPES = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
}
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _media_type_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _MEDIA_TYPES:
        return _MEDIA_TYPES[ext]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _iter_file_range(path: Path, start: int, end: int, chunk_size: int = 65536):
    remaining = (end - start) + 1
    with open(path, "rb") as handle:
        handle.seek(start)
        while remaining > 0:
            data = handle.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("")
async def list_files(
    request: Request,
    subdir: str = Query(default=""),
    q: str = Query(default=""),
    fmt: str = Query(default=""),
    device: str = Query(default=""),
    integrity: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    sort: str = Query(default="mtime_desc"),
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=200),
) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    resolved_page_size = page_size if page_size is not None else cfg.dashboard.default_page_size
    storage_root = Path(cfg.recorder.storage_dir)

    if not storage_root.exists():
        return {
            "storage_dir": str(storage_root),
            "subdir": "",
            "subdirectories": [],
            "items": [],
            "total": 0,
            "page": page,
            "page_size": resolved_page_size,
        }

    target_dir = resolve_safe_recording_path(
        storage_root, subdir, allow_root=True, must_exist=True
    )
    if not target_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Requested path is not a directory")

    root_real = Path(os.path.realpath(storage_root))
    subdirs: list[str] = []
    entries: list[dict[str, Any]] = []
    rec_status = svc.read_recorder_status(cfg)
    active_file = rec_status.get("current_file")

    for child in target_dir.iterdir():
        if child.name.startswith("."):
            continue
        # Ensure symlinks never escape storage_root
        real_child = Path(os.path.realpath(child))
        if not real_child.is_relative_to(root_real):
            continue
        if real_child.is_dir():
            subdirs.append(str(real_child.relative_to(root_real)))
            continue
        if not real_child.is_file() or real_child.suffix.lower() not in _AUDIO_EXTENSIONS:
            continue

        rel = str(real_child.relative_to(root_real))
        st = real_child.stat()
        mtime_iso = datetime.fromtimestamp(st.st_mtime).isoformat()
        info = inspect_audio_file(real_child, use_ffprobe=False)
        item = info.to_dict()
        item["rel_path"] = rel
        item["mtime"] = mtime_iso
        item["mtime_epoch"] = st.st_mtime
        is_active = bool(active_file and os.path.realpath(active_file) == str(real_child))
        item["is_active"] = is_active
        if is_active:
            item["integrity"] = "recording"
            item["repairable"] = False

        # Apply filters
        if q and q.lower() not in info.filename.lower() and q.lower() not in (info.device_name or "").lower():
            continue
        if fmt and info.format.lower() != fmt.lower():
            continue
        if device and device.lower() not in (info.device_name or "").lower():
            continue
        if integrity:
            if integrity == "recovered":
                if not info.recovered:
                    continue
            elif info.integrity != integrity:
                continue
        item_date = (info.started_at or mtime_iso)[:10]
        if date_from and item_date < date_from:
            continue
        if date_to and item_date > date_to:
            continue

        entries.append(item)

    sort_key_map = {
        "mtime_desc": (lambda x: x["mtime_epoch"], True),
        "mtime_asc": (lambda x: x["mtime_epoch"], False),
        "name_asc": (lambda x: x["filename"].lower(), False),
        "name_desc": (lambda x: x["filename"].lower(), True),
        "size_desc": (lambda x: x["size_bytes"], True),
        "size_asc": (lambda x: x["size_bytes"], False),
    }
    key_fn, reverse = sort_key_map.get(sort, sort_key_map["mtime_desc"])
    entries.sort(key=key_fn, reverse=reverse)

    total = len(entries)
    start_idx = (page - 1) * resolved_page_size
    paged = entries[start_idx : start_idx + resolved_page_size]

    return {
        "storage_dir": str(storage_root),
        "subdir": "" if target_dir == root_real else str(target_dir.relative_to(root_real)),
        "subdirectories": sorted(subdirs),
        "items": paged,
        "total": total,
        "page": page,
        "page_size": resolved_page_size,
    }


@router.get("/stream/{rel_path:path}")
async def stream_recording(rel_path: str, request: Request) -> Response:
    """Stream recording with full HTTP Byte-Range (206 Partial Content) support for seeking."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    file_path = resolve_safe_recording_path(cfg.recorder.storage_dir, rel_path, must_exist=True)
    if not file_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found")

    file_size = file_path.stat().st_size
    media_type = _media_type_for(file_path)
    range_header = request.headers.get("Range")

    if not range_header:
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
        }
        return StreamingResponse(
            _iter_file_range(file_path, 0, max(0, file_size - 1)) if file_size > 0 else iter(()),
            status_code=status.HTTP_200_OK,
            media_type=media_type,
            headers=headers,
        )

    m = _RANGE_RE.match(range_header.strip())
    if not m or file_size == 0:
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail="Invalid byte range",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    raw_start, raw_end = m.group(1), m.group(2)
    if raw_start == "" and raw_end == "":
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail="Empty byte range",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if raw_start == "":
        suffix_len = int(raw_end)
        if suffix_len <= 0:
            raise HTTPException(
                status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                detail="Invalid suffix range",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else file_size - 1
        end = min(end, file_size - 1)

    if start >= file_size or start > end:
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail="Requested range out of bounds",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    content_len = (end - start) + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(content_len),
    }
    return StreamingResponse(
        _iter_file_range(file_path, start, end),
        status_code=status.HTTP_206_PARTIAL_CONTENT,
        media_type=media_type,
        headers=headers,
    )


@router.get("/download/{rel_path:path}")
async def download_recording(rel_path: str, request: Request) -> StreamingResponse:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    file_path = resolve_safe_recording_path(cfg.recorder.storage_dir, rel_path, must_exist=True)
    if not file_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found")

    size = file_path.stat().st_size
    safe_name = file_path.name.replace('"', "")
    headers = {
        "Content-Disposition": f'attachment; filename="{safe_name}"',
        "Content-Length": str(size),
    }
    return StreamingResponse(
        _iter_file_range(file_path, 0, max(0, size - 1)) if size > 0 else iter(()),
        media_type=_media_type_for(file_path),
        headers=headers,
    )


@router.post("/repair/{rel_path:path}")
async def repair_recording(rel_path: str, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    file_path = resolve_safe_recording_path(cfg.recorder.storage_dir, rel_path, must_exist=True)
    if file_path.suffix.lower() != ".wav":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header repair only applies to WAV files",
        )
    res = repair_wav_header(file_path, delete_stub=False)
    info = inspect_audio_file(file_path)
    return {"ok": res.action != "error", "repair": res.to_dict(), "file": info.to_dict()}


@router.delete("/{rel_path:path}")
async def delete_recording(rel_path: str, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    if not cfg.dashboard.allow_delete:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Deleting recordings is disabled in dashboard config",
        )
    file_path = resolve_safe_recording_path(cfg.recorder.storage_dir, rel_path, must_exist=True)
    if not file_path.is_file():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete directory")

    rec_status = svc.read_recorder_status(cfg)
    active_file = rec_status.get("current_file")
    if active_file and os.path.realpath(active_file) == str(file_path):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete the currently active recording chunk",
        )

    file_path.unlink(missing_ok=True)
    sidecar = file_path.with_name(f".{file_path.name}.meta.json")
    sidecar.unlink(missing_ok=True)
    return {"ok": True, "deleted": rel_path}
