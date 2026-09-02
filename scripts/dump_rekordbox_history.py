"""Debug helper: dumps the most recent rekordbox History entries.

Run this if BLITZ PULSE can't detect the currently playing track. It exercises the exact same
pyrekordbox query used by server/detection/rekordbox_history.py, prints the raw rows, and
reports a clear error if the schema/API doesn't match what's expected (e.g. after a pyrekordbox
or rekordbox update) — see ARCHITECTURE.md 1.1 "留意点".

Usage (from the repo root, with the venv active):
    python scripts/dump_rekordbox_history.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    from server.detection.rekordbox_history import _import_pyrekordbox

    db_class, models = _import_pyrekordbox()
    print(f"Using {db_class.__module__}.{db_class.__name__}")
    print("Connecting to rekordbox master.db ...")
    db = db_class()
    print("Connected.\n")

    histories = list(db.get_history().order_by(models.DjmdHistory.DateCreated.desc()).limit(3))
    if not histories:
        print("No History sessions found. Play a track in rekordbox first, then re-run this script.")
        return

    for history in histories:
        print(f"History session: {history.Name!r} (ID={history.ID}, DateCreated={history.DateCreated})")
        songs = sorted(history.Songs, key=lambda s: s.TrackNo)
        for song in songs:
            content = song.Content
            title = getattr(content, "Title", None) if content else None
            artist_obj = getattr(content, "Artist", None) if content else None
            artist = getattr(artist_obj, "Name", None) if artist_obj else None
            print(f"    TrackNo={song.TrackNo} -> {artist!r} - {title!r}")
        print()


if __name__ == "__main__":
    main()
