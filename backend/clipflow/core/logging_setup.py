from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading
from typing import Any


@dataclass(frozen=True)
class LogRecordEntry:
    timestamp: str
    level: str
    logger: str
    message: str


class RingBufferHandler(logging.Handler):
    """Thread-safe bounded in-memory log buffer for UI diagnostics (RAM bounded)."""

    def __init__(self, maxlen: int = 400) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._buffer: deque[LogRecordEntry] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            entry = LogRecordEntry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                level=record.levelname,
                logger=record.name,
                message=msg,
            )
            with self._lock:
                self._buffer.append(entry)
        except Exception:
            self.handleError(record)

    def tail(self, limit: int = 100, level: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._buffer)
        if level:
            lvl = level.upper()
            items = [item for item in items if item.level == lvl]
        return [
            {
                "timestamp": item.timestamp,
                "level": item.level,
                "logger": item.logger,
                "message": item.message,
            }
            for item in items[-limit:]
        ]


_RING_HANDLER: RingBufferHandler | None = None
_CONFIGURED_LOG_FILE: Path | None = None


def configure_logging(logs_dir: Path, level: str = "INFO") -> RingBufferHandler:
    global _RING_HANDLER, _CONFIGURED_LOG_FILE

    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "clipflow.log"

    root = logging.getLogger("clipflow")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    if _RING_HANDLER is None:
        _RING_HANDLER = RingBufferHandler(maxlen=400)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        _RING_HANDLER.setFormatter(fmt)
        root.addHandler(_RING_HANDLER)

    if _CONFIGURED_LOG_FILE != log_file:
        # Remove old file handlers if reconfigured (e.g. during tests)
        for h in list(root.handlers):
            if isinstance(h, RotatingFileHandler):
                root.removeHandler(h)
                h.close()
        fh = RotatingFileHandler(
            log_file,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root.addHandler(fh)
        _CONFIGURED_LOG_FILE = log_file

    return _RING_HANDLER


def get_ring_handler() -> RingBufferHandler | None:
    return _RING_HANDLER
