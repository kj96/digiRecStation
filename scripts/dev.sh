#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=scripts/_common.sh
source "$SCRIPT_DIR/_common.sh"

DRY_RUN=0
MOCK_MODE="auto"
PORT=8080
DURATION_SECS=30

usage() {
  cat <<EOF
Usage: $0 [options]
Start digiRecStation locally in dev mode writing safely to ./.dev_data/.

Options:
  --mock               Force virtual synthetic audio source
  --real               Disable virtual audio fallback (require physical mic)
  --port PORT          Web dashboard port (default: 8080)
  --duration-secs N    Chunk duration in seconds for quick dev testing (default: 30)
  --dry-run            Print commands without launching processes
  -h, --help           Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mock) MOCK_MODE="1"; shift ;;
    --real) MOCK_MODE="0"; shift ;;
    --port) PORT="$2"; shift 2 ;;
    --duration-secs) DURATION_SECS="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) log_error "Unknown option: $1"; usage; exit 2 ;;
  esac
done

detect_os
AUDIO_STACK="$(detect_audio_stack_shell)"
log_info "Detected OS: $OS_PRETTY ($HOST_ARCH) | Audio stack: $AUDIO_STACK"

DEV_ROOT="$REPO_ROOT/.dev_data"
DEV_REC="$DEV_ROOT/recordings"
DEV_RUN="$DEV_ROOT/run"
DEV_LOG="$DEV_ROOT/logs"
DEV_CFG="$DEV_ROOT/config.yaml"

# Select virtual/mock fallback if no physical capture device is attached
_has_capture_device() {
  if [[ -e "/proc/asound/Device" ]]; then
    return 0
  fi
  if command -v arecord >/dev/null 2>&1 && arecord -l 2>/dev/null | grep -q "^card "; then
    return 0
  fi
  if [[ "$AUDIO_STACK" == "pipewire" ]] && command -v pw-cli >/dev/null 2>&1 && pw-cli list-objects Node 2>/dev/null | grep -q "Audio/Source"; then
    return 0
  fi
  if [[ "$AUDIO_STACK" == "pulseaudio" ]] && command -v pactl >/dev/null 2>&1 && pactl list short sources 2>/dev/null | grep -qv "\.monitor"; then
    return 0
  fi
  return 1
}

if [[ "$MOCK_MODE" == "auto" ]]; then
  if _has_capture_device; then
    MOCK_MODE="0"
    log_info "Physical audio capture device detected; using live hardware capture."
  else
    MOCK_MODE="1"
    log_warn "No physical capture device detected; enabling virtual synthetic audio source fallback."
  fi
fi

VENV_PY="$REPO_ROOT/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  VENV_PY="python3"
  log_warn ".venv not found; using $VENV_PY (ensure dependencies are installed)."
fi

if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Would prepare $DEV_ROOT (recordings: $DEV_REC, config: $DEV_CFG)"
  log_info "[DRY-RUN] Would start digirec-recorder (mock=$MOCK_MODE) and digirec-web on 127.0.0.1:$PORT"
  exit 0
fi

mkdir -p "$DEV_REC" "$DEV_RUN" "$DEV_LOG"

if [[ ! -f "$DEV_CFG" ]]; then
  cat > "$DEV_CFG" <<EOF
schema_version: 2
recorder:
  max_duration_mins: 1
  max_duration_secs_override: ${DURATION_SECS}
  heartbeat_secs: 2
  storage_dir: "${DEV_REC}"
  auto_record_on_plugin: true
  retention_min_free_mb: 100
  preferred_device: "auto"
  backend_preference: "auto"
  quality:
    sample_rate: 48000
    bit_depth: 16
    bitrate_kbps: 128
    channels: 1
    audio_format: "wav"
dashboard:
  host: "127.0.0.1"
  port: ${PORT}
  auth_enabled: false
runtime_dir: "${DEV_RUN}"
log_dir: "${DEV_LOG}"
EOF
  log_ok "Created dev config: $DEV_CFG"
fi

export DIGIREC_CONFIG="$DEV_CFG"
export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

REC_PID=""
cleanup_dev() {
  if [[ -n "$REC_PID" ]] && kill -0 "$REC_PID" 2>/dev/null; then
    log_info "Stopping dev recorder ($REC_PID) gracefully..."
    kill -INT "$REC_PID" 2>/dev/null || true
    wait "$REC_PID" 2>/dev/null || true
  fi
}
trap cleanup_dev SIGINT SIGTERM EXIT

REC_ARGS=(--config "$DEV_CFG" --startup-delay 0)
WEB_ARGS=(--config "$DEV_CFG" --host 127.0.0.1 --port "$PORT" --reload)
if [[ "$MOCK_MODE" == "1" ]]; then
  REC_ARGS+=(--mock)
  WEB_ARGS+=(--mock)
fi

"$VENV_PY" -m digirec.recorder.cli "${REC_ARGS[@]}" &
REC_PID=$!
log_ok "Started dev recorder (PID $REC_PID) -> $DEV_REC"
log_ok "Starting dev dashboard at http://127.0.0.1:$PORT (Ctrl+C to stop)..."

"$VENV_PY" -m digirec.web.cli "${WEB_ARGS[@]}"
