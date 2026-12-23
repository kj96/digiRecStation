# digiRecStation — Agent Instructions

**digiRecStation** is an always-on, headless USB and wireless audio recording station designed for unattended continuous capture with a low-footprint LAN web dashboard.

## Hardware & Platform Targets
- **Primary production target:** Raspberry Pi 3B (`aarch64`, 1 GB RAM, microSD storage) running Debian / Raspberry Pi OS Lite (`bookworm`/`trixie`, kernel `6.18.x`), user `ka`, install path `/opt/digiRecStation`, legacy recordings path `/home/ka/.recordings/digiv1.1/`.
- **Supported targets:** Raspberry Pi OS / Debian (`aarch64`, `armv7l`) and Ubuntu Server/Desktop (`aarch64`, `x86_64`) using `systemd` and either bare ALSA, PipeWire, or PulseAudio.
- **Baseline USB receiver:** Digitek 2-in-1 wireless mic USB-C receiver (`VID:PID 4c4a:4155`, Jieli Technology USB Composite Device), ALSA `hw:CARD=Device,DEV=0` at `48000 Hz`, `S16_LE`, 1 mono channel. Wireless transmitters run ~4–6 h on battery at ~10–20 m range, so RF dropouts and USB reconnects are expected normal events.

## Resource & Reliability Constraints
- **1 GB RAM ceiling:** Keep the recorder daemon and FastAPI/Uvicorn dashboard lightweight (no Node.js runtime on the Pi, single-worker Uvicorn, bounded in-memory ring buffers, progressive vanilla JS/HTML UI).
- **MicroSD wear awareness:** Buffer audio writes cleanly, avoid tight polling loops writing to disk, and call `fsync` at chunk boundaries, repairs, and atomic config saves (`temp + fsync + os.replace`).

## Critical Invariants (Never Violate)
1. **No volatile ALSA card indices:** Never hardcode `hw:0,0` or `plughw:1,0`. Always resolve capture devices by stable ALSA card ID (`hw:CARD=...`), USB `VID:PID` + port/serial, udev symlink, PipeWire/PulseAudio node name, or Bluetooth MAC.
2. **Strict recorder/web decoupling:** Never let a web UI crash, restart, slow HTTP client, or live-stream disconnect block or interrupt active disk recording. Live streaming must tee through a bounded non-blocking buffer/socket that drops listener frames rather than backpressuring the audio writer.
3. **No unsafe shell execution:** Never run `subprocess` with `shell=True` using untrusted or user-supplied input. Always pass argument arrays and validate device IDs, paths, and config fields strictly.
4. **No stubs or unhandled crashes:** All shipped code must be complete, error-handled, and recoverable across USB unplugs, disk exhaustion, missing tools (`ffmpeg`, `bluetoothctl`), and corrupt WAV headers.
5. **Preserve user recordings:** Never overwrite or delete live recordings in `/home/ka/.recordings/digiv1.1/` during upgrades or uninstalls.

## Repository Map
- `digiRecStation/` — Legacy baseline recording scripts (`start_recording.sh`, `start_recording_v2.sh`) preserved for reference and migration compatibility.
- `service/` & `udev-rules/` — Legacy `usb-mic-record.service` and `99-usb-mic.rules` templates and updated unit/rule assets.
- `src/digirec/` — Core Python package (`recorder/`, `audio/`, `config/`, `web/`, `devices/`) *(Phase 2)*.
- `scripts/` — Lifecycle scripts (`dev.sh`, `install.sh`, `update.sh`, `uninstall.sh`, helper tools) *(Phase 2)*.
- `tests/` — Unit, integration, API/security, and script dry-run tests *(Phase 2)*.
- `docs/` — Architecture, development, and testing documentation *(Phase 2)*.
- `.agents/` — Workspace rules, skills, custom subagents, MCP example config, and `plugins/digirec-toolkit/`.

## Standard Dev, Lint & Test Commands
- Syntax-check shell scripts: `bash -n scripts/*.sh digiRecStation/*.sh` (and `shellcheck` when installed)
- Validate Antigravity workspace plugin: `agy plugin validate --strict .agents/plugins/digirec-toolkit`
- Run automated test suite (no physical mic required): `pytest -q`
- Start local dev environment (with virtual mic fallback): `./scripts/dev.sh`
- Dry-run target install/update: `sudo ./scripts/install.sh --dry-run` / `sudo ./scripts/update.sh --dry-run`
