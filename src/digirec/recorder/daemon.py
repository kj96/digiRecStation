"""Crash-safe chunked audio recording daemon with disconnect recovery and live tee."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import queue
import select
import shutil
import signal
import struct
import subprocess
import threading
import time
from typing import Any

from digirec.audio.activity import AudioActivityTracker
from digirec.audio.backends import build_capture_command, build_encoder_command
from digirec.audio.integrity import (
    build_wav_header,
    repair_wav_header,
    write_recording_metadata,
)
from digirec.audio.live_stream import LiveStreamServer
from digirec.config import (
    AppConfig,
    atomic_write_text,
    load_config,
    resolve_config_path,
)
from digirec.devices.discovery import discover_capture_devices, virtual_mock_device
from digirec.devices.matcher import resolve_capture_device
from digirec.devices.models import CaptureDevice
from digirec.logging_setup import correlation_id_var, new_correlation_id
from digirec.platform import detect_platform

logger = logging.getLogger("digirec.recorder")


@dataclass
class RecorderStatus:
    state: str = "starting"  # starting, recording, waiting_for_device, paused, retrying, low_disk_space, error, stopped
    pid: int = 0
    correlation_id: str = "-"
    device_id: str | None = None
    device_name: str | None = None
    backend: str | None = None
    current_file: str | None = None
    chunk_started_at: str | None = None
    chunk_elapsed_secs: float = 0.0
    chunk_max_secs: int = 1800
    bytes_written: int = 0
    audio_level_db: float = -96.0
    rms_norm: float = 0.0
    peak_norm: float = 0.0
    audio_input_state: str = "idle"  # idle, active, silent, unavailable
    audio_input_reason: str | None = None
    current_silence_secs: float = 0.0
    current_unavailable_secs: float = 0.0
    live_silence_spans: list[dict[str, Any]] | None = None
    live_no_audio_spans: list[dict[str, Any]] | None = None
    audio_format: str = "wav"
    sample_rate: int = 48000
    channels: int = 1
    bit_depth: int = 16
    live_listeners: int = 0
    last_heartbeat: str = ""
    last_error: str | None = None
    recovered_chunks: int = 0
    deleted_stubs: int = 0
    completed_chunks: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _generate_sine_pcm(
    num_frames: int,
    sample_rate: int,
    channels: int,
    bit_depth: int,
    phase: float,
    freq_hz: float = 440.0,
) -> tuple[bytes, float]:
    """Generate clean synthetic PCM frames for virtual/mock mode."""
    amp = 0.20
    two_pi_f = 2.0 * math.pi * freq_hz / float(sample_rate)
    if bit_depth == 16:
        scale = 32767.0 * amp
        buf = bytearray(num_frames * channels * 2)
        offset = 0
        for i in range(num_frames):
            val = int(math.sin(phase + i * two_pi_f) * scale)
            for _ in range(channels):
                struct.pack_into("<h", buf, offset, val)
                offset += 2
        return bytes(buf), (phase + num_frames * two_pi_f) % (2.0 * math.pi)
    # 24/32-bit fallback via 16-bit shifted or 32-bit
    scale32 = 2147483647.0 * amp
    buf32 = bytearray(num_frames * channels * 4)
    offset = 0
    for i in range(num_frames):
        val = int(math.sin(phase + i * two_pi_f) * scale32)
        for _ in range(channels):
            struct.pack_into("<i", buf32, offset, val)
            offset += 4
    return bytes(buf32), (phase + num_frames * two_pi_f) % (2.0 * math.pi)


class RecorderDaemon:
    """Always-on decoupled audio recorder with chunk rollover & live stream fan-out."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        mock_mode: bool = False,
        oneshot_on_disconnect: bool = False,
        startup_delay_secs: float | None = 0.0,
        fast_mock: bool = False,
    ) -> None:
        self.config_path = resolve_config_path(config_path)
        self.mock_mode = mock_mode
        self.oneshot_on_disconnect = oneshot_on_disconnect
        self.fast_mock = fast_mock

        self.config: AppConfig = load_config(self.config_path)
        self.startup_delay_secs = (
            self.config.recorder.startup_delay_secs
            if startup_delay_secs is None
            else max(0.0, float(startup_delay_secs))
        )
        self._config_mtime: float = self._read_config_mtime()
        self.runtime_dir = Path(self.config.runtime_dir)
        self.status_path = self.runtime_dir / "status.json"
        self.command_path = self.runtime_dir / "command.json"
        self.live_server = LiveStreamServer(
            self.runtime_dir / "live.sock",
            max_client_frames=self.config.recorder.live_max_client_frames,
        )

        self.status = RecorderStatus(
            pid=os.getpid(),
            chunk_max_secs=self.config.recorder.chunk_duration_secs,
            audio_format=self.config.recorder.quality.audio_format,
            sample_rate=self.config.recorder.quality.sample_rate,
            channels=self.config.recorder.quality.channels,
            bit_depth=self.config.recorder.quality.bit_depth,
        )

        self._stop_event = threading.Event()
        self._rollover_event = threading.Event()
        self._reprobe_event = threading.Event()
        self._reload_pending = False
        self._active_capture_proc: subprocess.Popen[bytes] | None = None
        self._active_encoder_proc: subprocess.Popen[bytes] | None = None
        self._last_heartbeat_ts = 0.0
        self._last_flush_ts = 0.0
        self._phase = 0.0
        self._active_tracker: AudioActivityTracker | None = None

    def _read_config_mtime(self) -> float:
        try:
            return self.config_path.stat().st_mtime if self.config_path.exists() else 0.0
        except OSError:
            return 0.0

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGINT, self._handle_stop_signal)
        signal.signal(signal.SIGTERM, self._handle_stop_signal)
        signal.signal(signal.SIGHUP, self._handle_reload_signal)
        signal.signal(signal.SIGUSR1, self._handle_reprobe_signal)
        signal.signal(signal.SIGUSR2, self._handle_rollover_signal)

    def _handle_stop_signal(self, signum: int, _frame: Any) -> None:
        logger.info("Received stop signal %s; draining active recording...", signum)
        self._stop_event.set()
        self._terminate_child(self._active_capture_proc)

    def _handle_reload_signal(self, _signum: int, _frame: Any) -> None:
        logger.info("Received SIGHUP; marking config reload pending.")
        self._reload_pending = True

    def _handle_reprobe_signal(self, _signum: int, _frame: Any) -> None:
        logger.info("Received SIGUSR1; scheduling device reprobe.")
        self._reprobe_event.set()

    def _handle_rollover_signal(self, _signum: int, _frame: Any) -> None:
        logger.info("Received SIGUSR2; rolling over chunk cleanly.")
        self._rollover_event.set()

    def request_stop(self) -> None:
        self._stop_event.set()
        self._terminate_child(self._active_capture_proc)

    def _terminate_child(self, proc: subprocess.Popen[bytes] | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.send_signal(signal.SIGINT)
        except OSError:
            pass

    def _write_heartbeat(self, force: bool = False) -> None:
        now = time.monotonic()
        hb_interval = max(1, self.config.recorder.heartbeat_secs)
        if not force and (now - self._last_heartbeat_ts) < hb_interval:
            return
        self._last_heartbeat_ts = now
        self.status.last_heartbeat = datetime.now(timezone.utc).isoformat()
        self.status.live_listeners = self.live_server.client_count
        if self._active_tracker is not None:
            sil_sp, unavail_sp = self._active_tracker.snapshot()
            self.status.live_silence_spans = sil_sp
            self.status.live_no_audio_spans = unavail_sp
        else:
            self.status.live_silence_spans = []
            self.status.live_no_audio_spans = []
        try:
            atomic_write_text(
                self.status_path,
                json.dumps(self.status.to_dict(), indent=2),
                mode=0o644,
            )
        except OSError as exc:
            logger.warning("Failed to write heartbeat status: %s", exc)

    def _poll_control_and_config(self) -> None:
        # 1. Check command file written by dashboard (rollover_now / reload_config / reprobe)
        if self.command_path.exists():
            try:
                cmd_data = json.loads(self.command_path.read_text(encoding="utf-8"))
                self.command_path.unlink(missing_ok=True)
                action = cmd_data.get("action")
                if action == "rollover_now":
                    self._reload_pending = True
                    self._rollover_event.set()
                elif action == "reload_config":
                    self._reload_pending = True
                elif action == "reprobe":
                    self._reprobe_event.set()
            except (OSError, json.JSONDecodeError):
                self.command_path.unlink(missing_ok=True)

        # 2. Detect config file change by mtime
        cur_mtime = self._read_config_mtime()
        if cur_mtime > self._config_mtime:
            self._config_mtime = cur_mtime
            self._reload_pending = True

        if self._reload_pending:
            try:
                new_cfg = load_config(self.config_path)
                self.config = new_cfg
                self.status.chunk_max_secs = new_cfg.recorder.chunk_duration_secs
                self.live_server.max_client_frames = new_cfg.recorder.live_max_client_frames
                if new_cfg.recorder.apply_mode == "immediate":
                    self._rollover_event.set()
                logger.info("Reloaded config from %s", self.config_path)
            except Exception as exc:
                logger.error("Ignoring invalid updated config: %s", exc)
            finally:
                self._reload_pending = False

    def _ensure_storage_ready(self) -> tuple[bool, str | None]:
        storage = Path(self.config.recorder.storage_dir)
        try:
            storage.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return False, f"Storage directory unavailable ({storage}): {exc}"

        if not os.access(storage, os.W_OK):
            return False, f"Storage directory is not writable (read-only SD/permissions): {storage}"

        try:
            free_mb = shutil.disk_usage(storage).free / (1024 * 1024)
        except OSError as exc:
            return False, f"Unable to check disk free space: {exc}"

        max_age_days = self.config.recorder.retention_max_age_days
        if max_age_days is not None and max_age_days > 0:
            self._prune_expired_recordings(storage, max_age_days)

        min_free = self.config.recorder.retention_min_free_mb
        if free_mb < min_free and self.config.recorder.auto_prune_oldest:
            self._prune_oldest_recordings(storage, min_free)
            free_mb = shutil.disk_usage(storage).free / (1024 * 1024)

        if free_mb < min_free:
            return False, f"Low disk space: {free_mb:.1f} MB free (threshold {min_free} MB)"

        return True, None

    def _list_prunable_recordings(self, storage: Path) -> list[tuple[float, Path]]:
        entries: list[tuple[float, Path]] = []
        root_real = Path(os.path.realpath(storage))
        for dirpath, dirnames, filenames in os.walk(root_real, followlinks=False):
            dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".")]
            cur_dir = Path(dirpath)
            for fname in filenames:
                if fname.startswith("."):
                    continue
                item = cur_dir / fname
                if item.suffix.lower() not in (".wav", ".flac", ".mp3", ".opus"):
                    continue
                try:
                    if item.is_file():
                        entries.append((item.stat().st_mtime, item))
                except OSError:
                    continue
        entries.sort(key=lambda pair: pair[0])
        return entries

    def _delete_recording_with_sidecar(self, storage: Path, item: Path) -> None:
        item.unlink(missing_ok=True)
        meta = item.with_name(f".{item.name}.meta.json")
        meta.unlink(missing_ok=True)
        parent = item.parent
        root_real = Path(os.path.realpath(storage))
        if parent != root_real:
            try:
                if not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass

    def _prune_expired_recordings(self, storage: Path, max_age_days: int) -> None:
        cutoff_epoch = time.time() - (max_age_days * 86400.0)
        for mtime, item in self._list_prunable_recordings(storage):
            if mtime >= cutoff_epoch:
                break
            try:
                logger.warning(
                    "Auto-pruning expired recording %s (> %s days old)", item.name, max_age_days
                )
                self._delete_recording_with_sidecar(storage, item)
            except OSError:
                break

    def _prune_oldest_recordings(self, storage: Path, target_free_mb: int) -> None:
        for _mtime, item in self._list_prunable_recordings(storage):
            if shutil.disk_usage(storage).free / (1024 * 1024) >= target_free_mb:
                break
            try:
                logger.warning("Auto-pruning oldest recording %s to free disk space", item.name)
                self._delete_recording_with_sidecar(storage, item)
            except OSError:
                break

    def _resolve_device(self) -> CaptureDevice | None:
        if self.mock_mode or self.config.recorder.backend_preference == "mock":
            return virtual_mock_device()

        plat = detect_platform()
        devices = discover_capture_devices(
            active_audio_stack=plat.active_audio_stack,
            registered_devices=self.config.registered_devices,
            include_mock=False,
        )
        pref_backend = self.config.recorder.backend_preference
        if pref_backend == "auto":
            pref_backend = plat.active_audio_stack

        return resolve_capture_device(
            devices,
            self.config.recorder.preferred_device,
            self.config.recorder.fallback_device,
            preferred_backend=pref_backend,
            allow_mock=False,
        )

    def _card_still_present(self, device: CaptureDevice) -> bool:
        if device.is_virtual or device.backend == "mock":
            return True
        if device.backend == "alsa" and device.card_id:
            proc_card = Path("/proc/asound") / device.card_id
            if proc_card.exists():
                return True
        # Re-query discovery to see if device still exists on system
        plat = detect_platform()
        devices = discover_capture_devices(
            active_audio_stack=plat.active_audio_stack,
            registered_devices=self.config.registered_devices,
            include_mock=False,
        )
        return any(d.online and d.id == device.id for d in devices)

    def _record_one_chunk(self, device: CaptureDevice) -> tuple[bool, str | None]:
        """Record a single time-bounded chunk. Returns (device_still_healthy, error_msg)."""
        quality = self.config.recorder.quality
        storage = Path(self.config.recorder.storage_dir)
        now_local = datetime.now()
        target_dir = (
            storage / now_local.strftime("%Y-%m-%d")
            if self.config.recorder.organize_by_date_dir
            else storage
        )
        target_dir.mkdir(parents=True, exist_ok=True)
        prefix = self.config.recorder.filename_prefix or "recording"
        ext = quality.audio_format
        ts_str = now_local.strftime("%Y%m%d_%H%M%S")
        output_path = target_dir / f"{prefix}_{ts_str}.{ext}"
        # Avoid filename collision if chunks roll over within the same second
        counter = 1
        while output_path.exists():
            output_path = target_dir / f"{prefix}_{ts_str}_{counter}.{ext}"
            counter += 1

        max_secs = self.config.recorder.chunk_duration_secs
        started_iso = datetime.now(timezone.utc).isoformat()
        self.live_server.set_format(quality.sample_rate, quality.channels, quality.bit_depth)

        self.status.state = "recording"
        self.status.device_id = device.id
        self.status.device_name = device.name
        self.status.backend = device.backend
        self.status.current_file = str(output_path)
        self.status.chunk_started_at = started_iso
        self.status.chunk_elapsed_secs = 0.0
        self.status.chunk_max_secs = max_secs
        self.status.bytes_written = 0
        self.status.audio_format = ext
        self.status.sample_rate = quality.sample_rate
        self.status.channels = quality.channels
        self.status.bit_depth = quality.bit_depth
        self.status.last_error = None
        self._write_heartbeat(force=True)

        wav_handle = None
        enc_proc: subprocess.Popen[bytes] | None = None
        cap_proc: subprocess.Popen[bytes] | None = None
        start_mono = time.monotonic()
        unexpected_disconnect = False
        err_msg: str | None = None
        act_cfg = self.config.recorder.activity
        activity = AudioActivityTracker(
            silence_min_duration_secs=act_cfg.silence_min_duration_secs,
            silence_threshold_db=act_cfg.silence_threshold_db,
            no_audio_timeout_secs=act_cfg.no_audio_timeout_secs,
            dead_signal_threshold_db=act_cfg.dead_signal_threshold_db,
            dead_peak_lsb_threshold=act_cfg.dead_peak_lsb_threshold,
            break_grace_secs=act_cfg.break_grace_secs,
        )
        self.status.audio_input_state = "active"
        self.status.audio_input_reason = None
        self.status.current_silence_secs = 0.0
        self.status.current_unavailable_secs = 0.0
        self.status.live_silence_spans = []
        self.status.live_no_audio_spans = []
        self._active_tracker = activity

        try:
            if ext == "wav":
                wav_handle = open(output_path, "wb")
                header = build_wav_header(quality.sample_rate, quality.channels, quality.bit_depth, 0)
                wav_handle.write(header)
                wav_handle.flush()
                self.status.bytes_written = len(header)
            else:
                if not shutil.which("ffmpeg"):
                    return True, f"ffmpeg is required to record '{ext}' format; falling back or waiting."
                enc_cmd = build_encoder_command(output_path, quality)
                enc_proc = subprocess.Popen(
                    enc_cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                self._active_encoder_proc = enc_proc

            if device.backend == "mock":
                err_msg, unexpected_disconnect = self._pump_mock_pcm(
                    wav_handle, enc_proc, max_secs, start_mono, activity
                )
            else:
                err_msg, unexpected_disconnect, cap_proc = self._pump_subprocess_pcm(
                    device, wav_handle, enc_proc, max_secs, start_mono, activity
                )

        except OSError as exc:
            err_msg = f"Disk I/O error while writing {output_path.name}: {exc}"
            logger.error(err_msg)
        finally:
            if cap_proc is not None:
                self._terminate_and_wait(cap_proc)
                self._active_capture_proc = None

            if wav_handle is not None:
                try:
                    wav_handle.flush()
                    os.fsync(wav_handle.fileno())
                except OSError:
                    pass
                wav_handle.close()

            if enc_proc is not None:
                try:
                    if enc_proc.stdin:
                        enc_proc.stdin.close()
                    enc_proc.wait(timeout=8)
                except (OSError, subprocess.TimeoutExpired):
                    enc_proc.kill()
                    enc_proc.wait(timeout=2)
                self._active_encoder_proc = None

            activity_summary = activity.finalize(
                total_duration_secs=round(max(self.status.chunk_elapsed_secs, time.monotonic() - start_mono), 2)
            )
            self._finalize_chunk_file(
                output_path,
                ext=ext,
                started_iso=started_iso,
                device=device,
                recovered=unexpected_disconnect,
                activity_summary=activity_summary,
            )
            self._active_tracker = None
            self.status.current_file = None
            self.status.chunk_elapsed_secs = 0.0
            self.status.audio_level_db = -96.0
            self.status.rms_norm = 0.0
            self.status.peak_norm = 0.0
            self.status.audio_input_state = "idle"
            self.status.audio_input_reason = None
            self.status.current_silence_secs = 0.0
            self.status.current_unavailable_secs = 0.0
            self.status.live_silence_spans = []
            self.status.live_no_audio_spans = []
            self._rollover_event.clear()

        if unexpected_disconnect:
            healthy = self._card_still_present(device)
            return healthy, err_msg
        return True, err_msg

    def _pump_mock_pcm(
        self,
        wav_handle: Any,
        enc_proc: subprocess.Popen[bytes] | None,
        max_secs: int,
        start_mono: float,
        activity: AudioActivityTracker,
    ) -> tuple[str | None, bool]:
        quality = self.config.recorder.quality
        # 50 ms frame block for responsive VU meter and low CPU usage
        frames_per_block = max(256, quality.sample_rate // 20)
        block_secs = frames_per_block / float(quality.sample_rate)
        target_bytes_total = int(max_secs * quality.sample_rate * quality.channels * (quality.bit_depth // 8))
        pcm_written = 0

        while not self._stop_event.is_set() and not self._rollover_event.is_set() and not self._reprobe_event.is_set():
            self._poll_control_and_config()
            if self._rollover_event.is_set():
                break

            if self.fast_mock:
                if pcm_written >= target_bytes_total:
                    break
            else:
                if (time.monotonic() - start_mono) >= max_secs:
                    break

            pcm, self._phase = _generate_sine_pcm(
                frames_per_block,
                quality.sample_rate,
                quality.channels,
                quality.bit_depth,
                self._phase,
            )
            pcm_written += len(pcm)
            elapsed_calc = (
                (pcm_written / float(quality.sample_rate * quality.channels * (quality.bit_depth // 8)))
                if self.fast_mock
                else (time.monotonic() - start_mono)
            )
            self.status.chunk_elapsed_secs = round(elapsed_calc, 1)
            self._write_pcm_block(pcm, wav_handle, enc_proc, activity, elapsed_calc)
            self._write_heartbeat()
            if not self.fast_mock:
                time.sleep(block_secs)
        return None, False

    def _should_use_plughw(self, device: CaptureDevice) -> bool:
        """Determine whether ALSA capture should wrap hw: with plughw: based on config."""
        if device.backend != "alsa":
            return False
        mode = self.config.recorder.alsa_use_plughw
        if mode == "always":
            return True
        if mode == "never":
            return False
        quality = self.config.recorder.quality
        return quality.sample_rate != 48000 or quality.channels != 1 or quality.bit_depth != 16

    def _pump_subprocess_pcm(
        self,
        device: CaptureDevice,
        wav_handle: Any,
        enc_proc: subprocess.Popen[bytes] | None,
        max_secs: int,
        start_mono: float,
        activity: AudioActivityTracker,
    ) -> tuple[str | None, bool, subprocess.Popen[bytes] | None]:
        quality = self.config.recorder.quality
        use_plughw = self._should_use_plughw(device)
        cmd_spec = build_capture_command(device, quality, use_plughw=use_plughw)
        try:
            cap_proc = subprocess.Popen(
                cmd_spec.cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            return f"Capture binary not found ({cmd_spec.cmd[0]}): {exc}", False, None
        except OSError as exc:
            return f"Failed to start capture ({cmd_spec.description}): {exc}", False, None

        self._active_capture_proc = cap_proc
        assert cap_proc.stdout is not None
        fd = cap_proc.stdout.fileno()
        byte_rate = max(1, quality.sample_rate * quality.channels * (quality.bit_depth // 8))
        block_size = max(1024, (quality.sample_rate // 10) * quality.channels * (quality.bit_depth // 8))
        pcm_bytes_seen = 0
        unexpected_disconnect = False
        err_msg: str | None = None

        while not self._stop_event.is_set() and not self._rollover_event.is_set() and not self._reprobe_event.is_set():
            self._poll_control_and_config()
            if self._rollover_event.is_set():
                break
            elapsed = time.monotonic() - start_mono
            self.status.chunk_elapsed_secs = round(elapsed, 1)
            if elapsed >= max_secs:
                break

            ready, _, _ = select.select([fd], [], [], 0.25)
            if ready:
                chunk = os.read(fd, block_size)
                if not chunk:
                    # Capture EOF (unexpected device unplug or stream death)
                    rc = cap_proc.poll()
                    stderr_txt = ""
                    if cap_proc.stderr:
                        try:
                            stderr_txt = cap_proc.stderr.read().decode("utf-8", errors="replace").strip()
                        except OSError:
                            pass
                    if not self._stop_event.is_set():
                        unexpected_disconnect = True
                        err_msg = stderr_txt or f"Capture stream ended unexpectedly (code {rc})"
                        if "Device or resource busy" in err_msg:
                            err_msg += " — PipeWire/PulseAudio may hold the device; use backend_preference='auto' or stop conflicting audio clients."
                    break
                pcm_bytes_seen += len(chunk)
                audio_elapsed = pcm_bytes_seen / float(byte_rate)
                self._write_pcm_block(chunk, wav_handle, enc_proc, activity, audio_elapsed)
            else:
                prev_st = self.status.audio_input_state
                activity.check_stall(elapsed)
                self.status.audio_input_state = activity.audio_input_state
                self.status.audio_input_reason = activity.audio_input_reason
                self.status.current_unavailable_secs = activity.current_unavailable_secs
                if self.status.audio_input_state != prev_st:
                    self._write_heartbeat(force=True)
            self._write_heartbeat()

        return err_msg, unexpected_disconnect, cap_proc

    def _write_pcm_block(
        self,
        pcm: bytes,
        wav_handle: Any,
        enc_proc: subprocess.Popen[bytes] | None,
        activity: AudioActivityTracker,
        elapsed_secs: float,
    ) -> None:
        quality = self.config.recorder.quality
        if wav_handle is not None:
            wav_handle.write(pcm)
            self.status.bytes_written += len(pcm)
            now = time.monotonic()
            if (now - self._last_flush_ts) >= max(1.0, float(self.config.recorder.heartbeat_secs)):
                wav_handle.flush()
                self._last_flush_ts = now
        elif enc_proc is not None and enc_proc.stdin is not None:
            try:
                enc_proc.stdin.write(pcm)
                enc_proc.stdin.flush()
            except BrokenPipeError:
                raise OSError("FFmpeg encoder stdin closed unexpectedly")

        prev_state = self.status.audio_input_state
        metrics = activity.feed_pcm(pcm, elapsed_secs, bit_depth=quality.bit_depth)
        self.status.rms_norm = metrics.rms_norm
        self.status.peak_norm = metrics.peak_norm
        self.status.audio_level_db = metrics.ac_rms_db
        self.status.audio_input_state = activity.audio_input_state
        self.status.audio_input_reason = activity.audio_input_reason
        self.status.current_silence_secs = activity.current_silence_secs
        self.status.current_unavailable_secs = activity.current_unavailable_secs
        if activity.audio_input_state != prev_state:
            self._write_heartbeat(force=True)
        # Non-blocking fan-out: zero impact on disk recording if 0 or N listeners
        self.live_server.publish(pcm)

    def _terminate_and_wait(self, proc: subprocess.Popen[bytes]) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait(timeout=2)

    def _finalize_chunk_file(
        self,
        output_path: Path,
        *,
        ext: str,
        started_iso: str,
        device: CaptureDevice,
        recovered: bool,
        activity_summary: dict[str, Any] | None = None,
    ) -> None:
        quality = self.config.recorder.quality
        if not output_path.exists():
            return

        act = activity_summary or {}
        if ext == "wav":
            res = repair_wav_header(output_path, delete_stub=True)
            if res.action == "deleted_stub":
                self.status.deleted_stubs += 1
                logger.info("Deleted empty WAV stub: %s", output_path.name)
                return
            if recovered:
                self.status.recovered_chunks += 1
            self.status.completed_chunks += 1
            write_recording_metadata(
                output_path,
                {
                    "started_at": started_iso,
                    "ended_at": datetime.now(timezone.utc).isoformat(),
                    "device_id": device.id,
                    "device_name": device.name,
                    "sample_rate": quality.sample_rate,
                    "channels": quality.channels,
                    "bit_depth": quality.bit_depth,
                    "duration_secs": res.duration_secs,
                    "recovered": recovered,
                    **act,
                },
            )
            state_label = "recovered" if recovered else "finalized"
            logger.info("Finalized %s (%s bytes, %s)", output_path.name, res.size_bytes, state_label)
        else:
            size = output_path.stat().st_size
            if size == 0:
                output_path.unlink(missing_ok=True)
                self.status.deleted_stubs += 1
                return
            try:
                with open(output_path, "rb") as handle:
                    os.fsync(handle.fileno())
            except OSError:
                pass
            self.status.completed_chunks += 1
            write_recording_metadata(
                output_path,
                {
                    "started_at": started_iso,
                    "ended_at": datetime.now(timezone.utc).isoformat(),
                    "device_id": device.id,
                    "device_name": device.name,
                    "sample_rate": quality.sample_rate,
                    "channels": quality.channels,
                    "bit_depth": quality.bit_depth,
                    "recovered": recovered,
                    **act,
                },
            )
            logger.info("Finalized %s (%s bytes)", output_path.name, size)

    def run(self, max_chunks: int | None = None) -> int:
        """Run the recording loop until stopped or optional max_chunks reached."""
        cid = new_correlation_id("rec")
        token = correlation_id_var.set(cid)
        self.status.correlation_id = cid
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.live_server.start()

        try:
            if self.startup_delay_secs > 0:
                logger.info("Waiting %.1fs for audio devices to settle...", self.startup_delay_secs)
                if self._stop_event.wait(self.startup_delay_secs):
                    return 0

            chunks_done = 0
            retry_backoff = float(self.config.recorder.retry_backoff_initial_secs)

            while not self._stop_event.is_set():
                if max_chunks is not None and chunks_done >= max_chunks:
                    break

                self._poll_control_and_config()
                self._reprobe_event.clear()

                poll_secs = float(self.config.recorder.device_poll_secs)

                if not self.config.recorder.auto_record_on_plugin and not self.mock_mode:
                    self.status.state = "paused"
                    self.status.last_error = None
                    self._write_heartbeat(force=True)
                    self._stop_event.wait(max(1.0, poll_secs))
                    continue

                ok_disk, disk_err = self._ensure_storage_ready()
                if not ok_disk:
                    self.status.state = "low_disk_space"
                    self.status.last_error = disk_err
                    logger.error("%s", disk_err)
                    self._write_heartbeat(force=True)
                    self._stop_event.wait(max(1.0, poll_secs))
                    continue

                device = self._resolve_device()
                if device is None:
                    self.status.state = "waiting_for_device"
                    self.status.device_id = self.config.recorder.preferred_device
                    self.status.device_name = None
                    self.status.last_error = (
                        f"Configured capture device '{self.config.recorder.preferred_device}' not connected."
                    )
                    self._write_heartbeat(force=True)
                    if self.oneshot_on_disconnect:
                        logger.info("Device absent in oneshot mode; exiting cleanly.")
                        break
                    self._stop_event.wait(poll_secs)
                    continue

                healthy, chunk_err = self._record_one_chunk(device)
                chunks_done += 1

                if self._stop_event.is_set():
                    break

                if chunk_err:
                    self.status.last_error = chunk_err
                    if not healthy:
                        logger.warning("Capture device %s disconnected: %s", device.id, chunk_err)
                        self.status.state = "waiting_for_device"
                        self._write_heartbeat(force=True)
                        if self.oneshot_on_disconnect:
                            break
                        self._stop_event.wait(poll_secs)
                        retry_backoff = float(self.config.recorder.retry_backoff_initial_secs)
                    else:
                        self.status.state = "retrying"
                        logger.warning(
                            "Transient audio error (%s); retrying in %.1fs...", chunk_err, retry_backoff
                        )
                        self._write_heartbeat(force=True)
                        self._stop_event.wait(retry_backoff)
                        retry_backoff = min(
                            retry_backoff * 2.0,
                            float(self.config.recorder.retry_backoff_max_secs),
                        )
                else:
                    retry_backoff = float(self.config.recorder.retry_backoff_initial_secs)

            return 0
        finally:
            self.status.state = "stopped"
            self.status.current_file = None
            self._write_heartbeat(force=True)
            self.live_server.stop()
            correlation_id_var.reset(token)
