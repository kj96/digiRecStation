"""Tests for silence window detection, dead-mic / no-audio detection, and heatmap markers."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import struct
from fastapi.testclient import TestClient

from digirec.audio.activity import AudioActivityTracker, analyze_pcm_frame, analyze_wav_activity
from digirec.audio.integrity import build_wav_header
from digirec.config import AppConfig, save_config
from digirec.devices.models import CaptureDevice
from digirec.recorder.daemon import RecorderDaemon
from digirec.web.app import create_app


def _sine_pcm(secs: float, rate: int = 8000, amp: float = 0.25) -> bytes:
    n = int(secs * rate)
    buf = bytearray(n * 2)
    for i in range(n):
        v = int(math.sin(2.0 * math.pi * 440.0 * i / rate) * 32767.0 * amp)
        struct.pack_into("<h", buf, i * 2, v)
    return bytes(buf)


def _quiet_room_pcm(secs: float, rate: int = 8000) -> bytes:
    # Low ambient floor ~ -58 dBFS (above -82 dead floor, below -48 silence threshold)
    n = int(secs * rate)
    buf = bytearray(n * 2)
    for i in range(n):
        v = 40 if (i % 2 == 0) else -40
        struct.pack_into("<h", buf, i * 2, v)
    return bytes(buf)


def _flatline_dc_pcm(secs: float, rate: int = 8000, dc_val: int = 1200) -> bytes:
    # Constant stuck DC offset (0 AC variance -> dead USB/mic ADC)
    return struct.pack("<h", dc_val) * int(secs * rate)


def test_dc_removed_flatline_and_tracker_thresholds() -> None:
    # Stuck DC offset must still be recognized as flatline / dead signal
    flat = analyze_pcm_frame(_flatline_dc_pcm(0.5))
    assert flat.is_flatline is True
    assert flat.dc_offset == 1200.0
    assert flat.ac_peak_lsb == 0

    quiet = analyze_pcm_frame(_quiet_room_pcm(0.5))
    assert quiet.is_flatline is False
    assert -65.0 <= quiet.ac_rms_db <= -50.0

    tracker = AudioActivityTracker(
        silence_min_duration_secs=60.0,
        silence_threshold_db=-48.0,
        no_audio_timeout_secs=10.0,
        dead_signal_threshold_db=-82.0,
    )
    # 1. Active speech (0..5s)
    tracker.feed_pcm(_sine_pcm(1.0), 5.0)
    assert tracker.audio_input_state == "active"

    # 2. Short quiet pause (5..25s = 20s < 60s) -> ignored for 60s silence marker
    tracker.feed_pcm(_quiet_room_pcm(0.5), 15.0)
    tracker.feed_pcm(_quiet_room_pcm(0.5), 25.0)
    assert tracker.audio_input_state == "silent"
    # Sustained loud audio (>= 0.6s grace) returns state to active
    tracker.feed_pcm(_sine_pcm(0.5), 26.0)
    tracker.feed_pcm(_sine_pcm(0.5), 26.8)
    assert tracker.audio_input_state == "active"
    assert len(tracker.silence_spans) == 0

    # 3. Long silence window (27..94s = 67s >= 60s), surviving a single 0.2s click at t=50s!
    for t in range(30, 95, 5):
        if t == 50:
            tracker.feed_pcm(_sine_pcm(0.2), 50.0)
            tracker.feed_pcm(_quiet_room_pcm(0.5), 50.3)
        else:
            tracker.feed_pcm(_quiet_room_pcm(0.5), float(t))
    tracker.feed_pcm(_sine_pcm(0.5), 95.0)
    tracker.feed_pcm(_sine_pcm(0.5), 95.8)
    assert len(tracker.silence_spans) == 1
    assert tracker.silence_spans[0].duration_secs >= 60.0

    # 4. Dead mic / battery dead flatline (96..112s >= 10s timeout) -> unavailable!
    tracker.feed_pcm(_flatline_dc_pcm(0.5), 102.0)
    tracker.feed_pcm(_flatline_dc_pcm(0.5), 112.0)
    assert tracker.audio_input_state == "unavailable"

    # 5. Stream stall check
    tracker2 = AudioActivityTracker(no_audio_timeout_secs=5.0)
    tracker2.feed_pcm(_sine_pcm(0.5), 1.0)
    tracker2.check_stall(7.0)
    assert tracker2.audio_input_state == "unavailable"


def test_analyze_wav_and_heatmap_silence_and_unavailable_markers(tmp_path: Path) -> None:
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir(parents=True)
    rt_dir = tmp_path / "run"
    rt_dir.mkdir(parents=True)
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    # Use 60s default silence window and 10s dead-mic timeout
    cfg.recorder.activity.silence_min_duration_secs = 60
    cfg.recorder.activity.no_audio_timeout_secs = 10
    save_config(cfg, cfg_path)

    # Create a 90s WAV on 2026-12-24 04:00:00: 15s speech + 65s quiet room + 10s dead flatline
    wav_path = rec_dir / "recording_20261224_040000.wav"
    payload = _sine_pcm(15.0) + _quiet_room_pcm(65.0) + _flatline_dc_pcm(10.0)
    wav_path.write_bytes(build_wav_header(8000, 1, 16, len(payload)) + payload)

    summary = analyze_wav_activity(wav_path, silence_min_duration_secs=60, no_audio_timeout_secs=10)
    assert summary is not None
    assert summary["silence_total_secs"] >= 60.0
    assert summary["no_audio_total_secs"] >= 9.0

    # Verify heatmap year, month, day APIs surface has_silence & has_unavailable markers
    app = create_app(config_path=cfg_path, mock_mode=True)
    client = TestClient(app)

    r_analyze = client.post("/api/heatmap/analyze")
    assert r_analyze.status_code == 200
    assert r_analyze.json()["files_with_silence"] == 1
    assert r_analyze.json()["files_with_unavailable"] == 1

    r_year = client.get("/api/heatmap/year?year=2026")
    assert r_year.status_code == 200
    dec24 = r_year.json()["months"][11]["days"][23]
    assert dec24["has_silence"] is True
    assert dec24["has_unavailable"] is True

    r_month = client.get("/api/heatmap/month?year=2026&month=12")
    assert r_month.status_code == 200
    hr4 = r_month.json()["days"][23]["hours"][4]
    assert hr4["has_silence"] is True
    assert hr4["has_unavailable"] is True

    r_day = client.get("/api/heatmap/day?date=2026-12-24")
    assert r_day.status_code == 200
    assert r_day.json()["hours"][4]["has_silence"] is True
    assert r_day.json()["hours"][4]["files"][0]["has_unavailable"] is True

    # Config API updates activity thresholds cleanly
    r_put = client.put(
        "/api/config",
        json={
            "activity": {
                "silence_min_duration_secs": 30,
                "silence_threshold_db": -52.0,
                "no_audio_timeout_secs": 8,
                "dead_signal_threshold_db": -80.0,
            }
        },
    )
    assert r_put.status_code == 200
    assert r_put.json()["config"]["recorder"]["activity"]["silence_min_duration_secs"] == 30


def test_daemon_live_dead_mic_detection(tmp_path: Path) -> None:
    """Simulate a wireless dongle plugged in while the mic transmitter battery is dead (zero PCM)."""
    rec_dir = tmp_path / "recordings"
    rt_dir = tmp_path / "run"
    cfg_path = tmp_path / "config.yaml"
    rec_dir.mkdir()

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    cfg.recorder.heartbeat_secs = 1
    cfg.recorder.quality.sample_rate = 8000
    cfg.recorder.activity.silence_min_duration_secs = 5
    cfg.recorder.activity.no_audio_timeout_secs = 3
    save_config(cfg, cfg_path)

    daemon = RecorderDaemon(
        config_path=cfg_path,
        mock_mode=False,
        oneshot_on_disconnect=True,
        startup_delay_secs=0.0,
    )

    import digirec.recorder.daemon as daemon_mod

    fake_dev = CaptureDevice(
        id="usb:4c4a:4155",
        backend="alsa",
        name="Mocked Dead Digitek",
        card_id="Device",
        vid_pid="4c4a:4155",
        online=True,
    )

    class _Cmd:
        backend = "alsa"
        description = "dead mic stream"
        cmd = [
            os.sys.executable,
            "-c",
            (
                "import sys, time\n"
                "for _ in range(20):\n"
                "    sys.stdout.buffer.write(b'\\x00\\x00' * 1600)\n"
                "    sys.stdout.buffer.flush()\n"
                "    time.sleep(0.2)\n"
            ),
        ]

    orig_build = daemon_mod.build_capture_command
    daemon_mod.build_capture_command = lambda *_a, **_kw: _Cmd()
    daemon._resolve_device = lambda: fake_dev  # type: ignore[method-assign]
    daemon._card_still_present = lambda _dev: False  # type: ignore[method-assign]
    try:
        daemon.run(max_chunks=1)
    finally:
        daemon_mod.build_capture_command = orig_build

    wavs = list(rec_dir.glob("*.wav"))
    assert len(wavs) == 1
    meta = json.loads(wavs[0].with_name(f".{wavs[0].name}.meta.json").read_text(encoding="utf-8"))
    assert meta["no_audio_total_secs"] >= 3.0


def test_live_status_spans_surface_in_heatmap_before_chunk_close(tmp_path: Path) -> None:
    rec_dir = tmp_path / "recordings"
    rt_dir = tmp_path / "run"
    rec_dir.mkdir(parents=True)
    rt_dir.mkdir(parents=True)
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    save_config(cfg, cfg_path)

    active_wav = rec_dir / "recording_20261224_050000.wav"
    active_wav.write_bytes(build_wav_header(48000, 1, 16, 48000 * 2 * 10) + (b"\x01\x00" * 48000 * 10))
    (rt_dir / "status.json").write_text(
        json.dumps(
            {
                "state": "recording",
                "current_file": str(active_wav),
                "audio_input_state": "unavailable",
                "live_silence_spans": [{"start_secs": 0.0, "end_secs": 70.0, "duration_secs": 70.0}],
                "live_no_audio_spans": [{"start_secs": 70.0, "end_secs": 90.0, "duration_secs": 20.0, "reason": "dead"}],
            }
        ),
        encoding="utf-8",
    )

    client = TestClient(create_app(config_path=cfg_path, mock_mode=True))
    day = client.get("/api/heatmap/day?date=2026-12-24&auto_analyze=false").json()
    hr5 = day["hours"][5]
    assert hr5["has_silence"] is True
    assert hr5["has_unavailable"] is True
    assert hr5["silence_seconds"] >= 70.0
    assert hr5["no_audio_seconds"] >= 20.0
