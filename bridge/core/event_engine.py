from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from bridge.core.event_bus import EventBus
from bridge.models import ConnectionState, DeckState, PlayState, Track
from bridge.normalize import track_key
from server.logging_setup import get_logger
from server.matching.normalize import opaque_metadata

log = get_logger("bridge.engine")

# How long after a deck starts moving a History row may still be attributed to
# it. Measured: about six seconds from pressing play to the row appearing. The
# window is generous because the cost of being late is a missed attribution,
# while the cost of being early is nothing — a newer start always wins.
HISTORY_ATTRIBUTION_SECONDS = 60.0

# Providers that supply track identity and nothing else. Direct memory outranks
# both for *state*, which must not silence them: it carries no identity at all.
IDENTITY_PROVIDERS = ("file_access", "history")

# Where an incoming name came from. It decides which deck signal owns it: a load
# is seen as the file opens, a History row about six seconds into the play.
SOURCE_LOAD = "load"
SOURCE_HISTORY = "history"

# A deck whose position jumped this recently may have been loaded. The access
# poll runs once a second and direct-memory positions arrive at 20Hz, so two
# seconds covers their ordering jitter. A wider window is unsafe: an unrelated
# process touching an audio file can otherwise reuse an old cue/reset and put a
# track that was never loaded onto a deck.
LOAD_ATTRIBUTION_SECONDS = 2.0

# FileAccess normally names the file at LOAD, but the packaged-build run on
# 2026-09-02 produced the opposite ordering: an unknown Deck began moving, then
# its file was reported 5.535 seconds later.  This window handles that measured
# delay.  It is intentionally unavailable to stopped Decks, and attribution is
# made only when exactly one still-unnamed Deck actually started moving; a
# browser preview or background file touch has no such transport witness.
LATE_LOAD_AFTER_PLAY_SECONDS = 8.0

# BLITZ PULSE's Windows workflow uses two physical decks.  Finding the current
# MASTER proves only one transport block; calling discovery "ready" at that
# point made the first load on the other deck look broken.  Readiness is earned
# only after two independently observed, MASTER-selected deck labels have
# actually produced positions in the current direct-memory connection.
DECK_LINK_REQUIRED_DECKS = 2

# Measured 2026-08-30: pressing play, then the row appearing, took about six
# seconds. A deck that started roughly that long ago is the one being named.
HISTORY_WRITE_DELAY_SECONDS = 6.0

# How long a loaded track with no deck stays available for MASTER to claim. Long
# enough to cue and beatmatch before bringing it in; short enough that a track
# the DJ decided against does not surface on a deck several songs later.
PREPARED_TRACK_SECONDS = 300.0

@dataclass
class _ProviderState:
    connected: bool
    degraded: bool
    version: str | None = None


class EventEngine:
    """Provider-independent state machine that turns observations into JSON events."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        decks: int = 4,
        settle_seconds: float = 0.05,
        position_epsilon: float = 0.003,
        position_max_step: float = 1.5,
        play_start_samples: int = 2,
        play_stop_seconds: float = 0.35,
        switch_on_master_before_play: bool = False,
    ):
        self.bus = event_bus
        self.decks: dict[int, DeckState] = {n: DeckState(deck=n) for n in range(1, decks + 1)}
        self.tempo_master_deck: int | None = None
        self.audible_deck: int | None = None
        # monotonic time each deck last began moving, used to attribute a
        # History row (which names a track only after it starts playing) to the
        # deck that started it. Memory gives no deck-to-title link of its own.
        self._deck_started_at: dict[int, float] = {}
        self._deck_moving: dict[int, bool] = {}
        self._deck_reset_at: dict[int, float] = {}
        self._deck_seen: set[int] = set()
        # Separate from _deck_seen because this is connection-session progress,
        # not attribution history. It is cleared when direct memory disconnects
        # so a rediscovery cannot inherit a false 2/2 from stale blocks.
        self._deck_link_seen: set[int] = set()
        # Decks already reported as playing something with no name, so the
        # warning is said once rather than on every start.
        self._deck_unknown: set[int] = set()
        # A loaded track whose deck could not be worked out. Its video is
        # prepared anyway, and MASTER selecting an unknown deck claims it.
        self._prepared_track: tuple[str, str] | None = None
        self._prepared_at = 0.0
        # Whether MASTER may take it by itself. Where the decks are visible and
        # none of them moved, the same observation describes a browser preview,
        # so it is shown and offered but never applied without the DJ saying so.
        self._prepared_claimable = True
        # Which kind of evidence put the current track on each deck. A load saw
        # the file open; History guessed from playback timing. The weaker one
        # must not overrule the stronger.
        self._deck_track_source: dict[int, str] = {}
        # A track named before any deck could claim it. A deck that holds no
        # track when the bridge starts has no transport block to find, so it is
        # invisible until it is loaded — and the load names the track before the
        # deck appears. Holding the name bridges that gap.
        self._pending_identity: tuple[str, str, float | None, float, float] | None = None
        self._pending_identity_source: str | None = None
        self._apple_reset_floor = 0.0
        self._apple_hint: tuple[str, str, float] | None = None
        # FileAccess names a track at LOAD, then rekordbox writes the same track
        # to History after playback starts.  Those are two observations of one
        # load, not two deck assignments.  Remember the load attribution long
        # enough for its delayed History confirmation to arrive.
        self._recent_load_identities: dict[str, tuple[int, float]] = {}

        # Whether deck link should be able to run here at all. Set by the app
        # from the platform and the layout; without it, "not discovered yet" is
        # indistinguishable from "never going to happen" and the page would sit
        # on a progress banner for ever.
        self.side_lock = None
        self.deck_link_expected = False
        self.connection_state = ConnectionState.DISCONNECTED
        self.provider: str | None = None
        self.rekordbox_version: str | None = None
        self._providers: dict[str, _ProviderState] = {}

        self._settle_seconds = settle_seconds
        self._position_epsilon = position_epsilon
        self._position_max_step = position_max_step
        self._play_start_samples = max(1, play_start_samples)
        self._play_stop_seconds = play_stop_seconds
        # Whether pressing MASTER on a deck that is cued but not yet playing
        # switches the video there and then. On, the switch lands on the MASTER
        # press, which is what the load-MASTER-play way of working expects. Off,
        # it waits for the deck to start, so the video never runs ahead of the
        # audio while the outgoing track is still on air.
        self._switch_on_master_before_play = switch_on_master_before_play

        self._deck_fields: dict[int, dict[str, str]] = {
            n: {"artist": "", "title": "", "album": "", "track_id": ""}
            for n in self.decks
        }
        self._deck_timing: dict[int, tuple[float | None, float]] = {}
        self._deck_settle_tasks: dict[int, asyncio.Task] = {}
        self._master_fields = {"artist": "", "title": "", "album": "", "track_id": ""}
        self._master_track: Track | None = None
        self._master_position: float | None = None
        self._master_timing: tuple[float | None, float] | None = None
        self._master_settle_task: asyncio.Task | None = None

        self._last_positions: dict[int, float] = {}
        self._movement_streak: dict[int, int] = {}
        self._last_progress_at: dict[int, float] = {}
        self._last_master_track_key: str | None = None

        self.last_detection_latency_ms: float | None = None
        self.last_master_switch_latency_ms: float | None = None
        self.last_received_timestamp: float | None = None

    async def observe_provider_packet(
        self, provider: str, *, received_timestamp: float | None = None  # noqa: ARG002
    ) -> None:
        self.last_received_timestamp = received_timestamp or time.time()

    async def observe_apple_track(self, artist: str, title: str, *, source: str) -> None:
        """Preload on detection. Only a matching transport reset can name a deck."""
        if opaque_metadata(artist, title):
            return
        now = time.monotonic()
        previous, self._apple_hint = self._apple_hint, None
        key = track_key(artist, title)
        if not title.strip() or any(d.track and d.track.key == key for d in self.decks.values()):
            return
        if (self.is_provider_connected("direct_memory")
                and source in ("apple_access", "apple_import", "spotify_access", "spotify_import")
                and not (previous and now - previous[2] <= LOAD_ATTRIBUTION_SECONDS
                         and track_key(*previous[:2]) != key)):
            self._apple_hint = (artist, title, now)
        await self._emit(
            "apple_track_detected", source_timestamp=None, received_timestamp=time.time(),
            track=Track(artist=artist, title=title).snapshot(), identity_source=source,
        )
        await self._match_apple_reset()

    async def _match_apple_reset(self) -> None:
        if self._apple_hint is None:
            return
        artist, title, observed = self._apple_hint
        now = time.monotonic()
        if now - observed > LOAD_ATTRIBUTION_SECONDS or not self.is_provider_connected("direct_memory"):
            self._apple_hint = None
            return
        # A preview, CUE on the on-air deck or an ambiguous pair of resets
        # must never be enough to change the program video.
        resets = [n for n, reset in self._deck_reset_at.items()
                  if now - reset <= LOAD_ATTRIBUTION_SECONDS and n in self._deck_link_seen]
        if len(resets) > 1:
            self._apple_hint = None
            return
        if not resets or self.tempo_master_deck not in self._deck_link_seen:
            return
        deck = resets[0]
        # Let the rest of this poll and adjacent samples arrive before
        # matching. Otherwise the first of two resets wins by iteration order.
        if self._deck_reset_at[deck] < self._apple_reset_floor:
            return
        if now - self._deck_reset_at[deck] < 0.12:
            return
        state = self.decks[deck]
        if (deck == self.tempo_master_deck or state.playing or self._deck_moving.get(deck)
                or self._movement_streak.get(deck, 0) or deck in self._deck_settle_tasks):
            return
        if self._pending_identity and now - self._pending_identity[4] <= LOAD_ATTRIBUTION_SECONDS:
            return
        self._apple_hint = None
        self._deck_reset_at.pop(deck, None)
        await self._assign(deck, artist, title, None, time.time(), "Streaming + reset",
                           placed_by=SOURCE_LOAD)
        self._recent_load_identities[track_key(artist, title)] = (deck, now)

    async def observe_history_track(
        self,
        artist: str,
        title: str,
        *,
        source: str = SOURCE_HISTORY,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None:
        """Publish metadata-only fallback without fabricating a Deck or MASTER decision.

        Gated on the History provider being connected, not on it winning
        ``_select_provider``. The ranking exists to name the best *state* source,
        and direct memory outranks History there — but direct memory carries no
        track identity at all, so ranking it higher must not silence the only
        thing that does. The two are complementary, not alternatives.
        """
        if not title.strip() or opaque_metadata(artist, title) or not any(
            (state := self._providers.get(name)) is not None and state.connected
            for name in IDENTITY_PROVIDERS
        ):
            return
        received = received_timestamp or time.time()
        self.last_received_timestamp = received
        track = Track(artist=artist, title=title)
        await self._attribute_history_track(
            artist,
            title,
            source=source,
            source_timestamp=source_timestamp,
            received_timestamp=received,
        )
        await self._emit(
            "history_track_detected",
            source_timestamp=source_timestamp,
            received_timestamp=received,
            track=track.snapshot(),
            degraded=True,
        )
        log.info("[HISTORY DEGRADED] %s - %s", artist, title)

    async def _attribute_history_track(
        self,
        artist: str,
        title: str,
        *,
        source: str,
        source_timestamp: float | None,
        received_timestamp: float,
    ) -> None:
        """Give an incoming name to the deck it belongs to.

        The right signal depends on where the name came from, and conflating
        them is what put a freshly loaded track on the deck already on air.

        A **load** is seen as the audio file is opened, at which instant the
        deck's position jumps back. So the deck that just reset owns it; a deck
        that merely started playing six seconds ago does not, and picking it
        overwrites the track the audience is watching.

        **History** names a track only once it has been *played*, about six
        seconds late, so there the deck that started moving around then is the
        one being named. Attribution is what lets a later MASTER change switch
        video instantly: the incoming deck's track is already resolved by the
        time it becomes master, which in a mix it always is.

        Without a candidate the name is held rather than dropped, and the row is
        still published as before; it simply drives nothing deck-specific yet.
        """
        now = time.monotonic()
        identity_key = track_key(artist, title)
        # This track was put on a deck moments ago and is still sitting there,
        # so whatever has just arrived is a second account of the same event —
        # not a new load to place somewhere. Two things produce one: History
        # reporting the play a few seconds later, and the two file watchers
        # both catching the same open (the notifier fires at once, the
        # access-time poller on its next pass).
        #
        # Holding it instead would leave a name in the air for twenty seconds,
        # to be claimed by whichever deck happened to reset next.
        # Already on a deck and playing there. Whatever has just arrived is
        # another account of that same track, not a new load: rekordbox reads
        # the file continuously while it plays, so the file system keeps
        # reporting it. Acting on it put the playing track onto the other deck
        # as well and stopped the track actually being cued from getting one.
        for number, deck_state in self.decks.items():
            if (
                deck_state.track is not None
                and deck_state.track.key == identity_key
                and self._deck_moving.get(number)
            ):
                return

        loaded_identity = self._recent_load_identities.get(identity_key)
        if (
            loaded_identity is not None
            and now - loaded_identity[1] <= HISTORY_ATTRIBUTION_SECONDS
            and self._deck_still_holds(loaded_identity[0], identity_key)
        ):
            if source == SOURCE_HISTORY:
                log.info(
                    "[ATTRIBUTE] history confirms recent load on deck %d; keeping assignment",
                    loaded_identity[0],
                )
            return
        # A load is the strongest signal: the file is opened and the deck's
        # position resets at the same moment, so the two line up directly.
        loaded = [
            (now - reset, deck)
            for deck, reset in self._deck_reset_at.items()
            if now - reset <= LOAD_ATTRIBUTION_SECONDS and deck in self.decks
        ]
        if loaded:
            deck = min(loaded)[1]
            # One reset is one load. Leaving it to stand for the rest of the
            # window let the next track loaded onto a different deck claim this
            # deck again, overwriting what had just been put there.
            self._deck_reset_at.pop(deck, None)
        elif source == SOURCE_LOAD:
            # An access-time change only proves that *some process* touched the
            # audio file. It does not prove rekordbox loaded it. While direct
            # memory is available, require the deck to corroborate the event by
            # resetting or starting; choosing the sole empty deck here caused
            # recurring ghost tracks such as a file indexed in the background.
            if self.is_provider_connected("direct_memory"):
                late_play_candidates = []
                for candidate, started in self._deck_started_at.items():
                    age = now - started
                    if (
                        0.0 <= age <= LATE_LOAD_AFTER_PLAY_SECONDS
                        and candidate in self.decks
                        and self._deck_moving.get(candidate)
                        and self.decks[candidate].track is None
                    ):
                        late_play_candidates.append(candidate)
                if len(late_play_candidates) == 1:
                    deck = late_play_candidates[0]
                    log.info(
                        "[ATTRIBUTE] delayed load followed unknown play -> deck %d",
                        deck,
                    )
                else:
                    self._hold_identity(
                        artist, title, source, source_timestamp, received_timestamp, now
                    )
                    return
            else:
                # Nothing jumped back. Either the deck was already sitting at
                # the start of a track — reloading it moves the position from
                # 0.0 to 0.0, which no rule can see — or it has never reported
                # a position at all. A deck that is stopped is the only one a
                # track can have been loaded onto; if exactly one is, that is
                # the answer.
                #
                # Movement, not DeckState.playing: a deck only counts as
                # playing once its track is known, so using that would make
                # attribution depend on the very thing it is establishing.
                #
                # And only decks holding nothing. A deck that already has a
                # track announces a load by its position jumping back, which
                # the branch above catches; letting one be picked here instead
                # overwrote the deck on air whenever the deck actually loaded
                # was not yet visible.
                idle = [
                    deck
                    for deck in sorted(self._deck_seen)
                    if deck in self.decks
                    and not self._deck_moving.get(deck)
                    and self.decks[deck].track is None
                ]
                if len(idle) != 1:
                    self._hold_identity(
                        artist, title, source, source_timestamp, received_timestamp, now
                    )
                    return
                deck = idle[0]
        else:
            # Closest to History's delay, not simply the most recent: a cue jump
            # on the outgoing deck also counts as a start, and picking the
            # newest would let it steal the incoming deck's name.
            recent = [
                (now - started, deck)
                for deck, started in self._deck_started_at.items()
                if now - started <= HISTORY_ATTRIBUTION_SECONDS
                and deck in self.decks
                and self._history_may_take(deck, identity_key)
            ]
            if not recent:
                self._hold_identity(
                    artist, title, source, source_timestamp, received_timestamp, now
                )
                return
            deck = min(recent, key=lambda item: abs(item[0] - HISTORY_WRITE_DELAY_SECONDS))[1]
        self._pending_identity = None
        self._pending_identity_source = None
        await self._assign(deck, artist, title, source_timestamp, received_timestamp, source)
        if source == SOURCE_LOAD:
            self._recent_load_identities[identity_key] = (deck, now)

    async def _claim_prepared_track(
        self, deck: int, source_timestamp: float | None, received_timestamp: float
    ) -> None:
        """Give the master deck the track that was prepared but never placed.

        A load whose deck could not be worked out still had its video resolved
        and held ready — it is simply not attached to anything. Pressing MASTER
        on a deck we know nothing about is the DJ saying "this one", and the
        prepared track is the only candidate there is.

        Consumed on use, so returning MASTER to a deck later does not put that
        same video back on screen a second time.
        """
        prepared = self._prepared_track
        if prepared is None or self.decks[deck].track is not None:
            return
        if not self._prepared_claimable:
            # The decks are visible and none of them moved for this name, which
            # is also what a browser preview looks like. It stays on offer in
            # the admin page for the DJ to place; MASTER does not decide it.
            return
        if time.monotonic() - self._prepared_at > PREPARED_TRACK_SECONDS:
            log.info("[ATTRIBUTE] the prepared track is too old to place; dropping it")
            self._prepared_track = None
            return
        self._prepared_track = None
        artist, title = prepared
        log.info("[ATTRIBUTE] prepared track -> deck %d (MASTER selected it)", deck)
        await self._assign(
            deck, artist, title, source_timestamp, received_timestamp, "prepared",
            placed_by=SOURCE_LOAD,
        )

    def _deck_still_holds(self, deck: int, identity_key: str) -> bool:
        state = self.decks.get(deck)
        return state is not None and state.track is not None and state.track.key == identity_key

    def _history_may_take(self, deck: int, identity_key: str) -> bool:
        """Whether a History row is allowed to claim this deck.

        Where load detection runs it is the better witness by a wide margin: it
        sees the audio file being opened, and pairs it with the deck whose
        position jumped at that instant. History knows only that *something*
        was played about six seconds ago, and guesses the deck from whichever
        started moving around then — a guess that is worst exactly when deck
        positions are briefly unavailable, which is when it gets relied upon.

        Observed: a track loaded onto deck 1 was replaced thirty seconds later
        by an unrelated History row, during a rediscovery.

        So while load detection is connected, History may only fill a deck that
        is holding nothing, and may never displace what a load put there. The
        same track is not a displacement — that is History confirming the load.
        Where load detection is unavailable, History is the only source of
        identity there is, and it may take any deck as before.
        """
        track = self.decks[deck].track
        if track is None or track.key == identity_key:
            return True
        if not self.is_provider_connected("file_access"):
            return True
        # History may still correct a deck it filled itself — that is how a
        # stale row gets replaced rather than sitting there forever. What it
        # may not do is overrule a load.
        return self._deck_track_source.get(deck) != SOURCE_LOAD

    def _hold_identity(
        self,
        artist: str,
        title: str,
        source: str,
        source_timestamp: float | None,
        received_timestamp: float,
        now: float,
    ) -> None:
        """Keep a name that no deck can own yet.

        The usual reason is that the deck it was loaded onto has never reported
        a position — a deck holding no track has no transport block to find — so
        the name arrives before the deck does. Returning silently here is what
        left a loaded track attached to no deck at all.
        """
        self._pending_identity = (artist, title, source_timestamp, received_timestamp, now)
        self._pending_identity_source = source
        if source == SOURCE_LOAD and self.is_provider_connected("direct_memory"):
            # Shown, but not applied on its own. See _prepared_claimable: with
            # the decks visible and none of them moving, this is what a browser
            # preview looks like too, so the DJ places it.
            self._prepared_track = (artist, title)
            self._prepared_at = now
            self._prepared_claimable = False
        if source == SOURCE_LOAD and not self.is_provider_connected("direct_memory"):
            # Its video is being prepared regardless of which deck it landed on.
            # Kept beyond the short holding window: the DJ may cue for minutes
            # before bringing it in, and MASTER is what finally claims it — but
            # not for ever. A track nobody ever brought in was still sitting
            # here much later, ready to be handed to the next deck that asked.
            #
            # Only where the decks cannot speak for themselves. With them
            # visible, a file opened without moving one is a preview, and
            # letting MASTER claim it later is how a track the DJ merely
            # listened to in the browser ended up on a deck.
            self._prepared_track = (artist, title)
            self._prepared_at = now
            self._prepared_claimable = True
        if not self._deck_seen:
            # On a platform without memory access no deck ever reports a
            # position, so every load would print this and read as a fault.
            return
        if source == SOURCE_LOAD and self.is_provider_connected("direct_memory"):
            # Direct-memory is available and no deck moved. That is what a browser
            # preview or an unrelated filesystem access looks like — but also what a load looks like when the new
            # track's cue point happens to sit where the old one stopped, so
            # this is not grounds to throw the name away. It is kept for a deck
            # to claim; what it does not get is a place in the prepared slot,
            # where MASTER would pick it up minutes later.
            log.info(
                "[ATTRIBUTE] no deck moved for %s - %s; offering it for a deck "
                "(a browser preview looks like this too) | %s",
                artist,
                title,
                self._deck_evidence(now),
            )
            return
        log.info("[ATTRIBUTE] no deck yet for %s - %s; holding it", artist, title)

    def _deck_evidence(self, now: float) -> str:
        """What each visible deck looked like when attribution gave up.

        A load is attributed by the deck whose position moved at that instant.
        When none did, the log said only that — which leaves two very different
        causes indistinguishable afterwards: the deck was not being sampled, or
        it was and its position genuinely did not change (loading onto a deck
        already resting at 0.0 moves nothing any rule can see). Print the
        evidence so the next occurrence names its own cause.
        """
        parts = []
        for deck in sorted(self._deck_seen):
            if deck not in self.decks:
                continue
            reset = self._deck_reset_at.get(deck)
            started = self._deck_started_at.get(deck)
            parts.append(
                "deck%d pos=%s %s %s reset=%s start=%s"
                % (
                    deck,
                    "?" if self._last_positions.get(deck) is None
                    else format(self._last_positions[deck], ".3f"),
                    "moving" if self._deck_moving.get(deck) else "still",
                    "named" if self.decks[deck].track is not None else "unnamed",
                    "-" if reset is None else format(now - reset, ".1f") + "s",
                    "-" if started is None else format(now - started, ".1f") + "s",
                )
            )
        return "; ".join(parts) if parts else "no deck is reporting a position"

    async def _assign(
        self,
        deck: int,
        artist: str,
        title: str,
        source_timestamp: float | None,
        received_timestamp: float,
        why: str,
        placed_by: str | None = None,
    ) -> None:
        self._apple_hint = None
        self._apple_reset_floor = time.monotonic()
        identity_key = track_key(artist, title)
        if why == SOURCE_HISTORY:
            # A late History row can outlive the recent-load confirmation
            # window and re-identify the same physical track under the now
            # correct transport label. Move it; leaving the previous copy
            # produced a permanently "loaded" ghost deck in the admin UI.
            for other, other_state in self.decks.items():
                if other == deck or other_state.track is None:
                    continue
                if other_state.track.key != identity_key:
                    continue
                other_state.track = None
                self._deck_fields[other] = {
                    "artist": "", "title": "", "album": "", "track_id": ""
                }
                self._deck_timing.pop(other, None)
                await self._emit(
                    "deck_track_cleared",
                    source_timestamp=source_timestamp,
                    received_timestamp=received_timestamp,
                    deck=other,
                )
                log.info(
                    "[ATTRIBUTE] history moved identity deck %d -> deck %d",
                    other,
                    deck,
                )
        state = self.decks[deck]
        if state.track is not None and state.track.key == identity_key:
            return
        log.info("[ATTRIBUTE] %s -> deck %d", why, deck)
        self._deck_unknown.discard(deck)
        if self._prepared_track == (artist, title):
            # It has a deck now, so it is no longer waiting for one.
            self._prepared_track = None
            self._prepared_claimable = True
        # "held" is a label for the log; what matters here is the evidence the
        # name originally came from, which decides who may overrule it later.
        self._deck_track_source[deck] = placed_by or why
        for field, value in (("artist", artist), ("title", title)):
            await self.observe_deck_metadata(
                deck,
                field,
                value,
                source_timestamp=source_timestamp,
                received_timestamp=received_timestamp,
            )

    def _only_nameless_visible_deck(self) -> int | None:
        """The single deck the bridge can see that does not know what it holds.

        A name no deck moved for is not handed out on timing alone. But when
        every visible deck except one has already been identified, there is only
        one deck the load can have gone to — and that deck starting to play is
        the DJ confirming it. Where two decks are both nameless (the very start
        of a set, or a session begun mid-set) there is nothing to choose
        between them and this refuses, which is the whole point of it.
        """
        nameless = [
            deck
            for deck in self._deck_seen
            if deck in self.decks and self.decks[deck].track is None
        ]
        return nameless[0] if len(nameless) == 1 else None

    async def _claim_pending_identity(
        self,
        deck: int,
        *,
        only_if_empty: bool = False,
        window: float = LOAD_ATTRIBUTION_SECONDS,
    ) -> None:
        """Give a held track to a deck that has just shown itself.

        Not to the master deck while it already holds a track. That deck is the
        one on air, and a hot cue on it looks exactly like a load; without this
        the name meant for the deck being prepared would land there and change
        the video mid-play. An *empty* master deck is a different matter — it is
        the likeliest owner of a name that arrived before any deck was visible,
        which is what happens when BLITZ PULSE starts mid-set.
        """
        pending = self._pending_identity
        if pending is None:
            return
        if deck == self.tempo_master_deck and self.decks[deck].track is not None:
            return
        # Starting a deck is a weak signal compared with a position reset, so it
        # may only fill a deck that is holding nothing.
        if only_if_empty and self.decks[deck].track is not None:
            return
        artist, title, source_timestamp, received_timestamp, held_at = pending
        pending_source = self._pending_identity_source
        self._pending_identity = None
        self._pending_identity_source = None
        if time.monotonic() - held_at > window:
            return
        # Same rule as the reset branch: this deck's load is now accounted for,
        # so it must not answer for the next track loaded somewhere else.
        self._deck_reset_at.pop(deck, None)
        await self._assign(
            deck,
            artist,
            title,
            source_timestamp,
            received_timestamp,
            "held",
            placed_by=pending_source or SOURCE_LOAD,
        )
        if pending_source == SOURCE_LOAD:
            self._recent_load_identities[track_key(artist, title)] = (deck, time.monotonic())

    async def swap_deck_labels(self, first: int = 1, second: int = 2) -> None:
        """Exchange everything two deck numbers refer to.

        Which transport block is Deck 1 is a guess. rekordbox does not number
        them, so the pair is labelled by address and can come out the wrong way
        round on a given machine. Correcting that has to move the whole deck
        with its label — its track, its transport, whether it is master —
        because the label is what the rest of BLITZ PULSE addresses a deck by.
        Swapping only what is displayed would leave "assign this video to Deck
        2" pointing at the other deck.
        """
        if first == second or first not in self.decks or second not in self.decks:
            return
        self._apple_hint = None
        self._apple_reset_floor = time.monotonic()
        swap = {first: second, second: first}

        def moved(mapping: dict) -> dict:
            return {swap.get(key, key): value for key, value in mapping.items()}

        self._deck_fields = moved(self._deck_fields)
        self._deck_timing = moved(self._deck_timing)
        self._deck_settle_tasks = moved(self._deck_settle_tasks)
        self._deck_track_source = moved(self._deck_track_source)
        self._deck_link_seen = {swap.get(deck, deck) for deck in self._deck_link_seen}
        self._deck_unknown = {swap.get(deck, deck) for deck in self._deck_unknown}
        self._last_positions = moved(self._last_positions)
        self._movement_streak = moved(self._movement_streak)
        self._last_progress_at = moved(self._last_progress_at)
        self._deck_started_at = moved(self._deck_started_at)
        self._deck_moving = moved(self._deck_moving)
        self._deck_reset_at = moved(self._deck_reset_at)
        self._deck_seen = {swap.get(deck, deck) for deck in self._deck_seen}
        self._recent_load_identities = {
            key: (swap.get(deck, deck), observed_at)
            for key, (deck, observed_at) in self._recent_load_identities.items()
        }

        relabelled: dict[int, DeckState] = {}
        for number, state in self.decks.items():
            state.deck = swap.get(number, number)
            relabelled[state.deck] = state
        self.decks = dict(sorted(relabelled.items()))

        if self.tempo_master_deck is not None:
            self.tempo_master_deck = swap.get(self.tempo_master_deck, self.tempo_master_deck)
        if self.audible_deck is not None:
            self.audible_deck = swap.get(self.audible_deck, self.audible_deck)
        for number, state in self.decks.items():
            state.is_tempo_master = number == self.tempo_master_deck

        log.info("[DECKS] swapped %d and %d", first, second)
        await self._emit(
            "decks_swapped",
            source_timestamp=None,
            received_timestamp=time.time(),
            decks=[first, second],
            tempo_master_deck=self.tempo_master_deck,
        )

    def _waiting_track_payload(self) -> dict | None:
        """The track that has been loaded but has no deck, for the admin page.

        ``claimable`` says whether MASTER will place it by itself. When it is
        false the page has to offer the DJ a deck to put it on, because nothing
        else is going to.
        """
        if self._prepared_track is None:
            return None
        return {
            "artist": self._prepared_track[0],
            "title": self._prepared_track[1],
            "claimable": self._prepared_claimable,
        }

    async def place_waiting_track(self, deck: int) -> tuple[str, str]:
        """Put the track that is waiting for a deck onto the one the DJ names.

        Attribution pairs a load with the deck whose position moved at that
        instant, and there are loads no rule can place: a deck resting exactly
        where the incoming track cues moves nothing at all, which is the normal
        state of both decks at the start of a set. The name is kept and shown
        rather than dropped, and this is how it gets a home — one click, in
        place of loading the track a second time to produce a jump.

        Explicit, so it may take a deck that already has a name: correcting the
        wrong one is a reason to reach for this.
        """
        if deck not in self.decks:
            raise ValueError(f"Deck {deck} は存在しません")
        waiting = self._prepared_track
        if waiting is None:
            raise ValueError("Deck判定待ちの曲はありません")
        return await self.place_named_track(deck, *waiting)

    async def place_named_track(self, deck: int, artist: str, title: str, *, origin: str = "placed by hand") -> tuple[str, str]:
        """Explicit DJ choice, including a streaming track already loaded at startup."""
        artist, title = artist.strip(), title.strip()
        if deck not in self.decks or not title or opaque_metadata(artist,title):
            raise ValueError("Deckと曲名を確認してください")
        key = track_key(artist, title)
        if self._prepared_track and track_key(*self._prepared_track) == key:
            self._prepared_track = None
            self._prepared_claimable = True
        if self._pending_identity and track_key(*self._pending_identity[:2]) == key:
            self._pending_identity = None
            self._pending_identity_source = None
        # A load placed by hand outranks a later History row, exactly as one
        # placed by a position reset does.
        self._deck_reset_at.pop(deck, None)
        received = time.time()
        await self._assign(
            deck, artist, title, None, received, origin, placed_by=SOURCE_LOAD
        )
        self._recent_load_identities[track_key(artist, title)] = (deck, time.monotonic())
        return artist, title

    async def reconcile_calibrated_master_identity(self, deck: int) -> bool:
        """Move a misattributed lone track onto the user-calibrated MASTER deck.

        Calibration can confirm that the visible MASTER block is physical Deck
        1 while FileAccess previously placed its title on an inferred Deck 2.
        Transport/master state must stay where it is; only identity moves.
        """
        if deck not in self.decks or self.decks[deck].track is not None:
            return False
        candidates = [
            number
            for number, state in self.decks.items()
            if number != deck and state.track is not None
        ]
        if len(candidates) != 1:
            return False
        source = candidates[0]
        if source in self._deck_link_seen or self.decks[source].playing:
            return False
        source_state = self.decks[source]
        target_state = self.decks[deck]
        track = source_state.track
        if track is None:
            return False

        target_state.track = track
        self._deck_fields[deck] = dict(self._deck_fields[source])
        if source in self._deck_timing:
            self._deck_timing[deck] = self._deck_timing[source]
        source_state.track = None
        self._deck_fields[source] = {
            "artist": "", "title": "", "album": "", "track_id": ""
        }
        self._deck_timing.pop(source, None)
        for key, (number, observed_at) in list(self._recent_load_identities.items()):
            if number == source and key == track.key:
                self._recent_load_identities[key] = (deck, observed_at)

        received = time.time()
        await self._emit(
            "deck_track_cleared",
            source_timestamp=None,
            received_timestamp=received,
            deck=source,
        )
        await self._emit(
            "deck_track_loaded",
            source_timestamp=None,
            received_timestamp=received,
            deck=deck,
            track=track.snapshot(),
            playing=target_state.playing,
            play_state=target_state.play_state.value,
            position=target_state.position,
        )
        log.info("[ATTRIBUTE] calibration moved identity deck %d -> deck %d", source, deck)
        self._last_master_track_key = None
        await self._maybe_emit_master_track(
            None, received, allow_stopped=True, force_stopped=True
        )
        return True

    async def invalidate_deck(self, deck: int) -> None:
        """Withdraw a transport association the new discovery cannot confirm.

        This is a provider withdrawal, including its timing evidence, rather
        than a user clearing a cued track. A reused label must start empty.
        """
        if deck not in self.decks:
            return
        task = self._deck_settle_tasks.pop(deck, None)
        if task:
            task.cancel()
        if self.tempo_master_deck == deck:
            await self.observe_tempo_master(None)
        if self.audible_deck == deck:
            self.audible_deck = None
        self.decks[deck] = DeckState(deck=deck)
        self._deck_fields[deck] = {"artist": "", "title": "", "album": "", "track_id": ""}
        for values in (
            self._deck_timing, self._deck_track_source, self._deck_started_at,
            self._deck_moving, self._deck_reset_at, self._last_positions,
            self._movement_streak, self._last_progress_at,
        ):
            values.pop(deck, None)
        for values in (self._deck_seen, self._deck_link_seen, self._deck_unknown):
            values.discard(deck)
        self._recent_load_identities = {
            key: value for key, value in self._recent_load_identities.items()
            if value[0] != deck
        }
        self._last_master_track_key = None
        await self._emit(
            "deck_track_cleared", source_timestamp=None,
            received_timestamp=time.time(), deck=deck,
        )
        log.info("[DECK%d] withdrawn pending MASTER confirmation", deck)

    async def clear_inactive_deck_identity(self, deck: int) -> bool:
        """Forget a stale title only when doing so cannot interrupt playback.

        Direct memory can prove transport motion but cannot distinguish an
        empty stopped deck from a loaded track sitting at its cue point.  A
        timeout would therefore erase legitimate next tracks.  This explicit
        correction is intentionally limited to a stopped, non-MASTER deck and
        emits the same public clear event as an observed metadata clear.
        """
        state = self.decks.get(deck)
        if state is None or state.track is None:
            return False
        if state.playing or deck == self.tempo_master_deck:
            raise ValueError("MASTERまたは再生中のDeckは消去できません")

        old_key = state.track.key
        state.track = None
        self._deck_fields[deck] = {
            "artist": "", "title": "", "album": "", "track_id": ""
        }
        self._deck_timing.pop(deck, None)
        self._deck_track_source.pop(deck, None)
        self._deck_unknown.discard(deck)
        self._reset_transport(deck, PlayState.STOPPED)
        for key, (number, _observed_at) in list(self._recent_load_identities.items()):
            if number == deck or key == old_key:
                self._recent_load_identities.pop(key, None)

        received = time.time()
        await self._emit(
            "deck_track_cleared",
            source_timestamp=None,
            received_timestamp=received,
            deck=deck,
        )
        log.info("[DECK%d] identity cleared manually", deck)
        return True

    async def observe_deck_metadata(
        self,
        deck: int,
        field: str,
        value: str,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None:
        if deck not in self.decks or field not in self._deck_fields[deck]:
            return
        received = received_timestamp or time.time()
        self.last_received_timestamp = received
        state = self.decks[deck]
        state.last_received_timestamp = received
        if self._deck_fields[deck].get(field) == value:
            return
        self._deck_fields[deck][field] = value
        self._deck_timing[deck] = (source_timestamp, received)
        old = self._deck_settle_tasks.pop(deck, None)
        if old:
            old.cancel()
        self._deck_settle_tasks[deck] = asyncio.create_task(self._settle_deck(state))

    async def _settle_deck(self, state: DeckState) -> None:
        try:
            await asyncio.sleep(self._settle_seconds)
            # The deck can be relabelled while its metadata is settling.
            await self._commit_deck_metadata(state.deck)
        except asyncio.CancelledError:
            return
        finally:
            current = asyncio.current_task()
            if self._deck_settle_tasks.get(state.deck) is current:
                self._deck_settle_tasks.pop(state.deck, None)

    async def _commit_deck_metadata(self, deck: int) -> None:
        fields = self._deck_fields[deck]
        previous = self.decks[deck].track
        source, received = self._deck_timing.get(deck, (None, time.time()))

        if not fields["artist"].strip() and not fields["title"].strip():
            if previous is not None:
                self.decks[deck].track = None
                self._reset_transport(deck, PlayState.STOPPED)
            await self._infer_tempo_master(source, received)
            return
        # Title is the only field that must exist. Artist may legitimately be empty.
        if not fields["title"].strip():
            return

        current = Track(
            artist=fields["artist"],
            title=fields["title"],
            album=fields["album"],
            track_id=fields["track_id"] or None,
        )
        changed = previous is None or previous.key != current.key
        self.decks[deck].track = current
        if changed:
            self._reset_transport(deck, PlayState.CUED)
            event = await self._emit(
                "deck_track_loaded",
                source_timestamp=source,
                received_timestamp=received,
                deck=deck,
                track=current.snapshot(),
            )
            log.info("[DECK%d] LOADED\n%s - %s", deck, current.artist, current.title)
            log.info("[VJ EVENT] %s deck=%d", event["type"], deck)

        await self._infer_tempo_master(source, received)
        # MASTER may already have been selected before identity arrives (the
        # common startup/reload order: position first, file-open second).  In
        # immediate MASTER mode, naming that deck is itself enough to publish
        # NOW PLAYING; waiting for another MASTER edge leaves the UI blank.
        await self._maybe_emit_master_track(
            source,
            received,
            allow_stopped=changed and self._switch_on_master_before_play,
        )

    def _reset_transport(self, deck: int, play_state: PlayState) -> None:
        state = self.decks[deck]
        state.playing = False
        state.play_state = play_state
        self._last_positions.pop(deck, None)
        self._movement_streak[deck] = 0
        self._last_progress_at.pop(deck, None)

    async def observe_deck_position(
        self,
        deck: int,
        position: float,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None:
        if deck not in self.decks:
            return
        received = received_timestamp or time.time()
        self.last_received_timestamp = received
        state = self.decks[deck]
        state.position = float(position)
        state.last_received_timestamp = received
        if self.is_provider_connected("direct_memory") and deck not in self._deck_link_seen:
            self._deck_link_seen.add(deck)
            # A first sample in this connection proves this adopted deck is
            # readable. It does not claim track identity or transport state.
            await self._emit(
                "deck_link_progress",
                source_timestamp=source_timestamp,
                received_timestamp=received,
                deck=deck,
            )
        previous = self._last_positions.get(deck)
        self._last_positions[deck] = float(position)
        if previous is None:
            # First sight of this deck. Deliberately *not* a reason to claim a
            # held name: when discovery finishes, every deck appears at once and
            # in address order, so claiming here always handed the track to deck
            # 1 no matter which deck it had been loaded onto. Wait for a signal
            # that actually distinguishes them — a position reset, or the deck
            # starting to move while it holds nothing.
            self._deck_seen.add(deck)
            return

        delta = float(position) - previous
        now = time.monotonic()
        progressing = self._position_epsilon <= delta <= self._position_max_step
        if progressing:
            self._movement_streak[deck] = self._movement_streak.get(deck, 0) + 1
            self._last_progress_at[deck] = now
            if self._movement_streak[deck] >= self._play_start_samples and not self._deck_moving.get(deck):
                # Movement resumed after a stop or a jump. Recorded even when no
                # track is known yet: the History row naming it lands about six
                # seconds later, and this timestamp is what attributes it here.
                # The streak alone cannot mark this — it survives a stop, so
                # keying on it reaching the threshold fires once per session.
                self._deck_moving[deck] = True
                self._deck_started_at[deck] = now
                if self.decks[deck].track is None and deck not in self._deck_unknown:
                    # Playing something nobody named. The usual cause is that
                    # the track was already on the deck when BLITZ PULSE started, so
                    # its file was opened before the watcher existed and no load
                    # was ever seen. Silence here reads as a fault; say what it
                    # is and what fixes it.
                    self._deck_unknown.add(deck)
                    log.info(
                        "[DECK%d] playing a track BLITZ PULSE never saw loaded "
                        "(loaded before BLITZ PULSE started?). Load it again to identify it.",
                        deck,
                    )
                # Pressing play also identifies the deck a held name belongs to,
                # for the case no rule could separate: two stopped decks at the
                # very start of a set, where a load moves nothing at all.
                #
                # Two seconds is the right window when the name is being paired
                # with a position reset, and far too short here: loading, cueing
                # and beatmatching before bringing a track in takes minutes, so
                # every real recovery had already expired by the time the DJ
                # pressed play. Where this deck is the only visible one still
                # nameless the answer does not depend on timing at all, so allow
                # the whole holding period.
                await self._claim_pending_identity(
                    deck,
                    only_if_empty=True,
                    window=(
                        PREPARED_TRACK_SECONDS
                        if self._only_nameless_visible_deck() == deck
                        else LOAD_ATTRIBUTION_SECONDS
                    ),
                )
            if (
                state.track is not None
                and not state.playing
                and self._movement_streak[deck] >= self._play_start_samples
            ):
                state.playing = True
                state.play_state = PlayState.PLAYING
                await self._emit(
                    "deck_play_started",
                    source_timestamp=source_timestamp,
                    received_timestamp=received,
                    deck=deck,
                    track=state.track.snapshot(),
                    position=state.position,
                )
                log.info("[DECK%d] PLAY", deck)
                await self._maybe_emit_master_track(source_timestamp, received)
            return

        # A large positive/negative delta is a cue, beat-jump, loop wrap, or scratch. It is
        # deliberately ignored for VJ transport and does not immediately stop a playing deck.
        if abs(delta) >= self._position_epsilon:
            was_moving = self._deck_moving.get(deck, False)
            self._movement_streak[deck] = 0
            self._deck_moving[deck] = False
            # A backwards jump is a load or a cue. Only a load opens a file, so
            # pairing this with a file-access event is safe: a cue produces no
            # identity for it to claim.
            # A backwards jump is a load or a cue. Only a load opens a file, so
            # pairing this with a file-access event is safe: a cue produces no
            # identity for it to claim.
            #
            # A *forward* jump is normally a beat jump or a loop wrap. Two cases
            # are not:
            #
            # A deck holding nothing has nothing to jump within, so the only
            # thing that can move its position is a track arriving on it.
            #
            # A deck that was already stopped cannot be beat jumping either.
            # rekordbox will not load onto a deck that is playing, so it stops
            # first — which means every load looks like a jump on a stopped
            # deck. Requiring a *backwards* jump missed the case where the new
            # track's cue point sits further in than where the old one stopped,
            # and the track loaded onto the right deck was left with no deck at
            # all while the previous one stayed on screen.
            if delta < 0 or self.decks[deck].track is None or not was_moving:
                self._deck_reset_at[deck] = now
                # The name may have arrived first, in the poll before this one.
                await self._claim_pending_identity(deck)

        last_progress = self._last_progress_at.get(deck)
        if last_progress is not None and now - last_progress >= self._play_stop_seconds:
            self._deck_moving[deck] = False
        if state.playing and last_progress is not None and now - last_progress >= self._play_stop_seconds:
            state.playing = False
            state.play_state = PlayState.CUED if state.track else PlayState.STOPPED
            await self._emit(
                "deck_play_stopped",
                source_timestamp=source_timestamp,
                received_timestamp=received,
                deck=deck,
                track=state.track.snapshot() if state.track else None,
                position=state.position,
            )
            log.info("[DECK%d] STOP", deck)
        if self._apple_hint is not None:
            await self._match_apple_reset()

    async def observe_master_metadata(
        self,
        field: str,
        value: str,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None:
        if field not in self._master_fields:
            return
        received = received_timestamp or time.time()
        self.last_received_timestamp = received
        if self._master_fields[field] == value:
            return
        self._master_fields[field] = value
        self._master_timing = (source_timestamp, received)
        if self._master_settle_task:
            self._master_settle_task.cancel()
        self._master_settle_task = asyncio.create_task(self._settle_master())

    async def _settle_master(self) -> None:
        try:
            await asyncio.sleep(self._settle_seconds)
            fields = self._master_fields
            if fields["title"].strip():
                self._master_track = Track(
                    artist=fields["artist"],
                    title=fields["title"],
                    album=fields["album"],
                    track_id=fields["track_id"] or None,
                )
            elif not fields["artist"].strip():
                self._master_track = None
            source, received = self._master_timing or (None, time.time())
            await self._infer_tempo_master(source, received)
            await self._maybe_emit_master_track(source, received)
        except asyncio.CancelledError:
            return
        finally:
            if self._master_settle_task is asyncio.current_task():
                self._master_settle_task = None

    async def observe_master_position(
        self,
        position: float,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None:
        self.last_received_timestamp = received_timestamp or time.time()
        self._master_position = float(position)
        await self._infer_tempo_master(source_timestamp, received_timestamp or time.time())

    async def _infer_tempo_master(
        self, source_timestamp: float | None, received_timestamp: float
    ) -> None:
        if self._master_track is None:
            return
        key = self._master_track.key
        matches = [deck for deck, state in self.decks.items() if state.track and state.track.key == key]
        inferred: int | None = None
        if len(matches) == 1:
            inferred = matches[0]
        elif len(matches) > 1:
            if self.tempo_master_deck in matches:
                inferred = self.tempo_master_deck
            elif self._master_position is not None:
                distances = [
                    (abs((self.decks[d].position or 0.0) - self._master_position), d)
                    for d in matches
                    if self.decks[d].position is not None
                ]
                if distances and min(distances)[0] <= 0.5:
                    inferred = min(distances)[1]
        if inferred is not None:
            await self.observe_tempo_master(
                inferred,
                source_timestamp=source_timestamp,
                received_timestamp=received_timestamp,
            )

    async def observe_tempo_master(
        self,
        deck: int | None,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
        force: bool = False,
        reset_identity: bool = False,
    ) -> None:
        if deck is not None and deck not in self.decks:
            return
        if deck == self.tempo_master_deck and not force:
            return
        received = received_timestamp or time.time()
        self.last_received_timestamp = received
        previous = self.tempo_master_deck
        self._apple_hint = None
        self._apple_reset_floor = time.monotonic()

        if reset_identity and deck is not None:
            # The provider replaced its transport topology and the same public
            # label now names a different block.  Keeping the old title on that
            # label makes a real MASTER switch look unchanged and leaves NOW
            # PLAYING on the outgoing song.  Drop only this untrustworthy
            # association; a held file-open/History identity below rebuilds it.
            task = self._deck_settle_tasks.pop(deck, None)
            if task:
                task.cancel()
            self._deck_fields[deck] = {
                "artist": "", "title": "", "album": "", "track_id": ""
            }
            self.decks[deck].track = None
            self._last_master_track_key = None
            self._reset_transport(deck, PlayState.STOPPED)

        self.tempo_master_deck = deck
        if deck is None:
            # A later rediscovery may select the same deck and the same track.
            # It still has to republish because downstream deliberately cleared
            # its MASTER state while the memory signal was unavailable.
            self._last_master_track_key = None
        for number, state in self.decks.items():
            state.is_tempo_master = number == deck
        await self._emit(
            "tempo_master_changed",
            source_timestamp=source_timestamp,
            received_timestamp=received,
            deck=deck,
            previous_deck=previous,
        )
        log.info("[MASTER] %s -> %s", previous, deck)
        if deck is not None:
            # A name may arrive before its deck becomes visible.  MASTER is an
            # explicit selector, so an empty selected deck is the strongest
            # available owner for that held identity.
            if not self.is_provider_connected("direct_memory"):
                # Where the decks cannot speak for themselves, MASTER is the
                # strongest signal there is and an empty selected deck should
                # take the held name. Where they can, a name that no deck ever
                # moved for is as likely to be a browser preview, and putting
                # that on air the moment MASTER is pressed is worse than leaving
                # the previous video up. The deck itself still claims it if it
                # moves.
                await self._claim_pending_identity(deck, only_if_empty=True)
            await self._claim_prepared_track(deck, source_timestamp, received)
        # The DJ has just named this deck. Switch now, playing or not.
        await self._maybe_emit_master_track(source_timestamp, received, allow_stopped=True)

    async def _maybe_emit_master_track(
        self,
        source_timestamp: float | None,
        received_timestamp: float,
        *,
        allow_stopped: bool = False,
        force_stopped: bool = False,
    ) -> None:
        """Publish the master deck's track, if it is time to.

        Normally the deck has to be playing: loading a track onto the deck that
        is *already* master must preload quietly, not put the new video on
        screen before the DJ has started it.

        Pressing MASTER is the exception, and that is what ``allow_stopped``
        marks — subject to ``switch_on_master_before_play``. The main way this
        is used is load, then MASTER, then play, so waiting for playback there
        moved the switch off the MASTER the DJ had already pressed and onto the
        play that followed it.
        """
        deck = self.tempo_master_deck
        if deck is None:
            return
        state = self.decks[deck]
        stopped_is_fine = allow_stopped and (
            self._switch_on_master_before_play or force_stopped
        )
        if state.track is None or not (state.playing or stopped_is_fine):
            return
        key = state.track.key
        if key == self._last_master_track_key:
            return
        self._last_master_track_key = key
        event = await self._emit(
            "master_track_changed",
            source_timestamp=source_timestamp,
            received_timestamp=received_timestamp,
            deck=deck,
            track=state.track.snapshot(),
            playing=state.playing,
        )
        self.last_master_switch_latency_ms = event["detection_latency_ms"]
        log.info("[VJ EVENT] master_track_changed deck=%d", deck)

    async def set_provider_connected(
        self,
        provider: str,
        connected: bool,
        *,
        degraded: bool = False,
        received_timestamp: float | None = None,
        version: str | None = None,
    ) -> None:
        received = received_timestamp or time.time()
        before = (self.connection_state, self.provider, self.rekordbox_version)
        if provider == "direct_memory" and not connected:
            self._apple_hint = None
            self._deck_reset_at.clear()
            self._deck_link_seen.clear()
            if self.is_provider_connected(provider):
                # File access may stay connected. Withdraw transport from both
                # snapshots and live subscribers, retaining the known titles.
                self._deck_moving.clear()
                self._deck_started_at.clear()
                self.audible_deck = None
                for deck, state in self.decks.items():
                    playing = state.playing
                    self._reset_transport(deck, PlayState.CUED if state.track else PlayState.STOPPED)
                    state.position = None
                    if playing:
                        await self._emit(
                            "deck_play_stopped", source_timestamp=None, received_timestamp=received,
                            deck=deck, track=state.track.snapshot() if state.track else None,
                            position=None,
                        )
        self._providers[provider] = _ProviderState(connected, degraded, version)
        self._select_provider()
        after = (self.connection_state, self.provider, self.rekordbox_version)
        if before == after:
            return
        event_type = (
            "rekordbox_disconnected"
            if self.connection_state is ConnectionState.DISCONNECTED
            else "rekordbox_connected"
        )
        await self._emit(
            event_type,
            source_timestamp=None,
            received_timestamp=received,
            connection_state=self.connection_state.value,
            provider=self.provider,
            rekordbox_version=self.rekordbox_version,
        )
        log.info("[RB] %s provider=%s", self.connection_state.value, self.provider or "-")
        if provider == "direct_memory" and not connected and self.tempo_master_deck is not None:
            # Do not retain a stale MASTER across a failed pointer quorum.  If
            # rediscovery finds the same label, keeping it here makes
            # observe_tempo_master() return as "unchanged" and NOW PLAYING is
            # never reconstructed.
            await self.observe_tempo_master(None, received_timestamp=received)

    def _select_provider(self) -> None:
        connected = [(name, value) for name, value in self._providers.items() if value.connected]
        if not connected:
            self.connection_state = ConnectionState.DISCONNECTED
            self.provider = None
            self.rekordbox_version = None
            return
        # Only a label for the diagnostic page; nothing branches on it. File
        # access outranks History because it names the track at load rather than
        # six seconds into the play, so it is the one describing what the user
        # is seeing — and on macOS, where direct memory cannot run, it is the
        # only fast source there is.
        rank = {"direct_memory": 0, "mock": 0, "file_access": 1, "history": 2}
        name, state = min(connected, key=lambda item: rank.get(item[0], 9))
        self.connection_state = ConnectionState.DEGRADED if state.degraded else ConnectionState.CONNECTED
        self.provider = name
        self.rekordbox_version = state.version

    async def _emit(
        self,
        event_type: str,
        *,
        source_timestamp: float | None,
        received_timestamp: float,
        **payload: Any,
    ) -> dict[str, Any]:
        emitted = time.time()
        latency = max(0.0, (emitted - received_timestamp) * 1000.0)
        event = {
            "type": event_type,
            "provider": self.provider,
            "connection_state": self.connection_state.value,
            # Whether deck link has finished looking for the decks. Discovery
            # takes about half a minute, and during it the pages looked simply
            # broken — decks blank, controls doing nothing — with no way to tell
            # that from a fault. Carried on every event so the banner clears the
            # moment it is done, without anyone reaching for refresh.
            "deck_link_expected": self.deck_link_expected,
            "side_lock": self.side_lock,
            "deck_link_ready": self.deck_link_ready,
            "deck_link_detected_count": self.deck_link_detected_count,
            "deck_link_required_count": self.deck_link_required_count,
            # On every event so the pages showing it never lag behind: it
            # changes on a load and again the moment MASTER claims it.
            "prepared_track": self._waiting_track_payload(),
            **payload,
            "timestamp": emitted,
            "source_timestamp": source_timestamp,
            "received_timestamp": received_timestamp,
            "emitted_timestamp": emitted,
            "detection_latency_ms": round(latency, 3),
        }
        self.last_detection_latency_ms = event["detection_latency_ms"]
        await self.bus.publish(event)
        return event

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        last_received = self.last_received_timestamp or 0.0
        return {
            "rekordbox_connected": self.connection_state is not ConnectionState.DISCONNECTED,
            "connection_state": self.connection_state.value,
            "provider": self.provider,
            "rekordbox_version": self.rekordbox_version,
            "tempo_master_deck": self.tempo_master_deck,
            "audible_deck": self.audible_deck,
            "deck_link_expected": self.deck_link_expected,
            "side_lock": self.side_lock,
            "deck_link_ready": self.deck_link_ready,
            "deck_link_detected_count": self.deck_link_detected_count,
            "deck_link_required_count": self.deck_link_required_count,
            "prepared_track": self._waiting_track_payload(),
            "decks": {str(n): state.snapshot() for n, state in self.decks.items()},
            "last_event": self.bus.last_event,
            "latency_ms": round((now - last_received) * 1000.0, 1) if last_received else None,
            "detection_latency_ms": self.last_detection_latency_ms,
            "master_switch_latency_ms": self.last_master_switch_latency_ms,
        }

    async def flush_settles(self) -> None:
        """Wait for currently scheduled metadata commits (used by tests and mock routes)."""
        tasks = [*self._deck_settle_tasks.values()]
        if self._master_settle_task:
            tasks.append(self._master_settle_task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def track_key_for_deck(self, deck: int) -> str | None:
        state = self.decks.get(deck)
        if not state or not state.track:
            return None
        return track_key(state.track.artist, state.track.title)

    @property
    def deck_link_required_count(self) -> int:
        return min(DECK_LINK_REQUIRED_DECKS, len(self.decks))

    @property
    def deck_link_detected_count(self) -> int:
        # A third transport cannot stand in for a missing FLX4 channel.
        seen = self._deck_link_seen if not self.side_lock else self._deck_link_seen & {1, 2}
        return min(len(seen), self.deck_link_required_count)

    @property
    def deck_link_ready(self) -> bool:
        return (
            self.is_provider_connected("direct_memory")
            and self.deck_link_detected_count >= self.deck_link_required_count
        )

    def is_provider_connected(self, provider: str) -> bool:
        state = self._providers.get(provider)
        return bool(state and state.connected)
