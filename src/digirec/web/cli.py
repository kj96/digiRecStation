"""CLI entrypoint for digiRecStation FastAPI/Uvicorn dashboard."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

import uvicorn

from digirec.config import load_config, resolve_config_path
from digirec.logging_setup import configure_logging
from digirec.web.app import create_app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="digirec-web",
        description="digiRecStation LAN web dashboard server",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml")
    parser.add_argument("--host", type=str, default=None, help="Bind host (overrides config)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (overrides config)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for dev mode")
    parser.add_argument("--mock", action="store_true", help="Expose virtual mock microphone")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg_path = resolve_config_path(args.config)
    os.environ["DIGIREC_CONFIG"] = str(cfg_path)
    if args.mock:
        os.environ["DIGIREC_MOCK"] = "1"

    cfg = load_config(cfg_path)
    configure_logging(
        "dashboard",
        log_dir=cfg.log_dir,
        level=cfg.logging.level,
        json_logs=cfg.logging.json_logs,
        max_bytes=cfg.logging.max_bytes,
        backup_count=cfg.logging.backup_count,
    )

    host = args.host or cfg.dashboard.host
    port = args.port or cfg.dashboard.port
    uv_level = cfg.logging.level.lower()

    if args.reload:
        uvicorn.run(
            "digirec.web.app:create_app",
            factory=True,
            host=host,
            port=port,
            reload=True,
            workers=1,
            log_level=uv_level,
        )
    else:
        app = create_app(config_path=cfg_path, mock_mode=args.mock or os.environ.get("DIGIREC_MOCK") == "1")
        uvicorn.run(app, host=host, port=port, workers=1, log_level=uv_level)
    return 0


if __name__ == "__main__":
    sys.exit(main())
