"""API, security (path traversal, CSRF, optional auth), Range 206 streaming, and live stream tests."""

from __future__ import annotations

from pathlib import Path
import struct
import threading
import time
from fastapi.testclient import TestClient

from digirec.audio.integrity import build_wav_header
from digirec.audio.live_stream import LiveStreamServer
from digirec.config import AppConfig, hash_password, save_config
from digirec.devices import BluetoothManager, CaptureDevice
from digirec.devices.udev import UdevApplyResult
from digirec.web.app import create_app
from digirec.web.state import DashboardServices


class FakeServices(DashboardServices):
    """Test-friendly DashboardServices using mocked device discovery and udev apply."""

    def discover_devices(self, cfg: AppConfig) -> list[CaptureDevice]:
        return [
            CaptureDevice(
                id="usb:4c4a:4155",
                backend="alsa",
                name="Digitek Wireless Mic Receiver",
                card_id="Device",
                card_index=1,
                vid_pid="4c4a:4155",
                online=True,
                registered=True,
            ),
            CaptureDevice(
                id="mock:virtual-mic",
                backend="mock",
                name="Virtual Mic",
                online=True,
                is_virtual=True,
            ),
        ]

    def apply_udev(self, cfg: AppConfig) -> UdevApplyResult:
        from digirec.devices.udev import render_udev_rules

        return UdevApplyResult(
            ok=True,
            message="Mocked udev apply OK",
            rules_content=render_udev_rules(cfg.registered_devices),
        )


def _make_client(tmp_path: Path, auth_enabled: bool = False) -> tuple[TestClient, Path, AppConfig]:
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir(parents=True, exist_ok=True)
    rt_dir = tmp_path / "run"
    rt_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    if auth_enabled:
        cfg.dashboard.auth_enabled = True
        cfg.dashboard.auth_mode = "both"
        cfg.dashboard.auth_username = "admin"
        cfg.dashboard.auth_password_hash = hash_password("hunter22")
    save_config(cfg, cfg_path)

    def bt_runner(cmd: list[str], _t: float) -> tuple[int, str, str]:
        if cmd == ["bluetoothctl", "show"]:
            return 0, "Controller 00:11:22:33:44:55\n", ""
        if cmd == ["bluetoothctl", "devices"]:
            return 0, "Device AA:BB:CC:DD:EE:FF BT Lapel Mic\n", ""
        if cmd[:2] == ["bluetoothctl", "info"]:
            return 0, "Name: BT Lapel Mic\n\tPaired: yes\n\tTrusted: yes\n\tConnected: yes\n\tUUID: Handsfree\n", ""
        return 0, "OK", ""

    services = FakeServices(config_path=cfg_path, mock_mode=True, bt_manager=BluetoothManager(runner=bt_runner))
    app = create_app(config_path=cfg_path, mock_mode=True, services=services)
    return TestClient(app), rec_dir, cfg


def test_status_and_config_crud(tmp_path: Path) -> None:
    client, rec_dir, _ = _make_client(tmp_path)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data["system"]["storage_writable"] is True
    assert data["system"]["estimated_remaining_hours"] is not None

    # Update parameters cleanly
    new_dir = tmp_path / "recordings_v2"
    r_put = client.put(
        "/api/config",
        json={
            "max_duration_mins": 20,
            "heartbeat_secs": 3,
            "storage_dir": str(new_dir),
            "quality": {
                "sample_rate": 44100,
                "bit_depth": 16,
                "bitrate_kbps": 192,
                "channels": 1,
                "audio_format": "flac",
                "live_stream_bitrate_kbps": 96,
            },
        },
    )
    assert r_put.status_code == 200
    updated = r_put.json()["config"]
    assert updated["recorder"]["max_duration_mins"] == 20
    assert updated["recorder"]["heartbeat_secs"] == 3
    assert updated["recorder"]["quality"]["audio_format"] == "flac"
    assert new_dir.exists()

    # Reject relative storage_dir
    r_bad = client.put("/api/config", json={"storage_dir": "relative/path"})
    assert r_bad.status_code == 400


def test_device_manager_endpoints(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path)

    r_list = client.get("/api/devices")
    assert r_list.status_code == 200
    assert len(r_list.json()["devices"]) == 2
    assert r_list.json()["bluetooth"]["devices"][0]["mac"] == "AA:BB:CC:DD:EE:FF"

    r_pref = client.post(
        "/api/devices/preferred",
        json={"preferred_device": "usb:4c4a:4155", "fallback_device": "mock:virtual-mic"},
    )
    assert r_pref.status_code == 200
    assert r_pref.json()["preferred_device"] == "usb:4c4a:4155"

    r_reg = client.post(
        "/api/devices/register",
        json={"label": "Studio USB Mic", "vid_pid": "1234:abcd", "set_as_preferred": True},
    )
    assert r_reg.status_code == 200
    assert r_reg.json()["udev_applied"] is True

    # Invalid VID:PID rejected cleanly
    r_bad_reg = client.post("/api/devices/register", json={"label": "Bad", "vid_pid": "nothex"})
    assert r_bad_reg.status_code == 400

    # Bluetooth scan/pair/disconnect
    assert client.post("/api/devices/bluetooth/scan", json={"duration_secs": 3}).status_code == 200
    assert (
        client.post(
            "/api/devices/bluetooth/pair",
            json={"mac": "AA:BB:CC:DD:EE:FF", "set_as_preferred": False},
        ).status_code
        == 200
    )
    assert (
        client.post("/api/devices/bluetooth/disconnect", json={"mac": "AA:BB:CC:DD:EE:FF"}).status_code
        == 200
    )


def test_file_browser_range_streaming_repair_and_path_traversal(tmp_path: Path) -> None:
    client, rec_dir, _ = _make_client(tmp_path)

    # Create valid WAV + corrupt WAV + subdirectory WAV + outside secret + symlink escape
    pcm = bytes(range(256)) * 20  # 5120 bytes
    valid_wav = rec_dir / "recording_20261224_010000.wav"
    valid_wav.write_bytes(build_wav_header(48000, 1, 16, len(pcm)) + pcm)

    corrupt_wav = rec_dir / "recording_20261224_020000.wav"
    bad_hdr = bytearray(build_wav_header(48000, 1, 16, 0))
    struct.pack_into("<I", bad_hdr, 4, 999999)
    corrupt_wav.write_bytes(bytes(bad_hdr) + pcm)

    sub = rec_dir / "2026-12-24"
    sub.mkdir()
    (sub / "recording_20261224_030000.wav").write_bytes(build_wav_header(48000, 1, 16, len(pcm)) + pcm)

    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")
    escape_link = rec_dir / "escape.wav"
    escape_link.symlink_to(secret)

    # List recordings (symlink escape must be excluded!)
    r_list = client.get("/api/files")
    assert r_list.status_code == 200
    names = [item["filename"] for item in r_list.json()["items"]]
    assert "recording_20261224_010000.wav" in names
    assert "recording_20261224_020000.wav" in names
    assert "escape.wav" not in names
    assert "2026-12-24" in r_list.json()["subdirectories"]

    # Path traversal and symlink escape rejections (URL-encoded + query + symlink + direct resolver)
    from digirec.web.security import resolve_safe_recording_path
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        resolve_safe_recording_path(rec_dir, "../secret.txt")
    assert exc_info.value.status_code == 403

    assert client.get("/api/files?subdir=..").status_code == 403
    for bad_path in ("..%2Fsecret.txt", "%2e%2e%2Fsecret.txt", "2026-12-24/..%2F..%2Fsecret.txt", "escape.wav", ".hidden.meta.json"):
        res_stream = client.get(f"/api/files/stream/{bad_path}")
        assert res_stream.status_code in (400, 403, 404)
        res_dl = client.get(f"/api/files/download/{bad_path}")
        assert res_dl.status_code in (400, 403, 404)
        res_del = client.delete(f"/api/files/{bad_path}")
        assert res_del.status_code in (400, 403, 404)

    # HTTP Range 206 Partial Content seeking
    total_size = valid_wav.stat().st_size
    r_range = client.get("/api/files/stream/recording_20261224_010000.wav", headers={"Range": "bytes=44-143"})
    assert r_range.status_code == 206
    assert r_range.headers["Accept-Ranges"] == "bytes"
    assert r_range.headers["Content-Range"] == f"bytes 44-143/{total_size}"
    assert len(r_range.content) == 100
    assert r_range.content == pcm[:100]

    # Out-of-bounds Range returns 416
    r_416 = client.get("/api/files/stream/recording_20261224_010000.wav", headers={"Range": "bytes=999999-"})
    assert r_416.status_code == 416

    # Repair corrupt WAV via API
    r_rep = client.post("/api/files/repair/recording_20261224_020000.wav")
    assert r_rep.status_code == 200
    assert r_rep.json()["repair"]["repaired"] is True
    assert r_rep.json()["file"]["integrity"] == "valid"

    # Active live recording should report 'recording' and repairable=False instead of corrupt_header
    status_file = Path(client.app.state.services.get_config().runtime_dir) / "status.json"
    status_file.write_text(
        f'{{"state":"recording","current_file":"{corrupt_wav}"}}',
        encoding="utf-8",
    )
    corrupt_hdr = bytearray(build_wav_header(48000, 1, 16, 0))
    corrupt_wav.write_bytes(bytes(corrupt_hdr) + pcm)
    r_live_list = client.get("/api/files").json()
    live_item = next(x for x in r_live_list["items"] if x["filename"] == "recording_20261224_020000.wav")
    assert live_item["is_active"] is True
    assert live_item["integrity"] == "recording"
    assert live_item["repairable"] is False
    status_file.unlink(missing_ok=True)

    # Delete recording safely
    r_del = client.delete("/api/files/2026-12-24/recording_20261224_030000.wav")
    assert r_del.status_code == 200
    assert not (sub / "recording_20261224_030000.wav").exists()


def test_live_stream_http_and_websocket(tmp_path: Path) -> None:
    client, _, cfg = _make_client(tmp_path)
    sock_path = Path(cfg.runtime_dir) / "live.sock"
    srv = LiveStreamServer(sock_path)
    srv.set_format(16000, 1, 16)
    srv.start()

    stop_pub = threading.Event()

    def publisher() -> None:
        pcm = b"\x00\x20" * 800
        while not stop_pub.is_set():
            srv.publish(pcm)
            time.sleep(0.03)

    t = threading.Thread(target=publisher, daemon=True)
    t.start()
    try:
        with client.websocket_connect("/ws/live") as ws:
            msg0 = ws.receive_json()
            assert msg0["type"] == "format"
            assert msg0["sample_rate"] == 16000
            msg1 = ws.receive_json()
            assert msg1["type"] == "vu"
            raw_pcm = ws.receive_bytes()
            assert len(raw_pcm) == 1600

        with client.stream("GET", "/api/stream/live") as resp:
            assert resp.status_code == 200
            chunk = next(resp.iter_bytes())
            assert chunk[:4] == b"RIFF"
    finally:
        stop_pub.set()
        t.join(timeout=1.0)
        srv.stop()


def test_optional_lan_auth_and_csrf_protection(tmp_path: Path) -> None:
    client, _, cfg = _make_client(tmp_path, auth_enabled=True)

    # Unauthenticated API call blocked
    assert client.get("/api/status").status_code == 401
    # Health remains public
    assert client.get("/api/health").status_code == 200

    # Token auth works
    r_tok = client.get("/api/status", headers={"X-API-Token": cfg.dashboard.api_token})
    assert r_tok.status_code == 200

    # Password login sets session cookie
    r_bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r_bad.status_code == 401

    r_ok = client.post("/api/auth/login", json={"username": "admin", "password": "hunter22"})
    assert r_ok.status_code == 200
    assert client.get("/api/status").status_code == 200

    # Cross-origin mutating request rejected by CSRF guard
    r_csrf = client.post(
        "/api/recorder/command",
        json={"action": "reprobe"},
        headers={"Origin": "http://evil.example.com", "Host": "localhost"},
    )
    assert r_csrf.status_code == 403


def test_html_dashboard_and_login_pages(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path, auth_enabled=False)
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert r_index.headers.get("Cache-Control") == "no-store"
    assert "digiRecStation Dashboard" in r_index.text
    assert "/static/app.js?v=" in r_index.text
    assert "digirec_csrf" in r_index.cookies
    assert client.get("/static/styles.css").status_code == 200
    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert r_js.headers.get("Cache-Control") == "no-cache"

    auth_client, _, _ = _make_client(tmp_path / "auth", auth_enabled=True)
    r_redir = auth_client.get("/", follow_redirects=False)
    assert r_redir.status_code == 303
    assert r_redir.headers["location"] == "/login"
    assert auth_client.get("/login").status_code == 200


def test_extended_config_put_and_downstream_effects(tmp_path: Path) -> None:
    from datetime import datetime
    from digirec.audio.integrity import write_recording_metadata

    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir(parents=True, exist_ok=True)
    rt_dir = tmp_path / "run"
    rt_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "config.yaml"

    cfg = AppConfig(runtime_dir=str(rt_dir), log_dir=str(tmp_path / "logs"))
    cfg.recorder.storage_dir = str(rec_dir)
    cfg.dashboard.auth_enabled = False
    cfg.dashboard.auth_password_hash = hash_password("hunter22")
    save_config(cfg, cfg_path)

    scan_durations: list[int] = []

    def bt_runner(cmd: list[str], _t: float) -> tuple[int, str, str]:
        if cmd == ["bluetoothctl", "show"]:
            return 0, "Controller 00:11:22:33:44:55\n", ""
        if len(cmd) >= 4 and cmd[:2] == ["bluetoothctl", "--timeout"]:
            scan_durations.append(int(cmd[2]))
            return 0, "Discovery started", ""
        return 0, "", ""

    services = FakeServices(
        config_path=cfg_path, mock_mode=True, bt_manager=BluetoothManager(runner=bt_runner)
    )
    client = TestClient(create_app(config_path=cfg_path, mock_mode=True, services=services))

    # Populate 15 small valid WAV files so we can test default_page_size=12 and custom heatmap levels
    base_hdr = build_wav_header(8000, 1, 16, 16000)
    wav_payload = base_hdr + b"\x00" * 16000  # 1.0s audio each
    now_dt = datetime.now().replace(minute=0, second=0, microsecond=0)
    day_prefix = now_dt.strftime("%Y%m%d")
    for idx in range(15):
        fname = rec_dir / f"recording_{day_prefix}_{idx:02d}0000.wav"
        fname.write_bytes(wav_payload)
        write_recording_metadata(
            fname,
            {
                "started_at": (now_dt.replace(hour=idx % 12)).isoformat(),
                "silence_spans": [],
                "no_audio_spans": [],
                "silence_min_duration_secs": 60,
                "silence_threshold_db": -48.0,
                "no_audio_timeout_secs": 15,
                "dead_signal_threshold_db": -78.0,
            },
        )

    r_put = client.put(
        "/api/config",
        json={
            "filename_prefix": "meeting",
            "organize_by_date_dir": True,
            "retention_max_age_days": 14,
            "alsa_use_plughw": "always",
            "startup_delay_secs": 1.5,
            "device_poll_secs": 4.0,
            "retry_backoff_initial_secs": 1.5,
            "retry_backoff_max_secs": 20.0,
            "live_max_client_frames": 48,
            "quality": {
                "sample_rate": 48000,
                "bit_depth": 16,
                "bitrate_kbps": 128,
                "channels": 1,
                "audio_format": "flac",
                "flac_compression_level": 7,
                "live_stream_bitrate_kbps": 96,
            },
            "activity": {
                "silence_min_duration_secs": 30,
                "silence_threshold_db": -42.0,
                "no_audio_timeout_secs": 10,
                "dead_signal_threshold_db": -72.0,
                "dead_peak_lsb_threshold": 12,
                "break_grace_secs": 1.2,
            },
            "heatmap": {
                "auto_analyze_on_day_click": False,
                "day_level_thresholds_mins": [1, 5, 10],
                "hour_level_thresholds_mins": [1, 2, 3],
            },
            "logging": {
                "level": "DEBUG",
                "max_bytes": 1048576,
                "backup_count": 5,
                "json_logs": True,
            },
            "default_page_size": 12,
            "bluetooth_scan_secs": 8,
            "sse_interval_secs": 0.5,
            "platform_cache_ttl_secs": 60.0,
            "allow_delete": False,
            "session_ttl_hours": 12,
        },
    )
    assert r_put.status_code == 200
    saved = r_put.json()["config"]
    assert saved["recorder"]["filename_prefix"] == "meeting"
    assert saved["recorder"]["organize_by_date_dir"] is True
    assert saved["recorder"]["retention_max_age_days"] == 14
    assert saved["recorder"]["alsa_use_plughw"] == "always"
    assert saved["recorder"]["quality"]["flac_compression_level"] == 7
    assert saved["recorder"]["activity"]["dead_peak_lsb_threshold"] == 12
    assert saved["dashboard"]["default_page_size"] == 12
    assert saved["dashboard"]["bluetooth_scan_secs"] == 8
    assert saved["heatmap"]["day_level_thresholds_mins"] == [1, 5, 10]
    assert saved["logging"]["json_logs"] is True

    # default_page_size applied when page_size omitted
    r_files = client.get("/api/files")
    assert r_files.status_code == 200
    assert r_files.json()["page_size"] == 12
    assert len(r_files.json()["items"]) == 12

    # allow_delete=False blocks deletions
    first_rel = r_files.json()["items"][0]["rel_path"]
    assert client.delete(f"/api/files/{first_rel}").status_code == 403

    # Bluetooth scan uses configured bluetooth_scan_secs when duration_secs omitted
    r_bt = client.post("/api/devices/bluetooth/scan", json={})
    assert r_bt.status_code == 200
    assert 8 in scan_durations

    # Clearing retention_max_age_days works cleanly
    r_clear = client.put("/api/config", json={"clear_retention_max_age": True, "auth_enabled": True})
    assert r_clear.status_code == 200
    assert r_clear.json()["config"]["recorder"]["retention_max_age_days"] is None

    # Login cookie max-age uses configured session_ttl_hours (12h = 43200s)
    r_login = client.post("/api/auth/login", json={"username": "admin", "password": "hunter22"})
    assert r_login.status_code == 200
    set_cookie = r_login.headers.get("set-cookie", "")
    assert "Max-Age=43200" in set_cookie

    # Verify custom heatmap day threshold [1, 5, 10] mins assigns level=2 when day has >= 1.5 mins
    long_hdr = build_wav_header(8000, 1, 16, 16000 * 90)
    long_wav = rec_dir / f"recording_{day_prefix}_230000.wav"
    long_wav.write_bytes(long_hdr + b"\x00" * (16000 * 90))
    write_recording_metadata(
        long_wav,
        {
            "started_at": now_dt.replace(hour=23).isoformat(),
            "silence_spans": [],
            "no_audio_spans": [],
            "silence_min_duration_secs": 30,
            "silence_threshold_db": -42.0,
            "no_audio_timeout_secs": 10,
            "dead_signal_threshold_db": -72.0,
            "dead_peak_lsb_threshold": 12,
            "break_grace_secs": 1.2,
        },
    )
    r_hm = client.get(f"/api/heatmap/year?year={now_dt.year}")
    assert r_hm.status_code == 200
    target_month = next(m for m in r_hm.json()["months"] if m["month"] == now_dt.month)
    target_day = next(d for d in target_month["days"] if d["day"] == now_dt.day)
    assert target_day["level"] == 2

