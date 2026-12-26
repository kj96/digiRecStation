"""Stable capture device matching across volatile ALSA card renumbering."""

from __future__ import annotations

from collections.abc import Iterable

from digirec.devices.models import CaptureDevice


def _pick_auto_device(online_devices: list[CaptureDevice]) -> CaptureDevice | None:
    """Select best online non-virtual capture device (USB/registered > Bluetooth > onboard)."""
    hardware = [d for d in online_devices if not d.is_virtual and d.backend != "mock"]
    if not hardware:
        return None
    for backend in ("pipewire", "pulseaudio", "alsa", "bluetooth"):
        for dev in hardware:
            if dev.backend == backend and dev.registered and dev.vid_pid:
                return dev
    for backend in ("pipewire", "pulseaudio", "alsa"):
        for dev in hardware:
            if dev.backend == backend and dev.vid_pid:
                return dev
    for dev in hardware:
        if dev.backend == "bluetooth" or dev.mac_address:
            return dev
    for backend in ("pipewire", "pulseaudio", "alsa"):
        for dev in hardware:
            if dev.backend == backend:
                return dev
    return hardware[0]


def _match_candidate(online_devices: list[CaptureDevice], target: str | None) -> CaptureDevice | None:
    if not target:
        return None
    needle = target.strip()
    lowered = needle.lower()

    if lowered in ("auto", "any"):
        return _pick_auto_device(online_devices)

    # 1. Exact persistent ID match
    for dev in online_devices:
        if dev.id.lower() == lowered:
            return dev

    # 2. USB VID:PID match ("usb:4c4a:4155" or "4c4a:4155")
    vid_pid = lowered[4:] if lowered.startswith("usb:") else lowered
    if ":" in vid_pid and len(vid_pid) == 9:
        # Prefer PipeWire/PulseAudio wrapper over raw ALSA if the session owns it
        for preferred_backend in ("pipewire", "pulseaudio", "alsa"):
            for dev in online_devices:
                if dev.backend == preferred_backend and dev.vid_pid and dev.vid_pid.lower() == vid_pid:
                    return dev
        for dev in online_devices:
            if dev.vid_pid and dev.vid_pid.lower() == vid_pid:
                return dev

    # 3. ALSA stable card ID match ("alsa:card:Device:dev:0" or "card:Device" or "Device")
    card_query = needle
    if lowered.startswith("alsa:card:"):
        card_query = needle[len("alsa:card:") :].split(":dev:")[0]
    elif lowered.startswith("card:"):
        card_query = needle[len("card:") :]
    for dev in online_devices:
        if dev.card_id and dev.card_id == card_query:
            return dev

    # 4. PipeWire / PulseAudio node name match
    node_query = needle[3:] if lowered.startswith(("pw:", "pa:")) else needle
    for dev in online_devices:
        if dev.node_name and dev.node_name == node_query:
            return dev

    # 5. Bluetooth MAC address match
    mac_query = lowered[3:] if lowered.startswith("bt:") else lowered
    for dev in online_devices:
        if dev.mac_address and dev.mac_address.lower() == mac_query:
            return dev

    return None


def resolve_capture_device(
    devices: Iterable[CaptureDevice],
    preferred_id: str | None,
    fallback_id: str | None = None,
    *,
    preferred_backend: str = "auto",
    allow_mock: bool = False,
) -> CaptureDevice | None:
    """Resolve the best currently online capture device using persistent identifiers.

    Never selects arbitrary numeric ALSA card indices; shifts in card index across
    reboots or USB replugs are transparent as long as VID:PID, card_id, node_name,
    or Bluetooth MAC matches. When preferred_id is 'auto', automatically chooses
    any connected hardware microphone across USB, ALSA, PipeWire, PulseAudio, or BlueZ.
    """
    online = [d for d in devices if d.online]

    if preferred_backend in ("pipewire", "pulseaudio", "alsa", "mock"):
        backend_filtered = [d for d in online if d.backend == preferred_backend]
    else:
        backend_filtered = online

    for pool in (backend_filtered, online):
        matched = _match_candidate(pool, preferred_id)
        if matched is not None:
            return matched

    for pool in (backend_filtered, online):
        matched = _match_candidate(pool, fallback_id)
        if matched is not None:
            return matched

    if allow_mock:
        for dev in online:
            if dev.is_virtual or dev.backend == "mock":
                return dev

    return None
