"""Audio capture device discovery, stable matching, udev rules, and BlueZ management."""

from digirec.devices.bluetooth import BluetoothManager, BluetoothResult
from digirec.devices.discovery import (
    discover_capture_devices,
    parse_arecord_l,
    parse_bluetoothctl_devices,
    parse_pactl_sources,
    parse_proc_asound_cards,
    parse_pw_cli_nodes,
    virtual_mock_device,
)
from digirec.devices.matcher import resolve_capture_device
from digirec.devices.models import BluetoothDevice, CaptureDevice
from digirec.devices.udev import apply_udev_rules, render_udev_rules

__all__ = [
    "BluetoothDevice",
    "BluetoothManager",
    "BluetoothResult",
    "CaptureDevice",
    "apply_udev_rules",
    "discover_capture_devices",
    "parse_arecord_l",
    "parse_bluetoothctl_devices",
    "parse_pactl_sources",
    "parse_proc_asound_cards",
    "parse_pw_cli_nodes",
    "render_udev_rules",
    "resolve_capture_device",
    "virtual_mock_device",
]
