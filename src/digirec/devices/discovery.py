"""Cross-platform audio capture device discovery across ALSA, PipeWire, PulseAudio, and BlueZ."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from digirec.config import RegisteredUsbDevice
from digirec.devices.models import CaptureDevice

CommandRunner = Callable[[list[str], float], tuple[int, str, str]]

_ARECORD_CARD_RE = re.compile(
    r"^card\s+(?P<card>\d+):\s+(?P<card_id>[^\s\[]+)\s+\[(?P<card_name>[^\]]+)\],\s+"
    r"device\s+(?P<dev>\d+):\s+(?P<dev_name>[^\[]+)\[(?P<dev_desc>[^\]]+)\]"
)
_PROC_CARD_RE = re.compile(r"^\s*(?P<card>\d+)\s+\[(?P<card_id>[^\]]+?)\s*\]:\s+(?P<rest>.+)$")
_BT_DEV_RE = re.compile(r"^Device\s+(?P<mac>(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s*(?P<name>.*)$")


def default_command_runner(cmd: list[str], timeout: float = 4.0) -> tuple[int, str, str]:
    """Run a read-only CLI command safely without shell=True."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"command timed out: {' '.join(cmd)}"
    except OSError as exc:
        return 1, "", str(exc)


def parse_proc_asound_cards(text: str) -> dict[int, dict[str, str]]:
    """Parse /proc/asound/cards into {card_index: {'card_id': ..., 'summary': ...}}."""
    cards: dict[int, dict[str, str]] = {}
    for line in text.splitlines():
        m = _PROC_CARD_RE.match(line)
        if m:
            cards[int(m.group("card"))] = {
                "card_id": m.group("card_id").strip(),
                "summary": m.group("rest").strip(),
            }
    return cards


def parse_arecord_l(text: str) -> list[dict[str, Any]]:
    """Parse `arecord -l` stdout into raw card/device dicts."""
    found: list[dict[str, Any]] = []
    for line in text.splitlines():
        m = _ARECORD_CARD_RE.match(line.strip())
        if m:
            found.append(
                {
                    "card_index": int(m.group("card")),
                    "card_id": m.group("card_id").strip(),
                    "card_name": m.group("card_name").strip(),
                    "device_num": int(m.group("dev")),
                    "device_name": m.group("dev_name").strip(),
                    "device_desc": m.group("dev_desc").strip(),
                }
            )
    return found


def read_sysfs_usb_metadata(
    card_index: int, sysfs_sound_root: Path = Path("/sys/class/sound")
) -> tuple[str | None, str | None, str | None]:
    """Inspect /sys/class/sound/card<N> to recover card_id, USB VID:PID, and port path."""
    card_dir = sysfs_sound_root / f"card{card_index}"
    if not card_dir.exists():
        return None, None, None

    card_id: str | None = None
    id_file = card_dir / "id"
    if id_file.exists():
        try:
            card_id = id_file.read_text(encoding="utf-8", errors="ignore").strip() or None
        except OSError:
            pass

    dev_link = card_dir / "device"
    if not dev_link.exists():
        return card_id, None, None

    try:
        resolved = dev_link.resolve()
    except OSError:
        return card_id, None, None

    # Walk up parent sysfs directories looking for USB idVendor + idProduct
    cur: Path | None = resolved
    for _ in range(6):
        if cur is None:
            break
        v_file = cur / "idVendor"
        p_file = cur / "idProduct"
        if v_file.exists() and p_file.exists():
            try:
                vid = v_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                pid = p_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if len(vid) == 4 and len(pid) == 4:
                    return card_id, f"{vid}:{pid}", cur.name
            except OSError:
                break
        if cur.parent == cur:
            break
        cur = cur.parent
    return card_id, None, None


def parse_pw_cli_nodes(text: str) -> list[dict[str, str]]:
    """Parse `pw-cli list-objects Node` output for Audio/Source nodes."""
    nodes: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("id ") and "type PipeWire:Interface:Node" in line:
            if current:
                nodes.append(current)
            current = {}
            continue
        if "=" in line and current is not None:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"')
            current[key] = val
    if current:
        nodes.append(current)

    sources: list[dict[str, str]] = []
    for node in nodes:
        media_class = node.get("media.class", "")
        if "Audio/Source" in media_class:
            sources.append(node)
    return sources


def parse_pactl_sources(text: str) -> list[dict[str, str]]:
    """Parse `pactl list sources` output (non-monitor capture sources)."""
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in text.splitlines():
        if raw_line.startswith("Source #"):
            if current:
                blocks.append(current)
            current = {"source_index": raw_line.split("#", 1)[1].strip()}
            continue
        stripped = raw_line.strip()
        if stripped.startswith("Name:"):
            current["name"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Description:"):
            current["description"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("State:"):
            current["state"] = stripped.split(":", 1)[1].strip()
        elif "=" in stripped:
            k, v = stripped.split("=", 1)
            current[k.strip()] = v.strip().strip('"')
    if current:
        blocks.append(current)

    results: list[dict[str, str]] = []
    for b in blocks:
        name = b.get("name", "")
        if not name or ".monitor" in name or b.get("device.class") == "monitor":
            continue
        results.append(b)
    return results


def parse_bluetoothctl_devices(text: str) -> list[tuple[str, str]]:
    """Parse `bluetoothctl devices` lines into (mac, name) pairs."""
    items: list[tuple[str, str]] = []
    for line in text.splitlines():
        m = _BT_DEV_RE.match(line.strip())
        if m:
            mac = m.group("mac").upper()
            name = m.group("name").strip() or mac
            items.append((mac, name))
    return items


def virtual_mock_device() -> CaptureDevice:
    """Return the built-in synthetic audio device used in dev/mock mode."""
    return CaptureDevice(
        id="mock:virtual-mic",
        backend="mock",
        name="Virtual Test Microphone (Synthetic 440Hz/PCM)",
        description="Hardware-free synthetic capture source for development and CI",
        online=True,
        is_virtual=True,
        channels=1,
        sample_rates=[16000, 44100, 48000],
    )


def discover_capture_devices(
    *,
    active_audio_stack: str = "alsa",
    registered_devices: list[RegisteredUsbDevice] | None = None,
    runner: CommandRunner = default_command_runner,
    proc_cards_path: Path = Path("/proc/asound/cards"),
    sysfs_sound_root: Path = Path("/sys/class/sound"),
    include_mock: bool = False,
) -> list[CaptureDevice]:
    """Discover capture devices across ALSA, PipeWire, PulseAudio, and BlueZ."""
    reg_by_vid = {d.vid_pid.lower(): d for d in (registered_devices or [])}
    devices: list[CaptureDevice] = []
    seen_ids: set[str] = set()
    seen_vids: set[str] = set()

    proc_cards: dict[int, dict[str, str]] = {}
    if proc_cards_path.exists():
        try:
            proc_cards = parse_proc_asound_cards(proc_cards_path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass

    # 1. Discover ALSA capture hardware
    alsa_by_card_id: dict[str, CaptureDevice] = {}
    if shutil.which("arecord") or runner is not default_command_runner:
        rc, out, _ = runner(["arecord", "-l"], 3.0)
        if rc == 0 and out:
            for item in parse_arecord_l(out):
                idx = item["card_index"]
                sys_card_id, vid_pid, usb_path = read_sysfs_usb_metadata(idx, sysfs_sound_root)
                card_id = sys_card_id or proc_cards.get(idx, {}).get("card_id") or item["card_id"]
                stable_id = f"usb:{vid_pid}" if vid_pid else f"alsa:card:{card_id}:dev:{item['device_num']}"
                if stable_id in seen_ids:
                    stable_id = f"alsa:card:{card_id}:dev:{item['device_num']}"
                reg = reg_by_vid.get(vid_pid or "")
                display_name = reg.label if reg else f"{item['card_name']} ({item['device_name']})"
                dev = CaptureDevice(
                    id=stable_id,
                    backend="alsa",
                    name=display_name,
                    description=f"ALSA hw:CARD={card_id},DEV={item['device_num']}",
                    card_index=idx,
                    card_id=card_id,
                    device_num=item["device_num"],
                    vid_pid=vid_pid,
                    usb_path=usb_path,
                    online=True,
                    registered=reg is not None,
                    channels=1,
                    sample_rates=[16000, 44100, 48000],
                )
                devices.append(dev)
                seen_ids.add(dev.id)
                if card_id and card_id not in alsa_by_card_id:
                    alsa_by_card_id[card_id] = dev
                if vid_pid:
                    seen_vids.add(vid_pid)

    # 2. Discover PipeWire sources if PipeWire is active (or mocked)
    if active_audio_stack == "pipewire" and (shutil.which("pw-cli") or runner is not default_command_runner):
        rc, out, _ = runner(["pw-cli", "list-objects", "Node"], 3.0)
        if rc == 0 and out:
            for node in parse_pw_cli_nodes(out):
                node_name = node.get("node.name", "")
                if not node_name:
                    continue
                vid = node.get("device.vendor.id", "").replace("0x", "").lower()
                pid = node.get("device.product.id", "").replace("0x", "").lower()
                vid_pid = f"{vid}:{pid}" if len(vid) == 4 and len(pid) == 4 else None
                card_id = node.get("alsa.card_name") or node.get("alsa.id")
                if not card_id:
                    obj_path = node.get("object.path", "")
                    parts = obj_path.split(":")
                    if len(parts) >= 3 and parts[0] == "alsa":
                        card_id = parts[2]
                alsa_match = alsa_by_card_id.get(card_id) if card_id else None
                usb_path = alsa_match.usb_path if alsa_match else None
                if not vid_pid and alsa_match:
                    vid_pid = alsa_match.vid_pid
                dev_id = f"pw:{node_name}"
                if dev_id in seen_ids:
                    continue
                reg = reg_by_vid.get(vid_pid or "")
                desc = reg.label if reg else (node.get("node.description") or node.get("node.nick") or node_name)
                dev = CaptureDevice(
                    id=dev_id,
                    backend="pipewire",
                    name=desc,
                    description=f"PipeWire node {node_name}",
                    card_id=card_id,
                    vid_pid=vid_pid,
                    usb_path=usb_path,
                    node_name=node_name,
                    online=True,
                    registered=reg is not None,
                    channels=1,
                    sample_rates=[16000, 44100, 48000],
                )
                devices.append(dev)
                seen_ids.add(dev.id)
                if vid_pid:
                    seen_vids.add(vid_pid)

    # 3. Discover PulseAudio sources if PulseAudio is active (or mocked)
    if active_audio_stack == "pulseaudio" and (shutil.which("pactl") or runner is not default_command_runner):
        rc, out, _ = runner(["pactl", "list", "sources"], 3.0)
        if rc == 0 and out:
            for src in parse_pactl_sources(out):
                node_name = src.get("name", "")
                dev_id = f"pa:{node_name}"
                if not node_name or dev_id in seen_ids:
                    continue
                vid = src.get("device.vendor.id", "").replace("0x", "").lower()
                pid = src.get("device.product.id", "").replace("0x", "").lower()
                vid_pid = f"{vid}:{pid}" if len(vid) == 4 and len(pid) == 4 else None
                card_id = src.get("alsa.card_name") or src.get("alsa.id")
                desc = src.get("description") or node_name
                dev = CaptureDevice(
                    id=dev_id,
                    backend="pulseaudio",
                    name=desc,
                    description=f"PulseAudio source {node_name}",
                    card_id=card_id,
                    vid_pid=vid_pid,
                    node_name=node_name,
                    online=True,
                    registered=(vid_pid in reg_by_vid) if vid_pid else False,
                    channels=1,
                    sample_rates=[16000, 44100, 48000],
                )
                devices.append(dev)
                seen_ids.add(dev.id)
                if vid_pid:
                    seen_vids.add(vid_pid)

    # 4. Discover paired Bluetooth audio devices via bluetoothctl
    if shutil.which("bluetoothctl") or runner is not default_command_runner:
        rc, out, _ = runner(["bluetoothctl", "devices", "Connected"], 2.0)
        connected_macs = {mac for mac, _ in parse_bluetoothctl_devices(out)} if rc == 0 else set()
        rc_all, out_all, _ = runner(["bluetoothctl", "devices"], 2.0)
        if rc_all == 0 and out_all:
            for mac, name in parse_bluetoothctl_devices(out_all):
                bt_id = f"bt:{mac}"
                if bt_id in seen_ids:
                    continue
                is_conn = mac in connected_macs
                bt_node = f"bluez_input.{mac.replace(':', '_')}.0"
                devices.append(
                    CaptureDevice(
                        id=bt_id,
                        backend="bluetooth",
                        name=f"{name} (Bluetooth)",
                        description=f"BlueZ MAC {mac}",
                        node_name=bt_node,
                        mac_address=mac,
                        online=is_conn,
                        channels=1,
                        sample_rates=[16000, 44100, 48000],
                    )
                )
                seen_ids.add(bt_id)

    # 5. Include registered USB devices that are currently offline
    for reg in registered_devices or []:
        vid_pid = reg.vid_pid.lower()
        if vid_pid not in seen_vids:
            offline_id = f"usb:{vid_pid}"
            if offline_id not in seen_ids:
                devices.append(
                    CaptureDevice(
                        id=offline_id,
                        backend="alsa",
                        name=reg.label,
                        description=f"Registered USB device ({vid_pid}) - currently unplugged",
                        card_id=reg.card_id,
                        vid_pid=vid_pid,
                        online=False,
                        registered=True,
                    )
                )
                seen_ids.add(offline_id)

    if include_mock:
        mock = virtual_mock_device()
        if mock.id not in seen_ids:
            devices.append(mock)

    return devices
