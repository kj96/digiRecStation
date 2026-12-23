---
trigger: model_decision
description: Apply when writing OS detection, package installation, systemd/udev setup, audio stack selection, or Bluetooth integration across Raspberry Pi OS/Debian and Ubuntu targets.
---

# Cross-Platform Linux Rules (Raspberry Pi OS / Debian & Ubuntu)

1. **OS & Architecture Detection**
   - Always inspect `/etc/os-release` (`ID` and `ID_LIKE`) and `uname -m` (`aarch64`, `armv7l`, `x86_64`) rather than assuming Raspberry Pi OS or ARM.
   - Support both headless Raspberry Pi OS Lite (`debian`/`raspbian`) and Ubuntu Desktop/Server (`ubuntu`).

2. **Audio Stack Differences**
   - Headless Raspberry Pi OS Lite typically runs **bare ALSA** (`arecord`, `/proc/asound/*`, `/dev/snd/*`) with no user sound daemon.
   - Ubuntu Desktop (and some Pi desktop images) runs **PipeWire** (`pw-record`, `wpctl`, `pw-cli`) or **PulseAudio** (`parec`, `pactl`) per user session, which claims USB audio devices exclusively if accessed via `hw:CARD=...`.
   - Abstract capture behind backend detection so the station selects PipeWire/PulseAudio when an active session daemon owns the device and uses direct ALSA on headless setups.

3. **Systemd & Udev Conventions**
   - Install system services to `/etc/systemd/system/` and custom udev rules to `/etc/udev/rules.d/` (e.g., `99-usb-mic.rules`).
   - Run `udevadm control --reload-rules` and `systemctl daemon-reload` in lifecycle scripts; support `--dry-run` without touching host `/etc`.
   - Remember that `udev` rules run as root with minimal `PATH` and cannot talk directly to a per-user PipeWire/PulseAudio session without explicit user/runtime context (`XDG_RUNTIME_DIR`).

4. **Users, Groups & Bluetooth (`BlueZ`)**
   - Ensure the service user belongs to `audio` (and `bluetooth` / `plugdev` when present on the distro).
   - Handle missing Bluetooth hardware or stopped `bluetooth.service` (`bluetoothd`) gracefully with clear diagnostic messages rather than unhandled exceptions.
   - Account for package differences cleanly (e.g., `alsa-utils`, `ffmpeg`, `python3-venv`, `bluez`, `pipewire-bin` / `pulseaudio-utils` where optional).
