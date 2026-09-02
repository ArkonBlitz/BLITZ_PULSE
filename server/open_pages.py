"""Open the pages a set needs, once they are actually answering.

Two addresses are needed before anything can be done: the admin page, and the
Bridge diagnostic page that says whether rekordbox has been found. They were
printed to a console that is behind the OBS window by the time it matters.

Opened only when the port accepts a connection. Opening on a timer instead
lands on "接続できません" often enough to be worse than not opening at all — the
bridge in particular is a separate process that binds a moment after this one.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
import webbrowser

from server.logging_setup import get_logger

log = get_logger("open_pages")

# How long to keep waiting for a port before giving up on its page. The bridge
# takes a moment to bind; if it never does, BLITZ PULSE still runs on the
# History database, so a missing diagnostic tab is not worth blocking on.
WAIT_SECONDS = 20.0
POLL_SECONDS = 0.2


def _accepting(host: str, port: int) -> bool:
    target = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    try:
        with socket.create_connection((target, port), timeout=0.25):
            return True
    except OSError:
        return False


def _wait_for(host: str, port: int) -> bool:
    """Each page gets its own budget: a slow bridge must not cost the admin page
    its chance to open, and vice versa."""
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if _accepting(host, port):
            return True
        time.sleep(POLL_SECONDS)
    return False


def open_url(url: str) -> None:
    """Hand a URL to the browser the way the logged-in user would.

    BLITZ PULSE runs elevated so it can read rekordbox's memory. A browser
    started directly from here would inherit that, which means a second Chrome
    running as administrator, separate from the one the DJ already has open —
    different profile, different windows, and on many machines Chrome simply
    declines. ``explorer.exe`` is already running as the user, so passing the
    URL through it opens the DJ's own browser at their own integrity level.
    """
    if sys.platform == "win32":
        try:
            subprocess.Popen(
                ["explorer.exe", url],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return
        except OSError as error:  # noqa: BLE001 - fall back rather than fail
            log.warning("could not open %s through explorer: %s", url, error)
    try:
        webbrowser.open(url)
    except Exception as error:  # noqa: BLE001 - opening a page is never fatal
        log.warning("could not open %s: %s", url, error)


def open_pages(config) -> None:
    """Wait for each page to answer, then open it. Runs on its own thread."""
    pages = (
        ("管理画面", config.server.host, config.server.port, "/admin"),
        ("Bridge診断画面", config.bridge.host, config.bridge.port, "/"),
    )
    for name, host, port, path in pages:
        if not _wait_for(host, port):
            log.info("%s は応答しなかったので開きません (%s:%d)", name, host, port)
            continue
        shown = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        open_url(f"http://{shown}:{port}{path}")


def open_pages_in_background(config) -> threading.Thread | None:
    """Start the wait-and-open on a daemon thread, if it is wanted at all."""
    if not getattr(config.server, "open_browser", True):
        return None
    thread = threading.Thread(target=open_pages, args=(config,), daemon=True)
    thread.start()
    return thread
