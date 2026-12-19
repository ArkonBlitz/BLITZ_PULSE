from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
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


class BridgeSupervisor:
    """Restart a missing local Bridge without disturbing an existing listener."""

    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self.child: subprocess.Popen | None = None
        self.stopping = threading.Event()
        self.worker = threading.Thread(target=self._watch, name="bridge-watch", daemon=True)
        self.started_at = 0.0
        self.delay = 1.0

    def check(self) -> float:
        if self.stopping.is_set():
            return 1.0
        if self.child is not None:
            code = self.child.poll()
            if code is None:
                return 1.0
            self.child = None
            if time.monotonic() - self.started_at >= 60:
                self.delay = 1.0
            log.warning("Bridge exited (code %s). Checking again in %gs", code, self.delay)
            wait = self.delay
            self.delay = min(30.0, wait * 2)
            return wait
        if _port_open(self.host, self.port) or self.stopping.is_set():
            return 2.0
        try:
            self.child = subprocess.Popen(
                bridge_command(),
                env={**os.environ, PARENT_PID_VAR: str(os.getpid())},
            )
        except OSError as error:
            log.warning("Cannot start Bridge: %s. Retrying in 10s", error)
            return 10.0
        self.started_at = time.monotonic()
        log.info("Started local Bridge (pid %s)", self.child.pid)
        return 1.0

    def _watch(self) -> None:
        while not self.stopping.is_set():
            wait = self.check()
            if self.host not in _LOOPBACK or self.stopping.wait(wait):
                return

    def close(self) -> None:
        self.stopping.set()
        self.worker.join()
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()


def main() -> None:
    config = load_config()
    host, port = config.bridge.host, config.bridge.port
    replace_stale_bridge(host, port)
    supervisor = BridgeSupervisor(host, port)
    supervisor.worker.start()
    try:
        run_server()
    except KeyboardInterrupt:
        log.info("stopping BLITZ PULSE")
    finally:
        supervisor.close()


if __name__ == "__main__":
    main()
