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
- `recorder`:
  - `max_duration_mins` (`1..1440`, default `30`): Chunk length before rollover.
  - `heartbeat_secs` (`1..300`, default `5`): Health/status update & buffer flush cadence.
  - `storage_dir` (default `/home/ka/.recordings/digiv1.1`): Writable destination folder.
  - `filename_prefix` (`1..32` safe chars `[A-Za-z0-9._-]`, default `recording`): Prefix for chunk filenames.
  - `organize_by_date_dir` (default `false`): Save recordings under `storage_dir/YYYY-MM-DD/`.
  - `retention_min_free_mb` (`50..100000`, default `500`), `retention_max_age_days` (`1..3650` or `null`), `auto_prune_oldest` (default `false`): Disk space reserve and optional oldest/age-based cleanup.
  - `preferred_device` / `fallback_device`: `"auto"` (selects any connected hardware microphone cleanly) or explicit stable IDs (`usb:4c4a:4155`, `alsa:card:Device:dev:0`, `pw:<node>`, `pa:<node>`, `bt:<MAC>`).
  - `backend_preference` (`auto` | `alsa` | `pipewire` | `pulseaudio` | `mock`) & `alsa_use_plughw` (`auto` | `always` | `never`).
  - `startup_delay_secs` (`0..30`, default `2.0`), `device_poll_secs` (`0.5..30`, default `2.0`), `retry_backoff_initial_secs` (`0.2..30`, default `1.0`), `retry_backoff_max_secs` (`1..120`, default `10.0`), `live_max_client_frames` (`4..200`, default `24`).
- `recorder.quality`:
  - `sample_rate`: `8000`, `16000`, `22050`, `32000`, `44100`, `48000` (default), `96000`.
  - `bit_depth`: `16` (default), `24`, `32`.
  - `bitrate_kbps`: `32..512` (default `128`, used for `mp3`/`opus`).
  - `flac_compression_level`: `0..8` (default `4`).
  - `channels`: `1` (mono, default) or `2` (stereo).
  - `audio_format`: `wav` (default, best power-loss resilience), `flac`, `mp3`, `opus`.
  - `live_stream_bitrate_kbps`: `24..320` (default `96`).
- `recorder.activity`:
  - `silence_min_duration_secs` (`5..3600`, default `60`), `silence_threshold_db` (`-85..-10`, default `-48.0`), `no_audio_timeout_secs` (`3..300`, default `15`), `dead_signal_threshold_db` (`-96..-55`, default `-78.0`), `dead_peak_lsb_threshold` (`0..200`, default `4`), `break_grace_secs` (`0..10`, default `0.6`).
- `dashboard`:
  - `host`, `port` (`1024..65535`), `auth_enabled`, `auth_mode`, `auth_username`, `session_ttl_hours` (`1..8760`, default `168`), `allow_delete` (`true`), `default_page_size` (`10..200`, default `30`), `sse_interval_secs` (`0.25..10`, default `1.0`), `platform_cache_ttl_secs` (`5..300`, default `30.0`), `bluetooth_scan_secs` (`2..20`, default `5`).
- `heatmap`:
  - `auto_analyze_on_day_click` (default `true`), `day_level_thresholds_mins` (`[60, 240, 600]`), `hour_level_thresholds_mins` (`[15, 30, 45]`).
- `logging`:
  - `level` (`DEBUG` | `INFO` | `WARNING` | `ERROR`), `max_bytes` (`65536..52428800`, default `2097152`), `backup_count` (`1..20`, default `3`), `json_logs` (default `false`).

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
