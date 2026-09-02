from __future__ import annotations

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.logging_setup import get_logger

log = get_logger("detect.rekordbox")


def _import_pyrekordbox():
    """pyrekordbox has been mid-renaming its DB class (Rekordbox6Database -> MasterDatabase)
    and its models module path across recent versions — try both so this keeps working
    regardless of which release is installed. See ARCHITECTURE.md 1.1 "留意点"."""
    try:
        from pyrekordbox import MasterDatabase as DBClass
    except ImportError:
        from pyrekordbox import Rekordbox6Database as DBClass  # deprecated, older versions

    try:
        from pyrekordbox.masterdb import models
    except ImportError:
        from pyrekordbox.db6 import tables as models  # older versions

    return DBClass, models


class RekordboxHistoryDetector:
    """Primary detector.

    Polls rekordbox's own `master.db` (SQLCipher encrypted) via pyrekordbox and reads the
    auto-generated "History" playlist that rekordbox appends to whenever a track is played.
    The last track in the most recent History session is treated as "currently playing" (i.e.
    "last deck that started playback" heuristic — see ARCHITECTURE.md 1.1).

    Important limitation: rekordbox's History rows don't record *which deck* played a track,
    only the order tracks were started in. With 2 decks, if the DJ preps/starts the next track
    early (e.g. beatmatching by ear before raising the channel fader), that track's History row
    can become "more recent" than the deck that's actually still audible — so the automatic pick
    can end up on the wrong side. There is no reliable free way to read live channel-fader state
    for an internally-mixed HID controller like the DDJ-FLX4 (see ARCHITECTURE.md 1.1), so this
    is corrected manually: `recent_tracks` exposes the last 2 distinct tracks so the admin UI's
    crossfader control (server/web/routes_admin.py `/api/force_track`) can let the DJ pick which
    one is actually live.

    This never writes to the DB. The connection is dropped and re-opened on any error so that a
    rekordbox restart / DB file replace is picked up automatically.
    """

    def __init__(self, config: AppConfig):
        self._config = config
        self._db = None
        self._models = None
        self._last_song_key: tuple[int, int] | None = None  # (history_id, track_no)
        self._last_track: TrackInfo | None = None
        self._warned_once = False
        self.recent_tracks: list[TrackInfo] = []  # newest first, deduped by track
        # When rekordbox wrote the newest row, as the DB reports it. A consumer
        # starting mid-session needs this to tell "playing right now" from
        # "played hours ago"; the row itself looks identical either way.
        self.last_song_created_at: str | None = None

    def _ensure_db(self):
        if self._db is not None:
            return self._db
        db_class, models = _import_pyrekordbox()
        self._models = models

        kwargs = {}
        if self._config.rekordbox.db_path:
            kwargs["path"] = self._config.rekordbox.db_path
        self._db = db_class(**kwargs)
        log.info("rekordbox master.db connected")
        return self._db

    async def poll(self) -> TrackInfo | None:
        try:
            db = self._ensure_db()
            m = self._models

            history = db.get_history().order_by(m.DjmdHistory.DateCreated.desc()).first()
            if history is None or not history.Songs:
                return None

            songs = sorted(history.Songs, key=lambda s: s.TrackNo, reverse=True)
            self.recent_tracks = _dedup_recent_tracks(songs, limit=2)

            last_song = songs[0]
            self.last_song_created_at = getattr(last_song, "created_at", None)
            key = (history.ID, last_song.TrackNo)
            if key == self._last_song_key:
                return self._last_track

            track = _track_from_content(last_song.Content)
            if track is None:
                return None

            self._last_song_key = key
            self._last_track = track
            self._warned_once = False
            return track
        except Exception as exc:  # noqa: BLE001 - keep polling alive across transient errors
            if not self._warned_once:
                log.warning(
                    "rekordbox DB polling failed (%s). Will keep retrying silently. "
                    "Run scripts/dump_rekordbox_history.py to debug schema issues.",
                    exc,
                )
                self._warned_once = True
            self._db = None  # force reconnect next time
            return None


def _dedup_recent_tracks(songs_newest_first, limit: int) -> list[TrackInfo]:
    seen_content_ids: set = set()
    result: list[TrackInfo] = []
    for song in songs_newest_first:
        if song.ContentID in seen_content_ids:
            continue
        track = _track_from_content(song.Content)
        if track is None:
            continue
        seen_content_ids.add(song.ContentID)
        result.append(track)
        if len(result) >= limit:
            break
    return result


def _track_from_content(content) -> TrackInfo | None:
    if content is None:
        return None
    artist = _extract_artist(content)
    title = getattr(content, "Title", None) or "Unknown Title"
    return TrackInfo(artist=artist, title=title, source="rekordbox")


def _extract_artist(content) -> str:
    for attr in ("ArtistName",):
        value = getattr(content, attr, None)
        if value:
            return value
    artist_obj = getattr(content, "Artist", None)
    if artist_obj is not None:
        name = getattr(artist_obj, "Name", None)
        if name:
            return name
    return "Unknown Artist"
