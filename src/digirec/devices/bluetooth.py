"""Safe BlueZ / bluetoothctl wrapper with graceful degradation when hardware is absent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
import shutil
import subprocess
from typing import Any

from digirec.config import MAC_RE
from digirec.devices.discovery import CommandRunner, default_command_runner, parse_bluetoothctl_devices
from digirec.devices.models import BluetoothDevice


@dataclass(frozen=True)
class BluetoothResult:
    ok: bool
    message: str
    devices: list[BluetoothDevice]
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "available": self.available,
            "devices": [d.to_dict() for d in self.devices],
        }


def validate_mac(mac: str) -> str:
    """Validate and normalize a Bluetooth MAC address."""
    cleaned = mac.strip().upper()
    if not MAC_RE.match(cleaned):
        raise ValueError("Invalid Bluetooth MAC address (expected AA:BB:CC:DD:EE:FF)")
    return cleaned


def _parse_bt_info(mac: str, name: str, info_text: str) -> BluetoothDevice:
    paired = "Paired: yes" in info_text
    trusted = "Trusted: yes" in info_text
    connected = "Connected: yes" in info_text
    is_audio = (
        "Audio Source" in info_text
        or "Audio Sink" in info_text
        or "Handsfree" in info_text
        or "Headset" in info_text
        or "UUID:" not in info_text
    )
    name_match = re.search(r"^\s*Name:\s*(.+)$", info_text, flags=re.MULTILINE)
    resolved_name = name_match.group(1).strip() if name_match else name
    return BluetoothDevice(
        mac=mac,
        name=resolved_name,
        paired=paired,
        trusted=trusted,
        connected=connected,
        audio_source=is_audio,
    )


class BluetoothManager:
    """Non-blocking BlueZ CLI controller with strict input validation."""

    def __init__(self, runner: CommandRunner = default_command_runner) -> None:
        self._runner = runner

    def _is_available(self) -> tuple[bool, str]:
        if self._runner is default_command_runner and shutil.which("bluetoothctl") is None:
            return False, "bluetoothctl is not installed on this host."
        rc, out, err = self._runner(["bluetoothctl", "show"], 3.0)
        combined = f"{out}\n{err}"
        if rc == 127:
            return False, "bluetoothctl is not installed on this host."
        if "No default controller available" in combined:
            return False, "No Bluetooth adapter detected on this host."
        if rc != 0 and ("org.bluez" in combined or "Waiting to connect to bluetoothd" in combined):
            return False, "BlueZ bluetoothd service is not running or inaccessible."
        if rc != 0:
            return False, combined.strip() or "Bluetooth controller unavailable."
        return True, "Bluetooth adapter ready."

    def list_devices(self) -> BluetoothResult:
        avail, msg = self._is_available()
        if not avail:
            return BluetoothResult(ok=False, message=msg, devices=[], available=False)

        rc, out, err = self._runner(["bluetoothctl", "devices"], 3.0)
        if rc != 0:
            return BluetoothResult(
                ok=False,
                message=(err or out).strip() or "Failed to list Bluetooth devices.",
                devices=[],
                available=True,
            )

        devices: list[BluetoothDevice] = []
        for mac, name in parse_bluetoothctl_devices(out):
            rc_i, info_out, _ = self._runner(["bluetoothctl", "info", mac], 2.0)
            if rc_i == 0 and info_out:
                devices.append(_parse_bt_info(mac, name, info_out))
            else:
                devices.append(BluetoothDevice(mac=mac, name=name))
        return BluetoothResult(ok=True, message=msg, devices=devices, available=True)

    def scan(self, duration_secs: int = 5) -> BluetoothResult:
        avail, msg = self._is_available()
        if not avail:
            return BluetoothResult(ok=False, message=msg, devices=[], available=False)

        bounded = max(2, min(int(duration_secs), 15))
        rc, out, err = self._runner(["bluetoothctl", "--timeout", str(bounded), "scan", "on"], float(bounded + 3))
        if rc not in (0, 124) and "Failed to start discovery" in f"{out}\n{err}":
            return BluetoothResult(
                ok=False,
                message=(err or out).strip(),
                devices=[],
                available=True,
            )
        listed = self.list_devices()
        if listed.ok:
            return BluetoothResult(
                ok=True,
                message=f"Bluetooth scan completed ({len(listed.devices)} device(s) visible).",
                devices=listed.devices,
                available=True,
            )
        return listed

    def pair_and_connect(self, mac: str) -> BluetoothResult:
        try:
            norm_mac = validate_mac(mac)
        except ValueError as exc:
            return BluetoothResult(ok=False, message=str(exc), devices=[], available=True)

        avail, msg = self._is_available()
        if not avail:
            return BluetoothResult(ok=False, message=msg, devices=[], available=False)

        # Ensure adapter is powered on, then pair -> trust -> connect
        self._runner(["bluetoothctl", "power", "on"], 3.0)
        for action, timeout in (("pair", 12.0), ("trust", 4.0), ("connect", 10.0)):
            rc, out, err = self._runner(["bluetoothctl", action, norm_mac], timeout)
            text = f"{out}\n{err}".strip()
            if rc != 0 and "AlreadyExists" not in text and "Already Connected" not in text:
                listed = self.list_devices()
                return BluetoothResult(
                    ok=False,
                    message=f"Bluetooth {action} failed for {norm_mac}: {text or f'exit {rc}'}",
                    devices=listed.devices,
                    available=True,
                )

        listed = self.list_devices()
        return BluetoothResult(
            ok=True,
            message=f"Paired, trusted, and connected {norm_mac}.",
            devices=listed.devices,
            available=True,
        )

    def disconnect(self, mac: str) -> BluetoothResult:
        try:
            norm_mac = validate_mac(mac)
        except ValueError as exc:
            return BluetoothResult(ok=False, message=str(exc), devices=[], available=True)

        avail, msg = self._is_available()
        if not avail:
            return BluetoothResult(ok=False, message=msg, devices=[], available=False)

        rc, out, err = self._runner(["bluetoothctl", "disconnect", norm_mac], 6.0)
        listed = self.list_devices()
        if rc != 0:
            return BluetoothResult(
                ok=False,
                message=(err or out).strip() or f"Failed to disconnect {norm_mac}",
                devices=listed.devices,
                available=True,
            )
        return BluetoothResult(
            ok=True,
            message=f"Disconnected {norm_mac}.",
            devices=listed.devices,
            available=True,
        )
