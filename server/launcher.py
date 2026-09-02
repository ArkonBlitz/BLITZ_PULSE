from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from bridge.parent_watch import PARENT_PID_VAR
from server.config import load_config
from server.logging_setup import get_logger
from server.main import main as run_server

log = get_logger("launcher")

_ROOT = Path(__file__).resolve().parents[1]
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}

# How long to wait for a replaced bridge to let go of its port.
PORT_RELEASE_SECONDS = 5.0


def bridge_command() -> list[str]:
    """Start the Bridge from source or re-enter the portable executable."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--bridge"]
    return [sys.executable, "-m", "bridge"]


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def newest_source_change() -> float:
    """When the code on disk was last edited."""
    newest = 0.0
    for package in ("bridge", "server"):
        for path in (_ROOT / package).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            try:
                newest = max(newest, path.stat().st_mtime)
            except OSError:
                continue
    return newest


def _running_bridge(host: str, port: int) -> dict | None:
    try:
        with urllib.request.urlopen(
            f"http://{host}:{port}/api/process", timeout=1.0
        ) as response:
            payload = json.load(response)
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
    if not isinstance(payload, dict) or "pid" not in payload:
        return None
    return payload


def replace_stale_bridge(host: str, port: int) -> bool:
    """Stop a bridge that is older than the code, so a fresh one can start.

    Closing the console window runs no cleanup, so the bridge subprocess
    survives its parent and keeps the port. The next launch then finds the port
    taken and simply uses it — which silently runs the previous build. That is
    invisible from the outside: the app starts, the pages load, and only the
    behaviour is a version behind.

    Only a bridge that started before the newest source edit is replaced, and
    only on this machine. A bridge running the same code is left alone, so
    starting the bridge by hand during development still works.
    """
    if host not in _LOOPBACK:
        return False
    info = _running_bridge(host, port)
    if info is None:
        # Something else holds the port, or it is not answering. Not ours to end.
        return False
    started_at = float(info.get("started_at") or 0.0)
    if started_at >= newest_source_change():
        return False
    pid = int(info["pid"])
    log.info("a bridge from an earlier build still holds port %d; replacing it", port)
    try:
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError) as error:
        log.warning("could not stop the old bridge (pid %d): %s", pid, error)
        return False
    deadline = time.monotonic() + PORT_RELEASE_SECONDS
    while time.monotonic() < deadline:
        if not _port_open(host, port):
            return True
        time.sleep(0.1)
    log.warning("the old bridge did not release port %d; continuing anyway", port)
    return False


def main() -> None:
    config = load_config()
    host, port = config.bridge.host, config.bridge.port
    replace_stale_bridge(host, port)
    bridge_process: subprocess.Popen | None = None
    if not _port_open(host, port):
        # The bridge watches this pid and ends itself when we do, so it cannot
        # be left holding the port by a closed window or an interrupted batch.
        bridge_process = subprocess.Popen(
            bridge_command(),
            env={**os.environ, PARENT_PID_VAR: str(os.getpid())},
        )
        # Do not block startup waiting for rekordbox; only give the HTTP service a
        # brief chance to bind before BLITZ PULSE's reconnecting client starts.
        time.sleep(0.35)
    try:
        run_server()
    except KeyboardInterrupt:
        # Ctrl+C is how this is meant to be stopped. Say so, rather than ending
        # on a traceback that reads like a crash.
        log.info("stopping BLITZ PULSE")
    finally:
        if bridge_process is not None and bridge_process.poll() is None:
            bridge_process.terminate()
            try:
                bridge_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                bridge_process.kill()


if __name__ == "__main__":
    main()
