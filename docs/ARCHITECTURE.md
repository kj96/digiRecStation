# Architecture & Design

**digiRecStation** separates audio capture from the web dashboard into two independent `systemd` services so UI restarts, slow LAN clients, or browser disconnects never interrupt disk recording.

## System & Data-Flow Architecture

```mermaid
flowchart LR
    USB["Any USB / XLR / Wired or Wireless Mic"] --> UDEV["udev (99-usb-mic.rules)"]
    BT["Bluetooth Mic (BlueZ)"] --> DAEMON
    UDEV -->|"start / SIGUSR1 reprobe"| DAEMON["digirec-recorder.service"]

    subgraph REC["Recorder Daemon (Python)"]
        DAEMON --> BACKEND["Capture Backend (ALSA / PipeWire / Pulse / Mock)"]
        BACKEND -->|"Raw PCM Stream"| TEE["Chunk Writer + Non-Blocking Tee"]
        TEE -->|"Critical Disk Path (WAV / FFmpeg FLAC/MP3/Opus)"| DISK[("Storage Directory (/home/ka/.recordings/digiv1.1)")]
        TEE -->|"Drop-oldest Bounded Queue"| SOCK["UNIX Socket (live.sock) + status.json"]
    end

    subgraph WEB["LAN Web Dashboard (FastAPI + Uvicorn)"]
        SOCK -->|"Async Reader / SSE / WS"| API["FastAPI App (1 worker)"]
        DISK -->|"Path-Jailed Range 206 Streaming"| API
        API -->|"Validated JSON via sudo"| HELPER["digirec-udev-helper (root)"]
        HELPER --> UDEV
    end

    API <-->|"HTTP / SSE / WebSocket"| UI["Browser UI (Desktop / Mobile LAN)"]
```

## Process Separation & Reliability Invariants
1. **Recorder Daemon (`digirec-recorder.service`):**
   - Runs as unprivileged user `ka` (group `audio`) with `KillSignal=SIGINT`, `TimeoutStopSec=15`, `NoNewPrivileges=yes`, and `ProtectSystem=full`.
   - Captures raw PCM from the resolved device (`arecord`, `pw-record`, `parec`, or `MockPcm`) so only **one** process ever opens the audio hardware handle.
   - Publishes status and VU meter telemetry (`rms_norm`, `peak_norm`, `audio_level_db`) atomically to `/run/digirecstation/status.json` every `heartbeat_secs`.
2. **Non-Blocking Live Stream Tee (`LiveStreamServer`):**
   - Pushes framed PCM chunks into per-client bounded queues (`deque(maxlen=24)`).
   - If a client stops reading or disconnects, the oldest queued live frame is dropped in memory—the disk write loop **never** awaits network or socket I/O.
3. **Web Dashboard (`digirec-dashboard.service`):**
   - Runs FastAPI + Uvicorn (`workers=1`) with Jinja2 templates and vanilla JS ES modules (no Node.js runtime on the Pi 3B).
   - Reads `status.json` and subscribes passively to `live.sock`.
   - Delegates `udev` rule updates strictly to `/usr/local/sbin/digirec-udev-helper --stdin` via `sudoers`, validating `VID:PID` (`^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$`) and systemd service names without `shell=True`.

## Disconnect Recovery & WAV Header Repair Internals
- For `wav` chunks, the recorder writes a 44-byte PCM header at chunk start, flushes userspace buffers at `heartbeat_secs` cadence (avoiding excessive microSD wear), and closes chunks cleanly at `max_duration_mins` rollover or on `SIGINT`/`SIGTERM`/`SIGHUP` or capture EOF.
- On close/disconnect, `repair_wav_header()` inspects the RIFF chunk tree starting at offset `12` (supporting both standard 44-byte `arecord` headers and extended WAV files with `LIST`/`INFO` subchunks):
  - Files `<= 44` bytes (or 0 audio payload bytes) are deleted automatically (`deleted_stub`).
  - Otherwise, `RIFF` size at offset `4` is patched to `file_size - 8`, the `data` chunk size at `data_header_offset + 4` is patched to `file_size - data_payload_offset`, and `os.fsync()` is issued on both the file descriptor and parent directory.
- For `flac`, `mp3`, and `opus`, raw PCM is piped to `ffmpeg`, closing `stdin` cleanly on rollover/stop so container trailers finalize properly.

## Raspberry Pi OS vs Ubuntu Audio Stack Matrix

| Aspect | Raspberry Pi OS Lite (Debian) | Ubuntu Desktop / Server |
| :--- | :--- | :--- |
| Default Audio Stack | Bare ALSA (`snd-usb-audio`) | PipeWire (`pw-record`) or PulseAudio (`parec`) on Desktop; ALSA on headless Server |
| Contention Handling | Direct `hw:CARD=<id>,DEV=<n>` | Selects `pw-record`/`parec` when active sound server holds the device, avoiding `Device or resource busy` |
| Persistent ID Resolution | `/sys/class/sound/card*` USB `VID:PID` + `/proc/asound/<card_id>` | `pw-cli` / `pactl` node name + `alsa.card_name` + USB `VID:PID` |
| Bluetooth Stack | `bluez` (`bluetoothctl`), optional | `bluez` + PipeWire/Pulse Bluetooth sources |
| RAM Footprint Target | ~50–90 MB combined (1 GB Pi 3B) | Low overhead across `aarch64` / `x86_64` |
