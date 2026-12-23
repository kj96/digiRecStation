---
name: release-and-deploy
description: Safely run install.sh and update.sh dry-runs, validate systemd units and udev rules, and verify backup and rollback readiness for digiRecStation deployments. Use when preparing or validating a deployment or upgrade from legacy usb-mic-record.service. Don't use for routine unit tests or adding web UI features.
---

# Release and Deploy

Validate installation, migration, systemd units, udev triggers, and rollback safety before applying changes to a live Pi 3B or Ubuntu host.

## Workflow

1. **Pre-Flight Script & Syntax Checks**
   - Validate shell syntax on all lifecycle scripts:
     ```bash
     bash -n scripts/*.sh digiRecStation/*.sh
     command -v shellcheck >/dev/null && shellcheck scripts/*.sh
     ```

2. **Dry-Run Install / Update**
   - Never apply directly to production without a clean `--dry-run` check:
     ```bash
     ./scripts/install.sh --dry-run
     ./scripts/update.sh --dry-run
     ./scripts/uninstall.sh --dry-run
     ```
   - Confirm `--keep-recordings` remains true by default and `/home/ka/.recordings/digiv1.1/` is untouched.

3. **Validate Systemd & Udev Assets**
   - Verify systemd units:
     ```bash
     systemd-analyze verify service/*.service
     ```
   - Verify udev rule syntax and reload behavior (on target host):
     ```bash
     sudo udevadm control --reload-rules
     ```
   - Ensure `KillSignal=SIGINT` and `TimeoutStopSec>=10` are set on recorder units so WAV/FLAC finalization completes on stop.

4. **Migration & Rollback Verification**
   - Follow [migration-checklist.md](./references/migration-checklist.md) when upgrading from legacy `/opt/digiRecStation/start_recording.sh` + `usb-mic-record.service`.
   - Confirm `update.sh` backs up config and unit files before stopping the recorder, waits for `SIGINT` header repair + `fsync`, runs smoke checks, and triggers automatic rollback on failed health verification.
