#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_common.sh
source "$SCRIPT_DIR/_common.sh"

DRY_RUN=0
KEEP_RECORDINGS=1
KEEP_CONFIG=1
INSTALL_DIR="/opt/digiRecStation"
CONFIG_DIR="/etc/digirecstation"
STORAGE_DIR="/home/ka/.recordings/digiv1.1"
OS_RELEASE_FILE="/etc/os-release"

usage() {
  cat <<EOF
Usage: sudo $0 [options]
Cleanly uninstall digiRecStation while preserving recordings by default.

Options:
  --keep-recordings      Keep user recordings (default: true)
  --purge-recordings     Explicitly delete recordings in storage directory
  --purge-config         Explicitly delete $CONFIG_DIR
  --install-dir DIR      Install directory (default: /opt/digiRecStation)
  --config-dir DIR       Config directory (default: /etc/digirecstation)
  --storage-dir DIR      Recordings path (default: /home/ka/.recordings/digiv1.1)
  --os-release-file FILE Override /etc/os-release path (for testing)
  --dry-run              Preview uninstall without deleting files
  -h, --help             Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep-recordings) KEEP_RECORDINGS=1; shift ;;
    --purge-recordings) KEEP_RECORDINGS=0; shift ;;
    --purge-config) KEEP_CONFIG=0; shift ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --config-dir) CONFIG_DIR="$2"; shift 2 ;;
    --storage-dir) STORAGE_DIR="$2"; shift 2 ;;
    --os-release-file) OS_RELEASE_FILE="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) log_error "Unknown option: $1"; usage; exit 2 ;;
  esac
done

require_root_unless_dry_run
detect_os "$OS_RELEASE_FILE"
log_info "Uninstalling digiRecStation on $OS_PRETTY (keep_recordings=$KEEP_RECORDINGS)"

for svc in digirec-dashboard.service digirec-recorder.service usb-mic-record.service; do
  if [[ "$DRY_RUN" == "1" ]]; then
    log_info "[DRY-RUN] Stop and disable $svc"
  else
    systemctl stop "$svc" 2>/dev/null || true
    systemctl disable "$svc" 2>/dev/null || true
    rm -f "/etc/systemd/system/$svc"
  fi
done

run_cmd rm -f /etc/udev/rules.d/99-usb-mic.rules /etc/sudoers.d/digirecstation /usr/local/sbin/digirec-udev-helper
run_cmd systemctl daemon-reload
run_cmd udevadm control --reload-rules
run_cmd rm -rf "$INSTALL_DIR"

if [[ "$KEEP_CONFIG" == "0" ]]; then
  run_cmd rm -rf "$CONFIG_DIR"
else
  log_info "Preserved configuration directory: $CONFIG_DIR"
fi

if [[ "$KEEP_RECORDINGS" == "0" ]]; then
  log_warn "Purging recordings directory as explicitly requested: $STORAGE_DIR"
  run_cmd rm -rf "$STORAGE_DIR"
else
  log_ok "Preserved user recordings directory: $STORAGE_DIR"
fi

log_ok "Uninstall complete."
