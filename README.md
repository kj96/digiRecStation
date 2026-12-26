<div align="center">

<img src="docs/images/hero-banner.jpg" alt="digiRecStation — 24/7 Headless Audio Recording Station & LAN Dashboard" width="100%" />

# digiRecStation

**An always-on, crash-safe audio recording station and LAN web dashboard for Raspberry Pi and Linux — compatible with almost any USB, XLR interface, analog/HAT, wireless, or Bluetooth microphone.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-1a73e8?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-Uvicorn-009688?style=flat-square&logo=fastapi&logoColor=white)](src/digirec/web/app.py)
[![Platform](https://img.shields.io/badge/Platform-Raspberry%20Pi%20OS%20%7C%20Debian%20%7C%20Ubuntu-34a853?style=flat-square&logo=linux&logoColor=white)](docs/ARCHITECTURE.md)
[![Audio](https://img.shields.io/badge/Audio-ALSA%20%7C%20PipeWire%20%7C%20PulseAudio%20%7C%20BlueZ-ea4335?style=flat-square)](src/digirec/devices/discovery.py)
[![Tests](https://img.shields.io/badge/Tests-47%20Passing-137333?style=flat-square)](docs/TESTING.md)

[Features](#features) • [Architecture](#architecture) • [Dashboard Tour](#dashboard-tour--screenshots) • [Quick Start](#quick-start) • [Usage & CLI](#usage--cli) • [Configuration](#configuration-reference) • [Troubleshooting](#troubleshooting)

</div>

---

## Why digiRecStation?

Unattended field and studio audio stations face real-world hardware failures: wireless mic batteries die after 4–6 hours while the USB receiver stays plugged in, transmitters drop out of RF range, USB dongles re-enumerate across card indices, and browser tabs disconnect mid-stream.

**digiRecStation** is engineered specifically to survive these events on constrained hardware like a **Raspberry Pi 3B (`1 GB` RAM, microSD storage)** as well as **Ubuntu Desktop/Server (`aarch64` / `x86_64`)**:

- **Zero-dependency signal resilience:** Automatically repairs WAV `RIFF`/`data` headers on sudden disconnect, deletes empty `<= 44`-byte stubs, and flushes via `os.fsync()` on chunk boundaries without excessive microSD wear.
- **Strict recorder/web isolation:** The capture daemon runs independently from FastAPI/Uvicorn. Even if a browser hangs or the web server crashes, disk recording continues uninterrupted.
- **Tiny footprint:** Uses ~50–90 MB RAM combined—no Node.js runtime or heavy frontend build step on the Raspberry Pi.

---

## Features

| Category | Capabilities |
| :--- | :--- |
| **Reliable Capture** | Configurable chunked recording (`wav`, `flac`, `mp3`, `opus`), `SIGINT`/`SIGTERM`/`SIGHUP` graceful drain, WAV header auto-repair, stub cleanup, and low-disk reserve protection / optional auto-pruning. |
| **Signal & Dead-Mic DSP** | Zero-dependency DC-removed RMS & variance analyzer detects **long silence windows** (`>= 60s` configurable) and **no-audio / battery-dead transmitters** (`<= -78 dBFS` / flatline or stream stall) in real time. |
| **Activity Heatmap** | Separate **GitHub-style monthwise calendar** that drills down on month click into a **Days × 24 Hours** availability matrix and hourly file timeline with silence (`•`) and unavailable (`!`) indicators. |
| **Universal Mic & Audio Stack** | Works out-of-the-box (`preferred_device: auto`) with nearly any USB mic, XLR/USB audio interface, webcam mic, wireless receiver, HAT, or Bluetooth mic across **ALSA**, **PipeWire**, **PulseAudio**, and **BlueZ**—avoiding desktop `Device or resource busy` errors. |
| **Stable Device Matching** | Auto-picks any connected hardware mic or pins a device by USB `VID:PID`, ALSA `CARD=<id>`, PipeWire/Pulse node name, or Bluetooth MAC—never volatile card numbers (`hw:0,0`). |
| **Live Listen Tee** | Non-blocking UNIX socket fan-out (`live.sock`) feeds a low-latency WebSocket PCM player + real-time VU meter (`dBFS`) and a direct HTTP WAV stream (`/api/stream/live`). |
| **Path-Jailed File Browser** | Search and filter recordings by format, integrity, date, and directory; stream in an HTML5 player with **HTTP `206 Partial Content`** seeking, speed (`0.75x–2x`), `±10s` skip, and one-click WAV header repair. |
| **Security & Operations** | `realpath` path-traversal/symlink jailing, CSRF origin/token guards, optional LAN password/token auth, narrow `sudo`-scoped `udev` helper, and idempotent `install.sh` / `update.sh` (with automatic rollback). |

---

## Architecture

<img src="docs/images/architecture-diagram.jpg" alt="digiRecStation Hardware & System Architecture" width="100%" />

1. **`udev` (`99-usb-mic.rules`)** detects plug/unplug events for any USB/ALSA sound card (plus optional per-`VID:PID` rules such as `4c4a:4155`) and signals `digirec-recorder.service` (`SIGUSR1`) to probe and capture immediately.
2. **`digirec-recorder.service`** captures a single raw PCM stream from the active backend (`ALSA`, `PipeWire`, `PulseAudio`, or `Mock`), writes audio chunks directly to storage, tracks live DSP silence/dead-mic metrics, and publishes telemetry to `/run/digirecstation/status.json`.
3. **Non-blocking Live Tee (`live.sock`)** fans out PCM frames through bounded drop-oldest queues—if zero listeners are connected or a browser tab drops, disk writes are never delayed.
4. **`digirec-dashboard.service`** serves the single-worker FastAPI + Uvicorn LAN dashboard on port `8080`, delegating USB `udev` rule updates strictly through `/usr/local/sbin/digirec-udev-helper --stdin`.

> For deep internals, WAV chunk offsets, and the Pi OS vs Ubuntu matrix, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Dashboard Tour & Screenshots

Every view shares a persistent **System Status & Health Header** showing the active chunk progress, capture device & live signal state (`Active`, `Silence`, or `Unavailable`), free storage + estimated remaining hours, and host CPU/RAM/SoC temperature.

### 1. Activity Heatmap (Monthwise & 24-Hour Availability)
Inspect recording coverage across the entire year at a glance without cluttering the Recordings list:
- **Compact Monthwise View (6 Months/Row on Desktop):** Tight GitHub-style calendar cards for every month with total hours, active days, chunk counts, **silence markers (`•`)**, and **no-audio / mic-off alerts (`!`)**.
- **24-Hour Drill-Down:** Clicking any month opens a **Day × 24 Hours** (`00`–`23`) grid; clicking a day or hour reveals per-hour bars and playable recordings overlapping that hour.
- **Scan Silence:** Backfills historical `.wav` files cleanly into `.meta.json` sidecars on demand.

<img src="docs/images/dashboard-heatmap.png" alt="Activity Heatmap showing Monthwise Calendar, Silence Dots, and Signal Unavailable Alert" width="100%" />

---

### 2. Recordings Library & Media Player
Browse recordings across directories with full-text search, format/integrity/date filters, sorting, and pagination.
- Includes a sticky HTML5 audio player supporting **HTTP Byte-Range (`206`) seeking**, `0.75x–2.0x` playback speed, `±10s` skip buttons, downloads, safe delete confirmation, and one-click **Repair Header** for any damaged WAV file.

<img src="docs/images/dashboard-recordings.jpg" alt="Recordings Library with Live Status, Integrity Badges, and Playback Controls" width="100%" />

---

### 3. Live Listen (Non-Blocking Audio Stream)
Monitor the microphone in real time from any desktop or mobile browser on your LAN:
- Streams raw PCM over `/ws/live` to Web Audio API with a live **dBFS VU meter**, **Mute** toggle, **Gain** slider, and automatic reconnect across chunk rollovers—or open `/api/stream/live` directly in VLC / another tab.

<img src="docs/images/dashboard-live-listen.png" alt="Live Audio Stream Tab with Real-Time VU Meter and Gain Control" width="100%" />

---

### 4. Audio Device Manager & BlueZ Pairing
Discover all capture sources across ALSA, PipeWire, PulseAudio, and Bluetooth:
- Keep **`Auto (Any Mic)`** enabled or pin **Primary** and **Fallback** capture devices using persistent IDs (e.g., `usb:4c4a:4155`, `alsa:card:...`, `pw:...`, `bt:...`).
- Register new USB microphones by `VID:PID` and friendly label to update `/etc/udev/rules.d/99-usb-mic.rules` safely.
- Scan, pair, trust, connect, and disconnect Bluetooth microphones via BlueZ (`bluetoothctl`).

<img src="docs/images/dashboard-devices.png" alt="Audio Device Manager with USB udev Registration and BlueZ Controls" width="100%" />

---

### 5. Station Parameters, Audio Quality & LAN Auth
Tune every recording and detection parameter cleanly without SSHing into the Pi:
- **Chunk & Heartbeat:** `max_duration_mins`, `heartbeat_secs`, storage path (validated writable), `filename_prefix`, daily `YYYY-MM-DD` subfolder organization, disk-space reserve / max-age retention pruning.
- **Audio Quality ("Beats"):** `audio_format` (`wav`, `flac`, `mp3`, `opus` with power-loss safety guidance), `sample_rate`, `bit_depth`, `bitrate_kbps`, `flac_compression_level`, `channels`, and `live_stream_bitrate_kbps`.
- **Silence & Dead-Mic DSP:** Configure `Silence Window Duration` (`60s` default), `Silence Threshold` (`-48 dBFS`), `No-Audio Timeout` (`15s`), `Dead-Signal Floor` (`-78 dBFS`), plus advanced LSB peak threshold and break-grace debounce.
- **Advanced Runtime Tuning:** Expand **Advanced Capture, Storage, Silence, Heatmap & Dashboard Settings** to tune ALSA `plughw`, startup settle delay, device polling & retry backoffs, live-stream client ring buffer size, heatmap intensity thresholds, page size, Bluetooth scan timeout, session TTL, and log verbosity.
- **Optional LAN Auth:** Disabled by default for trusted LANs; toggle **Username & Password** and/or **API Token** auth with token rotation in one click.
- Apply changes safely on **Next Chunk Rollover** or trigger **Apply & Restart Chunk Now** with confirmation.

<img src="docs/images/dashboard-parameters.png" alt="Station Parameters Editor with Audio Quality, Silence Thresholds, and Optional LAN Auth" width="100%" />

---

## Quick Start

### Microphone & Hardware Compatibility
- **Broad Microphone Support:** Works with almost any audio input recognized by Linux ALSA, PipeWire, PulseAudio, or BlueZ — including wired USB condenser/dynamic mics, USB XLR audio interfaces, webcam/conference mics, wireless mic USB receivers, Raspberry Pi USB/I2S cards, and Bluetooth headsets/lapel mics.
- **Primary Target:** Raspberry Pi 3B (`aarch64`, 1 GB RAM) running Raspberry Pi OS / Debian (`bookworm` / `trixie`)
- **Also Supported:** Ubuntu Server & Desktop (`aarch64`, `x86_64`) with `systemd`
- **Tested Field Baseline Example:** Digitek 2-in-1 Wireless Mic USB-C Receiver (`VID:PID 4c4a:4155`, ALSA `hw:CARD=Device,DEV=0`, `48000 Hz`, `S16_LE`, Mono) — included in default `udev` rules as an example baseline alongside generic ALSA card hotplug detection.

### 1. Local Development (Works With or Without a Mic)
```bash
git clone <your-repo-url> digiRecStation
cd digiRecStation

# Create local venv & install with dev/test tools
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Start recorder + auto-reloading dashboard writing safely to ./.dev_data/
./scripts/dev.sh --mock      # Use synthetic audio when no USB mic is attached
./scripts/dev.sh --real      # Capture from your plugged-in USB/PipeWire mic
```
Open **`http://127.0.0.1:8080`** in your browser.

### 2. Fresh Production Install (Raspberry Pi OS / Ubuntu)
```bash
# Preview all actions first
sudo ./scripts/install.sh --dry-run

# Install to /opt/digiRecStation, configure systemd + udev, and start on :8080
sudo ./scripts/install.sh
```
Useful flags: `--install-dir DIR`, `--storage-dir DIR`, `--config-dir DIR`, `--user USER`, `--skip-apt`, `--dry-run`.

### 3. Safe Upgrade & Legacy Migration (With Rollback)
Upgrading from an earlier version or migrating from the legacy `usb-mic-record.service` (`/opt/digiRecStation/start_recording.sh`) preserves all recordings in `/home/ka/.recordings/digiv1.1/` untouched:
```bash
sudo ./scripts/update.sh --dry-run
sudo ./scripts/update.sh
```
`update.sh` creates a timestamped backup in `/var/backups/digirecstation/`, drains active recordings via `SIGINT` so WAV headers repair & `fsync`, migrates config, updates units, runs `/api/health` smoke checks, and automatically rolls back on failure.

### 4. Clean Uninstall
```bash
# Removes services, udev rules, and /opt/digiRecStation while keeping all recordings by default
sudo ./scripts/uninstall.sh --dry-run
sudo ./scripts/uninstall.sh
```
Pass `--purge-recordings` and/or `--purge-config` only if you explicitly want to delete audio files or `/etc/digirecstation/`.

---

## Usage & CLI

### `digirec-ctl` Administrative CLI
```bash
# Inspect detected OS, audio stack (alsa/pipewire/pulseaudio), disk, and RAM/CPU
/opt/digiRecStation/.venv/bin/digirec-ctl status

# List discovered capture devices with persistent IDs
/opt/digiRecStation/.venv/bin/digirec-ctl devices

# Repair a truncated WAV file manually (and clean <=44-byte empty stubs)
/opt/digiRecStation/.venv/bin/digirec-ctl repair /home/ka/.recordings/digiv1.1/recording_example.wav
```

### Key HTTP & WebSocket Endpoints
| Method & Path | Purpose |
| :--- | :--- |
| `GET /api/health` | Public liveness & recorder state probe (`200 OK`) |
| `GET /api/status` & `GET /api/status/stream` | Full recorder, signal-state, storage, and host health snapshot / SSE stream |
| `GET /api/config` & `PUT /api/config` | Read and atomically update configuration (`/etc/digirecstation/config.yaml`) |
| `POST /api/recorder/command` | Send `rollover_now`, `reload_config`, or `reprobe` signal to recorder |
| `GET /api/devices` & `POST /api/devices/preferred` | List ALSA/PipeWire/Pulse/BlueZ devices and set primary/fallback IDs |
| `POST /api/devices/register` | Register USB `VID:PID` and update udev rules via `digirec-udev-helper` |
| `POST /api/devices/bluetooth/{scan,pair,disconnect}` | Manage BlueZ microphones cleanly |
| `GET /api/heatmap/{year,month,day}` & `POST /api/heatmap/analyze` | Year, Day×24h matrix, hourly timeline, and silence/dead-mic WAV scanner |
| `GET /api/files` | Search, filter, sort, and paginate recordings inside jailed storage root |
| `GET /api/files/stream/{path}` | HTTP `Range` (`206 Partial Content`) media streaming for browser seeking |
| `POST /api/files/repair/{path}` & `DELETE /api/files/{path}` | Repair damaged WAV RIFF/data headers or delete recordings |
| `WS /ws/live` & `GET /api/stream/live` | Real-time PCM + VU telemetry WebSocket and HTTP WAV stream |

---

## Configuration Reference

Default configuration lives at `/etc/digirecstation/config.yaml` (override with `DIGIREC_CONFIG` or `--config`):

```yaml
schema_version: 2
recorder:
  max_duration_mins: 30
  heartbeat_secs: 5
  storage_dir: /home/ka/.recordings/digiv1.1
  filename_prefix: recording     # Safe filename prefix ([A-Za-z0-9._-])
  organize_by_date_dir: false    # Write chunks into storage_dir/YYYY-MM-DD/
  auto_record_on_plugin: true
  retention_min_free_mb: 500
  retention_max_age_days: null   # Optional age limit (1..3650 days; null = keep)
  auto_prune_oldest: false
  preferred_device: auto         # "auto" (any connected mic) or pin usb:..., alsa:card:..., pw:..., bt:...
  fallback_device: null
  backend_preference: auto       # auto | alsa | pipewire | pulseaudio | mock
  alsa_use_plughw: auto          # auto | always | never
  apply_mode: next_chunk         # next_chunk | immediate
  startup_delay_secs: 2.0
  device_poll_secs: 2.0
  retry_backoff_initial_secs: 1.0
  retry_backoff_max_secs: 10.0
  live_max_client_frames: 24
  quality:
    sample_rate: 48000           # 8000..96000
    bit_depth: 16                # 16 | 24 | 32
    bitrate_kbps: 128            # Used for mp3 / opus
    flac_compression_level: 4    # 0..8
    channels: 1                  # 1 (Mono) | 2 (Stereo)
    audio_format: wav            # wav | flac | mp3 | opus
    live_stream_bitrate_kbps: 96
  activity:
    silence_min_duration_secs: 60
    silence_threshold_db: -48.0
    no_audio_timeout_secs: 15
    dead_signal_threshold_db: -78.0
    dead_peak_lsb_threshold: 4
    break_grace_secs: 0.6
dashboard:
  host: 0.0.0.0
  port: 8080
  auth_enabled: false
  auth_mode: password            # password | token | both
  auth_username: admin
  session_ttl_hours: 168
  allow_delete: true
  default_page_size: 30
  sse_interval_secs: 1.0
  platform_cache_ttl_secs: 30.0
  bluetooth_scan_secs: 5
heatmap:
  auto_analyze_on_day_click: true
  day_level_thresholds_mins: [60, 240, 600]
  hour_level_thresholds_mins: [15, 30, 45]
logging:
  level: INFO                    # DEBUG | INFO | WARNING | ERROR
  max_bytes: 2097152
  backup_count: 3
  json_logs: false
```

> Full parameter descriptions, Antigravity workspace automation, and optional MCP setup live in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

---

## Testing

All **47 automated tests** run without physical mic hardware, Bluetooth adapters, or root access:

```bash
.venv/bin/pytest -v
bash -n digiRecStation/*.sh scripts/*.sh .agents/plugins/digirec-toolkit/scripts/post_edit_check.sh
agy plugin validate --strict .agents/plugins/digirec-toolkit
```

See [docs/TESTING.md](docs/TESTING.md) for the Raspberry Pi 3B USB hot-unplug checklist, manual UI QA script, and 4–6 hour soak test procedure.

---

## Troubleshooting

```bash
# 1. Check service health & live journal logs
systemctl status digirec-recorder digirec-dashboard --no-pager
journalctl -u digirec-recorder -u digirec-dashboard -n 80 --no-pager

# 2. Watch real-time signal state (active / silent / unavailable) and dBFS
watch -n 1 'python3 -c "import json; d=json.load(open(\"/run/digirecstation/status.json\")); print(d[\"state\"], d[\"audio_input_state\"], d[\"audio_level_db\"], \"sil:\", d[\"current_silence_secs\"], \"unavail:\", d[\"current_unavailable_secs\"])"'

# 3. Verify API health locally on the Pi
curl -sS http://127.0.0.1:8080/api/health
```

- **Ubuntu Desktop `Device or resource busy`:** Keep `backend_preference: auto` (or `pipewire`) so `pw-record` / `parec` captures cleanly alongside your desktop sound server.
- **`Signal: Unavailable` while USB receiver is green/online:** Check the wireless transmitter battery, power switch, or range (`~10–20 m`)—the receiver outputs digital zeros/idle floor (`<= -78 dBFS`) when no mic is linked.
- **Permission denied on `/etc/digirecstation/config.yaml`:** Re-run `sudo ./scripts/update.sh --skip-pip` (or `sudo ./scripts/install.sh`) to restore `$SERVICE_USER:audio` ownership (`0750` directory / `0640` config).

---

## Repository Structure

```text
digiRecStation/          # Legacy v1/v2 recording shell scripts (preserved for reference)
service/                 # Systemd units (digirec-recorder, digirec-dashboard, legacy usb-mic-record)
udev-rules/              # USB hot-plug rule template (99-usb-mic.rules)
scripts/                 # dev.sh, install.sh, update.sh, uninstall.sh, digirec-udev-helper
src/digirec/             # Core Python package (audio/, config/, devices/, recorder/, web/)
tests/                   # Automated unit, integration, API/security, heatmap & script tests
docs/                    # ARCHITECTURE.md, DEVELOPMENT.md, TESTING.md, and images/
.agents/                 # Antigravity workspace rules, skills, subagents, and digirec-toolkit plugin
```
