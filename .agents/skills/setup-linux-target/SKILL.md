---
name: setup-linux-target
description: Detect Raspberry Pi OS/Debian vs Ubuntu, verify system dependencies, inspect audio backends (ALSA, PipeWire, PulseAudio), and diagnose USB/udev permissions for digiRecStation. Use when setting up or troubleshooting a target Linux host or dev machine. Don't use for writing FastAPI UI endpoints or modifying WAV header repair logic.
---

# Setup Linux Target

Inspect and prepare a Raspberry Pi OS / Debian or Ubuntu host for digiRecStation without breaking existing recordings or desktop audio.

## Workflow

1. **Detect OS, Architecture, and Audio Stack**
   - Read `/etc/os-release` (`ID`, `ID_LIKE`, `VERSION_CODENAME`) and `uname -m`.
   - Check active audio stack:
     - Bare ALSA: `arecord -l` and `/proc/asound/cards`
     - PipeWire: `pgrep -x pipewire` and `wpctl status` / `pw-cli list-objects Node`
     - PulseAudio: `pgrep -x pulseaudio` and `pactl list short sources`
   - See [audio-backends.md](./references/audio-backends.md) for Debian/Pi OS vs Ubuntu differences.

2. **Verify Required Packages & Groups**
   - Check binaries: `python3` (>=3.11), `arecord`, `ffmpeg`, `ffprobe`, `systemctl`, `udevadm`, and `bluetoothctl` (optional if Bluetooth hardware is present).
   - Confirm service user (`ka` on Pi or active user) belongs to `audio` (and `bluetooth` / `plugdev` when those groups exist): `id -nG "$USER"`.

3. **Diagnose USB Receiver & Udev Permissions**
   - List USB audio devices: `lsusb | grep -iE '4c4a:4155|audio'` and inspect `/dev/snd/`.
   - Confirm stable card ID in `/proc/asound/` (e.g., `/proc/asound/Device`) rather than numeric `card0`/`card1`.
   - Verify `/etc/udev/rules.d/99-usb-mic.rules` matches `ATTRS{idVendor}` and `ATTRS{idProduct}` and test permissions without writing live config.

4. **Dry-Run Target Installation**
   - Preview setup changes before mutating `/opt/digiRecStation` or `/etc`:
     ```bash
     sudo ./scripts/install.sh --dry-run
     ```
