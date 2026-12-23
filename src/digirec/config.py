"""Configuration schema, validation, migration, and atomic persistence."""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator
import yaml

SUPPORTED_FORMATS: tuple[str, ...] = ("wav", "flac", "mp3", "opus")
SUPPORTED_SAMPLE_RATES: tuple[int, ...] = (8000, 16000, 22050, 32000, 44100, 48000, 96000)
SUPPORTED_BIT_DEPTHS: tuple[int, ...] = (16, 24, 32)
VID_PID_RE = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")

FORMAT_POWER_LOSS_INFO: dict[str, dict[str, str]] = {
    "wav": {
        "resilience": "best",
        "note": "Uncompressed PCM WAV. Highest sudden power-loss resilience; RIFF/data headers are automatically repaired on disconnect.",
    },
    "flac": {
        "resilience": "good",
        "note": "Lossless compressed FLAC. Good sudden power-loss resilience when chunked; smaller files with minimal CPU on Pi 3B.",
    },
    "mp3": {
        "resilience": "fair",
        "note": "Compressed MP3 via FFmpeg. Buffered frames at the very end may be lost on sudden power loss.",
    },
    "opus": {
        "resilience": "fair",
        "note": "Ogg/Opus compressed stream. Lowest storage usage, but buffered Ogg pages may drop on hard power cut.",
    },
}

DEFAULT_RECORDINGS_DIR = "/home/ka/.recordings/digiv1.1"
DEFAULT_CONFIG_PATH = "/etc/digirecstation/config.yaml"
DEFAULT_RUNTIME_DIR = "/run/digirecstation"
DEFAULT_LOG_DIR = "/var/log/digirecstation"


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a dashboard password using stdlib scrypt."""
    raw_salt = salt if salt is not None else secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=raw_salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${raw_salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return hmac.compare_digest(derived, expected)


class RegisteredUsbDevice(BaseModel):
    """A user-registered USB capture device mapped to udev rules."""

    label: str = Field(min_length=1, max_length=64)
    vid_pid: str
    card_id: str | None = Field(default=None, max_length=64)
    enabled: bool = True

    @field_validator("vid_pid")
    @classmethod
    def _validate_vid_pid(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not VID_PID_RE.match(cleaned):
            raise ValueError("vid_pid must match xxxx:yyyy hex format")
        return cleaned

    @field_validator("label")
    @classmethod
    def _validate_label(cls, value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9 _.\-]", "", value).strip()
        if not cleaned:
            raise ValueError("label must contain alphanumeric characters")
        return cleaned


class AudioQualityConfig(BaseModel):
    """Audio capture quality & format settings (part of audio/heartbeat 'beats')."""

    sample_rate: int = Field(default=48000, ge=8000, le=96000)
    bit_depth: int = Field(default=16)
    bitrate_kbps: int = Field(default=128, ge=32, le=512)
    channels: int = Field(default=1, ge=1, le=2)
    audio_format: Literal["wav", "flac", "mp3", "opus"] = "wav"
    live_stream_bitrate_kbps: int = Field(default=96, ge=24, le=320)

    @field_validator("sample_rate")
    @classmethod
    def _validate_sample_rate(cls, value: int) -> int:
        if value not in SUPPORTED_SAMPLE_RATES:
            raise ValueError(f"sample_rate must be one of {SUPPORTED_SAMPLE_RATES}")
        return value

    @field_validator("bit_depth")
    @classmethod
    def _validate_bit_depth(cls, value: int) -> int:
        if value not in SUPPORTED_BIT_DEPTHS:
            raise ValueError(f"bit_depth must be one of {SUPPORTED_BIT_DEPTHS}")
        return value


class DashboardConfig(BaseModel):
    """Web dashboard HTTP & optional LAN authentication settings."""

    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1024, le=65535)
    auth_enabled: bool = False
    auth_mode: Literal["password", "token", "both"] = "password"
    auth_username: str = Field(default="admin", min_length=1, max_length=64)
    auth_password_hash: str = ""
    api_token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    session_secret: str = Field(default_factory=lambda: secrets.token_hex(32))
    allow_delete: bool = True


class AudioActivityConfig(BaseModel):
    """Configurable silence window and dead-mic / no-audio detection thresholds."""

    silence_min_duration_secs: int = Field(default=60, ge=5, le=3600)
    silence_threshold_db: float = Field(default=-48.0, ge=-85.0, le=-10.0)
    no_audio_timeout_secs: int = Field(default=15, ge=3, le=300)
    dead_signal_threshold_db: float = Field(default=-82.0, ge=-96.0, le=-55.0)


class RecorderConfig(BaseModel):
    """Recorder daemon configuration."""

    max_duration_mins: int = Field(default=30, ge=1, le=1440)
    max_duration_secs_override: int | None = Field(default=None, ge=2, le=86400)
    heartbeat_secs: int = Field(default=5, ge=1, le=300)
    storage_dir: str = DEFAULT_RECORDINGS_DIR
    auto_record_on_plugin: bool = True
    retention_min_free_mb: int = Field(default=500, ge=50, le=100000)
    auto_prune_oldest: bool = False
    preferred_device: str = "usb:4c4a:4155"
    fallback_device: str | None = None
    backend_preference: Literal["auto", "alsa", "pipewire", "pulseaudio", "mock"] = "auto"
    apply_mode: Literal["next_chunk", "immediate"] = "next_chunk"
    quality: AudioQualityConfig = Field(default_factory=AudioQualityConfig)
    activity: AudioActivityConfig = Field(default_factory=AudioActivityConfig)

    @property
    def chunk_duration_secs(self) -> int:
        if self.max_duration_secs_override is not None:
            return int(self.max_duration_secs_override)
        return int(self.max_duration_mins) * 60


class AppConfig(BaseModel):
    """Top-level digiRecStation persisted configuration."""

    schema_version: int = 2
    recorder: RecorderConfig = Field(default_factory=RecorderConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    registered_devices: list[RegisteredUsbDevice] = Field(
        default_factory=lambda: [
            RegisteredUsbDevice(
                label="Digitek Wireless Mic Receiver",
                vid_pid="4c4a:4155",
                card_id="Device",
                enabled=True,
            )
        ]
    )
    runtime_dir: str = DEFAULT_RUNTIME_DIR
    log_dir: str = DEFAULT_LOG_DIR

    @model_validator(mode="after")
    def _ensure_default_device_registered(self) -> "AppConfig":
        if not self.registered_devices:
            self.registered_devices = [
                RegisteredUsbDevice(
                    label="Digitek Wireless Mic Receiver",
                    vid_pid="4c4a:4155",
                    card_id="Device",
                    enabled=True,
                )
            ]
        return self


def resolve_config_path(explicit: str | Path | None = None) -> Path:
    """Resolve configuration file path from argument, env, or default."""
    if explicit is not None:
        return Path(explicit)
    env_path = os.environ.get("DIGIREC_CONFIG")
    if env_path:
        return Path(env_path)
    return Path(DEFAULT_CONFIG_PATH)


def atomic_write_text(path: Path, content: str, mode: int = 0o640) -> None:
    """Write text atomically via temp file + flush + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
        os.replace(tmp_path, path)
        try:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def migrate_raw_config(raw: dict | None, legacy_env: dict[str, str] | None = None) -> dict:
    """Migrate legacy v1/env configuration dictionaries to schema v2."""
    data = dict(raw or {})
    env = legacy_env if legacy_env is not None else os.environ

    # Legacy v1 flat keys support
    if "recorder" not in data:
        rec: dict = {}
        if "MAX_DURATION_MINS" in data:
            rec["max_duration_mins"] = int(data.pop("MAX_DURATION_MINS"))
        elif "max_duration_mins" in data:
            rec["max_duration_mins"] = int(data.pop("max_duration_mins"))
        elif "MAX_DURATION_MINS" in env:
            try:
                rec["max_duration_mins"] = int(env["MAX_DURATION_MINS"])
            except ValueError:
                pass
        if "storage_dir" in data:
            rec["storage_dir"] = data.pop("storage_dir")
        if "OUTPUT_DIR" in data:
            rec["storage_dir"] = data.pop("OUTPUT_DIR")
        if rec:
            data["recorder"] = rec
    elif "MAX_DURATION_MINS" in env and "max_duration_mins" not in data.get("recorder", {}):
        try:
            data["recorder"]["max_duration_mins"] = int(env["MAX_DURATION_MINS"])
        except ValueError:
            pass

    data["schema_version"] = 2
    return data


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load and validate configuration from YAML/JSON, migrating if needed."""
    cfg_path = resolve_config_path(path)
    if not cfg_path.exists():
        migrated = migrate_raw_config({})
        return AppConfig.model_validate(migrated)

    raw_text = cfg_path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text) if raw_text.strip() else {}
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Configuration file {cfg_path} must contain a mapping")
    migrated = migrate_raw_config(loaded)
    return AppConfig.model_validate(migrated)


def save_config(config: AppConfig, path: str | Path | None = None) -> Path:
    """Persist configuration atomically as YAML."""
    cfg_path = resolve_config_path(path)
    payload = config.model_dump(mode="json")
    text = yaml.safe_dump(payload, sort_keys=False, default_flow_style=False)
    atomic_write_text(cfg_path, text, mode=0o640)
    return cfg_path
