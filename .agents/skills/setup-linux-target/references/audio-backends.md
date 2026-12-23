# Audio Stack Matrix: Raspberry Pi OS vs Ubuntu

| Property | Raspberry Pi OS Lite (Debian) | Ubuntu Server / Desktop |
| :--- | :--- | :--- |
| Default Audio Stack | Bare ALSA (`snd-usb-audio`) | PipeWire (22.10+) or PulseAudio |
| Exclusive Lock Risk | Low (no desktop mixer) | High if `arecord -D hw:CARD=...` fights user PipeWire/PulseAudio |
| Preferred Capture Tool | `arecord` / `ffmpeg -f alsa` | `pw-record` / `parec` / `ffmpeg -f pulse` when session owns device |
| Stable ID Source | `/proc/asound/<ID>`, `hw:CARD=<ID>,DEV=0` | `alsa.card_name` / `node.name` / `udev` `ID_PATH` |
| Systemd Unit Location | `/etc/systemd/system/` | `/etc/systemd/system/` |
| Required User Groups | `audio`, `bluetooth` (optional) | `audio`, `bluetooth`, `plugdev` (optional) |
| Bluetooth Stack | `bluez` (`bluetoothd`) | `bluez` (`bluetoothd`) + `pipewire-pulse` / `bluez-alsa` |
