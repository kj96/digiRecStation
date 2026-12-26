# Testing & Verification Guide

## 1. Automated Hardware-Free Test Suite
All automated tests run deterministically without a physical USB microphone, Bluetooth controller, or root privileges:

```bash
# Full pytest suite (unit, integration, API, security, script dry-runs)
.venv/bin/pytest -v

# Targeted suites
.venv/bin/pytest -v tests/test_audio_integrity_and_recorder.py
.venv/bin/pytest -v tests/test_api_and_security.py
.venv/bin/pytest -v tests/test_devices.py
.venv/bin/pytest -v tests/test_scripts_dry_run.py

# Shell syntax and optional static checks
bash -n digiRecStation/*.sh scripts/*.sh .agents/plugins/digirec-toolkit/scripts/post_edit_check.sh
command -v shellcheck >/dev/null && shellcheck scripts/*.sh

# Antigravity plugin strict validation
agy plugin validate --strict .agents/plugins/digirec-toolkit
```

## 2. Physical Hardware-in-the-Loop Checklist (Raspberry Pi 3B)
Run these checks directly on the target Raspberry Pi 3B with any USB microphone or wireless receiver (for example, our Digitek 2-in-1 receiver `4c4a:4155`):

1. **Hot-Plug Auto-Start:**
   - Unplug the USB mic / receiver, confirm `digirec-recorder` transitions to `waiting_for_device`.
   - Plug the receiver back in; confirm `udev` triggers `SIGUSR1` reprobe and a new chunk starts automatically within ~3 seconds regardless of whether ALSA assigns `card 0` or `card 1`.
2. **Sudden USB Unplug Recovery:**
   - Record for 20 seconds, then yank the USB-C receiver mid-chunk without stopping the service.
   - Verify the saved `.wav` file is valid via `ffprobe` and plays cleanly in the dashboard Media Player (with seeking).
   - Plug and immediately unplug within <1 second; verify zero `<= 44`-byte stub files remain in `/home/ka/.recordings/digiv1.1/`.
3. **RF Range / Battery Dropout Test:**
   - Turn off both wireless transmitters while leaving the USB receiver plugged in, wait 30 seconds, turn one back on, and verify continuous clean chunk capture without daemon crash.
4. **BlueZ Microphone Test (if Bluetooth dongle/onboard BT enabled):**
   - Scan, pair, trust, and connect a Bluetooth headset/mic in the Audio Devices tab; set it as fallback and verify switching when USB mic is unplugged.

## 3. Manual Web UI QA Script
1. Open `http://<pi-ip>:8080` on both desktop and mobile browsers.
2. Verify Status Header displays active chunk filename, elapsed timer, free space, estimated hours, and Pi CPU temperature.
3. Open **Live Listen**, click **Start Live Listen**, confirm live VU meter moves and audio plays; close the browser tab abruptly and verify `journalctl -u digirec-recorder` shows zero dropped disk writes or restarts.
4. Open **Recordings**, filter by format/date, play a file, seek forward/back using the timeline and `±10s` buttons (confirm HTTP `206` in DevTools Network tab), change playback speed (`1.5x`), and test **Repair Header** on a test truncated WAV.
5. Open **Parameters**, test validation error on an invalid path, switch format/chunk duration, save, and verify `Apply & Restart Chunk Now` rolls over cleanly.

## 4. Raspberry Pi 3B CPU / RAM Soak Test
Leave the station recording continuously (`48000 Hz`, `S16_LE`, mono, 30-min chunks) with live dashboard telemetry open for 4–6 hours:
```bash
# Monitor RSS memory, CPU load, and temperature every 60s
watch -n 60 'ps -eo pid,comm,rss,%mem,%cpu --sort=-rss | head -n 10; vcgencmd measure_temp 2>/dev/null || cat /sys/class/thermal/thermal_zone0/temp'
```
Confirm combined `digirec-recorder` + `digirec-web` RSS stays comfortably under ~120 MB on the 1 GB Pi 3B with zero memory growth over time.

## 5. Raspberry Pi Live Debugging Commands
When troubleshooting status updates, signal state, or UI caching on a running Raspberry Pi (`ssh -t ka@<pi-ip>`):

```bash
# 1. Check services, active recording process, and live status.json
systemctl status digirec-recorder digirec-dashboard --no-pager
cat /run/digirecstation/status.json

# 2. Watch real-time signal state & dBFS every second
watch -n 1 'python3 -c "import json; d=json.load(open(\"/run/digirecstation/status.json\")); print(d[\"state\"], d[\"audio_input_state\"], d[\"audio_level_db\"], \"sil:\", d[\"current_silence_secs\"], \"unavail:\", d[\"current_unavailable_secs\"])"'

# 3. Sample live PCM frames directly from /run/digirecstation/live.sock
/opt/digiRecStation/.venv/bin/python3 -c '
import socket, struct
from digirec.audio.activity import analyze_pcm_frame
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect("/run/digirecstation/live.sock")
print(s.recv(256).split(b"\n", 1)[0].decode())
for i in range(10):
    n = struct.unpack(">I", s.recv(4))[0]
    buf = b""
    while len(buf) < n: buf += s.recv(n - len(buf))
    print(i, analyze_pcm_frame(buf, 16))
'

# 4. Inspect API responses & logs
curl -sS http://127.0.0.1:8080/api/status
journalctl -u digirec-recorder -u digirec-dashboard -n 50 --no-pager
```
