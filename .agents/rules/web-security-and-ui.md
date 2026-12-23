---
trigger: glob
globs: "**/web/**, **/api/**, **/dashboard/**, **/*.html, **/*.js, **/*.ts, **/*.css"
---

# Web Security & Low-Footprint UI Rules

1. **Path Traversal & File Access Jailing**
   - Every file browse, metadata, repair, stream, download, and delete endpoint MUST resolve the requested path with `os.path.realpath()` / `Path.resolve()` and verify it stays strictly inside the configured recordings root (`Path.is_relative_to()`).
   - Reject `..`, null bytes, absolute path overrides, and symlink escapes with HTTP `400`/`403`/`404` before touching the filesystem.

2. **Safe Subprocess & Privilege Boundaries**
   - Never pass `shell=True` or string-interpolated commands from web handlers.
   - Validate all user inputs (`VID:PID` hex format, Bluetooth MAC addresses, numeric audio settings, writable storage paths) using strict Pydantic models and regex allowlists.
   - Privileged operations (writing `/etc/udev/rules.d/` or reloading `udevadm`) must go through a narrow, argument-validated helper script rather than running the web server as root.

3. **HTTP Streaming & API Safety**
   - Media playback endpoints MUST support HTTP `Range` requests (`206 Partial Content`, `Accept-Ranges: bytes`, `Content-Range`, `Content-Length`) for HTML5 `<audio>` seeking without loading files into RAM.
   - Protect state-changing endpoints against CSRF (origin/token check) and support optional LAN authentication cleanly without breaking live `<audio>` / WebSocket playback when enabled.

4. **Pi 3B Frontend Standards**
   - Keep UI lightweight: server-rendered HTML + vanilla JS ES modules + clean CSS (or HTMX), zero heavy client bundles or Node build requirement on the Raspberry Pi.
   - Support responsive desktop and mobile layouts, accessible semantic controls, clear error states, and low polling overhead.
