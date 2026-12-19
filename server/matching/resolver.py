from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import quote

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.logging_setup import get_logger
from server.matching.blacklist import Blacklist
from server.matching.cache_db import CacheDB
from server.matching.local_videos import LocalVideoIndex
from server.matching.mapping_store import MappingStore
from server.matching.youtube_api import YoutubeApiClient, YoutubeApiError, is_playable
from server.matching.youtube_search import SearchUnavailable, matches_track, search_candidates
from server.matching.normalize import track_key
from server.matching import niconico
from server.models import Candidate, VideoSource

log = get_logger("match.resolver")

OnInvalidated = Callable[[TrackInfo], Awaitable[None]]


class Resolver:
    """Priority chain (ARCHITECTURE.md 3):
    manual mapping.json > local videos > SQLite cache > fallback.

    YouTube search for an unseen track is manual by default. force_search() and
    the mapping UI still use the official API, but resolve() does not guess a
    new video unless youtube.auto_search_enabled is explicitly enabled.

    YouTube playback never touches a video file or stream URL server-side — only the video_id
    metadata is resolved here; actual playback happens client-side via the official IFrame
    Player API (see server/web/static/output.js).
    """

    def __init__(
        self,
        config: AppConfig,
        mapping: MappingStore,
        local_index: LocalVideoIndex,
        cache: CacheDB,
        blacklist: Blacklist,
        youtube_client: YoutubeApiClient,
        on_invalidated: OnInvalidated | None = None,
    ):
        self._config = config
        self._mapping = mapping
        self._local_index = local_index
        self._cache = cache
        self._blacklist = blacklist
        self._client = youtube_client
        self._on_invalidated = on_invalidated
        self._bg_tasks: set[asyncio.Task] = set()
        self._fallback_idx = 0
        self._recent_candidates: dict[str, list[Candidate]] = {}
        self.last_lookup_source = "none"  # manual_mapping|local_video|cache|youtube_search|fallback

    def _output_rejected(self, video_id: str) -> bool:
        check = getattr(self._client, "output_rejected", None)
        return bool(check and check(video_id))

    def _pick(self, track: TrackInfo, candidates: list[Candidate]) -> Candidate | None:
        key = track_key(track.artist, track.title)
        self._recent_candidates[key] = candidates
        if len(self._recent_candidates) > 64:
            self._recent_candidates.pop(next(iter(self._recent_candidates)))
        return next((c for c in candidates if c.embeddable is True
                     and c.score >= self._config.youtube.auto_accept_score_threshold
                     and matches_track(track.artist, track.title, c)
                     and not self._output_rejected(c.video_id)), None)

    def after_nico_error(self, artist, title, candidates):
        # Only reuse a verified match from the same track. Never run a second search.
        cfg = self._config.youtube
        if cfg.enabled and cfg.auto_search_enabled:
            for c in candidates:
                if (not c.video_id.startswith("nico:") and c.embeddable is True
                        and c.score >= cfg.auto_accept_score_threshold
                        and matches_track(artist, title, c)
                        and not self._output_rejected(c.video_id)
                        and not self._blacklist.is_blocked(c.video_id, c.channel_id)):
                    return self._youtube_source(c.video_id, c.title, c.channel)
        return self.fallback_source()

    def local_source(self, path: Path) -> VideoSource:
        rel = path.relative_to(self._config.resolve_path(self._config.local_video.directory))
        return VideoSource(kind="local", play_url=f"/media/local/{quote(rel.as_posix())}", label=path.name)

    def _youtube_source(self, video_id: str, label: str, channel_name: str | None = None) -> VideoSource:
        return VideoSource(kind="niconico" if video_id.startswith("nico:") else "youtube", video_id=video_id, label=label, channel_name=channel_name)

    def fallback_source(self) -> VideoSource:
        directory = self._config.fallback.directory
        if directory:
            folder = self._config.resolve_path(directory)
            files = sorted(p for p in folder.glob("*") if p.is_file()) if folder.exists() else []
            if files:
                mode = self._config.fallback.mode
                if mode == "random":
                    chosen = random.choice(files)
                else:
                    chosen = files[self._fallback_idx % len(files)]
                    self._fallback_idx += 1
                rel = chosen.relative_to(folder)
                return VideoSource(kind="fallback", play_url=f"/media/fallback_dir/{quote(rel.as_posix())}", label=chosen.name)
        return VideoSource(kind="fallback", play_url="/media/fallback.mp4", label="fallback")

    def _nico_enabled(self):
        return getattr(self._config.youtube, "niconico_enabled", False)

    async def _search(self, artist, title, force=False):
        cfg = self._config.youtube
        yt = asyncio.to_thread(search_candidates, self._config, artist, title, self._blacklist,
                               self._client) if (force or cfg.auto_search_enabled) and cfg.enabled and self._client.available else None
        nico = asyncio.to_thread(niconico.search, artist, title, self._blacklist,
                                 self._client) if self._nico_enabled() else None
        hits = await niconico.combined(yt, nico)
        return [c for c in hits if force or (self._nico_enabled() if c.video_id.startswith("nico:")
                                             else cfg.auto_search_enabled)]

    async def resolve(self, track: TrackInfo) -> tuple[VideoSource, list[Candidate]]:
        artist, title = track.artist, track.title

        mapped = self._mapping.get(artist, title)
        if mapped:
            log.info("Manual Mapping: HIT (%s)", mapped.get("type"))
            if mapped["type"] == "local":
                path = self._config.resolve_path(
                    f"{self._config.local_video.directory}/{mapped['path']}"
                )
                if path.exists():
                    self.last_lookup_source = "manual_mapping"
                    return self.local_source(path), []
                log.warning("mapped local file missing: %s", path)
            elif mapped["type"] == "niconico":
                vid = mapped["video_id"]
                if niconico.extract(vid) == vid and not self._output_rejected(vid):
                    self.last_lookup_source = "manual_mapping"
                    return self._youtube_source(vid, f"{artist} - {title}"), []
            elif mapped["type"] == "youtube":
                video_id = mapped["video_id"]
                if not self._output_rejected(video_id) and await self._quick_check_playable(video_id):
                    self.last_lookup_source = "manual_mapping"
                    return self._youtube_source(video_id, f"{artist} - {title}"), []
                log.warning("Manual Mapping invalid: video_id=%s is no longer playable", video_id)
                # fall through to the rest of the chain instead of trusting a broken mapping
        else:
            log.info("Manual Mapping: MISS")

        local_path = self._local_index.find(artist, title)
        if local_path:
            log.info("Local Video: HIT (%s)", local_path.name)
            await self._cache.upsert_local(artist, title, str(local_path))
            self.last_lookup_source = "local_video"
            return self.local_source(local_path), []
        log.info("Local Video: MISS")

        cached = await self._cache.get(artist, title)
        if cached:
            log.info("Cache: HIT (%s)", cached["source_type"])
            if cached["source_type"] == "local" and cached["local_path"]:
                p = Path(cached["local_path"])
                # Cache rows survive a change of the configured video folder.
                # Only paths still served by /media/local are eligible.
                directory = self._config.resolve_path(self._config.local_video.directory)
                if (p.is_relative_to(directory) and p.is_file()
                        and p.resolve().is_relative_to(directory.resolve())):
                    self.last_lookup_source = "cache"
                    return self.local_source(p), []
            elif (cached["source_type"] in ("youtube", "niconico") and cached["youtube_video_id"]
                  and (cached["source_type"] != "niconico" or self._nico_enabled()
                       or cached.get("manual_override"))
                  and not self._output_rejected(cached["youtube_video_id"])):
                video_id = cached["youtube_video_id"]
                source = self._youtube_source(
                    video_id, cached.get("youtube_title") or f"{artist} - {title}",
                    cached.get("youtube_channel_name"),
                )
                if cached["source_type"] == "youtube" and self._is_stale(cached.get("youtube_last_verified")):
                    self._spawn_bg(self._background_reverify(track, video_id))
                self.last_lookup_source = "cache"
                return source, self._recent_candidates.get(track_key(artist, title), [])
        else:
            log.info("Cache: MISS")

        if not self._config.youtube.auto_search_enabled and not self._nico_enabled():
            # Live playback is mapping-led. Existing cache entries remain useful,
            # but a previously unseen track must be chosen by the DJ through
            # force_search() or the mapping UI rather than guessed automatically.
            self.last_lookup_source = "manual_only"
            return self.fallback_source(), []

        if not self._nico_enabled() and (not self._config.youtube.enabled or not self._client.available):
            self.last_lookup_source = "fallback"
            return self.fallback_source(), []

        try:
            candidates = await self._search(artist, title)
        except SearchUnavailable as exc:
            # The question was never asked. Fall back for now so something plays,
            # but say so, because this one is worth asking again — unlike "no
            # match", which is an answer and would only waste quota to repeat.
            log.warning("youtube search unavailable (%s); will try this track again", exc)
            self.last_lookup_source = "unavailable"
            return self.fallback_source(), []

        if not self._config.youtube.auto_search_enabled and not self._nico_enabled():
            return self.fallback_source(), candidates
        if not candidates:
            log.warning("no YouTube candidates found, using fallback")
            self.last_lookup_source = "fallback"
            return self.fallback_source(), []

        top = self._pick(track, candidates)
        if top is not None:
            log.info("Embedded Playback Verified: %s (score=%.1f)", top.video_id, top.score)
            source = self._youtube_source(top.video_id, top.title, top.channel)
            await self._cache.upsert_youtube(
                artist, title, top.video_id, top.title, top.channel_id, top.channel,
                embeddable=True,
            )
            self.last_lookup_source = source.kind + "_search"
            return source, candidates

        log.info("No verified track match, using fallback pending review")
        self.last_lookup_source = "fallback"
        return self.fallback_source(), candidates

    async def force_search(self, track: TrackInfo) -> tuple[VideoSource, list[Candidate]]:
        """Explicit "re-search" from the admin UI: bypasses mapping/local/cache and always hits
        the YouTube Data API fresh (still respects the search rate limit inside the client)."""
        if not self._nico_enabled() and (not self._config.youtube.enabled or not self._client.available):
            return self.fallback_source(), []

        candidates = await self._search(track.artist, track.title, force=True)
        if not candidates:
            return self.fallback_source(), []

        top = self._pick(track, candidates)
        if top is not None:
            source = self._youtube_source(top.video_id, top.title, top.channel)
            await self._cache.upsert_youtube(
                track.artist, track.title, top.video_id, top.title, top.channel_id, top.channel,
                embeddable=True,
            )
            return source, candidates
        return self.fallback_source(), candidates

    async def confirm_choice(self, track: TrackInfo, candidate: Candidate, save_mapping: bool) -> VideoSource:
        await self._cache.upsert_youtube(
            track.artist, track.title, candidate.video_id, candidate.title,
            candidate.channel_id, candidate.channel, embeddable=True,
            mapping_source="manual_mapping" if save_mapping else "auto_cache",
            manual_override=save_mapping,
        )
        if save_mapping:
            self._mapping.set(
                track.artist, track.title, {"type": "niconico" if candidate.video_id.startswith("nico:") else "youtube", "video_id": candidate.video_id}
            )
        return self._youtube_source(candidate.video_id, candidate.title, candidate.channel)

    async def _quick_check_playable(self, video_id: str) -> bool:
        try:
            status = await asyncio.to_thread(self._client.verify, [video_id])
        except YoutubeApiError as exc:
            log.warning("could not verify manual mapping %s (%s), trusting it", video_id, exc)
            return True  # don't break DJ flow over a transient API error
        info = status.get(video_id)
        if info is None:
            return not self._client.available  # A successful API lookup omitted this id.
        return is_playable(info)

    def _is_stale(self, last_verified: str | None) -> bool:
        if not last_verified:
            return True
        try:
            verified_at = datetime.fromisoformat(last_verified)
        except ValueError:
            return True
        age_days = (datetime.now(timezone.utc) - verified_at).total_seconds() / 86400
        return age_days > self._config.youtube.verification_ttl_days

    def _spawn_bg(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _background_reverify(self, track: TrackInfo, video_id: str) -> None:
        try:
            status = await asyncio.to_thread(self._client.verify, [video_id])
        except YoutubeApiError as exc:
            log.warning("background re-verification failed for %s: %s", video_id, exc)
            return
        info = status.get(video_id)
        if info is None:
            return
        embeddable = is_playable(info)
        await self._cache.mark_verified(track.artist, track.title, embeddable)
        if embeddable:
            log.info("background re-verification OK: %s", video_id)
            return
        log.warning("background re-verification FAILED, invalidating cache: %s", video_id)
        await self._cache.invalidate(track.artist, track.title)
        if self._on_invalidated:
            await self._on_invalidated(track)
