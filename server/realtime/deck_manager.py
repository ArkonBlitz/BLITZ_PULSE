from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.logging_setup import get_logger
from server.matching.normalize import track_key
from server.matching.resolver import Resolver
from server.models import Candidate, VideoSource
from server.nowplaying_writer import NowPlayingWriter
from server.state import AppState

log = get_logger("realtime.decks")

# How a track whose search was refused gets picked up again. Spaced well past
# the client's own cooldown so the retries queue behind real work rather than
# competing with it, and bounded so a key that is out of quota for the night
# does not keep asking until morning.
#
# Measured 2026-08-31: a 429 spell lasted about twenty minutes and cleared on
# the fourth attempt — the last one there was. Long enough to cover that with
# room to spare, since a track sitting on a deck for half an hour is a track
# the DJ still intends to play.
SEARCH_RETRY_SECONDS = 45.0
SEARCH_RETRY_ATTEMPTS = 40

# The key the idle fallback is shown under. Distinct from any track key, so a
# song is never mistaken for it and the switch back is always a real change.
IDLE_KEY = "__idle__"


@dataclass
class DeckState:
    artist: str = ""
    title: str = ""
    album: str = ""
    key: str = ""
    generation: int = 0
    source: VideoSource | None = None
    candidates: list[Candidate] = field(default_factory=list)
    ready: bool = False
    playing: bool = False
    play_state: str = "UNKNOWN"
    position: float | None = None
    tempo_master: bool = False

    def snapshot(self) -> dict:
        return {
            "artist": self.artist,
            "title": self.title,
            "album": self.album,
            "playing": self.playing,
            "play_state": self.play_state,
            "position": self.position,
            "tempo_master": self.tempo_master,
            "source_kind": self.source.kind if self.source else None,
            "source_label": self.source.label if self.source else None,
            "ready": self.ready,
            # Full payload so output.js can re-warm its preload pool after an OBS reload.
            "preload_source": _source_payload(self.source) if self.source else None,
            # The search results for this deck's track, so the next video can be
            # chosen while the track is still cueing rather than after the
            # automatic pick has already gone out on air.
            "candidates": [
                {
                    "video_id": candidate.video_id,
                    "title": candidate.title,
                    "channel": candidate.channel,
                    "score": round(candidate.score, 1),
                    "thumbnail": candidate.thumbnail,
                    "embeddable": candidate.embeddable,
                }
                for candidate in self.candidates
            ],
        }


class DeckStateManager:
    """Core of the realtime pipeline (see ARCHITECTURE.md 1.8):

    - Deck load  → resolve + preload only. The visible video does not change.
    - Master change → display switch only. All expensive work (mapping/local/cache lookup,
      YouTube search, player load) has already happened at deck-load time, so the master-change
      handler does nothing but look up the prepared entry and broadcast a "switch" message —
      keeping internal latency well under the 100ms budget.

    Stale async results are discarded via a per-deck generation counter: if the DJ replaces the
    loaded track while its video is still resolving, the finished resolve compares its captured
    generation against the deck's current one and is dropped on mismatch.
    """

    def __init__(
        self,
        config: AppConfig,
        state: AppState,
        resolver: Resolver,
        nowplaying_writer: NowPlayingWriter,
    ):
        self._config = config
        self._state = state
        self._resolver = resolver
        self._nowplaying = nowplaying_writer
        self._decks: dict[int, DeckState] = {}
        self._master_key: str | None = None
        self._master_deck: int | None = None
        self._pending_master_key: str | None = None
        self._master_changed_at = 0.0
        self._bg_tasks: set[asyncio.Task] = set()
        # FileAccess can name a track before its transport block is visible, so
        # deck attribution may still be pending.  Resolve it anyway: identity
        # and deck ownership are separate facts, and waiting to resolve until
        # MASTER would turn an instant memory signal into a YouTube-search wait.
        self._identity_tasks: dict[str, asyncio.Task] = {}
        self._identity_prepared: dict[str, tuple[VideoSource, list[Candidate]]] = {}
        # The track that just left the screen, and the deck still playing it.
        # While that deck runs, the music is a blend of two songs and the output
        # page keeps a trace of the outgoing video over the incoming one. When
        # the deck stops, the blend is over and the trace is released.
        self._ghost_key: str | None = None
        self._ghost_deck: int | None = None
        # Whether the screen is currently back on the fallback because nothing
        # is playing, and the timer that decides it.
        self._idle_showing = False
        self._following_partner = False
        self._idle_task: asyncio.Task | None = None
        self._idle_mapping: tuple[str, float] | None = None
        self.stop_generation = 0

    def stop_output(self) -> None:
        """Invalidate pending output changes without discarding deck preloads."""
        self.stop_generation += 1
        self._pending_master_key = None
        self._cancel_idle()
        self._idle_showing = False
        self._following_partner = False
        self._idle_mapping = None
        self._ghost_key = self._ghost_deck = None
        self._state.current_source = None
        self._state.normalized_key = None
        self._state.manual = self._state.manual_output = False
        self._state.status = "stopped"

    def snapshot(self) -> dict:
        return {str(n): deck.snapshot() for n, deck in sorted(self._decks.items())}

    async def on_deck_track(
        self, deck_num: int, artist: str, title: str, album: str = ""
    ) -> None:
        deck = self._decks.setdefault(deck_num, DeckState())
        key = track_key(artist, title)
        if key == deck.key:
            return  # same track re-loaded — don't re-resolve (spec: 曲ロード時の誤検知対策)

        self._idle_mapping = None
        self._state.unassigned_tracks = [
            t for t in self._state.unassigned_tracks if t["key"] != key
        ]
        deck.generation += 1
        deck.artist, deck.title, deck.album, deck.key = artist, title, album, key
        deck.playing, deck.play_state, deck.position = False, "CUED", None
        deck.tempo_master = deck_num == self._master_deck
        deck.source, deck.candidates, deck.ready = None, [], False
        generation = deck.generation

        log.info("Deck%d Track Loaded: %s - %s", deck_num, artist, title)
        await self._follow_silence(deck_num, False)
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

        prepared = self._identity_prepared.get(key)
        if prepared is not None:
            await self._mark_deck_ready(deck_num, deck, generation, *prepared)
            return
        identity_task = self._identity_tasks.get(key)
        if identity_task is not None:
            self._spawn(self._attach_identity_result(deck_num, deck, generation, identity_task))
            return
        self._spawn(self._resolve_deck(deck_num, deck, generation))

    async def on_deck_track_cleared(self, deck_num: int) -> None:
        """Clear wrong identity while preserving this deck's transport state."""
        self._idle_mapping = None
        deck = self._decks.setdefault(deck_num, DeckState())
        deck.generation += 1
        deck.artist = deck.title = deck.album = deck.key = ""
        deck.source, deck.candidates, deck.ready = None, [], False
        if self._master_deck != deck_num:
            deck.playing, deck.play_state, deck.position = False, "STOPPED", None
        await self._follow_silence(deck_num, deck.playing)
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

    async def on_identity_track(self, artist: str, title: str, album: str = "", *, source="load_identity") -> None:
        """Preload a detected track even when no Deck can own it yet.

        FileAccess fires at LOAD time.  Memory may discover the corresponding
        transport block a few seconds later, but that must not delay video
        preparation: MASTER switching should only reveal an already prepared
        layer, never begin a network lookup.
        """
        key = track_key(artist, title)
        if not title or not key or any(deck.key == key for deck in self._decks.values()):
            return
        hint = dict(key=key, artist=artist, title=title, source=source, ready=False, candidates=[])
        self._state.unassigned_tracks = [hint] + [
            t for t in self._state.unassigned_tracks if t["key"] != key
        ][:3]
        if key in self._identity_prepared:
            self._update_hint(key, *self._identity_prepared[key])
        if key in self._identity_prepared or key in self._identity_tasks:
            await self._state.broadcast_state()
            return
        track = TrackInfo(artist=artist, title=title, source=source)
        task = asyncio.create_task(self._prepare_unassigned(key, track))
        self._identity_tasks[key] = task
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        await self._state.broadcast_state()

    def _update_hint(self, key, source, candidates):
        for hint in self._state.unassigned_tracks:
            if hint["key"] == key:
                hint.update(ready=True, label=source.label if source.kind != "fallback" else "",
                            candidates=DeckState(candidates=candidates).snapshot()["candidates"])
                return True
        return False

    async def _prepare_unassigned(self, key: str, track: TrackInfo):
        log.info("Unassigned Track Preload Started: %s - %s", track.artist, track.title)
        try:
            try:
                source, candidates = await self._resolver.resolve(track)
            except Exception:  # noqa: BLE001
                log.exception("unassigned track resolve failed, preparing fallback")
                source, candidates = self._resolver.fallback_source(), []
            self._identity_prepared[key] = (source, candidates)
            # Keep only a small recent pool. output.js likewise keeps the active
            # source plus two pending deck tracks.
            while len(self._identity_prepared) > 4:
                self._identity_prepared.pop(next(iter(self._identity_prepared)))
            await self._state.broadcast(
                {"type": "preload", "key": key, "source": _source_payload(source)}
            )
            if self._update_hint(key, source, candidates):
                await self._state.broadcast_state()
            log.info("Unassigned Track Video Ready: [%s] %s", source.kind, source.label)
            return source, candidates
        finally:
            self._identity_tasks.pop(key, None)

    async def _attach_identity_result(
        self,
        deck_num: int,
        deck: DeckState,
        generation: int,
        task: asyncio.Task,
    ) -> None:
        try:
            source, candidates = await task
        except Exception:  # pragma: no cover - _prepare_unassigned contains its failures
            return
        await self._mark_deck_ready(deck_num, deck, generation, source, candidates)

    async def _resolve_deck(self, deck_num: int, deck: DeckState, generation: int) -> None:
        track = TrackInfo(artist=deck.artist, title=deck.title, source="direct_memory")
        t0 = time.monotonic()
        log.info("Deck%d Resolve Started", deck_num)
        try:
            source, candidates = await self._resolver.resolve(track)
        except Exception:  # noqa: BLE001
            log.exception("Deck%d resolve failed, preparing fallback", deck_num)
            source, candidates = self._resolver.fallback_source(), []

        await self._mark_deck_ready(deck_num, deck, generation, source, candidates, t0=t0)

    async def _retry_when_available(
        self, deck_num: int, deck: DeckState, generation: int
    ) -> None:
        """Ask again for a track whose search was refused, while it is still there.

        Bounded: a handful of attempts, spaced well apart, and abandoned the
        moment the deck moves on. The client's own cooldown serialises these
        against everything else, so this cannot become a burst of its own.
        """
        for attempt in range(1, SEARCH_RETRY_ATTEMPTS + 1):
            await asyncio.sleep(SEARCH_RETRY_SECONDS)
            if deck.generation != generation or not deck.key:
                return
            if deck.source is not None and deck.source.kind != "fallback":
                return  # something else resolved it in the meantime
            log.info("Deck%d retrying the YouTube search (%d)", deck_num, attempt)
            track = TrackInfo(artist=deck.artist, title=deck.title, source="direct_memory")
            try:
                source, candidates = await self._resolver.resolve(track)
            except Exception:  # noqa: BLE001 - a retry must not take the deck down
                log.exception("Deck%d retry failed", deck_num)
                return
            if self._resolver.last_lookup_source == "unavailable":
                continue  # still refused; wait out another interval
            await self._mark_deck_ready(deck_num, deck, generation, source, candidates)
            return

    async def _mark_deck_ready(
        self,
        deck_num: int,
        deck: DeckState,
        generation: int,
        source: VideoSource,
        candidates: list[Candidate],
        *,
        t0: float | None = None,
    ) -> None:
        if deck.generation != generation:
            log.info(
                "Deck%d resolve result discarded (generation %d != %d — track was replaced)",
                deck_num, generation, deck.generation,
            )
            return

        deck.source, deck.candidates, deck.ready = source, candidates, True
        elapsed_ms = (time.monotonic() - t0) * 1000 if t0 is not None else 0.0
        log.info(
            "Deck%d Video Ready in %.0fms: [%s] %s", deck_num, elapsed_ms, source.kind, source.label
        )
        if self._resolver.last_lookup_source == "unavailable":
            # The search never happened — rate limited, or the key is out of
            # quota. The track keeps the fallback for now and is picked up again
            # once the API is willing, so a set does not stay on fallback for
            # every track loaded during a bad minute.
            self._spawn(self._retry_when_available(deck_num, deck, generation))

        # The unassigned path may already have sent this preload. Repeating it
        # is harmless (output.js deduplicates by key) and repairs a browser
        # source that connected after the first message.
        await self._state.broadcast(
            {"type": "preload", "key": deck.key, "source": _source_payload(source)}
        )
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

        if self._pending_master_key == deck.key:
            log.info("Deck%d became master while resolving — switching now", deck_num)
            await self._switch_to(deck.key, source, deck.candidates, latency_start=None)

    async def nico_failed(self, video_id: str) -> None:
        """Replace only layers still using the failed embed, including a hidden deck."""
        state = self._state
        current = state.current_source
        replacement = None
        changed = False
        for key, (source, _) in list(self._identity_prepared.items()):
            if source.video_id == video_id:
                self._identity_prepared.pop(key)
        for deck in self._decks.values():
            if not deck.source or deck.source.video_id != video_id:
                continue
            for c in deck.candidates:
                if c.video_id == video_id:
                    c.embeddable = False
            new = self._resolver.after_nico_error(deck.artist, deck.title, deck.candidates)
            if current is deck.source:
                replacement = new
            deck.source = new
            changed = True
        if changed:
            state.decks = self.snapshot()
        if current and current.video_id == video_id:
            track = state.current_track
            if replacement is None:
                replacement = self._resolver.after_nico_error(
                    track.artist if track else "", track.title if track else "", state.candidates)
            state.current_source = replacement
            state.normalized_key = None
            state.manual = state.manual_output = False
            await state.broadcast({"type": "play", "source": _source_payload(replacement),
                                   "crossfade_ms": self._config.video.crossfade_ms})
            changed = True
        if changed:
            await state.broadcast_state()

    async def reresolve_key(self, key: str, *, registered=False) -> tuple[bool, bool]:
        """Re-run the resolve chain for whichever deck currently holds `key`. Used by the admin
        pre-mapping API: on_deck_track dedupes identical re-loads, so without this a mapping
        saved after the track was loaded would not take effect until a different track cycles
        through the deck.

        Returns ``(found, switching)``. ``switching`` says whether this path will
        also put the new video on screen, which it only does for the MASTER
        deck. The caller needs to know: when the song being mapped is the one
        currently showing but is not on a MASTER deck — the ordinary case when
        identity comes from History rather than deck link — nothing here changes
        the picture, and pressing 登録 has to change it.
        """
        generation = self.stop_generation
        self._identity_prepared.pop(key, None)
        task = self._identity_tasks.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        hint = next((t for t in self._state.unassigned_tracks if t["key"] == key), None)
        if hint:
            await self.on_identity_track(hint["artist"], hint["title"], source=hint["source"])
        found = False
        switching = False
        for deck_num, deck in self._decks.items():
            if deck.key != key:
                continue
            found = True
            deck.generation += 1
            deck.source, deck.candidates, deck.ready = None, [], False
            if self._master_key == key and generation == self.stop_generation:
                # A mapping saved during idle may finish before the first PLAY.
                self._idle_mapping = ((key, time.monotonic()) if registered and self._idle_showing
                                      and deck_num == self._master_deck else None)
                # Let _resolve_deck's deferred-switch path swap the live video when ready.
                self._pending_master_key = key
                switching = True
            self._spawn(self._resolve_deck(deck_num, deck, deck.generation))
        if found:
            self._state.decks = self.snapshot()
            await self._state.broadcast_state()
        return found, switching

    async def on_play_state(
        self, deck_num: int, playing: bool, position: float | None = None
    ) -> None:
        deck = self._decks.setdefault(deck_num, DeckState())
        was_playing = deck.playing
        deck.playing = playing
        deck.play_state = "PLAYING" if playing else ("CUED" if deck.key else "STOPPED")
        if position is not None:
            deck.position = position
        if not playing and deck_num == self._ghost_deck:
            await self._release_ghost("the deck stopped")
        if (
            playing and not was_playing and position is not None
            and 0 <= position <= 1.0 and deck.key
            and (self._master_deck == deck_num or self._idle_showing or self._master_deck is None)
        ):
            await self._state.broadcast({
                "type": "restart", "key": deck.key,
                "source": _source_payload(deck.source) if deck.source else None,
            })
        await self._follow_silence(deck_num, playing)
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

    async def _follow_silence(self, deck_num: int, playing: bool) -> None:
        """Take the video off when the music stops, and put it back when it returns.

        A track played to its end leaves its deck stopped and the video looping
        over silence. Asked for 2026-09-02: "曲が終わったら映像も止まるようにすれば
        事故も防げる".

        The test is that *no* deck is playing, not that a particular track
        ended: nothing readable gives a track's length, and while any deck runs
        there is still music. A pause or a cue jump is far inside the grace
        period, so scratching does not black the screen.
        """
        if self._config.video.idle_fallback_seconds <= 0 or self._state.status == "stopped":
            return
        if playing:
            self._cancel_idle()
            # The bridge deduplicates MASTER by track. If the other deck woke
            # us from idle, the same MASTER can resume without another change.
            if self._idle_showing or (self._following_partner and deck_num == self._master_deck):
                await self._leave_idle(deck_num)
            return
        if any(deck.playing for deck in self._decks.values()):
            return
        if self._idle_showing or (self._idle_task is not None and not self._idle_task.done()):
            return
        self._idle_task = asyncio.create_task(self._go_idle_after_grace())
        self._bg_tasks.add(self._idle_task)
        self._idle_task.add_done_callback(self._bg_tasks.discard)

    def _cancel_idle(self) -> None:
        if self._idle_task is not None:
            self._idle_task.cancel()
            self._idle_task = None

    async def _go_idle_after_grace(self) -> None:
        try:
            await asyncio.sleep(self._config.video.idle_fallback_seconds)
        except asyncio.CancelledError:
            return
        if any(deck.playing for deck in self._decks.values()) or self._idle_showing:
            return
        self._idle_showing = True
        self._following_partner = False
        self._pending_master_key = None
        await self._release_ghost("everything stopped")
        log.info("Nothing is playing — returning to the fallback")
        await self._switch_to(IDLE_KEY, self._resolver.fallback_source(), [], None)

    async def _leave_idle(self, deck_num: int) -> None:
        """Music again. Put the playing deck's video back up."""
        selected = self._master_deck
        master = deck = self._decks.get(selected)
        saved, self._idle_mapping = self._idle_mapping, None
        if deck is None or not deck.playing:
            selected = deck_num
            deck = self._decks.get(selected)
            # A split MASTER/PLAY can otherwise discard the DJ's explicit choice.
            # Never override a playable partner, or a track still resolving there.
            if (saved and time.monotonic() - saved[1] <= 30
                    and master and master.key == self._master_key == saved[0]
                    and master.ready and master.source and master.source.kind != "fallback"
                    and deck and deck.ready and deck.source and deck.source.kind == "fallback"):
                selected, deck = self._master_deck, master
        # A stopped MASTER may keep its identity while its partner resumes.
        # Publish the selected deck even if the video is still being resolved.
        self._following_partner = self._master_deck is not None and selected != self._master_deck
        if deck and deck.key:
            self._publish_deck_track(deck)
        if deck is None or not deck.ready or deck.source is None:
            self._pending_master_key = deck.key if deck is not None else None
            return
        log.info("Playing again — restoring Deck%s's video (PLAY Deck%s)", selected, deck_num)
        await self._switch_to(deck.key, deck.source, deck.candidates, None)

    def _publish_deck_track(self, deck: DeckState) -> None:
        current = getattr(self._state, "current_track", None)
        if current and (current.artist, current.title) == (deck.artist, deck.title):
            return
        track = TrackInfo(artist=deck.artist, title=deck.title, source="direct_memory")
        self._state.current_track = track
        self._nowplaying.write(track)

    async def show_ready_deck(self, number: int, key: str) -> bool:
        """Explicit output override. Never change the transport or the physical MASTER."""
        deck = self._decks.get(number)
        if (not deck or not key or deck.key != key or not deck.ready
                or not deck.source or deck.source.kind == "fallback"):
            return False
        self._idle_mapping = None
        self._cancel_idle()
        self._idle_showing = False
        self._following_partner = False
        track = TrackInfo(artist=deck.artist, title=deck.title, source="manual")
        self._state.current_track = track
        self._nowplaying.write(track)
        await self._switch_to(key, deck.source, deck.candidates, None, manual_output=True)
        return True

    async def _release_ghost(self, why: str) -> None:
        """Let the outgoing video go: the two songs are no longer both playing."""
        key, self._ghost_key, self._ghost_deck = self._ghost_key, None, None
        if not key:
            return
        log.info("Ghost Released (%s): %s", why, key)
        await self._state.broadcast({"type": "release", "key": key})

    async def on_decks_swapped(self, first: int, second: int) -> None:
        """The bridge decided its Deck 1 and Deck 2 were the wrong way round.

        Everything already resolved for a deck moves with it, preloaded video
        included, so the correction costs nothing but the label.
        """
        self._idle_mapping = None
        if self._ghost_deck in (first, second):
            self._ghost_deck = second if self._ghost_deck == first else first
        moving = {first: self._decks.pop(second, None), second: self._decks.pop(first, None)}
        for number, deck in moving.items():
            if deck is not None:
                self._decks[number] = deck
        if self._master_deck in (first, second):
            self._master_deck = second if self._master_deck == first else first
            self._state.tempo_master_deck = self._master_deck
        for number, deck in self._decks.items():
            deck.tempo_master = number == self._master_deck
        log.info("Decks Swapped: %d <-> %d", first, second)
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

    async def on_tempo_master_changed(self, deck_num: int | None) -> None:
        if self._master_deck != deck_num:
            self._idle_mapping = None
            self._following_partner = False
        self._master_deck = deck_num
        self._state.tempo_master_deck = deck_num
        if deck_num is not None:
            # MASTER can be detected before this process has seen the deck's
            # file-open/History identity. Keep the deck visible in the admin UI
            # instead of showing two empty fixed cards while state says MASTER
            # is an otherwise invisible Deck 1 or Deck 3.
            self._decks.setdefault(deck_num, DeckState())
        for number, deck in self._decks.items():
            deck.tempo_master = number == deck_num
        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

    async def on_master_track(
        self,
        artist: str,
        title: str,
        deck_num: int | None = None,
        album: str = "",
    ) -> None:
        key = track_key(artist, title)
        if key == self._master_key:
            return
        self._master_changed_at = time.monotonic()
        self._following_partner = False
        self._master_key = key
        if deck_num is not None:
            generation = self.stop_generation
            await self.on_tempo_master_changed(deck_num)
            if generation != self.stop_generation:
                return
        self._pending_master_key = None
        log.info("Master Changed: %s - %s", artist, title)

        track = TrackInfo(artist=artist, title=title, source="direct_memory")
        self._state.current_track = track
        self._nowplaying.write(track)

        deck = self._find_deck(key, deck_num)
        if deck is not None and deck.ready and deck.source is not None:
            await self._switch_to(key, deck.source, deck.candidates, self._master_changed_at)
            return

        if deck is not None:
            # Resolve already in flight from the deck-load event; switch fires on completion.
            log.info("Master changed but video still resolving — keeping current video")
            self._pending_master_key = key
            self._state.status = "searching"
            await self._state.broadcast_state()
            return

        # No deck-load event was seen for this track (e.g. BLITZ PULSE started mid-set, or Bridge
        # tracks fewer decks than are in use). Resolve now as a cold path — current video keeps
        # playing until the new one is ready.
        log.info("Master track was never preloaded — cold resolving now")
        self._pending_master_key = key
        self._state.status = "searching"
        await self._state.broadcast_state()
        self._spawn(self._cold_resolve_master(key, track))

    async def _cold_resolve_master(self, key: str, track: TrackInfo) -> None:
        try:
            source, candidates = await self._resolver.resolve(track)
        except Exception:  # noqa: BLE001
            log.exception("cold resolve failed, using fallback")
            source, candidates = self._resolver.fallback_source(), []
        if self._pending_master_key != key:
            return  # master moved on while we were searching
        await self._switch_to(key, source, candidates, latency_start=None)

    async def _switch_to(
        self,
        key: str,
        source: VideoSource,
        candidates: list[Candidate],
        latency_start: float | None,
        *, manual_output: bool = False,
    ) -> None:
        self._pending_master_key = None
        if key != IDLE_KEY:
            if self._idle_showing and not any(deck.playing for deck in self._decks.values()):
                # A cued MASTER or a late resolver result is not a PLAY event.
                # Keep the fallback until music actually resumes.
                return
            # Any real switch means the screen is no longer parked on the idle
            # fallback, however it got back there.
            self._idle_showing = False
            if any(deck.playing for deck in self._decks.values()):
                self._cancel_idle()
            else:
                await self._follow_silence(self._master_deck or 0, False)
            # A deferred switch must also carry the matching metadata. Keep
            # transport MASTER independent and never derive titles from videos.
            deck = next((d for d in self._decks.values()
                         if d.key == key and d.source is source), None)
            if deck and not manual_output:
                self._publish_deck_track(deck)
        # The tempo MASTER notification can precede the track change. Bind
        # the trace to the actual outgoing layer at the time of the switch.
        old_key = getattr(self._state, "normalized_key", None)
        self._ghost_key = self._ghost_deck = None
        if old_key and old_key != key and key != IDLE_KEY:
            for number, outgoing in self._decks.items():
                if (outgoing.playing and outgoing.key == old_key
                        and outgoing.source is self._state.current_source):
                    self._ghost_key, self._ghost_deck = old_key, number
                    break
        self._state.normalized_key = key
        self._state.current_source = source
        self._state.manual = False
        self._state.manual_output = manual_output
        self._state.candidates = candidates
        self._state.status = "ready"
        self._state.last_cache_result = self._resolver.last_lookup_source

        await self._state.broadcast(
            {
                "type": "switch",
                "ghost_key": self._ghost_key,
                "manual_output": manual_output,
                "key": key,
                "source": _source_payload(source),
                "crossfade_ms": self._config.video.crossfade_ms,
            }
        )

        if latency_start is not None:
            latency_ms = (time.monotonic() - latency_start) * 1000
            self._state.last_switch_latency_ms = round(latency_ms, 1)
            log.info("Crossfade Started (master→switch latency: %.0fms)", latency_ms)
        else:
            log.info("Crossfade Started (deferred switch — video became ready)")

        self._state.decks = self.snapshot()
        await self._state.broadcast_state()

    def _find_deck(self, key: str, deck_num: int | None = None) -> DeckState | None:
        if deck_num is not None:
            deck = self._decks.get(deck_num)
            if deck is not None and deck.key == key:
                return deck
        for deck in self._decks.values():
            if deck.key == key:
                return deck
        return None

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)


def _source_payload(source: VideoSource) -> dict:
    return {
        "kind": source.kind,
        "play_url": source.play_url,
        "label": source.label,
        "video_id": source.video_id,
        "channel_name": source.channel_name,
    }
