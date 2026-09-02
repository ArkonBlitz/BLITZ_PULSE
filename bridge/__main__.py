from __future__ import annotations

import argparse

import uvicorn

from bridge.app import build_bridge_app
from bridge.parent_watch import exit_when_parent_does
from server.config import load_config
from server.logging_setup import setup_logging


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone Rekordbox Bridge")
    parser.add_argument("--mock", action="store_true", help="use the fake provider")
    parser.add_argument("--host", help="override bridge listen host")
    parser.add_argument("--port", type=int, help="override bridge listen port")
    args = parser.parse_args()

    config = load_config()
    setup_logging(config)
    # Started by the launcher: do not outlive it. A bridge left holding the port
    # is adopted by the next launch, which then runs whatever build it happens
    # to be — invisibly.
    exit_when_parent_does()
    app = build_bridge_app(config, mock=args.mock)
    uvicorn.run(
        app,
        host=args.host or config.bridge.host,
        port=args.port or config.bridge.port,
        log_config=None,
    )


if __name__ == "__main__":
    main()

