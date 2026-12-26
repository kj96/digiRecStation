"""CLI entrypoint for digiRecStation recorder daemon."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from digirec.config import load_config, resolve_config_path
from digirec.logging_setup import configure_logging
from digirec.recorder.daemon import RecorderDaemon


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="digirec-recorder",
        description="digiRecStation headless audio recording daemon",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.yaml (defaults to DIGIREC_CONFIG or /etc/digirecstation/config.yaml)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use synthetic virtual PCM audio generator instead of physical mic hardware",
    )
    parser.add_argument(
        "--oneshot-on-disconnect",
        action="store_true",
        help="Exit cleanly if the capture device is disconnected (legacy udev compatibility)",
    )
    parser.add_argument(
        "--startup-delay",
        type=float,
        default=None,
        help="Seconds to wait on boot/USB plug for ALSA nodes to settle (default: from config)",
    )
    parser.add_argument(
        "--max-chunks",
        type=int,
        default=None,
        help="Optional maximum number of chunks to record before exiting",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg_path = resolve_config_path(args.config)
    cfg = load_config(cfg_path)
    configure_logging(
        "recorder",
        log_dir=cfg.log_dir,
        level=cfg.logging.level,
        json_logs=cfg.logging.json_logs,
        max_bytes=cfg.logging.max_bytes,
        backup_count=cfg.logging.backup_count,
    )

    startup_delay = (
        cfg.recorder.startup_delay_secs
        if args.startup_delay is None
        else max(0.0, args.startup_delay)
    )
    daemon = RecorderDaemon(
        config_path=cfg_path,
        mock_mode=args.mock,
        oneshot_on_disconnect=args.oneshot_on_disconnect,
        startup_delay_secs=startup_delay,
    )
    daemon.install_signal_handlers()
    return daemon.run(max_chunks=args.max_chunks)


if __name__ == "__main__":
    sys.exit(main())
