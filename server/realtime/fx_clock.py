"""An optional transport clock. Never block deck detection or read audio files."""
import asyncio
import json
import time
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import websockets

from server.detection.rekordbox_history import _import_pyrekordbox
from server.logging_setup import get_logger

log = get_logger("realtime.fx_clock")


@dataclass(frozen=True)
class Timing:
    bpm: float
    times: tuple = ()
    offset: int = 0

    def beat(self, position):
        if not self.times:
            return position * self.bpm / 60, self.bpm
        i = max(0, min(len(self.times) - 2, bisect_right(self.times, position) - 1))
        step = self.times[i + 1] - self.times[i]
        return i + self.offset + (position - self.times[i]) / step, 60 / step


@lru_cache(maxsize=64)
def lookup(artist, title):
    from sqlalchemy import text

    db = _import_pyrekordbox()[0]()
    try:
        db.session.execute(text("PRAGMA query_only=ON"))
        main = next(r[2] for r in db.session.execute(text("PRAGMA database_list")) if r[1] == "main")
        rows = db.session.execute(text("""
            SELECT c.BPM, c.AnalysisDataPath, c.FolderPath LIKE 'apple-music:%'
            FROM djmdContent c LEFT JOIN djmdArtist a ON c.ArtistID=a.ID
            WHERE c.Title = :title COLLATE NOCASE AND COALESCE(a.Name,'') = :artist COLLATE NOCASE
              AND COALESCE(c.rb_local_deleted,0)=0 AND c.BPM BETWEEN 4000 AND 30000
        """), {"title": title, "artist": artist}).fetchall()
    finally:
        db.close()
    if len({r[0] for r in rows}) != 1:
        return None
    bpm, path, apple = rows[0]
    base = Timing(bpm / 100)
    # Apple LOAD detection watches access times on its analysis files.
    # Opening those would look like a user action. Never touch them here.
    if (apple or len(rows) != 1 or not path or not path.startswith("/PIONEER/USBANLZ/")
            or ":" in path or ".." in Path(path).parts or not path.lower().endswith(".dat")):
        return base
    try:
        from pyrekordbox.anlz.file import AnlzFile
        root = (Path(main).parent / "share").resolve()
        target = (root / path[1:]).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return base
        beats, _, times = AnlzFile.parse_file(target).get("PQTZ")
        if (len(times) >= 2 and 1 <= beats[0] <= 4
                and all(0.19 <= b - a <= 1.51 for a, b in zip(times, times[1:]))):
            return Timing(base.bpm, tuple(map(float, times)), int(beats[0]) - 1)
    except Exception:
        pass  # A missing or unsupported analysis file still has a usable collection tempo.
    return base


class Clock:
    def __init__(self):
        self.previous = None
        self.speed = 1.0

    def sample(self, row, timing):
        if not row or not timing:
            self.previous = None
            return {"type": "fx_clock", "bpm": None}
        key = (row["deck"], row["artist"], row["title"])
        pos, now = row["position"], row["time"]
        if self.previous and self.previous[0] == key:
            dt = now - self.previous[2]
            speed = (pos - self.previous[1]) / dt if 0.08 < dt < 0.7 else 0
            self.speed = .65 * self.speed + .35 * speed if .5 <= speed <= 1.5 else 1.0
        else:
            self.speed = 1.0
        self.previous = key, pos, now
        beat, tempo = timing.beat(pos)
        return {"type": "fx_clock", "beat": beat, "bpm": tempo * self.speed,
                "at": round(now * 1000), "grid": bool(timing.times), "deck": row["deck"]}


async def run_fx_clock(state, url):
    def enabled():
        return state.live_fx.get("sync") == "deck" and state.link_connected

    warned = False
    while True:
        if not enabled():
            await asyncio.sleep(.25)
            continue
        try:
            async with websockets.connect(url.rstrip("/") + "/fx", open_timeout=2, close_timeout=1) as ws:
                clock = Clock()
                current = timing = None
                while enabled():
                    row = json.loads(await asyncio.wait_for(ws.recv(), 1.5))
                    if not enabled():
                        break
                    if row:
                        key = row["artist"], row["title"]
                        if key != current:
                            timing = await asyncio.to_thread(lookup, *key)
                            current = key
                        if time.time() - row["time"] > .7:
                            continue
                    if enabled():
                        await state.broadcast(clock.sample(row, timing))
                        warned = False
        except Exception as error:
            if not warned:
                log.warning("FX clock unavailable (%s); retrying", type(error).__name__)
                warned = True
            # Older bridges do not have a clock. The output expires stale samples.
            await asyncio.sleep(2)
