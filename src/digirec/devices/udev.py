"""Validated udev rule generation and safe helper invocation."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from digirec.config import RegisteredUsbDevice, VID_PID_RE

DEFAULT_UDEV_HELPER = "/usr/local/sbin/digirec-udev-helper"
DEFAULT_UDEV_RULES_PATH = "/etc/udev/rules.d/99-usb-mic.rules"
_SAFE_SERVICE_RE = re.compile(r"^[A-Za-z0-9_.@-]+\.service$")


@dataclass(frozen=True)
class UdevApplyResult:
    ok: bool
    message: str
    rules_content: str


def render_udev_rules(
    devices: list[RegisteredUsbDevice],
    service_name: str = "digirec-recorder.service",
) -> str:
    """Render deterministic udev rules for enabled USB audio devices."""
    if not _SAFE_SERVICE_RE.match(service_name):
        raise ValueError(f"Invalid systemd unit name: {service_name}")

    lines = [
        "# Managed by digiRecStation — do not edit manually if using dashboard Device Manager.",
        "# Triggers recorder start/reprobe on any USB/ALSA audio device plug/unplug.",
        f'ACTION=="add|change", SUBSYSTEM=="sound", KERNEL=="card[0-9]*", '
        f'RUN+="/bin/systemctl start --no-block {service_name}", '
        f'RUN+="/bin/systemctl kill --signal=SIGUSR1 {service_name}"',
        f'ACTION=="remove", SUBSYSTEM=="sound", KERNEL=="card[0-9]*", '
        f'RUN+="/bin/systemctl kill --signal=SIGUSR1 {service_name}"',
    ]
    for dev in devices:
        if not dev.enabled:
            continue
        vid_pid = dev.vid_pid.lower()
        if not VID_PID_RE.match(vid_pid):
            raise ValueError(f"Invalid VID:PID: {vid_pid}")
        vid, pid = vid_pid.split(":", 1)
        safe_label = dev.label.replace("\n", " ").replace("\r", " ")
        lines.append(f"# Device: {safe_label} ({vid_pid})")
        lines.append(
            f'ACTION=="add", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", '
            f'ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}", '
            f'RUN+="/bin/systemctl start --no-block {service_name}", '
            f'RUN+="/bin/systemctl kill --signal=SIGUSR1 {service_name}"'
        )
        lines.append(
            f'ACTION=="remove", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", '
            f'ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}", '
            f'RUN+="/bin/systemctl kill --signal=SIGUSR1 {service_name}"'
        )
    return "\n".join(lines) + "\n"


def apply_udev_rules(
    devices: list[RegisteredUsbDevice],
    *,
    service_name: str = "digirec-recorder.service",
    helper_path: str = DEFAULT_UDEV_HELPER,
    rules_path: str = DEFAULT_UDEV_RULES_PATH,
    dry_run: bool = False,
) -> UdevApplyResult:
    """Apply updated udev rules through the narrow root-owned helper script (never shell=True)."""
    content = render_udev_rules(devices, service_name=service_name)
    if dry_run:
        return UdevApplyResult(ok=True, message="Dry-run: udev rules rendered.", rules_content=content)

    # If already root and rules_path is writable directly (e.g. during install or privileged test)
    target = Path(rules_path)
    if os.geteuid() == 0 and target.parent.exists():
        target.write_text(content, encoding="utf-8")
        if shutil.which("udevadm"):
            subprocess.run(["udevadm", "control", "--reload-rules"], check=False, timeout=5)
        return UdevApplyResult(ok=True, message=f"Updated {rules_path} and reloaded udev.", rules_content=content)

    helper = Path(helper_path)
    if not helper.exists():
        return UdevApplyResult(
            ok=False,
            message=(
                f"Device saved in config, but privileged udev helper {helper_path} is not installed. "
                "Run install.sh/update.sh on target to enable web udev rule updates."
            ),
            rules_content=content,
        )

    payload = json.dumps(
        {
            "service_name": service_name,
            "devices": [
                {"label": d.label, "vid_pid": d.vid_pid, "enabled": d.enabled}
                for d in devices
                if d.enabled
            ],
        }
    )
    cmd = ["sudo", "-n", str(helper), "--stdin"]
    try:
        proc = subprocess.run(
            cmd,
            input=payload,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return UdevApplyResult(ok=False, message=f"Failed to run udev helper: {exc}", rules_content=content)

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        return UdevApplyResult(
            ok=False,
            message=f"Device saved in config; udev helper failed ({err}).",
            rules_content=content,
        )
    return UdevApplyResult(ok=True, message="Updated udev rules and reloaded udevadm.", rules_content=content)
