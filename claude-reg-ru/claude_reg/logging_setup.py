"""Файловый лог приложения."""

from __future__ import annotations

import logging
import time
from pathlib import Path


def setup_file_logger(directory: Path) -> logging.Logger:
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("claude_reg")
    logger.setLevel(logging.DEBUG)
    if logger.handlers:
        return logger

    path = directory / f"{time.strftime('%Y-%m-%d_%H-%M-%S')}.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    )
    logger.addHandler(handler)
    return logger


def tail(path: Path, limit: int = 200) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-limit:]
