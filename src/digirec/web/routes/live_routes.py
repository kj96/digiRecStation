"""Decoupled live audio streaming endpoints (HTTP WAV stream + WebSocket PCM/VU)."""

from __future__ import annotations

import asyncio
import hmac
import json
from pathlib import Path
import struct

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse

from digirec.audio.integrity import build_wav_header
from digirec.audio.live_stream import compute_pcm_levels
from digirec.web.security import SESSION_COOKIE_NAME, verify_session_token
from digirec.web.state import DashboardServices

router = APIRouter(tags=["live"])


async def _open_live_socket(sock_path: Path):
    reader, writer = await asyncio.open_unix_connection(str(sock_path))
    header_line = await asyncio.wait_for(reader.readline(), timeout=2.0)
    fmt = json.loads(header_line.decode("utf-8"))
    return reader, writer, fmt


@router.get("/api/stream/live")
async def http_live_stream(request: Request) -> StreamingResponse:
    """Stream live captured PCM inside an open-ended WAV container for browser/VLC."""
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    sock_path = Path(cfg.runtime_dir) / "live.sock"

    async def stream_gen():
        q = cfg.recorder.quality
        writer = None
        sent_header = False
        try:
            if sock_path.exists():
                try:
                    reader, writer, fmt = await _open_live_socket(sock_path)
                    sr = int(fmt.get("sample_rate", q.sample_rate))
                    ch = int(fmt.get("channels", q.channels))
                    bd = int(fmt.get("bit_depth", q.bit_depth))
                    hdr = bytearray(build_wav_header(sr, ch, bd, 0))
                    struct.pack_into("<I", hdr, 4, 0x7FFFFFFF)
                    struct.pack_into("<I", hdr, 40, 0x7FFFFFFF)
                    yield bytes(hdr)
                    sent_header = True

                    while not await request.is_disconnected():
                        len_bytes = await asyncio.wait_for(reader.readexactly(4), timeout=5.0)
                        frame_len = struct.unpack(">I", len_bytes)[0]
                        if frame_len == 0 or frame_len > 2_000_000:
                            break
                        pcm = await asyncio.wait_for(reader.readexactly(frame_len), timeout=5.0)
                        yield pcm
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError):
                    pass

            if not sent_header:
                # Emit a valid empty/silent WAV header cleanly if recorder is currently idle
                yield build_wav_header(q.sample_rate, q.channels, q.bit_depth, 0)
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    return StreamingResponse(
        stream_gen(),
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store, no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.websocket("/ws/live")
async def ws_live_stream(websocket: WebSocket) -> None:
    """WebSocket streaming live PCM audio frames and real-time VU meter telemetry."""
    svc: DashboardServices = websocket.app.state.services
    cfg = svc.get_config()

    if cfg.dashboard.auth_enabled:
        authed = False
        tok = websocket.query_params.get("token") or websocket.headers.get("X-API-Token")
        if tok and cfg.dashboard.api_token and hmac.compare_digest(tok, cfg.dashboard.api_token):
            authed = True
        elif verify_session_token(websocket.cookies.get(SESSION_COOKIE_NAME), cfg.dashboard.session_secret):
            authed = True
        if not authed:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

    await websocket.accept()
    sock_path = Path(cfg.runtime_dir) / "live.sock"
    writer = None

    try:
        while True:
            if not sock_path.exists():
                await websocket.send_json(
                    {
                        "type": "status",
                        "state": "idle",
                        "message": "Waiting for active recording stream...",
                    }
                )
                await asyncio.sleep(1.0)
                continue

            try:
                reader, writer, fmt = await _open_live_socket(sock_path)
                await websocket.send_json({"type": "format", **fmt})
                bd = int(fmt.get("bit_depth", 16))
                while True:
                    len_bytes = await asyncio.wait_for(reader.readexactly(4), timeout=4.0)
                    frame_len = struct.unpack(">I", len_bytes)[0]
                    if frame_len == 0 or frame_len > 2_000_000:
                        break
                    pcm = await asyncio.wait_for(reader.readexactly(frame_len), timeout=4.0)
                    rms, peak, db = compute_pcm_levels(pcm, bd)
                    await websocket.send_json({"type": "vu", "rms": rms, "peak": peak, "db": db})
                    await websocket.send_bytes(pcm)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError):
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
                    writer = None
                await websocket.send_json(
                    {
                        "type": "status",
                        "state": "reconnecting",
                        "message": "Recorder stream paused or rolling over; reconnecting...",
                    }
                )
                await asyncio.sleep(0.75)
    except WebSocketDisconnect:
        pass
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
