"""Administrative CLI utility for digiRecStation diagnostics, repair, and migration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from digirec.audio.integrity import inspect_audio_file, repair_wav_header
from digirec.config import load_config, migrate_raw_config, resolve_config_path, save_config
from digirec.devices import discover_capture_devices
from digirec.platform import detect_platform, read_system_metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="digirec-ctl", description="digiRecStation CLI tool")
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Print platform, storage, and device status as JSON")
    sub.add_parser("devices", help="Discover audio capture devices")

    rep = sub.add_parser("repair", help="Inspect and repair a WAV recording header")
    rep.add_argument("file", type=Path, help="Path to WAV file")
    rep.add_argument("--keep-stub", action="store_true", help="Do not delete <=44-byte empty stub")

    mig = sub.add_parser("migrate-config", help="Create or migrate config.yaml preserving defaults")
    mig.add_argument("--output", type=Path, required=True, help="Target config path")
    mig.add_argument("--storage-dir", type=str, default=None, help="Override storage_dir")

    args = parser.parse_args(argv)
    cfg_path = resolve_config_path(args.config)

    if args.cmd == "status":
        cfg = load_config(cfg_path)
        plat = detect_platform().to_dict()
        metrics = read_system_metrics(cfg.recorder.storage_dir)
        print(json.dumps({"platform": plat, "storage": metrics}, indent=2))
        return 0

    if args.cmd == "devices":
        cfg = load_config(cfg_path)
        plat = detect_platform()
        devs = discover_capture_devices(
            active_audio_stack=plat.active_audio_stack,
            registered_devices=cfg.registered_devices,
            include_mock=False,
        )
        print(json.dumps([d.to_dict() for d in devs], indent=2))
        return 0

    if args.cmd == "repair":
        res = repair_wav_header(args.file, delete_stub=not args.keep_stub)
        info = inspect_audio_file(args.file) if args.file.exists() else None
        print(json.dumps({"repair": res.to_dict(), "info": info.to_dict() if info else None}, indent=2))
        return 0 if res.action != "error" else 1

    if args.cmd == "migrate-config":
        cfg = load_config(args.output if args.output.exists() else cfg_path)
        if args.storage_dir:
            cfg.recorder.storage_dir = args.storage_dir
        raw = migrate_raw_config(cfg.model_dump(mode="json"))
        from digirec.config import AppConfig

        migrated = AppConfig.model_validate(raw)
        saved = save_config(migrated, args.output)
        print(f"Saved migrated config to {saved}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
