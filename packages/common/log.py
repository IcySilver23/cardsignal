"""Logging setup: console + rotating file, one log per entry point."""

from __future__ import annotations

import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from packages.common import config

_FMT = "%(asctime)sZ %(levelname)-7s %(name)s :: %(message)s"
_configured: set[str] = set()


def get_logger(name: str, *, log_file: str | None = None) -> logging.Logger:
    logger = logging.getLogger(name)
    if name in _configured:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter(_FMT, datefmt="%Y-%m-%dT%H:%M:%S")
    # The format string appends 'Z', so the clock must be UTC. logging's default
    # converter is time.localtime, which labelled local time as UTC — a log line
    # from a crawl read hours older than it was.
    formatter.converter = time.gmtime

    # pythonw.exe (the Task Scheduler launcher) has no console streams.
    if sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        logger.addHandler(stream)

    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = Path(config.LOG_DIR) / (log_file or f"{name.split('.')[-1]}.log")
        file_handler = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # A read-only data dir must not stop an ingestion run.
        pass

    _configured.add(name)
    return logger
