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


def test_extended_config_defaults_and_validation(tmp_path: Path) -> None:
    cfg = AppConfig()
    assert cfg.recorder.filename_prefix == "recording"
    assert cfg.recorder.preferred_device == "auto"
    assert cfg.recorder.organize_by_date_dir is False
    assert cfg.recorder.retention_max_age_days is None
    assert cfg.recorder.alsa_use_plughw == "auto"
    assert cfg.recorder.startup_delay_secs == 2.0
    assert cfg.recorder.device_poll_secs == 2.0
    assert cfg.recorder.retry_backoff_initial_secs == 1.0
    assert cfg.recorder.retry_backoff_max_secs == 10.0
    assert cfg.recorder.live_max_client_frames == 24
    assert cfg.recorder.quality.flac_compression_level == 4
    assert cfg.recorder.activity.dead_peak_lsb_threshold == 4
    assert cfg.recorder.activity.break_grace_secs == 0.6
    assert cfg.dashboard.session_ttl_hours == 168
    assert cfg.dashboard.default_page_size == 30
    assert cfg.dashboard.sse_interval_secs == 1.0
    assert cfg.dashboard.platform_cache_ttl_secs == 30.0
    assert cfg.dashboard.bluetooth_scan_secs == 5
    assert cfg.heatmap.auto_analyze_on_day_click is True
    assert cfg.heatmap.day_level_thresholds_mins == [60, 240, 600]
    assert cfg.heatmap.hour_level_thresholds_mins == [15, 30, 45]
    assert cfg.logging.level == "INFO"
    assert cfg.logging.max_bytes == 2097152
    assert cfg.logging.backup_count == 3
    assert cfg.logging.json_logs is False

    # Reject invalid filename_prefix, non-ascending thresholds, and invalid flac level
    with pytest.raises(Exception):
        AppConfig.model_validate({"recorder": {"filename_prefix": "../bad"}})
    with pytest.raises(Exception):
        AppConfig.model_validate({"heatmap": {"day_level_thresholds_mins": [200, 100, 300]}})
    with pytest.raises(Exception):
        AppConfig.model_validate({"heatmap": {"hour_level_thresholds_mins": [10, 20]}})
    with pytest.raises(Exception):
        AppConfig.model_validate({"recorder": {"quality": {"flac_compression_level": 9}}})
    with pytest.raises(Exception):
        AppConfig.model_validate({"recorder": {"alsa_use_plughw": "sometimes"}})


def test_configurable_prefix_date_folders_age_pruning_and_dsp(tmp_path: Path) -> None:
    import os
    import struct
    import time
    from digirec.audio.activity import analyze_pcm_frame
    from digirec.audio.backends import build_encoder_command
    from digirec.audio.integrity import parse_recording_timestamp
    from digirec.devices.models import CaptureDevice
    from digirec.recorder.daemon import RecorderDaemon

    storage = tmp_path / "rec_store"
    rt_dir = tmp_path / "run"
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(storage)
    cfg.recorder.filename_prefix = "booth_a"
    cfg.recorder.organize_by_date_dir = True
    cfg.recorder.max_duration_secs_override = 2
    cfg.recorder.retention_max_age_days = 7
    cfg.recorder.quality.flac_compression_level = 8
    cfg.recorder.alsa_use_plughw = "always"
    save_config(cfg, cfg_path)

    # Plant an expired file inside an older date subfolder + its sidecar
    old_dir = storage / "2020-01-01"
    old_dir.mkdir(parents=True)
    old_wav = old_dir / "booth_a_20200101_000000.wav"
    old_wav.write_bytes(b"RIFF" + b"\x00" * 60)
    old_meta = old_dir / ".booth_a_20200101_000000.wav.meta.json"
    old_meta.write_text("{}", encoding="utf-8")
    old_epoch = time.time() - (10 * 86400)
    os.utime(old_wav, (old_epoch, old_epoch))

    daemon = RecorderDaemon(cfg_path, mock_mode=True, fast_mock=True)
    rc = daemon.run(max_chunks=1)
    assert rc == 0

    # Expired recording & empty subfolder should have been pruned cleanly
    assert not old_wav.exists()
    assert not old_meta.exists()
    assert not old_dir.exists()

    # Fresh chunk created inside today's YYYY-MM-DD folder with custom prefix
    wavs = list(storage.glob("*/*.wav"))
    assert len(wavs) == 1
    assert wavs[0].name.startswith("booth_a_")
    assert len(wavs[0].parent.name) == 10 and wavs[0].parent.name[4] == "-"
    assert parse_recording_timestamp(wavs[0].name) is not None

    # Verify alsa_use_plughw helper and flac compression level
    alsa_dev = CaptureDevice(id="usb:4c4a:4155", backend="alsa", name="Test", card_id="Device", device_num=0)
    assert daemon._should_use_plughw(alsa_dev) is True
    daemon.config.recorder.alsa_use_plughw = "never"
    assert daemon._should_use_plughw(alsa_dev) is False

    daemon.config.recorder.quality.audio_format = "flac"
    enc_cmd = build_encoder_command(tmp_path / "out.flac", daemon.config.recorder.quality)
    assert enc_cmd is not None and "-compression_level" in enc_cmd
    assert enc_cmd[enc_cmd.index("-compression_level") + 1] == "8"

    # Verify configurable dead_peak_lsb_threshold
    quiet_pcm = struct.pack("<200h", *([8, -8] * 100))
    m_low = analyze_pcm_frame(quiet_pcm, 16, dead_signal_threshold_db=-95.0, dead_peak_lsb_threshold=4)
    m_high = analyze_pcm_frame(quiet_pcm, 16, dead_signal_threshold_db=-95.0, dead_peak_lsb_threshold=20)
    assert m_low.is_flatline is False
    assert m_high.is_flatline is True
