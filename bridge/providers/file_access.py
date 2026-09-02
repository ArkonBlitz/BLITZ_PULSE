from __future__ import annotations

import asyncio
import ntpath
import re
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from bridge.core.event_engine import SOURCE_LOAD
from bridge.load_watch import LoadWatcher, create_load_watchers, needs_roots, platform_supported
from bridge.providers.base import ProviderSink
from server.config import AppConfig
from server.detection.rekordbox_history import _import_pyrekordbox
from server.logging_setup import get_logger

log = get_logger("bridge.provider.file_access")

PROVIDER_NAME = "file_access"
# Things that are not a track whatever else says so. The macOS watcher reports
# every file rekordbox holds open — its databases, artwork and caches included —
# so there is something to reject there.
#
# Deliberately a deny list. It used to be an allow list of audio extensions,
# which silently dropped every format rekordbox plays that nobody had added:
# video tracks above all. Naming what a track *is* cannot be done from this
# side, and the library index already answers it.
NON_TRACK_SUFFIXES = {
    ".db", ".db-wal", ".db-shm", ".edb", ".sqlite", ".xml", ".json", ".log",
    ".txt", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",
}
# One open can be reported several times; ignore repeats of the same file. Two
# watchers run on Windows and report the same open at different moments — the
# notifier at once, the access-time poller on its next pass — and that gap was
# measured at 2.2s, just past the old two-second window.
REPEAT_SUPPRESSION_SECONDS = 5.0
ROOT_MIN_TRACKS = 20
ROOT_DEPTH = 3

_WINDOWS = sys.platform == "win32"
# Some rekordbox builds store the library path as a file URL rather than a plain
# path. Accepting both costs nothing and saves the provider from going silent on
# a machine that happens to write them that way.
_FILE_URL = re.compile(r"^file://(?:localhost)?")


def path_key(path: str | Path) -> str:
    """One dictionary key for a path, matching how the platform compares paths.

    Windows and macOS are both case-insensitive, so the case is folded on each;
    only the separator differs. Doing this in one place is what lets the
    database's stored paths and the watcher's reported paths meet.
    """
    text = str(path)
    if _FILE_URL.match(text):
        text = unquote(_FILE_URL.sub("", text))
    if _WINDOWS:
        return ntpath.normcase(text.replace("/", "\\"))
    return text.replace("\\", "/").casefold()


class FileAccessProvider:
    """Identity at load time, from the file system rather than the process.

    rekordbox opens the audio file when a track is *loaded*. The History
    database only records a *play*, about six seconds later, and seven routes
    through the process's own memory produced no load-time identity at all:
    names live in the library cache, deck state lives in the audio engine, and
    nothing joins them.

    The file system is outside that split, on both platforms — though they reach
    it differently: Windows is pushed the open by ``ReadDirectoryChangesW``,
    while macOS polls rekordbox's open-file table, because it has no access
    notification to be pushed. :mod:`bridge.load_watch` picks between them.

    Either way no process is opened, so no clean-room rule applies here, and
    there is no offset for a rekordbox update to move.

    It reports metadata only. Which deck the track landed on is decided by the
    engine, from the deck whose position reset.
    """

    name = PROVIDER_NAME

    def __init__(self, sink: ProviderSink, config: AppConfig, roots: list[str] | None = None):
        self._sink = sink
        self._config = config
        self._roots = [Path(root) for root in roots] if roots else []
        self._watchers: list[LoadWatcher] = []
        self._by_path: dict[str, tuple[str, str]] = {}
        self._recent: dict[str, float] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        if not platform_supported():
            log.info("load detection is not implemented for %s; skipping", sys.platform)
            return
        try:
            await asyncio.to_thread(self._load_index)
        except Exception as error:  # noqa: BLE001 - the bridge must still start
            log.warning("could not index the rekordbox library: %s", error)
            return
        if not self._by_path:
            log.info("library index is empty; file-access identity disabled")
            return
        roots = self._roots or self._derive_roots()
        if needs_roots() and not roots and not self._by_path:
            log.warning("could not work out where the library lives; load detection disabled")
            return
        for watcher in create_load_watchers(roots, self._on_access, list(self._by_path)):
            try:
                watcher.start()
            except OSError as error:
                log.warning("cannot watch %s: %s", watcher.description, error)
                continue
            self._watchers.append(watcher)
            log.info("watching %s for track loads", watcher.description)
        if not self._watchers:
            return
        self._connected = True
        # Metadata only, exactly like History: no deck, no PLAY, no MASTER.
        await self._sink.set_provider_connected(self.name, True, degraded=True)

    async def stop(self) -> None:
        for watcher in self._watchers:
            watcher.stop()
        self._watchers.clear()
        if self._connected:
            self._connected = False
            await self._sink.set_provider_connected(self.name, False)

    def _load_index(self) -> None:
        from sqlalchemy import text

        db_class, _models = _import_pyrekordbox()
        db = db_class()
        rows = db.session.execute(
            text(
                "SELECT c.FolderPath, c.Title, a.Name FROM djmdContent c "
                "LEFT JOIN djmdArtist a ON a.ID = c.ArtistID "
                "WHERE c.FolderPath IS NOT NULL"
            )
        ).fetchall()
        index: dict[str, tuple[str, str]] = {}
        for path, title, artist in rows:
            if not title:
                continue
            index[path_key(path)] = (artist or "Unknown Artist", title)
        self._by_path = index
        log.info("indexed %d library tracks by path", len(index))

    def _derive_roots(self) -> list[Path]:
        """Watch the folders the library actually lives in, not the whole disk."""
        separator = "\\" if _WINDOWS else "/"
        # A POSIX path starts with the separator, so splitting it yields an empty
        # first part: "/Users/me/Music" has to be cut one deeper than
        # "D:\Library\Music" to name the same amount of folder.
        depth = ROOT_DEPTH if _WINDOWS else ROOT_DEPTH + 1
        counter: Counter[str] = Counter()
        for key in self._by_path:
            parts = key.split(separator)
            if len(parts) > depth:
                counter[separator.join(parts[:depth])] += 1
        return [
            Path(root)
            for root, count in counter.most_common()
            if count >= ROOT_MIN_TRACKS and Path(root).is_dir()
        ]

    def _on_access(self, path: Path) -> None:
        # The library index decides what counts as a track. An allow list of
        # audio extensions used to gate this instead, and it silently dropped
        # every format rekordbox plays that nobody had thought to add.
        #
        # Observed 2026-09-02: a .mp4 in the library was loaded, played, and
        # named by History — so it appeared under 再生中 while its Deck card
        # stayed empty, because the load that would have attributed it to a deck
        # never got past this line.
        if path.suffix.lower() in NON_TRACK_SUFFIXES:
            return
        key = path_key(path)
        entry = self._by_path.get(key)
        if entry is None:
            return
        now = time.monotonic()
        if now - self._recent.get(key, 0.0) < REPEAT_SUPPRESSION_SECONDS:
            return
        self._recent[key] = now
        artist, title = entry
        # The file, not just the name. rekordbox opens an audio file for reasons
        # other than loading it onto a deck — previewing from the browser will
        # do it — and when a stray one lands between a real load and the MASTER
        # press it takes the deck. Knowing which file was touched, and when, is
        # what separates that from a fault in the detection.
        log.debug("access %s", key)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        # The watcher runs on its own thread; hand the event to the loop.
        asyncio.run_coroutine_threadsafe(self._publish(artist, title), loop)

    async def _publish(self, artist: str, title: str) -> None:
        log.info("[LOAD] %s - %s", artist, title)
        await self._sink.observe_provider_packet(self.name)
        # Marked as a load, not a History row: this arrives as the file opens,
        # so the deck that just reset owns it. History's six-second-late rule
        # would hand it to whichever deck is already playing.
        await self._sink.observe_history_track(artist, title, source=SOURCE_LOAD)
