# Legacy Migration & Rollback Checklist

1. **Preserve User Recordings**
   - Keep `/home/ka/.recordings/digiv1.1/` intact and readable by the dashboard.
   - Ensure migrated config points `storage_dir` to `/home/ka/.recordings/digiv1.1` unless explicitly overridden.

2. **Graceful Recorder Drain**
   - Send `SIGINT` (not `SIGKILL`) to active `usb-mic-record.service` or `digirec-recorder.service`.
   - Wait up to `TimeoutStopSec` for WAV header repair (`RIFF` / `data` sizes) and `fsync` completion.

3. **Backup & Schema Migration**
   - Archive existing `/etc/digirecstation/`, `/etc/systemd/system/usb-mic-record.service`, and `/etc/udev/rules.d/99-usb-mic.rules` into a timestamped backup directory before replacing files.
   - Map legacy `MAX_DURATION_MINS` environment variable into persisted config if no config file exists yet.

4. **Post-Update Smoke Checks & Rollback**
   - Verify recorder unit and dashboard HTTP `/api/health` endpoint respond cleanly.
   - On failure, restore backed-up config/units, reload `systemd`/`udev`, and restart the prior service state.
