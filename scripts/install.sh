#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=scripts/_common.sh
source "$SCRIPT_DIR/_common.sh"

DRY_RUN=0
SKIP_APT=0
INSTALL_DIR="/opt/digiRecStation"
CONFIG_DIR="/etc/digirecstation"
STORAGE_DIR="/home/ka/.recordings/digiv1.1"
SERVICE_USER=""
OS_RELEASE_FILE="/etc/os-release"

usage() {
  cat <<EOF
Usage: sudo $0 [options]
Idempotent installation of digiRecStation on Raspberry Pi OS / Debian or Ubuntu.

Options:
  --install-dir DIR      Target installation directory (default: /opt/digiRecStation)
  --config-dir DIR       Configuration directory (default: /etc/digirecstation)
  --storage-dir DIR      Recordings storage path (default: /home/ka/.recordings/digiv1.1)
  --user USER            Service user (default: ka if present, else SUDO_USER/current user)
  --os-release-file FILE Override /etc/os-release path (for testing)
  --skip-apt             Skip apt-get package installation
  --dry-run              Preview every action without modifying the system
  -h, --help             Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --config-dir) CONFIG_DIR="$2"; shift 2 ;;
    --storage-dir) STORAGE_DIR="$2"; shift 2 ;;
    --user) SERVICE_USER="$2"; shift 2 ;;
    --os-release-file) OS_RELEASE_FILE="$2"; shift 2 ;;
    --skip-apt) SKIP_APT=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) log_error "Unknown option: $1"; usage; exit 2 ;;
  esac
done

require_root_unless_dry_run
detect_os "$OS_RELEASE_FILE"
AUDIO_STACK="$(detect_audio_stack_shell)"

if [[ -z "$SERVICE_USER" ]]; then
  if id -u ka >/dev/null 2>&1; then
    SERVICE_USER="ka"
  else
    SERVICE_USER="${SUDO_USER:-$(id -un)}"
  fi
fi

log_info "OS: $OS_PRETTY (id=$OS_ID, arch=$HOST_ARCH, audio_stack=$AUDIO_STACK)"
log_info "Target: install_dir=$INSTALL_DIR, config_dir=$CONFIG_DIR, storage_dir=$STORAGE_DIR, user=$SERVICE_USER"

# 1. Install OS packages cleanly on Debian/Raspbian/Ubuntu
if [[ "$SKIP_APT" == "0" ]]; then
  if is_debian_family && command -v apt-get >/dev/null 2>&1; then
    PKGS=(alsa-utils ffmpeg python3-venv python3-pip rsync)
    if [[ -d /sys/class/bluetooth ]] || lsusb 2>/dev/null | grep -qi bluetooth; then
      PKGS+=(bluez)
      log_info "Bluetooth hardware detected; including bluez package."
    fi
    if [[ "$AUDIO_STACK" == "pipewire" ]]; then
      PKGS+=(pipewire-bin)
    elif [[ "$AUDIO_STACK" == "pulseaudio" ]]; then
      PKGS+=(pulseaudio-utils)
    fi
    run_cmd apt-get update -qq
    run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${PKGS[@]}"
  else
    log_warn "Non-apt distro ($OS_ID); ensure alsa-utils, ffmpeg, python3-venv, and optional bluez are installed."
  fi
fi

# 2. Ensure service user and audio/bluetooth groups
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  log_info "Creating system service user $SERVICE_USER..."
  run_cmd useradd --system --create-home --shell /usr/sbin/nologin "$SERVICE_USER"
fi

for grp in audio bluetooth plugdev; do
  if getent group "$grp" >/dev/null 2>&1; then
    run_cmd usermod -aG "$grp" "$SERVICE_USER"
  fi
done

# 3. Copy source and create virtualenv
run_cmd mkdir -p "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR" /var/log/digirecstation
if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Sync repository to $INSTALL_DIR (preserving .venv and recordings)"
  log_info "[DRY-RUN] Create Python venv $INSTALL_DIR/.venv and install package"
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
    rm -rf "$INSTALL_DIR/.venv" "$INSTALL_DIR/.dev_data" "$INSTALL_DIR/.git"
  fi
  if [[ ! -d "$INSTALL_DIR/.venv" ]]; then
    python3 -m venv "$INSTALL_DIR/.venv"
  fi
  "$INSTALL_DIR/.venv/bin/pip" install --upgrade pip wheel setuptools -q
  "$INSTALL_DIR/.venv/bin/pip" install -e "$INSTALL_DIR" -q
fi

# 4. Initialize config atomically without overwriting existing user config
CFG_FILE="$CONFIG_DIR/config.yaml"
if [[ -f "$CFG_FILE" ]]; then
  log_info "Preserving existing config at $CFG_FILE"
else
  if [[ "$DRY_RUN" == "1" ]]; then
    log_info "[DRY-RUN] Write initial config $CFG_FILE with storage_dir=$STORAGE_DIR"
  else
    "$INSTALL_DIR/.venv/bin/digirec-ctl" migrate-config --output "$CFG_FILE" --storage-dir "$STORAGE_DIR"
    chmod 0640 "$CFG_FILE"
    chown root:"$SERVICE_USER" "$CFG_FILE" || chown "$SERVICE_USER":"$SERVICE_USER" "$CFG_FILE"
  fi
fi

run_cmd chown -R "$SERVICE_USER":audio "$STORAGE_DIR" /var/log/digirecstation || true

# 5. Install narrow root udev helper + sudoers rule
run_cmd install -m 0755 -o root -g root "$REPO_ROOT/scripts/digirec-udev-helper" /usr/local/sbin/digirec-udev-helper
if [[ "$DRY_RUN" == "1" ]]; then
  log_info "[DRY-RUN] Install /etc/sudoers.d/digirecstation for $SERVICE_USER -> /usr/local/sbin/digirec-udev-helper --stdin"
else
  SUDOERS_TMP="/etc/sudoers.d/.digirecstation.tmp"
  printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/digirec-udev-helper --stdin\n' "$SERVICE_USER" > "$SUDOERS_TMP"
  chmod 0440 "$SUDOERS_TMP"
  if command -v visudo >/dev/null 2>&1; then
    visudo -cf "$SUDOERS_TMP"
  fi
  mv "$SUDOERS_TMP" /etc/sudoers.d/digirecstation
fi

# 6. Install systemd units and udev rules
render_unit_template "$REPO_ROOT/service/digirec-recorder.service" /etc/systemd/system/digirec-recorder.service "$SERVICE_USER" "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR"
render_unit_template "$REPO_ROOT/service/digirec-dashboard.service" /etc/systemd/system/digirec-dashboard.service "$SERVICE_USER" "$INSTALL_DIR" "$CONFIG_DIR" "$STORAGE_DIR"
run_cmd install -m 0644 -o root -g root "$REPO_ROOT/udev-rules/99-usb-mic.rules" /etc/udev/rules.d/99-usb-mic.rules

run_cmd systemctl daemon-reload
run_cmd udevadm control --reload-rules
run_cmd systemctl enable --now digirec-recorder.service digirec-dashboard.service

if [[ "$DRY_RUN" == "0" ]]; then
  sleep 2
  systemctl is-active --quiet digirec-recorder.service && log_ok "digirec-recorder.service is active"
  systemctl is-active --quiet digirec-dashboard.service && log_ok "digirec-dashboard.service is active"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS "http://127.0.0.1:8080/api/health" >/dev/null && log_ok "Dashboard /api/health responded OK"
  fi
fi

log_ok "digiRecStation installation complete."
cat <<EOF

Next steps:
  - Open dashboard: http://$(hostname -I 2>/dev/null | awk '{print $1}' || echo 'localhost'):8080
  - Inspect logs:   journalctl -u digirec-recorder -u digirec-dashboard -f
  - Config file:    $CFG_FILE
  - Recordings:     $STORAGE_DIR
EOF
