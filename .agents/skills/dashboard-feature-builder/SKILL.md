---
name: dashboard-feature-builder
description: Add or update FastAPI endpoints, SSE/WebSocket live audio streams, device management controls, and responsive vanilla JS/HTML views with matching tests and security checks. Use when modifying the digiRecStation web API or dashboard UI. Don't use for systemd unit files, udev rules, or bash install scripts.
---

# Dashboard Feature Builder

Implement secure, low-overhead FastAPI endpoints and responsive UI features tailored for Raspberry Pi 3B RAM constraints.

## Workflow

1. **Enforce Security & Safety Invariants**
   - Jail every file/path parameter with `Path.resolve()` and `is_relative_to(storage_root)` to prevent traversal or symlink escapes.
   - Validate inputs via Pydantic schemas (`VID:PID` hex regex, Bluetooth MAC regex, allowed codecs/rates, integer ranges).
   - Never call `subprocess` with `shell=True`; pass argument arrays only.
   - Keep live-stream endpoints purely non-blocking consumers of the recorder's ring buffer/socket.

2. **Implement Backend Endpoint & Tests Together**
   - Add route handler under `src/digirec/web/routes/`, preserving clean JSON errors (`HTTPException` with actionable detail).
   - For media playback/download, support `Accept-Ranges: bytes` and HTTP `206 Partial Content`.
   - For state mutations, enforce CSRF protection and atomic config persistence (`temp + fsync + os.replace`).

3. **Build Lightweight Responsive UI**
   - Update Jinja2 templates / vanilla JS ES modules / CSS under `src/digirec/web/`; avoid heavy client frameworks or Node build steps.
   - Verify keyboard accessibility, mobile layout usability, and clear error banners when backend tools (`bluetoothctl`, `ffmpeg`) or hardware are absent.

4. **Verify via Automated Tests**
   - Run API and security tests:
     ```bash
     pytest -q tests/test_api*.py tests/test_security*.py
     ```
