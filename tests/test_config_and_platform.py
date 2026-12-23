"""Tests for configuration validation, atomic writes, migration, and OS/audio detection."""

from __future__ import annotations

from pathlib import Path
import pytest

from digirec.config import (
    AppConfig,
    hash_password,
    load_config,
    migrate_raw_config,
    save_config,
    verify_password,
)
from digirec.platform import detect_audio_stack, detect_platform, parse_os_release, read_system_metrics


def test_config_roundtrip_and_atomic_save(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    cfg.recorder.max_duration_mins = 15
    cfg.recorder.heartbeat_secs = 3
    cfg.recorder.quality.sample_rate = 44100
    cfg.recorder.quality.audio_format = "flac"
    cfg.dashboard.auth_enabled = True
    cfg.dashboard.auth_password_hash = hash_password("secret-pass")

    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)

    assert loaded.recorder.max_duration_mins == 15
    assert loaded.recorder.heartbeat_secs == 3
    assert loaded.recorder.quality.sample_rate == 44100
    assert loaded.recorder.quality.audio_format == "flac"
    assert loaded.dashboard.auth_enabled is True
    assert verify_password("secret-pass", loaded.dashboard.auth_password_hash)
    assert not verify_password("wrong-pass", loaded.dashboard.auth_password_hash)


def test_legacy_env_and_flat_config_migration(tmp_path: Path) -> None:
    migrated = migrate_raw_config(
        {"OUTPUT_DIR": "/home/ka/.recordings/digiv1.1"},
        legacy_env={"MAX_DURATION_MINS": "45"},
    )
    cfg = AppConfig.model_validate(migrated)
    assert cfg.schema_version == 2
    assert cfg.recorder.max_duration_mins == 45
    assert cfg.recorder.storage_dir == "/home/ka/.recordings/digiv1.1"


def test_invalid_sample_rate_and_vid_pid_rejected() -> None:
    with pytest.raises(Exception):
        AppConfig.model_validate({"recorder": {"quality": {"sample_rate": 12345}}})
    with pytest.raises(Exception):
        AppConfig.model_validate({"registered_devices": [{"label": "Bad", "vid_pid": "zzzz:1234"}]})


def test_os_release_detection_raspbian_and_ubuntu(tmp_path: Path) -> None:
    pi_os = tmp_path / "os-release-pi"
    pi_os.write_text(
        'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nID_LIKE=debian\n',
        encoding="utf-8",
    )
    pi_model = tmp_path / "model"
    pi_model.write_bytes(b"Raspberry Pi 3 Model B Rev 1.2\x00")
    info = detect_platform(os_release_path=pi_os, model_path=pi_model)
    assert info.os_id == "debian"
    assert info.is_raspberry_pi is True
    assert "Raspberry Pi 3" in (info.pi_model or "")

    ubuntu_os = tmp_path / "os-release-ubuntu"
    ubuntu_os.write_text(
        'PRETTY_NAME="Ubuntu 24.04 LTS"\nID=ubuntu\nID_LIKE=debian\n',
        encoding="utf-8",
    )
    no_model = tmp_path / "missing-model"
    info_u = detect_platform(os_release_path=ubuntu_os, model_path=no_model)
    assert info_u.os_id == "ubuntu"
    assert "debian" in info_u.os_like
    assert info_u.is_raspberry_pi is False
    assert parse_os_release(ubuntu_os)["ID"] == "ubuntu"


def test_audio_stack_detection() -> None:
    assert detect_audio_stack(has_pw_record=True, has_parec=True, pipewire_running=True, pulse_running=False) == "pipewire"
    assert detect_audio_stack(has_pw_record=False, has_parec=True, pipewire_running=False, pulse_running=True) == "pulseaudio"
    assert detect_audio_stack(has_pw_record=False, has_parec=False, pipewire_running=False, pulse_running=False) == "alsa"


def test_read_system_metrics(tmp_path: Path) -> None:
    metrics = read_system_metrics(tmp_path)
    assert metrics["storage_dir"] == str(tmp_path)
    assert metrics["storage_writable"] is True
    assert metrics["disk_free_bytes"] > 0
