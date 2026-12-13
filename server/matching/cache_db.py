from __future__ import annotations

from datetime import datetime, timezone

import aiosqlite

from server.config import AppConfig
from server.logging_setup import get_logger
from server.matching.normalize import normalize

log = get_logger("match.cache")

# Metadata only — no YouTube stream URLs, no downloaded/cached video files (see ARCHITECTURE.md
# "YouTubeキャッシュ仕様"). Only IDs and verification bookkeeping are persisted.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  normalized_artist TEXT NOT NULL,
  normalized_title TEXT NOT NULL,
  display_artist TEXT,
  display_title TEXT,
  source_type TEXT,                 -- 'local' | 'youtube' | 'fallback'
  local_path TEXT,
  youtube_video_id TEXT,
  youtube_title TEXT,
  youtube_channel_id TEXT,
  youtube_channel_name TEXT,
  youtube_embeddable INTEGER,
  youtube_last_verified TEXT,
  mapping_source TEXT,              -- 'auto_cache' | 'manual_mapping'
  manual_override INTEGER DEFAULT 0,
  last_used TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(normalized_artist, normalized_title)
);
"""


class CacheDB:
    def __init__(self, config: AppConfig):
        self._path = config.resolve_path(config.cache.db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)

    async def init(self) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(_SCHEMA)
            await db.commit()

    async def get(self, artist: str, title: str) -> dict | None:
        na, nt = normalize(artist), normalize(title)
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM tracks WHERE normalized_artist = ? AND normalized_title = ?",
                (na, nt),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            await db.execute(
                "UPDATE tracks SET last_used = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), row["id"]),
            )
            await db.commit()
            return dict(row)

    async def upsert_local(self, artist: str, title: str, local_path: str) -> None:
        await self._upsert(artist, title, source_type="local", local_path=local_path)

    async def upsert_youtube(
        self,
        artist: str,
        title: str,
        video_id: str,
        yt_title: str | None = None,
        channel_id: str | None = None,
        channel_name: str | None = None,
        embeddable: bool | None = True,
        mapping_source: str = "auto_cache",
        manual_override: bool = False,
    ) -> None:
        await self._upsert(
            artist, title, source_type="niconico" if video_id.startswith("nico:") else "youtube",
            youtube_video_id=video_id, youtube_title=yt_title,
            youtube_channel_id=channel_id, youtube_channel_name=channel_name,
            youtube_embeddable=embeddable, verified_now=True,
            mapping_source=mapping_source, manual_override=manual_override,
        )

    async def mark_verified(self, artist: str, title: str, embeddable: bool) -> None:
        na, nt = normalize(artist), normalize(title)
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """UPDATE tracks SET youtube_embeddable = ?, youtube_last_verified = ?,
                   updated_at = ? WHERE normalized_artist = ? AND normalized_title = ?""",
                (int(embeddable), now, now, na, nt),
            )
            await db.commit()

    async def invalidate(self, artist: str, title: str) -> None:
        na, nt = normalize(artist), normalize(title)
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "DELETE FROM tracks WHERE normalized_artist = ? AND normalized_title = ? "
                "AND manual_override = 0",
                (na, nt),
            )
            await db.commit()
        log.info("cache invalidated: %s - %s", artist, title)

    async def _upsert(
        self,
        artist: str,
        title: str,
        source_type: str,
        local_path: str | None = None,
        youtube_video_id: str | None = None,
        youtube_title: str | None = None,
        youtube_channel_id: str | None = None,
        youtube_channel_name: str | None = None,
        youtube_embeddable: bool | None = None,
        verified_now: bool = False,
        mapping_source: str = "auto_cache",
        manual_override: bool = False,
    ) -> None:
        na, nt = normalize(artist), normalize(title)
        now = datetime.now(timezone.utc).isoformat()
        verified_at = now if verified_now else None
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO tracks (
                    normalized_artist, normalized_title, display_artist, display_title,
                    source_type, local_path, youtube_video_id, youtube_title,
                    youtube_channel_id, youtube_channel_name, youtube_embeddable,
                    youtube_last_verified, mapping_source, manual_override,
                    last_used, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(normalized_artist, normalized_title) DO UPDATE SET
                    display_artist=excluded.display_artist,
                    display_title=excluded.display_title,
                    source_type=excluded.source_type,
                    local_path=excluded.local_path,
                    youtube_video_id=excluded.youtube_video_id,
                    youtube_title=excluded.youtube_title,
                    youtube_channel_id=excluded.youtube_channel_id,
                    youtube_channel_name=excluded.youtube_channel_name,
                    youtube_embeddable=excluded.youtube_embeddable,
                    youtube_last_verified=COALESCE(excluded.youtube_last_verified, tracks.youtube_last_verified),
                    mapping_source=excluded.mapping_source,
                    manual_override=excluded.manual_override,
                    last_used=excluded.last_used,
                    updated_at=excluded.updated_at
                """,
                (
                    na, nt, artist, title, source_type, local_path, youtube_video_id,
                    youtube_title, youtube_channel_id, youtube_channel_name,
                    None if youtube_embeddable is None else int(youtube_embeddable),
                    verified_at, mapping_source, int(manual_override), now, now, now,
                ),
            )
            await db.commit()
        log.info("cache upsert: %s - %s -> %s", artist, title, source_type)
