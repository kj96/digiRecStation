"""Tests for GitHub-style monthwise, 24-hour matrix, and daily recording heatmaps."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from fastapi.testclient import TestClient

from digirec.audio.integrity import build_wav_header, write_recording_metadata
from digirec.config import AppConfig, save_config
from digirec.web.app import create_app


def _make_wav(path: Path, sample_rate: int, duration_secs: int) -> None:
    pcm = b"\x05\x00" * (sample_rate * duration_secs)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_wav_header(sample_rate, 1, 16, len(pcm)) + pcm)


def _setup_client(tmp_path: Path) -> tuple[TestClient, Path]:
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir(parents=True, exist_ok=True)
    rt_dir = tmp_path / "run"
    rt_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    save_config(cfg, cfg_path)
    app = create_app(config_path=cfg_path, mock_mode=True)
    return TestClient(app), rec_dir


def test_heatmap_year_month_day_and_boundary_splitting(tmp_path: Path) -> None:
    client, rec_dir = _setup_client(tmp_path)

    # 1. Recording crossing an hour and midnight boundary:
    # 2026-12-23 23:59:30 -> 2026-12-24 00:00:30 (60 seconds split 30s + 30s)
    cross_wav = rec_dir / "recording_20261223_235930.wav"
    _make_wav(cross_wav, 8000, 60)

    # 2. Subfolder recording on 2026-12-24 at 03:15:00 for 20s
    sub_wav = rec_dir / "2026-12-24" / "recording_20261224_031500.wav"
    _make_wav(sub_wav, 8000, 20)

    # 3. Recording with explicit metadata sidecar in November 2026
    nov_wav = rec_dir / "nov_session.wav"
    _make_wav(nov_wav, 8000, 120)
    local_tz = datetime.now().astimezone().tzinfo
    nov_start = datetime(2026, 11, 10, 14, 59, 0, tzinfo=local_tz)
    write_recording_metadata(
        nov_wav,
        {"started_at": nov_start.isoformat(), "duration_secs": 120.0},
    )

    # 4. Empty stub and symlink escape must be ignored
    stub = rec_dir / "recording_20261224_050000.wav"
    stub.write_bytes(build_wav_header(8000, 1, 16, 0))
    outside = tmp_path / "outside.wav"
    _make_wav(outside, 8000, 30)
    (rec_dir / "escape.wav").symlink_to(outside)

    # Year endpoint
    r_year = client.get("/api/heatmap/year?year=2026")
    assert r_year.status_code == 200
    ydata = r_year.json()
    assert ydata["year"] == 2026
    assert ydata["total_chunks"] == 3
    assert ydata["active_days"] == 3
    assert len(ydata["months"]) == 12

    dec = ydata["months"][11]
    assert dec["month"] == 12
    assert dec["days_in_month"] == 31
    assert dec["active_days"] == 2
    day23 = dec["days"][22]
    day24 = dec["days"][23]
    assert day23["date"] == "2026-12-23" and day23["seconds"] == 30.0
    assert day24["date"] == "2026-12-24" and day24["seconds"] == 50.0

    # Month endpoint (Days x 24 Hours)
    r_month = client.get("/api/heatmap/month?year=2026&month=12")
    assert r_month.status_code == 200
    mdata = r_month.json()
    assert len(mdata["days"]) == 31
    assert len(mdata["days"][22]["hours"]) == 24
    assert mdata["days"][22]["hours"][23]["seconds"] == 30.0
    assert mdata["days"][23]["hours"][0]["seconds"] == 30.0
    assert mdata["days"][23]["hours"][3]["seconds"] == 20.0
    assert mdata["days"][23]["hours"][5]["seconds"] == 0.0  # stub ignored

    # November sidecar split across 14:59 -> 15:01
    r_nov = client.get("/api/heatmap/month?year=2026&month=11")
    assert r_nov.status_code == 200
    nov_day10 = r_nov.json()["days"][9]
    assert nov_day10["hours"][14]["seconds"] == 60.0
    assert nov_day10["hours"][15]["seconds"] == 60.0

    # Day endpoint (24-hour detail + files)
    r_day = client.get("/api/heatmap/day?date=2026-12-24")
    assert r_day.status_code == 200
    ddata = r_day.json()
    assert len(ddata["hours"]) == 24
    assert ddata["hours"][0]["files"][0]["filename"] == "recording_20261223_235930.wav"
    assert ddata["hours"][0]["files"][0]["overlap_secs"] == 30.0
    assert ddata["hours"][3]["files"][0]["filename"] == "recording_20261224_031500.wav"
    assert ddata["hours"][3]["files"][0]["rel_path"] == "2026-12-24/recording_20261224_031500.wav"

    # Invalid date rejected
    assert client.get("/api/heatmap/day?date=2026-02-31").status_code == 400


def test_white_google_theme_and_separate_tabs_in_ui(tmp_path: Path) -> None:
    client, _ = _setup_client(tmp_path)
    html = client.get("/").text
    assert 'data-theme="light"' in html
    assert 'data-tab="heatmap"' in html
    assert 'data-tab="files"' in html
    assert 'id="tab-heatmap"' in html
    assert 'id="tab-files"' in html
    assert 'id="btn-set-auto-device"' in html

    css = client.get("/static/styles.css").text
    assert "repeat(6, minmax(0, 1fr))" in css

    css = client.get("/static/styles.css").text
    assert "--bg: #ffffff;" in css
    assert "--accent: #1a73e8;" in css
