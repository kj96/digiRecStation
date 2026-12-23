# digiRecStation

Always-on, headless USB and wireless audio recording station with crash-safe chunk recovery, cross-platform Linux audio backend support (ALSA, PipeWire, PulseAudio, BlueZ), and a low-footprint FastAPI LAN dashboard designed to run comfortably on a **Raspberry Pi 3B (1 GB RAM)** as well as **Ubuntu** hosts.

## Hardware & Baseline Compatibility
- **Tested USB Receiver:** Digitek 2-in-1 wireless mic USB-C receiver (`VID:PID 4c4a:4155`, Jieli Technology USB Composite Device) exposed in ALSA as `hw:CARD=Device,DEV=0` (`48000 Hz`, `S16_LE`, mono). Wireless transmitters typically run 4–6 h on battery at ~10–20 m range; RF dropouts and USB reconnects are handled automatically.
- **Backward Compatibility:** Preserves existing recordings in `/home/ka/.recordings/digiv1.1/` and migrates smoothly from the legacy single-script `usb-mic-record.service` (`/opt/digiRecStation/start_recording.sh`) without overwriting live audio.
- **Supported Targets:** Raspberry Pi OS / Debian (`aarch64`, `armv7l`) and Ubuntu (`aarch64`, `x86_64`) with `systemd`.

## Key Features
- **Decoupled Recording Daemon (`digirec-recorder.service`):** Continuous chunked recording (`wav`, `flac`, `mp3`, `opus`) with `SIGINT`/`SIGTERM`/`SIGHUP` handling, WAV `RIFF`/`data` header repair on sudden disconnect, `os.fsync()` on chunk close, and `<= 44`-byte stub cleanup.
- **Zero-Interruption Live Stream Tee:** Non-blocking UNIX socket fan-out (`live.sock`) so opening, pausing, or dropping browser live-listen tabs or crashing the web server never interrupts disk recording.
- **Stable Device Matching:** Resolves devices by persistent USB `VID:PID`, ALSA `CARD=<id>`, PipeWire/PulseAudio node name, or Bluetooth MAC—never volatile card indices (`hw:0,0`).
- **LAN Web Dashboard (`digirec-dashboard.service`):**
  - Clean light/white Google-style UI (with optional dark mode toggle) and live system health header (chunk progress, disk free & estimated remaining hours, CPU/RAM/temp).
  - **Activity Heatmap** (separate from Recordings): GitHub-style monthwise calendar view that drills down on month click into a 24-hour-by-day availability matrix and hourly recording breakdown.
  - Parameters editor for chunk duration, audio quality & heartbeat interval (`sample_rate`, `bit_depth`, `bitrate_kbps`, `channels`, `audio_format`, `heartbeat_secs`), storage path, and optional LAN authentication.
  - Audio Device Manager with primary/fallback assignment, validated USB `udev` rule registration, and BlueZ Bluetooth scan/pair/connect.
  - Live Audio Stream View with Web Audio PCM playback + real-time VU meter.
  - Path-jailed Recordings Browser with search/filtering, one-click WAV header repair, and HTML5 Media Player with HTTP `Range` (`206 Partial Content`) seeking.

## Quickstart

### 1. Local Development (No Physical Mic Required)
```bash
./scripts/dev.sh --mock
```
Opens the dashboard at `http://127.0.0.1:8080` and writes synthetic PCM chunks into `./.dev_data/recordings/`. Use `--dry-run` to preview actions first.

### 2. Fresh Production Install (Raspberry Pi OS / Ubuntu)
```bash
sudo ./scripts/install.sh --dry-run
sudo ./scripts/install.sh
```
Installs into `/opt/digiRecStation`, creates `/etc/digirecstation/config.yaml`, preserves `/home/ka/.recordings/digiv1.1`, configures `systemd` services and `udev` rules, and starts the station on port `8080`.

### 3. Safe Upgrade & Legacy Migration (With Automatic Rollback)
```bash
sudo ./scripts/update.sh --dry-run
sudo ./scripts/update.sh
```
Backs up existing config/units, drains active recordings via `SIGINT`, migrates legacy `usb-mic-record.service` settings while leaving `/home/ka/.recordings/digiv1.1/` untouched, restarts services, runs health smoke checks, and automatically rolls back on failure.

### 4. Troubleshooting Quick Checks
```bash
# Check service status and logs
systemctl status digirec-recorder digirec-dashboard
journalctl -u digirec-recorder -u digirec-dashboard -n 100 --no-pager

# Inspect detected platform and audio devices
/opt/digiRecStation/.venv/bin/digirec-ctl status
/opt/digiRecStation/.venv/bin/digirec-ctl devices

# Repair a truncated WAV manually
/opt/digiRecStation/.venv/bin/digirec-ctl repair /home/ka/.recordings/digiv1.1/recording_example.wav


# RESTART
# Restart both services and verify
sudo systemctl restart digirec-recorder digirec-dashboard
sudo systemctl status digirec-recorder digirec-dashboard --no-pager
curl -fsS http://127.0.0.1:8080/
```

## Documentation
- [Architecture & Data Flow](docs/ARCHITECTURE.md)
- [Development Guide & Antigravity Workspace](docs/DEVELOPMENT.md)
- [Testing & Hardware Verification](docs/TESTING.md)
