"""Read Apple Music metadata already imported into the rekordbox collection."""

import asyncio
import logging
import re
import time
from pathlib import Path
from collections import Counter

from server.detection.rekordbox_history import _import_pyrekordbox
from server.matching.normalize import opaque_metadata, track_key


def read_apple_tracks() -> list[dict[str, str]]:
    from sqlalchemy import text

    db_class, _ = _import_pyrekordbox()
    db = db_class()
    try:
        db.session.execute(text("PRAGMA query_only=ON"))
        rows = db.session.execute(text("""
            SELECT a.Name, c.Title
            FROM djmdContent c LEFT JOIN djmdArtist a ON c.ArtistID = a.ID
            WHERE c.FolderPath LIKE 'apple-music:%'
              AND COALESCE(c.rb_local_deleted, 0) = 0
            ORDER BY c.created_at DESC, c.ID DESC
        """)).fetchall()
    finally:
        db.close()

    # Multiple collection entries may share one mapping. Never expose media
    # locations or account-specific identifiers to the browser.
    tracks = {}
    for artist, title in rows:
        artist, title = (artist or "").strip(), (title or "").strip()
        if title and not opaque_metadata(artist,title):
            tracks.setdefault(track_key(artist, title), {"artist": artist, "title": title})
    return list(tracks.values())


def analysis_index(*, include_spotify=False, spotify_ids=None):
    """Resolve analysis files relative to the active database, even on external drives."""
    from sqlalchemy import text

    db_class, _ = _import_pyrekordbox()
    db = db_class()
    try:
        db.session.execute(text("PRAGMA query_only=ON"))
        main = next(r[2] for r in db.session.execute(text("PRAGMA database_list")) if r[1] == "main")
        base = Path(main).parent / "share"
        rows = db.session.execute(text("""
            SELECT a.Name, c.Title, c.AnalysisDataPath,
                   c.FolderPath LIKE 'apple-music:%', c.FolderPath
            FROM djmdContent c LEFT JOIN djmdArtist a ON c.ArtistID = a.ID
            WHERE COALESCE(c.rb_local_deleted, 0)=0 AND (
                c.FolderPath LIKE 'apple-music:%' OR
                (:spotify AND (c.FolderPath LIKE 'spotify:%' OR
                               c.FolderPath LIKE 'https://open.spotify.com/track/%')))
        """ + (" ORDER BY c.updated_at DESC" if spotify_ids is not None else "")),
            {"spotify": include_spotify}).fetchall()
    finally:
        db.close()
    tracks = {}
    files = {}
    for artist, title, path, apple, location in rows:
        if not title or not title.strip() or opaque_metadata(artist,title):
            # Optional public IDs stay separate from displayable collection
            # rows and must never become track hints or outbound DJ packets.
            public = re.fullmatch(r"(?:spotify:track:|https://open\.spotify\.com/track/)([A-Za-z0-9]{22})",location or "")
            if not (include_spotify and spotify_ids is not None and public and path):
                continue
            key = "public:" + public[1]
        else:
            name = ((artist or "").strip(), title.strip())
            key = track_key(*name)
            if not apple:
                key = "spotify:" + key
            tracks[key] = name
        if not path or not path.startswith("/PIONEER/USBANLZ/"):
            continue
        rel = Path(path[1:])
        if ".." in rel.parts or ":" in path or rel.suffix.lower() != ".dat":
            continue
        if key.startswith("public:"):
            spotify_ids[key] = key[7:]
        for suffix in (".DAT", ".EXT", ".2EX"):
            files[(base / rel).with_suffix(suffix)] = key
    return tracks, files


class AppleAccess:
    """Hints only. An import, preview or library scan cannot own a deck."""

    def __init__(self, *, include_spotify=False, resolve_spotify=False):
        self.include_spotify = include_spotify
        self.resolve_spotify = include_spotify and resolve_spotify
        self.public_ids = {}
        self.spotify_candidates = ()
        self.tracks = None
        self.files = {}
        self.stamps = {}
        self.refresh_at = 0
        self.recent = {}

    def scan(self):
        now = time.monotonic()
        added = set()
        if now >= self.refresh_at:
            ids = {}
            tracks, files = analysis_index(include_spotify=self.include_spotify,
                                           spotify_ids=ids if self.resolve_spotify else None)
            if self.tracks is not None:
                added = tracks.keys() - self.tracks.keys()
                added.update(ids.keys() - self.public_ids.keys())
            if list(ids) != list(self.public_ids):
                self.public_ids = ids
                self.spotify_candidates = tuple(ids.values())[:2]
            self.tracks, self.files = tracks, files
            self.refresh_at = now + 1.5
        reads = Counter()
        written = set()
        stamps = {}
        for path, key in self.files.items():
            try:
                stat = path.stat()
            except OSError:
                continue
            stamp = (stat.st_atime_ns, stat.st_mtime_ns)
            stamps[path] = stamp
            previous = self.stamps.get(path)
            if previous is None:
                continue
            if stamp[1] != previous[1]:
                written.add(key)
            elif stamp[0] > previous[0]:
                reads[key] += 1
        self.stamps = stamps
        hits = added | {k for k, count in reads.items() if count >= 2 and k not in written}
        public_hits = hits & self.public_ids.keys()
        if public_hits:
            if len(public_hits) <= 2:
                recent = [self.public_ids[k] for k in public_hits]
                self.spotify_candidates = tuple(dict.fromkeys([*recent,*self.spotify_candidates]))[:2]
            hits -= public_hits
        if len(hits) != 1:
            return None
        key = next(iter(hits))
        if now - self.recent.get(key, -100) < 6:
            return None
        self.recent[key] = now
        service = "spotify" if self.include_spotify and key.startswith("spotify:") else "apple"
        return (*self.tracks[key], service + ("_import" if key in added else "_access"))

    async def run(self, notify):
        while True:
            try:
                hit = await asyncio.to_thread(self.scan)
                if hit:
                    artist, title, source = hit
                    await notify(artist, title, source=source)
                await asyncio.sleep(0.5)
            except Exception as exc:
                logging.getLogger("detect.apple").warning("Collection watcher: %s", type(exc).__name__)
                await asyncio.sleep(15)
