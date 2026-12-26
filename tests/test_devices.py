"""Tests for stable device discovery, card-shift resilience, udev rules, and BlueZ wrappers."""

from __future__ import annotations

from pathlib import Path

from digirec.config import RegisteredUsbDevice
from digirec.devices import (
    BluetoothManager,
    CaptureDevice,
    discover_capture_devices,
    parse_arecord_l,
    parse_pactl_sources,
    parse_pw_cli_nodes,
    render_udev_rules,
    resolve_capture_device,
)


ARECORD_FIXTURE = """
**** List of CAPTURE Hardware Devices ****
card 2: Device [USB Composite Device], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
  Subdevice #0: subdevice #0
card 3: Headset [USB Headset], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
"""

PW_CLI_FIXTURE = """
id 45, type PipeWire:Interface:Node/3
  node.name = "alsa_input.usb-Jieli_Technology_USB_Composite_Device-00.mono-fallback"
  node.description = "USB Composite Device Mono"
  media.class = "Audio/Source"
  alsa.card_name = "Device"
  device.vendor.id = "0x4c4a"
  device.product.id = "0x4155"
"""

PACTL_FIXTURE = """
Source #1
  State: RUNNING
  Name: alsa_output.pci-0000.monitor
  Description: Monitor of Built-in Audio
  device.class = "monitor"
Source #2
  State: SUSPENDED
  Name: alsa_input.usb-Jieli_4c4a-00.mono
  Description: Digitek Wireless Mic
  alsa.card_name = "Device"
  device.vendor.id = "0x4c4a"
  device.product.id = "0x4155"
"""


def test_parse_audio_cli_fixtures() -> None:
    alsa_items = parse_arecord_l(ARECORD_FIXTURE)
    assert len(alsa_items) == 2
    assert alsa_items[0]["card_index"] == 2
    assert alsa_items[0]["card_id"] == "Device"

    pw_nodes = parse_pw_cli_nodes(PW_CLI_FIXTURE)
    assert len(pw_nodes) == 1
    assert pw_nodes[0]["alsa.card_name"] == "Device"

    pa_sources = parse_pactl_sources(PACTL_FIXTURE)
    assert len(pa_sources) == 1
    assert pa_sources[0]["name"] == "alsa_input.usb-Jieli_4c4a-00.mono"


def test_stable_device_matcher_survives_card_number_shift(tmp_path: Path) -> None:
    # Build mock sysfs tree where card 2 has VID:PID 4c4a:4155
    usb_dev = tmp_path / "sys_usb" / "1-1.3"
    usb_dev.mkdir(parents=True)
    (usb_dev / "idVendor").write_text("4c4a\n", encoding="utf-8")
    (usb_dev / "idProduct").write_text("4155\n", encoding="utf-8")
    sound_iface = usb_dev / "1-1.3:1.0"
    sound_iface.mkdir()

    sysfs_sound = tmp_path / "sound"
    card2 = sysfs_sound / "card2"
    card2.mkdir(parents=True)
    (card2 / "id").write_text("Device\n", encoding="utf-8")
    (card2 / "device").symlink_to(sound_iface)

    def fake_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        if cmd == ["arecord", "-l"]:
            return 0, ARECORD_FIXTURE, ""
        if cmd[:2] == ["bluetoothctl", "devices"]:
            return 0, "", ""
        return 1, "", ""

    devices = discover_capture_devices(
        active_audio_stack="alsa",
        registered_devices=[RegisteredUsbDevice(label="Digitek", vid_pid="4c4a:4155", card_id="Device")],
        runner=fake_runner,
        proc_cards_path=tmp_path / "no_cards",
        sysfs_sound_root=sysfs_sound,
    )

    matched = resolve_capture_device(devices, "usb:4c4a:4155")
    assert matched is not None
    assert matched.card_index == 2
    assert matched.alsa_capture_spec == "hw:CARD=Device,DEV=0"

    # Also resolves by card ID even if card number changed from 0 to 2
    matched_by_card = resolve_capture_device(devices, "alsa:card:Device:dev:0")
    assert matched_by_card is not None
    assert matched_by_card.vid_pid == "4c4a:4155"


def test_fallback_when_preferred_offline() -> None:
    devices = [
        CaptureDevice(id="usb:4c4a:4155", backend="alsa", name="Digitek", online=False, vid_pid="4c4a:4155"),
        CaptureDevice(
            id="pw:bluez_input.AA_BB_CC_DD_EE_FF.0",
            backend="pipewire",
            name="BT Mic",
            node_name="bluez_input.AA_BB_CC_DD_EE_FF.0",
            online=True,
        ),
    ]
    resolved = resolve_capture_device(
        devices,
        preferred_id="usb:4c4a:4155",
        fallback_id="pw:bluez_input.AA_BB_CC_DD_EE_FF.0",
    )
    assert resolved is not None
    assert resolved.backend == "pipewire"


def test_render_udev_rules() -> None:
    rules = render_udev_rules([RegisteredUsbDevice(label="Digitek Mic", vid_pid="4c4a:4155")])
    assert 'ATTRS{idVendor}=="4c4a"' in rules
    assert 'ATTRS{idProduct}=="4155"' in rules
    assert 'ACTION=="add"' in rules
    assert 'ACTION=="remove"' in rules


def test_bluetooth_manager_mocked_and_missing_adapter() -> None:
    def missing_runner(cmd: list[str], _t: float) -> tuple[int, str, str]:
        return 0, "No default controller available\n", ""

    bt_missing = BluetoothManager(runner=missing_runner)
    res_missing = bt_missing.list_devices()
    assert res_missing.ok is False
    assert res_missing.available is False
    assert "No Bluetooth adapter" in res_missing.message

    def ok_runner(cmd: list[str], _t: float) -> tuple[int, str, str]:
        if cmd == ["bluetoothctl", "show"]:
            return 0, "Controller 00:11:22:33:44:55\n\tPowered: yes\n", ""
        if cmd == ["bluetoothctl", "devices"]:
            return 0, "Device AA:BB:CC:DD:EE:FF Wireless Headset\n", ""
        if cmd[:2] == ["bluetoothctl", "info"]:
            return 0, "Name: Wireless Headset\n\tPaired: yes\n\tTrusted: yes\n\tConnected: no\n\tUUID: Handsfree\n", ""
        return 0, "OK", ""

    bt_ok = BluetoothManager(runner=ok_runner)
    res_pair = bt_ok.pair_and_connect("aa:bb:cc:dd:ee:ff")
    assert res_pair.ok is True
    assert len(res_pair.devices) == 1
    assert res_pair.devices[0].mac == "AA:BB:CC:DD:EE:FF"


def test_pipewire_links_alsa_vid_pid_via_object_path(tmp_path: Path) -> None:
    usb_dev = tmp_path / "sys_usb" / "3-8"
    usb_dev.mkdir(parents=True)
    (usb_dev / "idVendor").write_text("4c4a\n", encoding="utf-8")
    (usb_dev / "idProduct").write_text("4155\n", encoding="utf-8")
    iface = usb_dev / "3-8:1.0"
    iface.mkdir()
    sysfs_sound = tmp_path / "sound"
    card1 = sysfs_sound / "card1"
    card1.mkdir(parents=True)
    (card1 / "id").write_text("Device\n", encoding="utf-8")
    (card1 / "device").symlink_to(iface)

    pw_real = """
id 118, type PipeWire:Interface:Node/3
  object.path = "alsa:acp:Device:1:capture"
  node.description = "USB Composite Device Mono"
  node.name = "alsa_input.usb-Jieli_Technology_USB_Composite_Device-00.mono-fallback"
  media.class = "Audio/Source"
"""

    def runner(cmd: list[str], _t: float) -> tuple[int, str, str]:
        if cmd == ["arecord", "-l"]:
            return 0, "card 1: Device [USB Composite Device], device 0: USB Audio [USB Audio]\n", ""
        if cmd == ["pw-cli", "list-objects", "Node"]:
            return 0, pw_real, ""
        return 1, "", ""

    devices = discover_capture_devices(
        active_audio_stack="pipewire",
        registered_devices=[RegisteredUsbDevice(label="Digitek", vid_pid="4c4a:4155", card_id="Device")],
        runner=runner,
        proc_cards_path=tmp_path / "none",
        sysfs_sound_root=sysfs_sound,
    )
    chosen = resolve_capture_device(devices, "usb:4c4a:4155", preferred_backend="pipewire")
    assert chosen is not None
    assert chosen.backend == "pipewire"
    assert chosen.vid_pid == "4c4a:4155"
    assert chosen.card_id == "Device"


def test_auto_device_resolution_and_universal_udev_rules() -> None:
    # Any non-Digitek USB mic or audio interface must be resolved automatically in "auto" mode
    devices = [
        CaptureDevice(id="mock:virtual-mic", backend="mock", name="Virtual Mic", online=True, is_virtual=True),
        CaptureDevice(
            id="usb:0d8c:0014",
            backend="alsa",
            name="Generic USB Condenser Mic",
            card_id="Microphone",
            vid_pid="0d8c:0014",
            online=True,
        ),
    ]
    picked = resolve_capture_device(devices, preferred_id="auto")
    assert picked is not None
    assert picked.id == "usb:0d8c:0014"

    # Generic ALSA card catch-all rule ensures any USB audio card wakes the recorder on hotplug
    rules = render_udev_rules([])
    assert 'SUBSYSTEM=="sound", KERNEL=="card[0-9]*"' in rules

