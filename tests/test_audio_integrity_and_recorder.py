"""Tests for WAV header repair, stub cleanup, chunk rollover, disconnect recovery, and live tee decoupling."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import struct
import time
import wave

from digirec.audio.integrity import build_wav_header, inspect_wav_header, repair_wav_header
from digirec.audio.live_stream import LiveStreamServer, compute_pcm_levels
from digirec.config import AppConfig, save_config
from digirec.recorder.daemon import RecorderDaemon


def test_wav_header_repair_and_stub_cleanup(tmp_path: Path) -> None:
    # 1. Empty 44-byte stub must be deleted
    stub = tmp_path / "stub.wav"
    stub.write_bytes(build_wav_header(48000, 1, 16, 0))
    res_stub = repair_wav_header(stub, delete_stub=True)
    assert res_stub.action == "deleted_stub"
    assert not stub.exists()

    # 2. Truncated/unclosed WAV with bogus 0xFFFFFFFF sizes must repair cleanly and open in Python wave
    broken = tmp_path / "recording_20261224_030000.wav"
    pcm = b"\x01\x00" * 4800  # 9600 bytes (0.1s at 48kHz mono 16-bit)
    raw_head = bytearray(build_wav_header(48000, 1, 16, 0))
    struct.pack_into("<I", raw_head, 4, 0xFFFFFFFF)
    struct.pack_into("<I", raw_head, 40, 0)
    broken.write_bytes(bytes(raw_head) + pcm)

    pre = inspect_wav_header(broken)
    assert pre.integrity == "corrupt_header"
    assert pre.repairable is True

    repaired = repair_wav_header(broken)
    assert repaired.repaired is True
    assert repaired.action == "repaired"
    assert repaired.size_bytes == 44 + len(pcm)

    post = inspect_wav_header(broken)
    assert post.integrity == "valid"
    assert post.duration_secs == 0.1

    with wave.open(str(broken), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 48000
        assert wf.getnframes() == 4800


def test_wav_repair_with_extra_list_chunk(tmp_path: Path) -> None:
    # Simulate FFmpeg-style WAV containing a LIST chunk before the data chunk
    wav_path = tmp_path / "extended.wav"
    fmt_chunk = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 48000, 96000, 2, 16)
    list_payload = b"INFOISFT\x04\x00\x00\x00test"
    list_chunk = struct.pack("<4sI", b"LIST", len(list_payload)) + list_payload
    data_hdr = struct.pack("<4sI", b"data", 0)
    pcm = b"\x10\x00" * 2400  # 4800 bytes
    riff_hdr = struct.pack("<4sI4s", b"RIFF", 0, b"WAVE")
    wav_path.write_bytes(riff_hdr + fmt_chunk + list_chunk + data_hdr + pcm)

    res = repair_wav_header(wav_path)
    assert res.repaired is True
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnframes() == 2400


def test_chunk_rollover_synthetic_audio(tmp_path: Path) -> None:
    rec_dir = tmp_path / "recordings"
    rt_dir = tmp_path / "run"
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    cfg.recorder.max_duration_secs_override = 3
    cfg.recorder.heartbeat_secs = 1
    cfg.recorder.quality.sample_rate = 16000
    save_config(cfg, cfg_path)

    daemon = RecorderDaemon(
        config_path=cfg_path,
        mock_mode=True,
        startup_delay_secs=0.0,
        fast_mock=True,
    )
    rc = daemon.run(max_chunks=2)
    assert rc == 0

    wavs = sorted(rec_dir.glob("*.wav"))
    assert len(wavs) == 2
    for w in wavs:
        info = inspect_wav_header(w)
        assert info.integrity == "valid"
        assert info.sample_rate == 16000
        assert info.duration_secs == 3.0
        with wave.open(str(w), "rb") as wf:
            assert wf.getnframes() == 48000


def test_recorder_sudden_disconnect_recovery_via_subprocess(tmp_path: Path) -> None:
    """Simulate a capture subprocess dying mid-stream (USB unplug) and verify recovery."""
    rec_dir = tmp_path / "recordings"
    rt_dir = tmp_path / "run"
    cfg_path = tmp_path / "config.yaml"
    rec_dir.mkdir()

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    cfg.recorder.max_duration_mins = 1
    cfg.recorder.quality.sample_rate = 16000
    save_config(cfg, cfg_path)

    daemon = RecorderDaemon(
        config_path=cfg_path,
        mock_mode=False,
        oneshot_on_disconnect=True,
        startup_delay_secs=0.0,
    )

    # Monkeypatch command builder & card check to spawn a python script that outputs 0.25s PCM then crashes
    from digirec.devices.models import CaptureDevice
    import digirec.recorder.daemon as daemon_mod

    fake_dev = CaptureDevice(
        id="usb:4c4a:4155",
        backend="alsa",
        name="Mocked Digitek",
        card_id="Device",
        vid_pid="4c4a:4155",
        online=True,
    )

    class _Cmd:
        backend = "alsa"
        description = "fake capture crash"
        cmd = [
            os.sys.executable,
            "-c",
            "import sys, time; sys.stdout.buffer.write(b'\\x20\\x00' * 4000); sys.stdout.buffer.flush(); time.sleep(0.05); sys.exit(1)",
        ]

    orig_build = daemon_mod.build_capture_command
    daemon_mod.build_capture_command = lambda *_a, **_kw: _Cmd()
    daemon._resolve_device = lambda: fake_dev  # type: ignore[method-assign]
    daemon._card_still_present = lambda _dev: False  # type: ignore[method-assign]
    try:
        rc = daemon.run(max_chunks=1)
    finally:
        daemon_mod.build_capture_command = orig_build

    assert rc == 0
    wavs = list(rec_dir.glob("*.wav"))
    assert len(wavs) == 1
    info = inspect_wav_header(wavs[0])
    assert info.integrity in ("valid", "repaired")
    assert wavs[0].stat().st_size == 44 + 8000
    with wave.open(str(wavs[0]), "rb") as wf:
        assert wf.getnframes() == 4000


def test_live_stream_decoupling_slow_and_dropped_clients(tmp_path: Path) -> None:
    sock_path = tmp_path / "live.sock"
    srv = LiveStreamServer(sock_path, max_client_frames=4)
    srv.start()
    try:
        # Connect a slow listener that never reads after the initial header
        slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        slow.connect(str(sock_path))
        slow.settimeout(2.0)
        header = slow.recv(256)
        assert b"sample_rate" in header

        # Wait briefly for server accept loop to register slot
        deadline = time.monotonic() + 1.0
        while srv.client_count < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert srv.client_count == 1

        # Publish many frames quickly; publish() must never block even though slow reader isn't draining
        t0 = time.monotonic()
        pcm = b"\x00\x10" * 1600
        for _ in range(50):
            srv.publish(pcm)
        elapsed = time.monotonic() - t0
        assert elapsed < 0.25

        # Drop slow client abruptly and publish again; must not raise
        slow.close()
        srv.publish(pcm)

        rms, peak, db = compute_pcm_levels(pcm, 16)
        assert rms > 0.0
        assert peak > 0.0
        assert db > -40.0
    finally:
        srv.stop()


def test_ffprobe_validates_wav_and_flac_and_ctl_cli(tmp_path: Path) -> None:
    import json
    import shutil
    import subprocess
    from digirec.cli import main as ctl_main

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        import pytest

        pytest.skip("ffmpeg/ffprobe not installed")

    rec_dir = tmp_path / "recordings"
    rt_dir = tmp_path / "run"
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    cfg.recorder.max_duration_secs_override = 2
    cfg.recorder.quality.sample_rate = 16000
    cfg.recorder.quality.audio_format = "flac"
    save_config(cfg, cfg_path)

    daemon = RecorderDaemon(
        config_path=cfg_path,
        mock_mode=True,
        startup_delay_secs=0.0,
        fast_mock=True,
    )
    assert daemon.run(max_chunks=1) == 0

    flacs = list(rec_dir.glob("*.flac"))
    assert len(flacs) == 1
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(flacs[0]),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    pdata = json.loads(probe.stdout)
    assert pdata["streams"][0]["codec_name"] == "flac"
    assert int(pdata["streams"][0]["sample_rate"]) == 16000

    # Also test digirec-ctl repair on a truncated WAV
    broken = rec_dir / "broken.wav"
    broken.write_bytes(build_wav_header(16000, 1, 16, 0) + (b"\x01\x00" * 1600))
    assert ctl_main(["--config", str(cfg_path), "repair", str(broken)]) == 0
    assert inspect_wav_header(broken).integrity == "valid"

