"""Typed models for capture devices and Bluetooth microphones."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class CaptureDevice:
    """Represents a discoverable audio capture device addressed by persistent ID."""

    id: str
    backend: Literal["alsa", "pipewire", "pulseaudio", "bluetooth", "mock"]
    name: str
    description: str = ""
    card_index: int | None = None
    card_id: str | None = None
    device_num: int = 0
    vid_pid: str | None = None
    usb_path: str | None = None
    node_name: str | None = None
    mac_address: str | None = None
    online: bool = True
    is_virtual: bool = False
    registered: bool = False
    channels: int = 1
    sample_rates: list[int] = field(default_factory=lambda: [48000])

    @property
    def alsa_capture_spec(self) -> str | None:
        """Return a stable ALSA capture specifier using CARD=<id>, never volatile index."""
        if self.card_id:
            return f"hw:CARD={self.card_id},DEV={self.device_num}"
        return None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["alsa_capture_spec"] = self.alsa_capture_spec
        return data


@dataclass(frozen=True)
class BluetoothDevice:
    """Represents a discovered or paired BlueZ audio device."""

    mac: str
    name: str
    paired: bool = False
    trusted: bool = False
    connected: bool = False
    audio_source: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
