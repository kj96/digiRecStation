"""Audio device discovery, preferred/fallback selection, udev registration, and BlueZ pairing routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from digirec.config import MAC_RE, RegisteredUsbDevice
from digirec.web.state import DashboardServices

router = APIRouter(prefix="/api/devices", tags=["devices"])


class PreferredDeviceRequest(BaseModel):
    preferred_device: str = Field(min_length=1, max_length=256)
    fallback_device: str | None = Field(default=None, max_length=256)


class RegisterUsbDeviceRequest(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    vid_pid: str
    card_id: str | None = Field(default=None, max_length=64)
    set_as_preferred: bool = False


class BluetoothScanRequest(BaseModel):
    duration_secs: int | None = Field(default=None, ge=2, le=20)


class BluetoothMacRequest(BaseModel):
    mac: str
    set_as_preferred: bool = False

    @field_validator("mac")
    @classmethod
    def _validate_mac(cls, val: str) -> str:
        cleaned = val.strip().upper()
        if not MAC_RE.match(cleaned):
            raise ValueError("Invalid Bluetooth MAC address (expected AA:BB:CC:DD:EE:FF)")
        return cleaned


@router.get("")
async def list_devices(request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    plat = svc.get_platform(cfg.dashboard.platform_cache_ttl_secs)
    devices = svc.discover_devices(cfg)
    bt_res = svc.bt_manager.list_devices()
    return {
        "devices": [d.to_dict() for d in devices],
        "preferred_device": cfg.recorder.preferred_device,
        "fallback_device": cfg.recorder.fallback_device,
        "registered_devices": [r.model_dump(mode="json") for r in cfg.registered_devices],
        "audio_stack": plat.active_audio_stack,
        "bluetooth": bt_res.to_dict(),
    }


@router.post("/preferred")
async def set_preferred_device(payload: PreferredDeviceRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    pref = payload.preferred_device.strip()
    fb = payload.fallback_device.strip() if payload.fallback_device else None
    if fb == pref:
        fb = None
    cfg.recorder.preferred_device = pref
    cfg.recorder.fallback_device = fb
    svc.save_config(cfg)
    cmd = svc.send_recorder_command(cfg, "reprobe")
    return {
        "ok": True,
        "preferred_device": cfg.recorder.preferred_device,
        "fallback_device": cfg.recorder.fallback_device,
        "command": cmd,
    }


@router.post("/register")
async def register_usb_device(payload: RegisterUsbDeviceRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    try:
        new_dev = RegisteredUsbDevice(
            label=payload.label,
            vid_pid=payload.vid_pid,
            card_id=payload.card_id,
            enabled=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    updated = [d for d in cfg.registered_devices if d.vid_pid.lower() != new_dev.vid_pid.lower()]
    updated.append(new_dev)
    cfg.registered_devices = updated
    if payload.set_as_preferred:
        cfg.recorder.preferred_device = f"usb:{new_dev.vid_pid}"

    svc.save_config(cfg)
    udev_res = svc.apply_udev(cfg)
    svc.send_recorder_command(cfg, "reprobe")
    return {
        "ok": True,
        "device": new_dev.model_dump(mode="json"),
        "udev_applied": udev_res.ok,
        "udev_message": udev_res.message,
        "registered_devices": [d.model_dump(mode="json") for d in cfg.registered_devices],
    }


@router.post("/bluetooth/scan")
async def bluetooth_scan(payload: BluetoothScanRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    cfg = svc.get_config()
    duration = (
        payload.duration_secs
        if payload.duration_secs is not None
        else cfg.dashboard.bluetooth_scan_secs
    )
    res = svc.bt_manager.scan(duration_secs=duration)
    return res.to_dict()


@router.post("/bluetooth/pair")
async def bluetooth_pair(payload: BluetoothMacRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    res = svc.bt_manager.pair_and_connect(payload.mac)
    if res.ok and payload.set_as_preferred:
        cfg = svc.get_config()
        cfg.recorder.preferred_device = f"bt:{payload.mac}"
        svc.save_config(cfg)
        svc.send_recorder_command(cfg, "reprobe")
    return res.to_dict()


@router.post("/bluetooth/disconnect")
async def bluetooth_disconnect(payload: BluetoothMacRequest, request: Request) -> dict[str, Any]:
    svc: DashboardServices = request.app.state.services
    res = svc.bt_manager.disconnect(payload.mac)
    return res.to_dict()
