---
name: test-runner
description: Run shell syntax checks (bash -n, shellcheck), pytest unit/integration/API suites, plugin validation, and hardware-in-the-loop checklists for digiRecStation. Use when verifying changes, running CI checks, or diagnosing test failures. Don't use for deploying to production hosts.
---

# Test Runner

Execute the full automated verification suite locally without requiring physical USB mic or Bluetooth hardware.

## Workflow

1. **Shell & Plugin Validation**
   ```bash
   bash -n digiRecStation/*.sh scripts/*.sh
   command -v shellcheck >/dev/null && shellcheck scripts/*.sh || echo "shellcheck not installed (skipped)"
   command -v agy >/dev/null && agy plugin validate --strict .agents/plugins/digirec-toolkit || echo "agy not installed (skipped)"
   ```

2. **Python Automated Test Suite**
   - Run all unit, integration, API, security, and script dry-run tests:
     ```bash
     pytest -q
     ```
   - Targeted suites when iterating fast:
     - Audio & recovery: `pytest -q -k "wav or disconnect or rollover or device"`
     - Web API & security: `pytest -q -k "api or range or traversal"`
     - Lifecycle scripts: `pytest -q -k "scripts or dry_run"`

3. **Report Exact Results & Hardware Gaps**
   - Report exact pass/fail counts and skipped checks (e.g., if `shellcheck` is absent).
   - Reference `docs/TESTING.md` for physical Pi 3B USB hot-unplug and soak checks that cannot be automated in CI.
