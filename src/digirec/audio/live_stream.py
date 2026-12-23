"""Decoupled non-blocking live audio fan-out server and VU meter calculator."""

from __future__ import annotations

import array
from collections import deque
from dataclasses import dataclass
import json
import logging
import math
import os
from pathlib import Path
import socket
import struct
import sys
import threading

logger = logging.getLogger("digirec.audio.live_stream")


def compute_pcm_levels(pcm_bytes: bytes, bit_depth: int = 16) -> tuple[float, float, float]:
    """Return (rms_norm, peak_norm, db_fs) from PCM frames using stdlib array."""
    if not pcm_bytes:
        return 0.0, 0.0, -96.0

    if bit_depth == 16 and len(pcm_bytes) >= 2:
        aligned = len(pcm_bytes) - (len(pcm_bytes) % 2)
        samples = array.array("h")
        samples.frombytes(pcm_bytes[:aligned])
        if sys.byteorder != "little":
            samples.byteswap()
        if not samples:
            return 0.0, 0.0, -96.0
        max_val = 32768.0
        sum_sq = 0.0
        peak = 0
        # Sample stride keeps CPU near zero on Pi 3B even at 48kHz+
        stride = max(1, len(samples) // 512)
        count = 0
        for val in samples[::stride]:
            abs_v = abs(val)
            if abs_v > peak:
                peak = abs_v
            sum_sq += float(val) * float(val)
            count += 1
        rms_norm = min(1.0, math.sqrt(sum_sq / count) / max_val) if count else 0.0
        peak_norm = min(1.0, peak / max_val)
    elif bit_depth == 32 and len(pcm_bytes) >= 4:
        aligned = len(pcm_bytes) - (len(pcm_bytes) % 4)
        samples_i = array.array("i")
        samples_i.frombytes(pcm_bytes[:aligned])
        if sys.byteorder != "little":
            samples_i.byteswap()
        if not samples_i:
            return 0.0, 0.0, -96.0
        max_val = 2147483648.0
        sum_sq = 0.0
        peak = 0
        stride = max(1, len(samples_i) // 512)
        count = 0
        for val in samples_i[::stride]:
            abs_v = abs(val)
            if abs_v > peak:
                peak = abs_v
            sum_sq += float(val) * float(val)
            count += 1
        rms_norm = min(1.0, math.sqrt(sum_sq / count) / max_val) if count else 0.0
        peak_norm = min(1.0, peak / max_val)
    else:
        # 24-bit packed S24_3LE fallback
        step = 3
        usable = len(pcm_bytes) - (len(pcm_bytes) % step)
        if usable < 3:
            return 0.0, 0.0, -96.0
        max_val = 8388608.0
        sum_sq = 0.0
        peak = 0
        count = 0
        hop = max(step, (usable // step // 512) * step)
        for idx in range(0, usable, hop):
            val = int.from_bytes(pcm_bytes[idx : idx + 3], "little", signed=True)
            abs_v = abs(val)
            if abs_v > peak:
                peak = abs_v
            sum_sq += float(val) * float(val)
            count += 1
        rms_norm = min(1.0, math.sqrt(sum_sq / count) / max_val) if count else 0.0
        peak_norm = min(1.0, peak / max_val)

    db_fs = round(20.0 * math.log10(max(rms_norm, 1e-5)), 1)
    return round(rms_norm, 4), round(peak_norm, 4), db_fs


@dataclass
class _ClientSlot:
    conn: socket.socket
    queue: deque[bytes]
    closed: bool = False


class LiveStreamServer:
    """UNIX domain socket broadcaster with bounded drop-oldest queues.

    publish() never blocks on socket I/O so slow or disconnected live listeners
    can never interrupt or backpressure the active disk recording path.
    """

    def __init__(self, socket_path: Path | str, max_client_frames: int = 24) -> None:
        self.socket_path = Path(socket_path)
        self.max_client_frames = max_client_frames
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._clients: list[_ClientSlot] = []
        self._format = {"sample_rate": 48000, "channels": 1, "bit_depth": 16}
        self._running = False
        self._srv_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._dispatch_thread: threading.Thread | None = None
        self.dropped_frames_total = 0

    def start(self) -> None:
        if self._running:
            return
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink(missing_ok=True)

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.socket_path))
        try:
            os.chmod(self.socket_path, 0o660)
        except OSError:
            pass
        srv.listen(16)
        srv.settimeout(0.5)
        self._srv_sock = srv
        self._running = True

        self._accept_thread = threading.Thread(target=self._accept_loop, name="digirec-live-accept", daemon=True)
        self._dispatch_thread = threading.Thread(
            target=self._dispatch_loop, name="digirec-live-dispatch", daemon=True
        )
        self._accept_thread.start()
        self._dispatch_thread.start()

    def stop(self) -> None:
        self._running = False
        with self._cond:
            self._cond.notify_all()
            clients = list(self._clients)
            self._clients.clear()
        for slot in clients:
            try:
                slot.conn.close()
            except OSError:
                pass
        if self._srv_sock is not None:
            try:
                self._srv_sock.close()
            except OSError:
                pass
            self._srv_sock = None
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=1.5)
        if self._dispatch_thread is not None:
            self._dispatch_thread.join(timeout=1.5)
        self.socket_path.unlink(missing_ok=True)

    def set_format(self, sample_rate: int, channels: int, bit_depth: int) -> None:
        with self._lock:
            self._format = {
                "sample_rate": sample_rate,
                "channels": channels,
                "bit_depth": bit_depth,
            }

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def publish(self, pcm_bytes: bytes) -> None:
        """Non-blocking fan-out: drops oldest queued frame for slow listeners."""
        if not self._running or not pcm_bytes:
            return
        frame = struct.pack(">I", len(pcm_bytes)) + pcm_bytes
        with self._cond:
            if not self._clients:
                return
            for slot in self._clients:
                if len(slot.queue) >= self.max_client_frames:
                    slot.queue.popleft()
                    self.dropped_frames_total += 1
                slot.queue.append(frame)
            self._cond.notify_all()

    def _accept_loop(self) -> None:
        assert self._srv_sock is not None
        while self._running:
            try:
                conn, _ = self._srv_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break

            try:
                conn.settimeout(1.0)
                with self._lock:
                    header = json.dumps(self._format).encode("utf-8") + b"\n"
                conn.sendall(header)
                slot = _ClientSlot(conn=conn, queue=deque())
                with self._cond:
                    self._clients.append(slot)
            except OSError:
                try:
                    conn.close()
                except OSError:
                    pass

    def _dispatch_loop(self) -> None:
        while self._running:
            pending: list[tuple[_ClientSlot, list[bytes]]] = []
            with self._cond:
                while self._running and not any(s.queue for s in self._clients):
                    self._cond.wait(timeout=0.5)
                for slot in self._clients:
                    if slot.queue:
                        chunks = list(slot.queue)
                        slot.queue.clear()
                        pending.append((slot, chunks))

            dead: list[_ClientSlot] = []
            for slot, chunks in pending:
                for frame in chunks:
                    try:
                        slot.conn.sendall(frame)
                    except OSError:
                        slot.closed = True
                        dead.append(slot)
                        break

            if dead:
                with self._lock:
                    for slot in dead:
                        if slot in self._clients:
                            self._clients.remove(slot)
                        try:
                            slot.conn.close()
                        except OSError:
                            pass
