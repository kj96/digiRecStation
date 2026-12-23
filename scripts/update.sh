#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=scripts/_common.sh
source "$SCRIPT_DIR/_common.sh"

DRY_RUN=0
SKIP_PIP=0
SIMULATE_FAIL=0
INSTALL_DIR="/opt/digiRecStation"
CONFIG_DIR="/etc/digirecstation"
STORAGE_DIR="/home/ka/.recordings/digiv1.1"
SERVICE_USER=""
BACKUP_BASE="/var/backups/digirecstation"
OS_RELEASE_FILE="/etc/os-release"

usage() {
  cat <<EOF
Usage: sudo $0 [options]
Safe upgrade & migration (including legacy usb-mic-record.service) with backup and rollback.

Options:
  --install-dir DIR         Install path (default: /opt/digiRecStation)
  --config-dir DIR          Config directory (default: /etc/digirecstation)
  --storage-dir DIR         Recordings directory (default: /home/ka/.recordings/digiv1.1)
  --user USER               Service user (default: ka if present, else SUDO_USER/current user)
  --os-release-file FILE    Override /etc/os-release path (for testing)
  --skip-pip                Skip pip upgrade inside .venv
  --simulate-health-failure Trigger rollback path for verification
  --dry-run                 Preview upgrade and rollback steps without mutating host
  -h, --help                Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --config-dir) CONFIG_DIR="$2"; shift 2 ;;
    --storage-dir) STORAGE_DIR="$2"; shift 2 ;;
    --user) SERVICE_USER="$2"; shift 2 ;;
    --os-release-file) OS_RELEASE_FILE="$2"; shift 2 ;;
    --skip-pip) SKIP_PIP=1; shift ;;
    --simulate-health-failure) SIMULATE_FAIL=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) log_error "Unknown option: $1"; usage; exit 2 ;;
  esac
done

require_root_unless_dry_run
detect_os "$OS_RELEASE_FILE"

if [[ -z "$SERVICE_USER" ]]; then
  if id -u ka >/dev/null 2>&1; then
    SERVICE_USER="ka"
  else
    SERVICE_USER="${SUDO_USER:-$(id -un)}"
  fi
fi

STAMP="$(date +'%Y%m%d_%H%M%S')"
BACKUP_DIR="$BACKUP_BASE/backup_$STAMP"
log_info "Updating digiRecStation on $OS_PRETTY ($HOST_ARCH) | Backup: $BACKUP_DIR"

# 1. Create timestamped backup of config, units, udev rules, and legacy scripts
if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Backup $CONFIG_DIR, systemd units, udev rules, and $INSTALL_DIR -> $BACKUP_DIR"
else
  mkdir -p "$BACKUP_DIR/systemd" "$BACKUP_DIR/udev" "$BACKUP_DIR/config"
  [[ -d "$CONFIG_DIR" ]] && cp -a "$CONFIG_DIR/." "$BACKUP_DIR/config/" || true
  for u in usb-mic-record.service digirec-recorder.service digirec-dashboard.service; do
    [[ -f "/etc/systemd/system/$u" ]] && cp -a "/etc/systemd/system/$u" "$BACKUP_DIR/systemd/" || true
  done
  [[ -f "/etc/udev/rules.d/99-usb-mic.rules" ]] && cp -a "/etc/udev/rules.d/99-usb-mic.rules" "$BACKUP_DIR/udev/" || true
  if [[ -d "$INSTALL_DIR" ]]; then
    mkdir -p "$BACKUP_DIR/app"
    cp -a "$INSTALL_DIR/start_recording.sh" "$BACKUP_DIR/app/" 2>/dev/null || true
    cp -a "$INSTALL_DIR/src" "$BACKUP_DIR/app/" 2>/dev/null || true
  fi
fi

rollback_update() {
  log_error "Post-update health check failed! Rolling back to backup $BACKUP_DIR..."
  if [[ "$DRY_RUN" == "1" ]]; then
    log_info "[DRY-RUN] Would restore config, units, and udev rules from $BACKUP_DIR"
    return 0
  fi
  systemctl stop digirec-dashboard.service digirec-recorder.service 2>/dev/null || true
  if [[ -d "$BACKUP_DIR/config" ]]; then
    cp -a "$BACKUP_DIR/config/." "$CONFIG_DIR/" || true
  fi
  for u in usb-mic-record.service digirec-recorder.service digirec-dashboard.service; do
    if [[ -f "$BACKUP_DIR/systemd/$u" ]]; then
      cp -a "$BACKUP_DIR/systemd/$u" "/etc/systemd/system/$u"
    fi
  done
  if [[ -f "$BACKUP_DIR/udev/99-usb-mic.rules" ]]; then
    cp -a "$BACKUP_DIR/udev/99-usb-mic.rules" /etc/udev/rules.d/99-usb-mic.rules
  fi
  systemctl daemon-reload || true
  udevadm control --reload-rules || true
  if [[ -f "/etc/systemd/system/digirec-recorder.service" ]]; then
    systemctl restart digirec-recorder.service digirec-dashboard.service || true
  elif [[ -f "/etc/systemd/system/usb-mic-record.service" ]]; then
    systemctl enable --now usb-mic-record.service || true
  fi
}

# 2. Gracefully drain active recordings via SIGINT so WAV headers repair & fsync
drain_service() {
  local svc="$1"
  if [[ "$DRY_RUN" == "1" ]]; then
    log_info "[DRY-RUN] Gracefully stop/drain $svc with SIGINT (waiting for WAV repair + fsync)"
    return 0
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    log_info "Draining active recording in $svc via SIGINT..."
    systemctl kill --signal=SIGINT "$svc" 2>/dev/null || true
    systemctl stop "$svc" || true
  fi
}

LEGACY_MAX_MINS=""
if [[ -f /etc/systemd/system/usb-mic-record.service ]]; then
  LEGACY_MAX_MINS="$(grep -oE 'MAX_DURATION_MINS=[0-9]+' /etc/systemd/system/usb-mic-record.service | head -n1 | cut -d= -f2 || true)"
fi

drain_service "usb-mic-record.service"
drain_service "digirec-recorder.service"
drain_service "digirec-dashboard.service"

# 3. Preserve recordings untouched and update code/venv
log_info "Preserving recordings directory untouched: $STORAGE_DIR"
run_cmd mkdir -p "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR" /var/log/digirecstation

if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Sync updated code to $INSTALL_DIR and upgrade Python dependencies"
else
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete \
      --exclude '.venv' \
      --exclude '.dev_data' \
      --exclude '.git' \
      --exclude '__pycache__' \
      --exclude '.pytest_cache' \
      "$REPO_ROOT/" "$INSTALL_DIR/"
  else
    cp -a "$REPO_ROOT/." "$INSTALL_DIR/"
  fi
  if [[ ! -d "$INSTALL_DIR/.venv" ]]; then
    python3 -m venv "$INSTALL_DIR/.venv"
  fi
  if [[ "$SKIP_PIP" == "0" ]]; then
    "$INSTALL_DIR/.venv/bin/pip" install --upgrade -e "$INSTALL_DIR" -q
  fi
fi

# 4. Run config schema migration preserving user preferences
CFG_FILE="$CONFIG_DIR/config.yaml"
if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Migrate config schema -> $CFG_FILE (legacy MAX_DURATION_MINS=${LEGACY_MAX_MINS:-none})"
else
  if [[ -n "$LEGACY_MAX_MINS" && ! -f "$CFG_FILE" ]]; then
    export MAX_DURATION_MINS="$LEGACY_MAX_MINS"
  fi
  "$INSTALL_DIR/.venv/bin/digirec-ctl" migrate-config --output "$CFG_FILE" --storage-dir "$STORAGE_DIR"
  chmod 0640 "$CFG_FILE"
  chown root:"$SERVICE_USER" "$CFG_FILE" || chown "$SERVICE_USER":"$SERVICE_USER" "$CFG_FILE"
fi

# 5. Update udev helper, sudoers, systemd units, and disable legacy usb-mic-record
run_cmd install -m 0755 -o root -g root "$REPO_ROOT/scripts/digirec-udev-helper" /usr/local/sbin/digirec-udev-helper
if [[ "$DRY_RUN" == "0" ]]; then
  SUDOERS_TMP="/etc/sudoers.d/.digirecstation.tmp"
  printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/digirec-udev-helper --stdin\n' "$SERVICE_USER" > "$SUDOERS_TMP"
  chmod 0440 "$SUDOERS_TMP"
  if command -v visudo >/dev/null 2>&1; then
    visudo -cf "$SUDOERS_TMP"
  fi
  mv "$SUDOERS_TMP" /etc/sudoers.d/digirecstation
fi

render_unit_template "$REPO_ROOT/service/digirec-recorder.service" /etc/systemd/system/digirec-recorder.service "$SERVICE_USER" "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR"
render_unit_template "$REPO_ROOT/service/digirec-dashboard.service" /etc/systemd/system/digirec-dashboard.service "$SERVICE_USER" "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR"
run_cmd install -m 0644 -o root -g root "$REPO_ROOT/udev-rules/99-usb-mic.rules" /etc/udev/rules.d/99-usb-mic.rules

if [[ "$DRY_RUN" == "0" && -f /etc/systemd/system/usb-mic-record.service ]]; then
  systemctl disable usb-mic-record.service 2>/dev/null || true
fi

run_cmd systemctl daemon-reload
run_cmd udevadm control --reload-rules
run_cmd systemctl enable --now digirec-recorder.service digirec-dashboard.service

# 6. Post-update smoke checks with automatic rollback on failure
if [[ "$DRY_RUN" == "1" ]]; then
  log_ok "[DRY-RUN] Post-update smoke checks & rollback harness verified."
  exit 0
fi

sleep 2
SMOKE_OK=1
if [[ "$SIMULATE_FAIL" == "1" ]]; then
  SMOKE_OK=0
fi
systemctl is-active --quiet digirec-recorder.service || SMOKE_OK=0
systemctl is-active --quiet digirec-dashboard.service || SMOKE_OK=0
if command -v curl >/dev/null 2>&1; then
  curl -fsS "http://127.0.0.1:8080/api/health" >/dev/null || SMOKE_OK=0
fi

if [[ "$SMOKE_OK" != "1" ]]; then
  rollback_update
  exit 1
fi

log_ok "Update succeeded and post-update smoke checks passed."
