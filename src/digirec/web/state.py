"""Shared runtime state container and recorder control helpers for FastAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
from typing import Any

from digirec.config import (
    AppConfig,
    atomic_write_text,
    load_config,
    resolve_config_path,
    save_config,
)
from digirec.devices import BluetoothManager, CaptureDevice, discover_capture_devices
from digirec.devices.udev import UdevApplyResult, apply_udev_rules
from digirec.platform import HostPlatformInfo, detect_platform


@dataclass
class DashboardServices:
    """Injectable service facade on app.state for production and hardware-free tests."""

    config_path: Path
    mock_mode: bool = False
    bt_manager: BluetoothManager = field(default_factory=BluetoothManager)
    _platform_cache: HostPlatformInfo | None = field(default=None, init=False, repr=False)
    _platform_cache_ts: float = field(default=0.0, init=False, repr=False)

    def get_config(self) -> AppConfig:
        return load_config(self.config_path)

    def save_config(self, cfg: AppConfig) -> Path:
        return save_config(cfg, self.config_path)

    def get_platform(self, cache_ttl_secs: float | None = None) -> HostPlatformInfo:
        import time

        ttl = 30.0 if cache_ttl_secs is None else max(1.0, float(cache_ttl_secs))
        now = time.monotonic()
        if self._platform_cache is None or (now - self._platform_cache_ts) >= ttl:
            self._platform_cache = detect_platform()
            self._platform_cache_ts = now
        return self._platform_cache

    def discover_devices(self, cfg: AppConfig) -> list[CaptureDevice]:
        plat = self.get_platform(cfg.dashboard.platform_cache_ttl_secs)
        return discover_capture_devices(
            active_audio_stack=plat.active_audio_stack,
            registered_devices=cfg.registered_devices,
            include_mock=self.mock_mode,
        )

    def apply_udev(self, cfg: AppConfig) -> UdevApplyResult:
        return apply_udev_rules(cfg.registered_devices)

    def read_recorder_status(self, cfg: AppConfig) -> dict[str, Any]:
        status_path = Path(cfg.runtime_dir) / "status.json"
        if not status_path.exists():
            return {
                "state": "offline",
                "pid": None,
                "device_id": cfg.recorder.preferred_device,
                "device_name": None,
                "backend": None,
                "current_file": None,
                "chunk_elapsed_secs": 0.0,
                "chunk_max_secs": cfg.recorder.chunk_duration_secs,
                "bytes_written": 0,
                "audio_level_db": -96.0,
                "rms_norm": 0.0,
                "peak_norm": 0.0,
                "audio_input_state": "idle",
                "audio_input_reason": None,
                "current_silence_secs": 0.0,
                "current_unavailable_secs": 0.0,
                "audio_format": cfg.recorder.quality.audio_format,
                "sample_rate": cfg.recorder.quality.sample_rate,
                "channels": cfg.recorder.quality.channels,
                "bit_depth": cfg.recorder.quality.bit_depth,
                "live_listeners": 0,
                "last_heartbeat": None,
                "heartbeat_stale": True,
                "last_error": "Recorder daemon status file not found (service may be stopped).",
                "recovered_chunks": 0,
                "deleted_stubs": 0,
                "completed_chunks": 0,
            }

        try:
            data = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "state": "error",
                "heartbeat_stale": True,
                "last_error": f"Unable to parse recorder status: {exc}",
            }

        stale = False
        hb_str = data.get("last_heartbeat")
        if hb_str:
            try:
                hb_dt = datetime.fromisoformat(hb_str)
                age = (datetime.now(timezone.utc) - hb_dt).total_seconds()
                threshold = max(15.0, float(cfg.recorder.heartbeat_secs) * 3.5)
                if data.get("state") != "stopped" and age > threshold:
                    stale = True
            except ValueError:
                stale = True
        data["heartbeat_stale"] = stale
        return data

    def send_recorder_command(self, cfg: AppConfig, action: str) -> dict[str, Any]:
        rt_dir = Path(cfg.runtime_dir)
        cmd_path = rt_dir / "command.json"
        atomic_write_text(
            cmd_path,
            json.dumps({"action": action, "ts": datetime.now(timezone.utc).isoformat()}),
            mode=0o644,
        )
        status_data = self.read_recorder_status(cfg)
        pid = status_data.get("pid")
        signaled = False
        if isinstance(pid, int) and pid > 1:
            sig = signal.SIGUSR2 if action == "rollover_now" else (
                signal.SIGUSR1 if action == "reprobe" else signal.SIGHUP
            )
            try:
                os.kill(pid, sig)
                signaled = True
            except OSError:
                signaled = False
        return {"ok": True, "action": action, "signaled": signaled}
