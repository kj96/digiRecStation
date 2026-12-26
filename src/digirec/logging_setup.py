"""Structured logging with correlation IDs and SD-wear-conscious rotation."""

from __future__ import annotations

import contextvars
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import uuid

correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "digirec_correlation_id", default="-"
)


def new_correlation_id(prefix: str = "req") -> str:
    """Generate a short correlation ID for a recording session or API request."""
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class CorrelationFilter(logging.Filter):
    """Inject active correlation ID into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = correlation_id_var.get("-")
        return True


class JsonLineFormatter(logging.Formatter):
    """Emit structured JSON log records."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "cid": getattr(record, "correlation_id", "-"),
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(
    component: str,
    log_dir: Path | str | None = None,
    level: str | None = None,
    json_logs: bool = False,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure console + optional rotating file logging for a component."""
    resolved_level = (level or os.environ.get("DIGIREC_LOG_LEVEL", "INFO")).upper()
    root = logging.getLogger("digirec")
    root.setLevel(getattr(logging, resolved_level, logging.INFO))

    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    corr_filter = CorrelationFilter()
    text_fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(name)s] [cid=%(correlation_id)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    formatter: logging.Formatter = JsonLineFormatter() if json_logs else text_fmt

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(corr_filter)
    root.addHandler(stream_handler)

    if log_dir is not None:
        target_dir = Path(log_dir)
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                target_dir / f"{component}.log",
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.addFilter(corr_filter)
            root.addHandler(file_handler)
        except OSError as exc:
            root.warning("Unable to initialize file logging in %s: %s", target_dir, exc)

    return logging.getLogger(f"digirec.{component}")
