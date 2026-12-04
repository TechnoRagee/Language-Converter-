"""Privacy-conscious structured audit logging setup."""

from __future__ import annotations

import logging
from pathlib import Path


def configure_logging(log_dir: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure application logger without persisting sensitive document text."""
    logger = logging.getLogger("lang_converter")
    if logger.handlers:
        return logger

    logger.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_dir / "converter.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    logger.propagate = False
    return logger
