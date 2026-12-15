"""Run the card API and page on localhost.

    .venv/Scripts/python.exe scripts/serve_api.py
    .venv/Scripts/python.exe scripts/serve_api.py --port 8010
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Serve the CardSignal card API and page")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    # Loopback only, always: this serves the local catalogue, not the network.
    uvicorn.run("services.api.main:app", host="127.0.0.1", port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
