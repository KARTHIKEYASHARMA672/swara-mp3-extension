"""Headless-safe launcher for the SwaraMP3 FastAPI bridge (safe under pythonw.exe)."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import uvicorn

SERVER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SERVER_DIR.parent
LOG_PATH = SERVER_DIR / "bridge.log"
PID_PATH = SERVER_DIR / ".bridge.pid"


def _ensure_stdio() -> None:
    """Ensure sys.stdout/sys.stderr are valid writable streams under pythonw.exe."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_file = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


def main() -> None:
    _ensure_stdio()
    PID_PATH.write_text(f"{os.getpid()}\n", encoding="utf-8")
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    uvicorn.run(
        "server.app:app",
        host="127.0.0.1",
        port=18765,
        log_level="warning",
        log_config=None,
    )


if __name__ == "__main__":
    main()
