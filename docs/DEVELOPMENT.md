# Development Guide

## Local Development Setup

### Prerequisites
- Python 3.11+ (`python3-venv`, `python3-pip`)
- System audio tools: `alsa-utils` (`arecord`), `ffmpeg` + `ffprobe`, and optional `bluez` (`bluetoothctl`), `pipewire-bin` (`pw-record`), `shellcheck`.

### Virtual Environment & Dev Server
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
./scripts/dev.sh --mock
```
`scripts/dev.sh` isolates all local state in `./.dev_data/` (`config.yaml`, `recordings/`, `run/`, `logs/`) and falls back to synthetic PCM audio automatically when no physical USB mic is attached.

## Configuration Reference (`/etc/digirecstation/config.yaml`)
- `recorder.max_duration_mins` (`1..1440`, default `30`): Chunk length before rollover.
- `recorder.heartbeat_secs` (`1..300`, default `5`): Health/status update & buffer flush cadence.
- `recorder.storage_dir` (default `/home/ka/.recordings/digiv1.1`): Writable destination folder.
- `recorder.quality`:
  - `sample_rate`: `8000`, `16000`, `22050`, `32000`, `44100`, `48000` (default), `96000`.
  - `bit_depth`: `16` (default), `24`, `32`.
  - `bitrate_kbps`: `32..512` (default `128`, used for `mp3`/`opus`).
  - `channels`: `1` (mono, default) or `2` (stereo).
  - `audio_format`: `wav` (default, best power-loss resilience), `flac`, `mp3`, `opus`.
  - `live_stream_bitrate_kbps`: `24..320` (default `96`).
- `recorder.preferred_device` / `fallback_device`: Stable IDs (`usb:4c4a:4155`, `alsa:card:Device:dev:0`, `pw:<node>`, `pa:<node>`, `bt:<MAC>`).
- `dashboard.auth_enabled` (default `false`): Optional LAN password/token authentication toggle.

## Antigravity Workspace Customizations
This repository includes first-class Antigravity configuration:
- **Root Instructions:** [AGENTS.md](../AGENTS.md)
- **Rules (`.agents/rules/`):** `audio-reliability.md`, `cross-platform-linux.md`, `web-security-and-ui.md`, `testing-standards.md`.
- **Skills (`.agents/skills/`):** `setup-linux-target`, `release-and-deploy`, `audio-disconnect-audit`, `dashboard-feature-builder`, `test-runner`.
- **Custom Subagents (`.agents/agents/`):** `linux-audio-engineer`, `dashboard-engineer`, `qa-test-engineer`, `ops-security-reviewer`.
- **Workspace Plugin:** `.agents/plugins/digirec-toolkit/` provides `PostToolUse` syntax checks (`bash -n`, `py_compile`, `json.tool`, optional `shellcheck`/`ruff`). Validate anytime with:
  ```bash
  agy plugin validate --strict .agents/plugins/digirec-toolkit
  ```

### Optional MCP Server Setup
See [`.agents/mcp_config.json.example`](../.agents/mcp_config.json.example) for template entries (`context7`, `github`). Do not commit tokens or enable third-party MCP servers blindly; enable vetted integrations through Antigravity's Plugins/MCP manager and export environment tokens locally.
