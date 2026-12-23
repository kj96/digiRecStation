"""Cross-platform Linux OS, audio stack, and hardware health inspection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import platform
import shutil
import subprocess
from typing import Any


@dataclass(frozen=True)
class HostPlatformInfo:
    os_id: str
    os_like: tuple[str, ...]
    pretty_name: str
    arch: str
    is_raspberry_pi: bool
    pi_model: str | None
    init_system: str
    active_audio_stack: str  # "pipewire", "pulseaudio", or "alsa"
    has_arecord: bool
    has_ffmpeg: bool
    has_ffprobe: bool
    has_pw_record: bool
    has_parec: bool
    has_pactl: bool
    has_bluetoothctl: bool
    bluetooth_service_active: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_os_release(os_release_path: Path | str = "/etc/os-release") -> dict[str, str]:
    """Parse /etc/os-release key-value pairs cleanly."""
    path = Path(os_release_path)
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip().strip('"').strip("'")
        result[key.strip()] = val
    return result


def _process_running(names: tuple[str, ...]) -> bool:
    """Check /proc/*/comm without invoking external shell tools."""
    proc = Path("/proc")
    if not proc.exists():
        return False
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            if comm in names:
                return True
        except OSError:
            continue
    return False


def _is_systemd_active(unit: str) -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "is-active", "--quiet", unit],
            check=False,
            timeout=2,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_audio_stack(
    *,
    has_pw_record: bool | None = None,
    has_parec: bool | None = None,
    pipewire_running: bool | None = None,
    pulse_running: bool | None = None,
) -> str:
    """Detect the dominant active Linux audio stack (pipewire, pulseaudio, or alsa)."""
    pw_bin = shutil.which("pw-record") is not None if has_pw_record is None else has_pw_record
    pa_bin = shutil.which("parec") is not None if has_parec is None else has_parec
    pw_up = _process_running(("pipewire", "pipewire-pulse")) if pipewire_running is None else pipewire_running
    pa_up = _process_running(("pulseaudio",)) if pulse_running is None else pulse_running

    # On systemd user sessions, also check XDG_RUNTIME_DIR/pipewire-0 or pulse/native
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        rt = Path(runtime_dir)
        if (rt / "pipewire-0").exists():
            pw_up = True
        if (rt / "pulse" / "native").exists() and not pw_up:
            pa_up = True

    if pw_up and pw_bin:
        return "pipewire"
    if pa_up and pa_bin:
        return "pulseaudio"
    return "alsa"


def detect_platform(
    os_release_path: Path | str = "/etc/os-release",
    model_path: Path | str = "/proc/device-tree/model",
) -> HostPlatformInfo:
    """Inspect OS distro, architecture, audio stack, and tool availability."""
    osr = parse_os_release(os_release_path)
    os_id = osr.get("ID", "linux").lower()
    os_like = tuple(x.lower() for x in osr.get("ID_LIKE", "").split() if x)
    pretty = osr.get("PRETTY_NAME", platform.platform())
    arch = platform.machine() or "unknown"

    pi_model: str | None = None
    is_pi = False
    mp = Path(model_path)
    if mp.exists():
        try:
            pi_model = mp.read_bytes().replace(b"\x00", b"").decode("utf-8", errors="replace").strip()
            is_pi = "raspberry pi" in pi_model.lower()
        except OSError:
            pass
    elif os_id == "raspbian":
        is_pi = True

    init_system = "systemd" if Path("/run/systemd/system").exists() else "other"
    has_arecord = shutil.which("arecord") is not None
    has_ffmpeg = shutil.which("ffmpeg") is not None
    has_ffprobe = shutil.which("ffprobe") is not None
    has_pw_record = shutil.which("pw-record") is not None
    has_parec = shutil.which("parec") is not None
    has_pactl = shutil.which("pactl") is not None
    has_bluetoothctl = shutil.which("bluetoothctl") is not None
    bt_active = _is_systemd_active("bluetooth.service") if has_bluetoothctl else False

    return HostPlatformInfo(
        os_id=os_id,
        os_like=os_like,
        pretty_name=pretty,
        arch=arch,
        is_raspberry_pi=is_pi,
        pi_model=pi_model,
        init_system=init_system,
        active_audio_stack=detect_audio_stack(
            has_pw_record=has_pw_record,
            has_parec=has_parec,
        ),
        has_arecord=has_arecord,
        has_ffmpeg=has_ffmpeg,
        has_ffprobe=has_ffprobe,
        has_pw_record=has_pw_record,
        has_parec=has_parec,
        has_pactl=has_pactl,
        has_bluetoothctl=has_bluetoothctl,
        bluetooth_service_active=bt_active,
    )


def read_system_metrics(storage_dir: Path | str) -> dict[str, Any]:
    """Read disk, RAM, CPU load, and SoC temperature cleanly without heavy tools."""
    target = Path(storage_dir)
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent

    disk_total = 0
    disk_free = 0
    disk_used_pct = 0.0
    writable = os.access(probe, os.W_OK)
    try:
        usage = shutil.disk_usage(probe)
        disk_total = usage.total
        disk_free = usage.free
        disk_used_pct = round(((usage.total - usage.free) / usage.total) * 100.0, 1) if usage.total else 0.0
    except OSError:
        pass

    mem_total_mb = 0
    mem_avail_mb = 0
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            vals: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ":" in line:
                    k, rest = line.split(":", 1)
                    nums = rest.strip().split()
                    if nums and nums[0].isdigit():
                        vals[k] = int(nums[0])
            mem_total_mb = vals.get("MemTotal", 0) // 1024
            mem_avail_mb = vals.get("MemAvailable", vals.get("MemFree", 0)) // 1024
        except OSError:
            pass

    load_1m = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except OSError:
        pass

    temp_c = None
    thermal = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal.exists():
        try:
            raw_t = thermal.read_text(encoding="utf-8", errors="ignore").strip()
            if raw_t.isdigit():
                temp_c = round(int(raw_t) / 1000.0, 1)
        except OSError:
            pass

    return {
        "storage_dir": str(target),
        "storage_exists": target.exists(),
        "storage_writable": writable,
        "disk_total_bytes": disk_total,
        "disk_free_bytes": disk_free,
        "disk_free_mb": round(disk_free / (1024 * 1024), 1),
        "disk_used_percent": disk_used_pct,
        "mem_total_mb": mem_total_mb,
        "mem_available_mb": mem_avail_mb,
        "load_1m": load_1m,
        "cpu_temp_c": temp_c,
    }
