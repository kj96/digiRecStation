---
trigger: model_decision
description: Apply whenever designing, writing, updating, or running automated tests, CI checks, mocks, or hardware verification checklists.
---

# Testing Standards

1. **Hardware-Free CI Execution**
   - Every automated unit, integration, API, and script test MUST run deterministically without a physical USB microphone, Bluetooth adapter, or root privileges.
   - Use synthetic audio streams (`ffmpeg` lavfi sine wave / generated PCM bytes), temporary directories, mocked subprocess runners, and fixture outputs (`arecord -l`, `pw-cli`, `bluetoothctl`, `/etc/os-release`).

2. **Mandatory Coverage for New Features**
   - Every new feature, bugfix, endpoint, or config field ships with corresponding `pytest` tests covering both happy paths and failure modes.
   - Audio tests must verify chunk rollover, sudden disconnect WAV header repair, corrupt/truncated header recovery, and `<= 44`-byte stub cleanup.
   - Web/API tests must verify path-traversal rejection (including symlinks), HTTP `206 Partial Content` byte-range seeking, config validation/atomic reload, and recorder/live-stream decoupling under slow or dropped clients.

3. **Shell & Lifecycle Script Verification**
   - Run `bash -n` (and `shellcheck` if installed) on all `.sh` files.
   - Test `install.sh`, `update.sh`, and `uninstall.sh` via `--dry-run` against mocked Debian/Raspberry Pi OS and Ubuntu fixtures.
