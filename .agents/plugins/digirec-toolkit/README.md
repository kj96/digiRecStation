# digiRecStation Toolkit Plugin (`digirec-toolkit`)

Self-contained Antigravity workspace plugin providing lightweight synchronous syntax validation hooks for **digiRecStation**.

## Bundled Components
- `plugin.json`: Plugin manifest (`digirec-toolkit`, v0.1.0).
- `hooks.json`: Synchronous `PostToolUse` hook running syntax checks whenever `.sh`, `.py`, or `.json` files are created or edited.
- `scripts/post_edit_check.sh`: Helper script executed by `hooks.json`.

## Prerequisites
- `bash` (standard on Linux; used for `bash -n`)
- `python3` (used for `py_compile`, JSON parsing, and hook stdin parsing)
- Optional: `shellcheck` (run on `.sh` files if present; skipped cleanly if missing)
- Optional: `ruff` (run on `.py` files if present; skipped cleanly if missing)

## Validation
Validate the plugin manifest and structure with the Antigravity CLI:

```bash
agy plugin validate --strict .agents/plugins/digirec-toolkit
```
