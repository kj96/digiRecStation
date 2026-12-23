---
trigger: glob
globs: "**/recorder/**, **/*.sh, **/systemd/**, **/udev/**"
---

# Audio Recording Reliability Rules

Apply these standards whenever modifying the capture daemon, shell scripts, `systemd` unit files, or `udev` rules:

1. **Stable Device Identification**
   - Never hardcode numeric ALSA card indices (`hw:0,0`, `plughw:1,0`) because card enumeration changes across boots and USB replugs.
   - Resolve devices via ALSA card ID (`hw:CARD=<id>,DEV=<dev>`), `/proc/asound/<card_id>`, USB `idVendor:idProduct` (plus USB port path/serial when available), PipeWire/PulseAudio node IDs, or Bluetooth MAC addresses.

2. **Atomic & Crash-Safe File Handling**
   - When writing WAV files, always handle unexpected termination (`SIGINT`, `SIGTERM`, `SIGHUP`, USB disconnect): repair `RIFF` chunk size (offset `4`, `size - 8`) and `data` chunk size (offset `40`, `size - 44`) on close.
   - Delete empty stub WAV files (`<= 44` bytes) after disconnect/abort so empty artifacts never pollute the library.
   - Flush and `os.fsync()` finalized audio chunks and atomic config updates (`write temp -> flush -> fsync -> os.replace`) to prevent corruption on power loss while avoiding continuous per-frame syncs that wear out microSD cards.

3. **Signal Handling & Graceful Rollover**
   - Trap `SIGINT`, `SIGTERM`, and `SIGHUP` cleanly, forward stop signals to child `arecord`/`ffmpeg`/`pw-record` processes, wait for child exit, repair headers, and flush before exiting.
   - Use `KillSignal=SIGINT` and generous `TimeoutStopSec` (at least `10s`) in `systemd` units so chunk finalization completes before `SIGKILL`.

4. **ALSA vs PipeWire/PulseAudio Safeguards**
   - Detect whether PipeWire or PulseAudio owns the audio device before calling `arecord -D hw:...` directly so desktop hosts do not silently fail with `Device or resource busy`.
   - Ensure live-stream teeing/fan-out never blocks disk writes: use non-blocking bounded queues/ring buffers that drop listener frames when slow or disconnected.
