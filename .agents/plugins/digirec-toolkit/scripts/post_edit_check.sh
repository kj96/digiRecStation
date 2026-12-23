#!/usr/bin/env bash
set -euo pipefail

# Read PostToolUse hook JSON from stdin and extract the edited file path.
payload="$(cat || true)"
if [[ -z "$payload" ]]; then
  printf '{}\n'
  exit 0
fi

target_path="$(
  python3 - "$payload" <<'PY'
import json
import sys

try:
    data = json.loads(sys.argv[1])
except Exception:
    sys.exit(0)

args = (data.get("toolCall") or {}).get("args") or {}
for key in ("Path", "TargetFile", "path", "file_path"):
    val = args.get(key)
    if isinstance(val, str) and val:
        print(val)
        break
PY
)"

if [[ -z "$target_path" || ! -f "$target_path" ]]; then
  printf '{}\n'
  exit 0
fi

case "$target_path" in
  *.sh)
    bash -n "$target_path" >&2
    if command -v shellcheck >/dev/null 2>&1; then
      shellcheck -x "$target_path" >&2 || true
    fi
    ;;
  *.py)
    python3 -m py_compile "$target_path" >&2
    if command -v ruff >/dev/null 2>&1; then
      ruff check "$target_path" >&2 || true
    fi
    ;;
  *.json)
    python3 -m json.tool "$target_path" >/dev/null 2>&1
    ;;
esac

printf '{}\n'
