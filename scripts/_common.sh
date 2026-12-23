#!/usr/bin/env bash
# Shared logging, OS detection, and dry-run helpers for digiRecStation scripts.

if [[ -t 1 ]]; then
  C_BLUE='\033[1;34m'
  C_GREEN='\033[1;32m'
  C_YELLOW='\033[1;33m'
  C_RED='\033[1;31m'
  C_RESET='\033[0m'
else
  C_BLUE='' C_GREEN='' C_YELLOW='' C_RED='' C_RESET=''
fi

log_info()  { printf '%b[INFO]%b  %s\n' "$C_BLUE" "$C_RESET" "$*"; }
log_ok()    { printf '%b[OK]%b    %s\n' "$C_GREEN" "$C_RESET" "$*"; }
log_warn()  { printf '%b[WARN]%b  %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
log_error() { printf '%b[ERR]%b   %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

OS_ID="linux"
OS_LIKE=""
OS_PRETTY="Linux"
HOST_ARCH="$(uname -m)"

detect_os() {
  local os_release="${1:-/etc/os-release}"
  if [[ ! -f "$os_release" ]]; then
    log_warn "Missing $os_release; defaulting to generic Linux."
    return 0
  fi
  # Parse ID, ID_LIKE, PRETTY_NAME safely without sourcing arbitrary code
  while IFS='=' read -r k v; do
    v="${v%\"}"
    v="${v#\"}"
    v="${v%\'}"
    v="${v#\'}"
    case "$k" in
      ID) OS_ID="${v,,}" ;;
      ID_LIKE) OS_LIKE="${v,,}" ;;
      PRETTY_NAME) OS_PRETTY="$v" ;;
    esac
  done < <(grep -E '^(ID|ID_LIKE|PRETTY_NAME)=' "$os_release" || true)
}

is_debian_family() {
  [[ "$OS_ID" == "debian" || "$OS_ID" == "raspbian" || "$OS_ID" == "ubuntu" || "$OS_LIKE" == *debian* ]]
}

detect_audio_stack_shell() {
  if pgrep -x pipewire >/dev/null 2>&1 && command -v pw-record >/dev/null 2>&1; then
    printf 'pipewire\n'
  elif pgrep -x pulseaudio >/dev/null 2>&1 && command -v parec >/dev/null 2>&1; then
    printf 'pulseaudio\n'
  else
    printf 'alsa\n'
  fi
}

run_cmd() {
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    printf '%b[DRY-RUN]%b %s\n' "$C_YELLOW" "$C_RESET" "$*"
    return 0
  fi
  "$@"
}

require_root_unless_dry_run() {
  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    return 0
  fi
  if [[ "$EUID" -ne 0 ]]; then
    log_error "This script modifies system files (/opt, /etc/systemd, /etc/udev). Re-run with sudo or use --dry-run."
    exit 1
  fi
}

render_unit_template() {
  local template_file="$1"
  local dest_file="$2"
  local service_user="$3"
  local install_dir="$4"
  local config_dir="$5"
  local storage_dir="$6"

  if [[ "${DRY_RUN:-0}" == "1" ]]; then
    log_info "[DRY-RUN] Render systemd unit $template_file -> $dest_file (User=$service_user)"
    return 0
  fi
  python3 - "$template_file" "$dest_file" "$service_user" "$install_dir" "$config_dir" "$storage_dir" <<'PY'
import pathlib, sys
src, dst, user, inst, cfg, stor = sys.argv[1:7]
text = pathlib.Path(src).read_text(encoding="utf-8")
text = (
    text.replace("__SERVICE_USER__", user)
        .replace("__INSTALL_DIR__", inst)
        .replace("__CONFIG_DIR__", cfg)
        .replace("__STORAGE_DIR__", stor)
)
pathlib.Path(dst).write_text(text, encoding="utf-8")
PY
}
