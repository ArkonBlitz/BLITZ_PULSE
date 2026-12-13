from __future__ import annotations

import asyncio
import json
import math
import struct
import time
from pathlib import Path

from bridge.compatibility import LAYOUT_FORMATS
from bridge.observation import (
    POINTER_TARGET_MAX,
    count_pointer_references,
    find_pointer_references,
    find_self_referential_slots,
    probe_transport_candidates,
)
from bridge.providers.base import ProviderSink
from bridge.windows_process import ReadOnlyWindowsProcess
from server.logging_setup import get_logger


log = get_logger("bridge.provider.direct_memory")

PROVIDER_NAME = "direct_memory"

# Step 2's constants, reused at runtime to test one address rather than a heap.
#
# Wider than the heap-wide scan's pair, deliberately. Applied to hundreds of
# thousands of addresses, every extra rate buys false positives; here it is
# applied only when a MASTER majority selects a newly visible target, after the
# pointer evidence has already narrowed the question to one address.
SAMPLE_RATES = (44100.0, 48000.0, 88200.0, 96000.0, 32000.0, 22050.0, 176400.0, 192000.0)
TRANSPORT_TOLERANCE = 1e-3

# Stop hunting for a partner deck once this many blocks are known. Two is what
# the MASTER pointer moves between in a normal set; a third and fourth deck
# still arrive through adopt() when MASTER lands on them.
DECK_BLOCKS_EXPECTED = 2

# How long to wait before restarting the poll loop after an unexpected failure.
MONITOR_RETRY_SECONDS = 5.0

# How long to wait before running discovery again when it came away with only
# one deck. Discovery costs about thirty seconds, so this is not a poll.
PAIR_RETRY_SECONDS = 45.0

# ...and how far that wait is allowed to stretch when the partner keeps not
# turning up. Measured 2026-09-02: discovery took 24-29s against a 45s timer
# started at the *beginning* of the attempt, so the provider was inside a
# rediscovery — with no polling, no deck positions and no MASTER edges — for
# more than half of every minute, indefinitely. Loads that arrived in those
# windows logged "no deck moved" and went unattributed. Backing off keeps the
# retry available without letting it own the loop; the fast path for a second
# deck is MASTER landing on it, which needs no rediscovery at all.
PAIR_RETRY_MAX_SECONDS = 300.0

# How often to report the MASTER pointer slots disagreeing with each other.
SLOT_LOG_SECONDS = 20.0

# How long every MASTER pointer slot must read as nothing before MASTER is
# published as None. No master is a real state — stopping every deck clears the
# pointer — but so is a slot being rewritten while a track loads, and the two are
# the same reading for a moment.
#
# Measured over one day: 28 such moments, all of which recovered. 26 came back
# within 250ms, and only two lasted long enough to be a DJ actually stopping both
# decks (8.9s and 17.2s). Each brief one published [MASTER] x -> None -> x, a
# pair of spurious master_track_changed events, and a window in which the master
# deck lost the protection that stops a held name landing on the deck on air.
# A second covers every one of them and still reports a genuine stop promptly.
EMPTY_SLOTS_HOLD_SECONDS = 1.0

# How many polls in a row must name the same unknown block before it is given a
# deck number. At the poll interval this is well under a tenth of a second, so a
# real MASTER change is still instant, while a single odd reading is not enough
# to invent a deck the DJ does not have.
NEW_DECK_CONFIRMATIONS = 3

# How far from a known deck block an address absent from startup's independently
# verified candidate set may be. A stale MASTER slot once pointed about 135MB
# away and invented Deck 3. A real Deck 2 has since also been measured about
# 135MB away, so distance must never reject a value that the complete startup
# transport scan already admitted; it only bounds newly appearing targets.
DECK_REGION_WINDOW = 0x10000

# Where the deck-order correction is remembered. Kept out of config.yaml so
# pressing the button never rewrites the user's own file (and never eats its
# comments); config.yaml's swap_decks stays the starting value.
SWAP_STATE_FILE = Path("data") / "deck_swap.json"


def load_swap_preference(root: Path, default: bool) -> bool:
    try:
        payload = json.loads((root / SWAP_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    value = payload.get("swapped") if isinstance(payload, dict) else None
    return default if value is None else bool(value)


def save_swap_preference(root: Path, value: bool) -> None:
    path = root / SWAP_STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"swapped": bool(value)}), encoding="utf-8")
    except OSError as error:  # noqa: BLE001 - remembering it is a convenience
        log.warning("could not remember the deck order: %s", error)


class DirectMemoryProvider:
    """Clean-room READ ONLY provider for the MASTER deck's play position.

    What it reports and what it deliberately does not:

    * **master position** — from the transport block the MASTER pointer selects.
    * **not the deck number** — no observed structure numbers the decks, and the
      rules that appeared to were retracted (see AGENTS.md).
    * **not track identity** — every route from a deck to a title or database id
      was tested and closed, so identity stays with History / audio recognition.

    Discovery costs tens of seconds, so it runs once and then only when the
    layout's rediscover conditions fire. Between discoveries a poll is two small
    reads: one MASTER pointer slot to learn which block is master, then that
    block's position. That is what makes following a MASTER change instant
    rather than a rescan.

    Without a layout marked ``validated`` the provider stays inert and never
    claims a connection, which keeps an unverified address out of production.
    """

    name = PROVIDER_NAME

    def __init__(
        self,
        sink: ProviderSink,
        *,
        rekordbox_version: str | None,
        root: Path | None = None,
        layout_root: Path | None = None,
        # 20Hz. A poll is now a handful of 8-byte reads on a handle that is
        # already open, so the interval is what MASTER latency is made of.
        poll_interval: float = 0.05,
        swap_decks: bool = False,
    ):
        self._sink = sink
        self._version = rekordbox_version
        self.requested_version = rekordbox_version
        self.discovery_enabled = True
        self._root = root or Path(__file__).resolve().parents[2]
        self._layout_root = layout_root or self._root
        self._swap_decks = load_swap_preference(self._root, swap_decks)
        self._interval = max(0.02, poll_interval)
        self._task: asyncio.Task | None = None
        self._layout: dict | None = None
        self._state: _Discovered | None = None
        self._current_master_block: int | None = None
        self._discovered_at = 0.0
        self._pair_retry_after = PAIR_RETRY_SECONDS
        self._slots_logged_at = 0.0
        self._inconclusive_logged_at = 0.0
        # When every pointer slot first read as nothing. Reset the moment one
        # reads again, so only a sustained absence publishes "no master".
        self._empty_slots_since: float | None = None
        # Last majority selected by the MASTER pointer slots.  Logging only an
        # actual edge keeps the 20Hz poll quiet while preserving the one piece
        # of evidence needed when rekordbox and BLITZ PULSE disagree: which address
        # won, by how many slots, and which runtime deck label owned it then.
        # Addresses and counters are explicitly permitted observation output;
        # no memory content is retained here.
        self._last_slot_selection: int | None = None
        self._new_master_block: int | None = None
        self._new_master_seen = 0
        self._process: ReadOnlyWindowsProcess | None = None

    async def start(self) -> None:
        self._layout = self._load_layout()
        self._task = asyncio.create_task(self._monitor())
        if self._layout is None:
            log.info(
                "clean-room READ ONLY provider started for rekordbox %s; "
                "no validated layout, staying on the observation fallback",
                self._version,
            )
        else:
            log.info(
                "clean-room READ ONLY provider started for rekordbox %s with a validated layout",
                self._version,
            )

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self._close_process()

    def swap_decks(self) -> bool:
        """Turn the deck pair around, now and next time.

        Applied to the live mapping so it takes effect without the forty-second
        rediscovery, and remembered so the correction survives a restart. If the
        blocks land in a different order next time rekordbox starts, the button
        is there to press again — this is a preference, not a measurement.
        """
        self._swap_decks = not self._swap_decks
        if self._state is not None:
            self._state.swap_pair()
            log.info("deck numbering: %s", self._state.describe())
        save_swap_preference(self._root, self._swap_decks)
        return self._swap_decks

    def calibrate_current_master(self, deck: int) -> tuple[int, int] | None:
        """Label the block currently selected by MASTER with a physical deck number.

        rekordbox exposes no verified deck-number field. This explicit user
        calibration is therefore the honest way to attach Deck 1..4 labels to
        already-validated MASTER transport blocks.
        """
        if self._state is None or self._current_master_block is None or deck < 1:
            return None
        previous = self._state.deck_of(self._current_master_block)
        if previous is None:
            previous = self._state.adopt(self._current_master_block)
        self._state.assign_number(self._current_master_block, deck)
        log.info("deck calibration: current MASTER deck %d -> %d", previous, deck)
        return previous, deck

    def _load_layout(self) -> dict | None:
        path = self._layout_root / "bridge" / "layouts" / f"{_normalise(self._version)}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or payload.get("format") not in LAYOUT_FORMATS:
            return None
        if not isinstance(payload.get("rekordbox_version"), str):
            return None
        target = _normalise(self._version)
        if target == "unknown" or _normalise(payload["rekordbox_version"]) != target:
            return None
        if payload.get("validated") is not True:
            return None
        return payload

    async def _monitor(self) -> None:
        """Poll forever. The only thing that ends this loop is cancellation.

        An unhandled exception here used to kill the task outright, and because
        a dead asyncio task raises nothing at anyone, the bridge simply stopped
        reporting deck positions with no line in the log. Everything downstream
        then degrades quietly: no positions means no load is ever seen, so a
        track loaded onto a deck gets attributed to nothing at all.
        """
        last_available: bool | None = None
        last_master: int | None = None
        while True:
            try:
                await self._monitor_once_forever(
                    last_available=last_available, last_master=last_master
                )
                return
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001 - the loop must outlive its own bugs
                log.exception("deck monitor failed; retrying in %.0fs", MONITOR_RETRY_SECONDS)
                self._state = None
                last_available = None
                last_master = None
                await self._sink.set_provider_connected(
                    self.name, False, degraded=True, version=self._version
                )
                await asyncio.sleep(MONITOR_RETRY_SECONDS)

    async def _monitor_once_forever(
        self, *, last_available: bool | None, last_master: int | None
    ) -> None:
        retry = None
        retry_state = None
        try:
            while True:
                # Switch layouts between scans on this task. A version change
                # during a worker-thread scan must never relabel its addresses.
                if self.requested_version != self._version or (
                    not self.discovery_enabled and self._state is not None
                ):
                    self._close_process()
                    self._state = None
                    self._current_master_block = self._new_master_block = None
                    self._new_master_seen = 0
                    self._last_slot_selection = self._empty_slots_since = None
                    last_master = last_available = None
                    self._version = self.requested_version
                    self._layout = self._load_layout()
                    await self._sink.set_provider_connected(
                        self.name, False, degraded=True, version=self._version
                    )
                if not self.discovery_enabled:
                    await asyncio.sleep(1.0)
                    continue
                if self._layout is None:
                    available = await asyncio.to_thread(self._probe_access)
                    if available != last_available:
                        log.info(
                            "rekordbox READ ONLY access %s; awaiting validated layout",
                            "available" if available else "unavailable",
                        )
                        last_available = available
                    # Access alone is not a data connection. Never claim CONNECTED
                    # until Deck/PLAY/MASTER values pass independent validation.
                    await asyncio.sleep(1.0)
                    continue

                if self._state is None:
                    # A worker cannot be stopped mid-scan. Discard its old result
                    # before starting discovery for a new process or layout.
                    if retry is not None:
                        await asyncio.gather(retry, return_exceptions=True)
                        retry = retry_state = None
                        continue
                    self._state = await asyncio.to_thread(self._discover)
                    if self.requested_version != self._version or not self.discovery_enabled:
                        self._state = None
                        continue
                    if self._state is None:
                        await self._sink.set_provider_connected(
                            self.name, False, degraded=True, version=self._version
                        )
                        await asyncio.sleep(2.0)
                        continue
                    log.info(
                        "master transport discovered: %d candidates, %d master pointers",
                        len(self._state.candidates),
                        len(self._state.pointer_slots),
                    )
                    # Addresses only, which the observation rules allow, and the
                    # one thing needed to tell a mislabelled deck from a moving
                    # one when someone reports the decks are the wrong way round.
                    log.info("deck numbering: %s", self._state.describe())
                    self._discovered_at = time.monotonic()
                    self._pair_retry_after = PAIR_RETRY_SECONDS
                    # Position only: identity and deck numbers are not available
                    # from memory, so the bridge stays degraded on purpose.
                    await self._sink.set_provider_connected(
                        self.name, True, degraded=True, version=self._version
                    )

                # Discovery run against a rekordbox with nothing loaded sees
                # almost nothing — measured at 9 transport candidates against
                # 143 with tracks on the decks — and comes away with one deck.
                # Every load then lands on that one deck. Try again once the DJ
                # has actually put something on the other deck.
                if (
                    retry is None
                    and self._state.confirmed_deck_count < DECK_BLOCKS_EXPECTED
                    and time.monotonic() - self._discovered_at > self._pair_retry_after
                ):
                    log.info("looking for the second deck while continuing to poll")
                    retry_state = self._state
                    retry = asyncio.create_task(asyncio.to_thread(self._discover))
                if retry is not None and retry.done():
                    finished, original = retry, retry_state
                    retry = retry_state = None
                    try:
                        found = finished.result()
                    except Exception:
                        log.exception("second deck scan failed; retaining active decks")
                        found = None
                    # A MASTER edge may already have completed the pair while
                    # the independent scan was running. Never undo that edge.
                    if (original is not self._state
                            or self._state.confirmed_deck_count >= DECK_BLOCKS_EXPECTED):
                        continue
                    if found is not None and found.pid != self._state.pid:
                        found = None
                    previous = dict(self._state.numbers())
                    # Timed from the end of the attempt, not its start. Started
                    # at the beginning, a 25s discovery left 20s of polling out
                    # of every 45 and the loop spent most of its life blind.
                    self._discovered_at = time.monotonic()
                    if found is not None:
                        found.preserve_numbers(previous)
                        carried = await asyncio.to_thread(
                            self._carry_over_decks, found, previous
                        )
                        self._state = found
                        self._new_master_block = None
                        self._new_master_seen = 0
                        if (
                            self._current_master_block in found._unconfirmed
                            or found.deck_of(self._current_master_block) is None
                        ):
                            self._current_master_block = None
                        if last_master in found._unconfirmed:
                            # invalidate_deck withdraws this MASTER below. Do
                            # not later clear a newly assigned identity again
                            # when its reserved number is reused on first poll.
                            last_master = None
                        for block in found._unconfirmed:
                            await self._sink.invalidate_deck(found.deck_of(block))
                        for block in carried:
                            log.info(
                                "kept deck block 0x%X, which this pass did not return",
                                block,
                            )
                        log.info("deck numbering: %s", found.describe())
                    if self._state.confirmed_deck_count < DECK_BLOCKS_EXPECTED:
                        self._pair_retry_after = min(
                            self._pair_retry_after * 2, PAIR_RETRY_MAX_SECONDS
                        )
                    else:
                        self._pair_retry_after = PAIR_RETRY_SECONDS

                reading = await asyncio.to_thread(self._poll)
                if self.requested_version != self._version or not self.discovery_enabled:
                    continue
                if reading is None:
                    log.info("deck blocks no longer read; rediscovering")
                    self._state = None
                    last_master = None
                    await self._sink.set_provider_connected(
                        self.name, False, degraded=True, version=self._version
                    )
                    continue
                master, positions = reading
                await self._sink.observe_provider_packet(self.name)
                for block, position in sorted(positions.items()):
                    deck = self._state.deck_of(block)
                    if deck is not None:
                        await self._sink.observe_deck_position(deck, position)
                if master is not None:
                    await self._sink.observe_master_position(positions[master])
                if master != last_master:
                    # The instant that matters: a deck became MASTER. Its track
                    # was resolved while it was cueing, so the switch needs no
                    # lookup and no rediscovery.
                    # A pair rediscovery can replace every block address.  If
                    # the old master no longer exists in the new topology, the
                    # same numeric label does not mean "unchanged" — it names a
                    # different block and its old title association is unsafe.
                    remapped = (
                        last_master is not None
                        and self._state.deck_of(last_master) is None
                    )
                    last_master = master
                    await self._sink.observe_tempo_master(
                        None if master is None else self._state.adopt(master),
                        force=remapped,
                        reset_identity=remapped,
                    )
                await asyncio.sleep(self._interval)
        except asyncio.CancelledError:
            return
        finally:
            if retry is not None:
                retry.cancel()
                await asyncio.gather(retry, return_exceptions=True)

    def _discover(self) -> "_Discovered | None":
        layout = self._layout or {}
        discovery = layout.get("discovery", {})
        enumerate_step = discovery.get("step_1_enumerate_objects", {})
        transport_step = discovery.get("step_2_keep_transports", {})
        master_step = discovery.get("step_3_pick_the_master", {})
        delta = _as_int(enumerate_step.get("self_pointer_delta"), 0xA0)
        frames_offset = _as_int(transport_step.get("frames_offset"), 0x10)
        seconds_offset = _as_int(transport_step.get("seconds_offset"), 0x18)
        min_referrers = int(master_step.get("min_referrers", 10))
        granule_shift = int(master_step.get("granule_shift", 16))

        try:
            self_scan = find_self_referential_slots(
                expected_version=_normalise(self._version),
                deltas=[delta], max_delta=0x2000, max_bytes=8 * 1024**3, max_matches=8192
            )
            key = f"0x{delta:X}"
            if self_scan["results_truncated"][key]:
                log.warning("self-pointer list truncated; discovery abandoned this round")
                return None
            pid = self_scan["pid"]
            bases = [int(address, 16) - delta for address in self_scan["matches"][key]]
            probe = probe_transport_candidates(
                bases,
                frames_offset=frames_offset,
                seconds_offset=seconds_offset,
                expected_pid=pid,
            )
            candidates = [int(row["base"], 16) for row in probe["candidates"]]
            if not candidates:
                return None
            counts = count_pointer_references(candidates, expected_pid=pid, max_bytes=8 * 1024**3)
            shortlist = [
                base
                for base in candidates
                if counts["counts"][f"0x{base:X}"] >= min_referrers
            ]
            if not shortlist:
                return None
            referrers: dict[str, list[str]] = {}
            for index in range(0, len(shortlist), POINTER_TARGET_MAX):
                scan = find_pointer_references(
                    shortlist[index : index + POINTER_TARGET_MAX],
                    expected_pid=pid,
                    max_bytes=8 * 1024**3,
                    max_matches=128,
                )
                referrers.update(scan["matches"])
        except (OSError, RuntimeError) as error:
            log.info("discovery could not complete: %s", error)
            return None

        best: tuple[int, int, int] | None = None
        best_slots: list[int] = []
        for base in shortlist:
            label = f"0x{base:X}"
            external = [
                int(value, 16)
                for value in referrers.get(label, [])
                if int(value, 16) != base + delta
            ]
            granules = len({value >> granule_shift for value in external})
            score = (granules, counts["counts"][label], base)
            if best is None or score > best:
                best = score
                best_slots = sorted(external)
        if best is None:
            return None
        master = best[2]
        runtime = layout.get("runtime", {})
        quorum = int(runtime.get("master_pointer_slots", {}).get("quorum", 3))
        return _Discovered(
            pid=pid,
            candidates=frozenset(candidates),
            # Keep every referrer found for the winning master block.  The
            # address scan is already capped at 128 retained matches *after*
            # scanning to completion; slicing that complete result down to the
            # lowest eight addresses selected an arbitrary subset.  Observed
            # 2026-08-31: 22 external referrers, 19 re-targeted Deck 1 -> 2 -> 1
            # with MASTER and three stayed deck-specific.  The lowest eight all
            # happened to be static, so runtime never saw a MASTER edge.  The
            # majority logic in _poll exists precisely to outvote those static
            # or transient referrers and therefore needs the full retained set.
            pointer_slots=best_slots,
            quorum=quorum,
            frames_offset=frames_offset,
            seconds_offset=seconds_offset,
            # Do not guess the other deck from proximity.  A 2026-08-31 run
            # found a transport-looking neighbour next to the startup master,
            # while the real other deck was 0x819B3F0 away.  The guess consumed
            # Deck 2 and pushed the real block selected by MASTER into Deck 3.
            # Only a block actually selected by the MASTER majority earns a
            # public deck number; the second one is learned on its first edge.
            deck_blocks=[master],
            swap=self._swap_decks,
        )

    @staticmethod
    def _near_a_deck(state: "_Discovered", value: int) -> bool:
        """Whether an address could be a deck, given the ones already known.

        A value already admitted by startup's full transport scan is valid at
        any distance.  Observed 2026-08-31: Deck 1 and Deck 2 were about 135MB
        apart, yet the latter was one of the 174 independently enumerated
        transport candidates and became the full-scan winner under MASTER 2.

        The distance bound remains useful only for a target absent from that
        startup set (for example a zero-position deck that becomes visible
        later).  It still rejects an unrelated stale pointer far from every
        known block, without throwing away an already verified candidate.
        """
        if value in state.candidates or state.deck_of(value) is not None:
            return True
        return any(
            abs(value - block) <= DECK_REGION_WINDOW for block in state.deck_blocks
        )

    def _carry_over_decks(
        self, found: "_Discovered", previous: dict[int, int]
    ) -> list[int]:
        """Keep deck blocks earned before a rediscovery that this pass lost.

        ``_discover`` only ever returns the single block the MASTER pointers
        select while it runs. A pass started to look for the partner therefore
        comes back holding one deck — and if the DJ moved MASTER during the
        twenty-five seconds it took, that one deck is the *other* one. Replacing
        the state with it throws away the deck already earned, and the pair can
        never complete because the two real blocks are never both present.

        Observed 2026-09-02 (portable build, one rekordbox process, admin page
        stuck at "1/2" for five minutes): ``0x2062FD8E680`` and ``0x20600B75890``
        took turns being "deck 1" across five consecutive rediscoveries, each
        one erasing what the last had found.

        Readable carried addresses reserve their old labels, but do not publish
        positions until this discovery's MASTER slots confirm them. Their old
        identity and motion evidence is withdrawn by the monitor. A newly
        confirmed target can reuse an unconfirmed reservation, so a stale
        startup object cannot consume a third label in a two-deck session.
        """
        if self._state is not None and found.pid != self._state.pid:
            # A different process. Old addresses mean nothing in it.
            return []
        missing = {
            block: number
            for block, number in previous.items()
            if found.deck_of(block) is None
        }
        if not missing:
            return []
        try:
            process = self._open_process()
            if process.pid != found.pid:
                return []
            kept = {
                block: number
                for block, number in missing.items()
                if self._transport_seconds(process, block, state=found) is not None
            }
        except OSError:
            self._close_process()
            return []
        if not kept:
            return []
        found.keep_blocks(kept)
        # Readability only proves a transport-shaped object still exists. It
        # does not prove the new MASTER slots ever select it (September 13:
        # the startup object survived and consumed a third deck label).
        found._unconfirmed.update(kept)
        return sorted(kept)

    def _transport_seconds(
        self, process, block: int, *, state: "_Discovered | None" = None
    ) -> float | None:
        """The block's play position, or None if it is not a transport block.

        Step 2's rule, applied to one address: ``frames / sample_rate ==
        seconds``, with the zero case kept because a deck cued at the start of a
        track satisfies it honestly.
        """
        state = state or self._state
        if state is None:
            return None
        try:
            frames_bytes = process.read(block + state.frames_offset, 8)
            seconds_bytes = process.read(block + state.seconds_offset, 8)
        except OSError:
            return None
        if len(frames_bytes) != 8 or len(seconds_bytes) != 8:
            return None
        frames = struct.unpack("<Q", frames_bytes)[0]
        seconds = struct.unpack("<d", seconds_bytes)[0]
        if not math.isfinite(seconds) or seconds < 0:
            return None
        if frames == 0 and seconds == 0.0:
            return 0.0
        if frames == 0 or seconds == 0.0:
            return None
        for rate in SAMPLE_RATES:
            expected = frames / rate
            if abs(expected - seconds) <= TRANSPORT_TOLERANCE * max(expected, seconds):
                return float(seconds)
        return None

    def _poll(self) -> "tuple[int, dict[int, float]] | None":
        """The current master block and every known deck's position.

        Returns None when the pointer quorum no longer describes one master, which
        is the signal to rediscover.
        """
        state = self._state
        if state is None:
            return None
        try:
            # Reused across polls. Opening it means walking the whole process
            # table to find rekordbox — measured at 7ms, paid ten times a second
            # for an answer that cannot change while the pid stays the same. The
            # handle is READ ONLY either way.
            process = self._open_process()
            if process.pid != state.pid:
                self._close_process()
                return None
            # Read every slot and take the majority rather than demanding
            # unanimity. The referrer scan cannot tell a MASTER pointer from a
            # transient referrer that merely held the address at scan time — a
            # stack slot did exactly that in an earlier session — and one such
            # slot must not cost a 25-second rediscovery.
            seen: list[int] = []
            for address in state.pointer_slots:
                try:
                    payload = process.read(address, 8)
                except OSError:
                    continue
                if len(payload) != 8:
                    continue
                value = struct.unpack("<Q", payload)[0]
                if not self._near_a_deck(state, value):
                    # A slot still holding an address from an earlier topology.
                    # Harmless while the real MASTER pointers outvote it, and
                    # decisive the moment they clear — which is exactly when it
                    # used to win.
                    continue
                # Do not require the target to have appeared in startup's
                # transport candidate set.  A deck sitting at zero can be
                # absent there; when MASTER moves onto it, several independently
                # observed MASTER slots selecting the same address are stronger
                # evidence than that incomplete startup enumeration.  The
                # target still has to pass the established transport rule below
                # before it is accepted.
                seen.append(value)
            # What the slots hold when they disagree. The referrer scan cannot
            # tell a MASTER pointer from something that merely held the address
            # when it ran, so a set of slots that never follows a MASTER change
            # is what to look at when rekordbox says one deck and BLITZ PULSE says
            # another. Addresses and counts only, and rarely.
            if (
                len(set(seen)) > 1
                and time.monotonic() - self._slots_logged_at > SLOT_LOG_SECONDS
            ):
                self._slots_logged_at = time.monotonic()
                tally = {value: seen.count(value) for value in set(seen)}
                log.info(
                    "master pointer slots disagree: %s",
                    ", ".join(
                        f"0x{value:X} x{count} (deck {state.deck_of(value) or '?'})"
                        for value, count in sorted(tally.items(), key=lambda item: -item[1])
                    ),
                )
            # No master is a state, not a failure. Stopping every deck clears
            # the MASTER pointer, and treating that as "the layout is lost" threw
            # away perfectly good deck blocks and spent thirty seconds finding
            # them again — during which nothing could be attributed to a deck at
            # all. Measured: a track loaded 0.2s into one of those windows was
            # held until it expired, and vanished. Keep reporting the decks; the
            # master simply becomes None until a deck claims it again.
            master: int | None = None
            inconclusive = False
            if not seen:
                # Nothing readable at all. That is either every deck stopped or
                # a slot caught mid-rewrite, and one poll cannot tell them
                # apart — so wait for it to persist rather than blinking MASTER
                # off and on again. See EMPTY_SLOTS_HOLD_SECONDS.
                if self._empty_slots_since is None:
                    self._empty_slots_since = time.monotonic()
                if time.monotonic() - self._empty_slots_since < EMPTY_SLOTS_HOLD_SECONDS:
                    inconclusive = True
            else:
                self._empty_slots_since = None
            if seen:
                busiest = max(set(seen), key=seen.count)
                votes = seen.count(busiest)
                # A majority of one is not a majority. ``min(quorum, len(seen))``
                # collapsed the layout's quorum of three to one whenever a single
                # slot was the only one left holding a plausible address, and the
                # deck-specific referrers that never follow MASTER are exactly the
                # slots that survive such a moment.
                #
                # Observed 2026-09-02, during a long blend with both decks
                # playing: 20 slots on deck 2 and one static slot on deck 1. Twice
                # the 20 briefly read as nothing, the lone dissenter won 1/1, and
                # MASTER went 2 -> 1 -> 2 inside 107ms — two spurious
                # master_track_changed events and two crossfades each time. The
                # longer the mix, the more chances to hit one.
                #
                # A real edge is not affected: the following majority moves
                # together, so a genuine change arrives as 19/20 or 20/21.
                needed = min(state.quorum, len(state.pointer_slots))
                if votes >= needed and votes * 2 > len(seen):
                    if busiest in state.candidates:
                        master = busiest
                    elif self._transport_seconds(process, busiest) is not None:
                        master = busiest
                        log.info("MASTER selected a newly visible transport block")
                else:
                    inconclusive = True
            if inconclusive:
                self._new_master_block = None
                self._new_master_seen = 0
                # Too little agreement to move MASTER, and too much to call it
                # "no master": something still points at a deck. Keep publishing
                # the master already established and say nothing, rather than
                # letting a poll that knows nothing change what is on screen.
                if time.monotonic() - self._inconclusive_logged_at > SLOT_LOG_SECONDS:
                    self._inconclusive_logged_at = time.monotonic()
                    log.info(
                        "MASTER pointer sample too weak to move MASTER: %d/%d slots; holding deck %s",
                        seen.count(max(set(seen), key=seen.count)) if seen else 0,
                        len(seen),
                        state.deck_of(self._current_master_block or 0) or "?",
                    )
                positions = self._deck_positions(process, state, state.deck_blocks)
                if not positions:
                    return None
                held = self._current_master_block
                return (held if held in positions else None, positions)
            if master != self._last_slot_selection:
                if master is None:
                    log.info(
                        "MASTER pointer selection changed: none (%d valid slots)",
                        len(seen),
                    )
                else:
                    log.info(
                        "MASTER pointer selection changed: 0x%X x%d/%d (deck %s)",
                        master,
                        seen.count(master),
                        len(seen),
                        state.deck_of(master) or "?",
                    )
                self._last_slot_selection = master
            if master is None:
                self._new_master_block = None
                self._new_master_seen = 0
                positions = self._deck_positions(process, state, state.deck_blocks)
                return None if not positions else (None, positions)
            previous_master = self._current_master_block
            # The MASTER pointers are the strongest evidence we have: anything
            # their majority repeatedly selects is a deck by definition. A
            # transport-looking neighbour is not enough; one such guess once
            # consumed Deck 2 and pushed the actual MASTER into Deck 3.
            if state.deck_of(master) is None or master in state._unconfirmed:
                # A new deck costs a number that the admin page then shows, so
                # it has to be more than a single reading. One odd value on one
                # poll used to be enough, and produced a DECK 3 on a two-deck
                # setup — which then collected tracks nobody could see.
                if self._new_master_block != master:
                    self._new_master_block = master
                    self._new_master_seen = 1
                else:
                    self._new_master_seen += 1
                if self._new_master_seen < NEW_DECK_CONFIRMATIONS:
                    await_confirmation = True
                else:
                    await_confirmation = False
                    # Record the actual gap for diagnosis only.  It is not a
                    # discovery rule: the same process has produced a real pair
                    # 0x819B3F0 apart, disproving the earlier small lattice.
                    gaps = "; ".join(
                        f"deck {number} +0x{master - block:X}" if master > block
                        else f"deck {number} -0x{block - master:X}"
                        for block, number in sorted(state.numbers().items(), key=lambda i: i[1])
                    )
                    known_before = len(state.deck_blocks)
                    state.adopt(master)
                    log.info(
                        "MASTER named a new deck block 0x%X (%s)", master, gaps or "the first"
                    )
                    if len(state.deck_blocks) == known_before:
                        log.info("a guessed deck block gave up its number to MASTER")
                    log.info("deck numbering: %s", state.describe())
                if await_confirmation:
                    # Report the decks we do know and wait for the next poll to
                    # agree before giving this block a number of its own. Not a
                    # failure, so never a rediscovery: the layout is intact and
                    # this is only a moment of doubt about one address. Keep the
                    # outgoing MASTER published during these few polls; emitting
                    # None here briefly cleared NOW PLAYING on every first switch
                    # to a newly learned real deck.
                    positions = self._deck_positions(process, state, state.deck_blocks)
                    return (
                        previous_master if previous_master in positions else None,
                        positions,
                    )
            else:
                self._new_master_block = None
                self._new_master_seen = 0
            self._current_master_block = master
            positions = self._deck_positions(process, state, {master, *state.deck_blocks})
        except OSError:
            # The handle may be the thing that went bad; drop it so the next
            # poll opens a fresh one rather than failing forever.
            self._close_process()
            return None
        if master not in positions:
            # The master block itself stopped reading, but the others may not
            # have. Keep the decks alive rather than blacking out for a
            # rediscovery; the master resolves again on a later poll.
            return (None, positions) if positions else None
        return master, positions

    @staticmethod
    def _deck_positions(process, state: "_Discovered", blocks) -> dict[int, float]:
        """Play position for each block that still reads as one."""
        positions: dict[int, float] = {}
        for block in blocks:
            if block in state._unconfirmed:
                continue
            try:
                payload = process.read(block + state.seconds_offset, 8)
            except OSError:
                continue
            if len(payload) != 8:
                continue
            value = struct.unpack("<d", payload)[0]
            if value == value and value >= 0:  # not NaN, not nonsense
                positions[block] = float(value)
        return positions

    def _open_process(self) -> ReadOnlyWindowsProcess:
        if self._process is None:
            self._process = ReadOnlyWindowsProcess("rekordbox.exe")
        return self._process

    def _close_process(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            try:
                process.close()
            except OSError:
                pass

    @staticmethod
    def _probe_access() -> bool:
        try:
            with ReadOnlyWindowsProcess("rekordbox.exe") as process:
                process.image_path()
            return True
        except OSError:
            return False


class _Discovered:
    __slots__ = (
        "pid",
        "candidates",
        "pointer_slots",
        "quorum",
        "frames_offset",
        "seconds_offset",
        "_deck_numbers",
        "_guessed",
        "_unconfirmed",
    )

    def __init__(
        self,
        *,
        pid: int,
        candidates: frozenset[int],
        pointer_slots: list[int],
        quorum: int,
        frames_offset: int,
        seconds_offset: int,
        deck_blocks: list[int] | None = None,
        swap: bool = False,
    ):
        self.pid = pid
        self.candidates = candidates
        self.pointer_slots = pointer_slots
        self.quorum = max(1, quorum)
        self.frames_offset = frames_offset
        self.seconds_offset = seconds_offset
        # Numbered by address. No observed structure numbers the decks, so this
        # is a labelling heuristic rather than a fact read out of rekordbox —
        # but it is the one that matches what the DJ sees: the transport blocks
        # are laid out in deck order, with Deck 1 the lower of the pair
        # (0x...15B60 for Deck 1 against 0x...164C0 for Deck 2, observed across
        # several sessions).
        #
        # Numbering by first sight instead ties Deck 1 to whichever deck merely
        # happened to be MASTER when discovery ran, which is arbitrary and put
        # the track playing on Deck 1 under Deck 2 in the admin page.
        #
        # Both blocks are normally known here: an empty deck still has its
        # object on the heap and still satisfies the transport rule, at zero.
        blocks = sorted(deck_blocks or [])
        if swap and len(blocks) >= 2:
            # Only the first pair is swapped; a third block keeps its place.
            blocks[0], blocks[1] = blocks[1], blocks[0]
        self._deck_numbers: dict[int, int] = {
            block: number for number, block in enumerate(blocks, 1)
        }
        # Blocks the neighbour search picked by proximity rather than ones the
        # MASTER pointer named. Weaker evidence, and the first to give way.
        self._guessed: set[int] = set()
        self._unconfirmed: set[int] = set()

    @property
    def deck_blocks(self) -> list[int]:
        return list(self._deck_numbers)

    @property
    def confirmed_deck_count(self) -> int:
        # A reserved label cannot publish a position. Counting it here can
        # permanently disable the retry while the UI is still waiting at 1/2.
        return len(self._deck_numbers.keys() - self._unconfirmed)

    def deck_of(self, block: int) -> int | None:
        return self._deck_numbers.get(block)

    def _displaceable_guess(self) -> int | None:
        """A proximity guess that should stand aside for MASTER's evidence."""
        if len(self._deck_numbers) < DECK_BLOCKS_EXPECTED:
            return None
        # The highest-numbered guess, so the deck found first keeps its place.
        guesses = [block for block in self._deck_numbers if block in self._guessed]
        if not guesses:
            return None
        return max(guesses, key=lambda block: self._deck_numbers[block])

    def numbers(self) -> dict[int, int]:
        return dict(self._deck_numbers)

    def preserve_numbers(self, previous: dict[int, int]) -> None:
        """Keep the numbers a rediscovery would otherwise reshuffle.

        A deck that is on air must not change number. The engine keys its track,
        its transport and its master flag by that number, so renumbering moves
        the track with it and the video follows. Continuity wins over the
        address ordering here; if the labels end up the wrong way round, the
        admin page has a button for that.
        """
        for block, number in previous.items():
            current = self._deck_numbers.get(block)
            if current is None or current == number:
                continue
            displaced = next(
                (other for other, value in self._deck_numbers.items() if value == number), None
            )
            self._deck_numbers[block] = number
            if displaced is not None:
                self._deck_numbers[displaced] = current

    def keep_blocks(self, kept: dict[int, int]) -> None:
        """Re-admit deck blocks a rediscovery did not return, at their old numbers.

        The number a deck already has is what the engine keys its track, its
        transport and its master flag by, so that is what has to survive; a
        block this pass found and numbered the same is moved up rather than
        allowed to displace it.

        A re-admitted block is also re-admitted as a MASTER pointer target. It
        was one before this pass ran, and without that, MASTER moving back onto
        it reads as the pointer leaving the candidate set — which costs the
        rediscovery this method exists to make unnecessary.
        """
        numbers = dict(kept)
        used = set(numbers.values())
        for block in sorted(self._deck_numbers, key=lambda item: self._deck_numbers[item]):
            if block in numbers:
                continue
            number = self._deck_numbers[block]
            while number in used:
                number += 1
            numbers[block] = number
            used.add(number)
        self._deck_numbers = dict(sorted(numbers.items(), key=lambda item: item[1]))
        self._guessed &= set(self._deck_numbers)
        self.candidates = self.candidates | set(kept)

    def order_pair_by_address(self, swap: bool) -> None:
        """Number the pair the way discovery itself would have.

        A partner found by the neighbour search arrives after the master has
        already been numbered, so it gets appended — and Deck 1 then means
        "whichever deck happened to be master when the bridge started". That is
        arbitrary and differs between runs, which is what stopped the swap
        preference from holding: the same setting meant opposite things on
        different nights. Ordering by address makes it mean one thing.

        Only for a pair, and only worth doing before either deck has been given
        a track — the caller decides that, because renumbering a deck that is
        on air would take its track with it.
        """
        blocks = sorted(self._deck_numbers)
        if len(blocks) != 2:
            return
        if swap:
            blocks.reverse()
        self._deck_numbers = {block: number for number, block in enumerate(blocks, 1)}

    def swap_pair(self) -> None:
        """Exchange the numbers on decks 1 and 2, leaving any others alone."""
        blocks = {number: block for block, number in self._deck_numbers.items()}
        if 1 in blocks and 2 in blocks:
            self._deck_numbers[blocks[1]] = 2
            self._deck_numbers[blocks[2]] = 1

    def assign_number(self, block: int, number: int) -> None:
        """Assign one observed block a user-supplied physical deck label."""
        current = self._deck_numbers.get(block)
        if current == number:
            return
        displaced = next(
            (other for other, value in self._deck_numbers.items() if value == number), None
        )
        self._deck_numbers[block] = number
        if displaced is not None and current is not None:
            self._deck_numbers[displaced] = current
        elif displaced is not None:
            del self._deck_numbers[displaced]

    def describe(self) -> str:
        return ", ".join(
            f"deck {number} = 0x{block:X}"
            for block, number in sorted(self._deck_numbers.items(), key=lambda item: item[1])
        )

    def adopt(self, block: int, *, guessed: bool = False) -> int:
        """Learn a deck block found after discovery, keeping every number stable.

        Appended above the decks already numbered, never inserted among them by
        address. Inserting would shift the deck that is on air to a different
        number, and its track, its transport and its Now Playing would all move
        with it mid-play. A late block may therefore carry a number that does
        not match its position on the controller; a wrong label on a deck that
        has just appeared is worth far less than a correct one that moves.

        ``guessed`` marks a block the neighbour search picked by proximity
        rather than one the MASTER pointer named. MASTER only ever selects a
        real deck, so when it names a block we do not have and the pair is
        already full, a guessed member gives up its place rather than the DJ
        getting a Deck 3 they do not own.
        """
        number = self._deck_numbers.get(block)
        if number is not None:
            self._unconfirmed.discard(block)
        if number is None:
            # Reuse an inactive reservation before inventing Deck 3. No track
            # association survives this reservation: the sink cleared it at
            # rediscovery, before any new position can reach the engine.
            if self._unconfirmed and not guessed:
                displaced = min(self._unconfirmed, key=self._deck_numbers.get)
                number = self._deck_numbers.pop(displaced)
                self._unconfirmed.remove(displaced)
                self._deck_numbers[block] = number
                self.candidates = self.candidates | {block}
                return number
            displaced = self._displaceable_guess() if not guessed else None
            if displaced is not None:
                number = self._deck_numbers.pop(displaced)
                self._guessed.discard(displaced)
                self._deck_numbers[block] = number
                self.candidates = self.candidates | {block}
                return number
            number = max(self._deck_numbers.values(), default=0) + 1
            self._deck_numbers[block] = number
            if guessed:
                self._guessed.add(block)
            # A block accepted as a deck has to be accepted as a master pointer
            # target too. Otherwise MASTER moving onto it reads as the pointer
            # leaving the candidate set, and the switch the DJ just made costs a
            # forty-second rediscovery instead of being instant.
            self.candidates = self.candidates | {block}
        return number


def _as_int(value, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError:
            return default
    return default


def _normalise(version: str | None) -> str:
    from bridge.compatibility import normalized_version

    return normalized_version(version) or "unknown"
