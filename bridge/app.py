from __future__ import annotations

import asyncio
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from bridge.compatibility import deck_link_supported, inspect_compatibility
from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine
from bridge.providers.file_access import FileAccessProvider
from bridge.providers.history import HistoryProvider
from bridge.providers.mock import MockProvider
from server.config import AppConfig, RESOURCE_ROOT
from server.logging_setup import get_logger

log = get_logger("bridge.app")
_WEB_DIR = Path(__file__).resolve().parent / "web"

# Recorded at import, which is as close to "when this build started running" as
# the process can get. The launcher compares it against the source files on disk
# to tell a live bridge from one left over by an earlier, older run.
PROCESS_ID = os.getpid()
STARTED_AT = time.time()

# Reading rekordbox's memory — the whole of the MASTER-follows-the-deck feature,
# and the observation endpoints that derived it — goes through the Windows
# memory API. Elsewhere those modules cannot even be imported, since
# ``ctypes.wintypes`` is Windows-only, so the import itself is what is guarded.
# macOS keeps load detection, which never touches the process at all.
if deck_link_supported():
    from bridge.observation import (
        REGION_FILTERS,
        find_pointer_references,
        find_texts,
        survey_regions,
    )
    from bridge.providers.direct_memory import DirectMemoryProvider
    from bridge.windows_process import running_version
else:
    REGION_FILTERS: dict = {}


class NamedTrack(BaseModel):
    artist: str
    title: str


class DebugLoadRequest(BaseModel):
    artist: str = ""
    title: str
    album: str = ""
    track_id: str = ""


class DebugJumpRequest(BaseModel):
    position: float


# Ceilings for the localhost-only observation endpoints. A request may ask for
# less, never more.
_OBSERVE_MAX_BYTES = 4 * 1024**3
_OBSERVE_MAX_MATCHES = 512


def _parse_address(value: str | int) -> int:
    if isinstance(value, int):
        parsed = value
    else:
        text = value.strip()
        try:
            parsed = int(text, 16 if text.lower().startswith("0x") else 10)
        except ValueError as exc:
            raise ValueError(f"invalid address: {value!r}") from exc
    if parsed < 0:
        raise ValueError("address must not be negative")
    return parsed


class ObservationScan(BaseModel):
    max_bytes: int = 512 * 1024**2
    max_matches: int = 128
    start_address: str | int = 0
    max_address: str | int | None = None
    region_filter: str = "private_heap"

    def window_kwargs(self) -> dict:
        if self.region_filter not in REGION_FILTERS:
            raise ValueError(f"region_filter must be one of {list(REGION_FILTERS)}")
        return {
            "start_address": _parse_address(self.start_address),
            "max_address": None if self.max_address is None else _parse_address(self.max_address),
            "region_filter": self.region_filter,
        }

    def as_kwargs(self) -> dict:
        return {
            "max_bytes": min(max(self.max_bytes, 0), _OBSERVE_MAX_BYTES),
            "max_matches": min(max(self.max_matches, 1), _OBSERVE_MAX_MATCHES),
            **self.window_kwargs(),
        }


class ObservationRequest(ObservationScan):
    needle: str | None = None
    needles: list[str] | None = None

    def needle_list(self) -> list[str]:
        values = list(self.needles or ([] if self.needle is None else [self.needle]))
        if not values:
            raise ValueError("needle or needles is required")
        return values


class PointerObservationRequest(ObservationScan):
    targets: list[str | int]

    def target_addresses(self) -> list[int]:
        return [_parse_address(value) for value in self.targets]


def build_bridge_app(config: AppConfig, *, mock: bool = False) -> FastAPI:
    settings = config.bridge
    bus = EventBus()
    engine = EventEngine(
        bus,
        decks=settings.decks,
        settle_seconds=max(0.0, settings.metadata_settle_ms / 1000.0),
        position_epsilon=settings.play_position_epsilon_seconds,
        position_max_step=settings.play_max_forward_step_seconds,
        play_start_samples=settings.play_start_samples,
        play_stop_seconds=settings.play_stop_seconds,
        switch_on_master_before_play=settings.switch_on_master_before_play,
    )

    providers = []
    mock_provider: MockProvider | None = None
    use_mock = mock or settings.provider.casefold() == "mock"

    def current_compatibility():
        return inspect_compatibility(
            RESOURCE_ROOT,
            expected_version=settings.expected_rekordbox_version,
            require_running=not use_mock,
            active_version=running_version() if deck_link_supported() and not use_mock else None,
        )

    compatibility = current_compatibility()
    if use_mock:
        mock_provider = MockProvider(engine, decks=settings.decks)
        providers.append(mock_provider)
    else:
        if deck_link_supported():
            # The pages show a "finding the decks" banner while this is true and
            # not yet connected. Saying so up front is what keeps that banner
            # from appearing on a machine where deck link is never coming.
            engine.deck_link_expected = compatibility.ready
            memory = DirectMemoryProvider(
                engine,
                rekordbox_version=compatibility.target_version,
                root=config.resolve_path("."),
                layout_root=RESOURCE_ROOT,
                swap_decks=settings.swap_decks,
            )
            memory.discovery_enabled = compatibility.ready
            providers.append(memory)
        else:
            log.info(
                "deck link needs the Windows memory API; on %s the video follows "
                "the load instead of the MASTER change",
                sys.platform,
            )
        # Identity at load time: rekordbox opens the audio file when a track is
        # loaded, which History only records once it is played, six seconds
        # later. Watching the file system costs no process access at all.
        providers.append(FileAccessProvider(engine, config))
        if settings.history_fallback_enabled:
            # A fallback, and only that. Load detection watches the audio file
            # being opened and pairs it with the deck whose position jumped, so
            # it knows both the track and the deck. History knows only that
            # something was played about six seconds ago and has to guess the
            # deck — a guess that put tracks on the wrong deck, displaced ones a
            # load had already placed correctly, and put an eight-minute-old
            # track on screen at startup.
            #
            # So it runs when load detection is not there to do the job: an
            # unreadable library, a watcher that could not start, a platform
            # without one. Then it is the only source of identity there is.
            providers.append(
                HistoryProvider(
                    engine,
                    config,
                    should_poll=lambda: not engine.is_provider_connected("file_access"),
                )
            )

    async def watch_version():
        nonlocal compatibility
        while True:
            await asyncio.sleep(1)
            report = await asyncio.to_thread(current_compatibility)
            if report != compatibility:
                compatibility = report
                memory.requested_version = report.target_version
                memory.discovery_enabled = report.ready
                engine.deck_link_expected = report.ready
                # Update the server even when the file watcher stayed connected.
                snapshot = bridge_snapshot()
                await bus.publish({
                    "type": "compatibility_changed",
                    **{key: snapshot[key] for key in (
                        "connection_state", "provider", "rekordbox_version", "compatibility",
                        "deck_link_expected", "deck_link_ready", "deck_link_detected_count",
                        "deck_link_required_count",
                    )},
                })

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for provider in providers:
            await provider.start()
        watcher = None
        if deck_link_supported() and not use_mock:
            watcher = asyncio.create_task(watch_version())
        log.info("Rekordbox Bridge ready")
        try:
            yield
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            for provider in reversed(providers):
                await provider.stop()

    app = FastAPI(title="Rekordbox Bridge", lifespan=lifespan)
    app.state.ctx = SimpleNamespace(
        config=config,
        engine=engine,
        bus=bus,
        providers=providers,
        mock_provider=mock_provider,
        observation_lock=asyncio.Lock(),
    )

    def bridge_snapshot() -> dict:
        snapshot = engine.snapshot()
        if compatibility.state == "WAITING_FOR_REKORDBOX":
            snapshot["rekordbox_version"] = None
        elif not snapshot["rekordbox_version"]:
            snapshot["rekordbox_version"] = compatibility.target_version
        snapshot["compatibility"] = compatibility.as_dict()
        return snapshot

    @app.get("/")
    async def diagnostic_page():
        return FileResponse(_WEB_DIR / "diagnostic.html")

    @app.get("/diagnostic.js")
    async def diagnostic_script():
        return FileResponse(_WEB_DIR / "diagnostic.js", media_type="application/javascript")

    @app.websocket("/events")
    async def events_socket(ws: WebSocket):
        await ws.accept()
        queue = bus.subscribe()
        try:
            await ws.send_json({"type": "bridge_snapshot", **bridge_snapshot()})
            while True:
                event_task = asyncio.create_task(queue.get())
                receive_task = asyncio.create_task(ws.receive())
                done, pending = await asyncio.wait(
                    {event_task, receive_task},
                    timeout=15.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                if receive_task in done:
                    message = receive_task.result()
                    if message.get("type") == "websocket.disconnect":
                        break
                if event_task in done:
                    await ws.send_json(event_task.result())
                elif not done:
                    snapshot = bridge_snapshot()
                    await ws.send_json(
                        {
                            "type": "heartbeat",
                            "connection_state": engine.connection_state.value,
                            "provider": engine.provider,
                            "rekordbox_version": snapshot["rekordbox_version"],
                            "latency_ms": snapshot["latency_ms"],
                            "compatibility": snapshot["compatibility"],
                        }
                    )
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            bus.unsubscribe(queue)

    @app.post("/api/decks/swap")
    async def api_swap_decks():
        """Turn the deck pair around when the labels came out backwards.

        Which block is Deck 1 is a guess — nothing in rekordbox numbers them —
        so this is the correction, applied live rather than through a restart
        and a forty-second rediscovery.
        """
        provider = next((item for item in providers if item.name == "direct_memory"), None)
        if provider is None:
            raise HTTPException(404, "deck link is not running")
        swapped = provider.swap_decks()
        await engine.swap_deck_labels()
        return {"ok": True, "swapped": swapped}

    @app.post("/api/decks/calibrate/{deck}")
    async def api_calibrate_deck(deck: int):
        """Name the currently selected MASTER block as physical Deck 1..4."""
        if deck < 1 or deck > settings.decks:
            raise HTTPException(400, f"deck must be between 1 and {settings.decks}")
        provider = next((item for item in providers if item.name == "direct_memory"), None)
        if provider is None:
            raise HTTPException(404, "deck link is not running")
        result = provider.calibrate_current_master(deck)
        if result is None:
            raise HTTPException(409, "MASTER deck has not been detected yet")
        previous, assigned = result
        if previous != assigned:
            await engine.swap_deck_labels(previous, assigned)
        await engine.reconcile_calibrated_master_identity(assigned)
        return {"ok": True, "previous_deck": previous, "deck": assigned}

    @app.post("/api/decks/clear/{deck}")
    async def api_clear_deck(deck: int):
        """Clear a stale title from a stopped, non-MASTER deck."""
        if deck < 1 or deck > settings.decks:
            raise HTTPException(400, f"deck must be between 1 and {settings.decks}")
        try:
            cleared = await engine.clear_inactive_deck_identity(deck)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        if not cleared:
            raise HTTPException(404, "このDeckに消去できる曲表示はありません")
        return {"ok": True, "deck": deck}

    @app.post("/api/decks/place_named/{deck}")
    async def api_place_named(deck: int, body: NamedTrack):
        try:
            artist, title = await engine.place_named_track(deck, body.artist, body.title)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {"ok": True, "deck": deck, "artist": artist, "title": title}

    @app.post("/api/decks/place_waiting/{deck}")
    async def api_place_waiting_track(deck: int):
        """Put the load that could not be attributed onto the deck the DJ names.

        A track loaded onto a deck resting exactly where it cues moves nothing,
        so no rule can tell which deck it went to — the normal state of both
        decks at the start of a set. The name is kept and shown; this places it.
        """
        if deck < 1 or deck > settings.decks:
            raise HTTPException(400, f"deck must be between 1 and {settings.decks}")
        try:
            artist, title = await engine.place_waiting_track(deck)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"ok": True, "deck": deck, "artist": artist, "title": title}

    @app.get("/api/process")
    async def api_process():
        """Who is answering on this port, and since when.

        A bridge outlives the window it was started from — closing the console
        runs no cleanup — so the next launch finds the port taken and adopts
        whatever is there. That is how a session ends up running yesterday's
        code. The launcher uses this to notice and replace it.
        """
        return {"pid": PROCESS_ID, "started_at": STARTED_AT}

    @app.get("/api/status")
    async def api_status():
        snapshot = bridge_snapshot()
        populated = sum(1 for deck in engine.decks.values() if deck.track is not None)
        return {
            "pid": PROCESS_ID,
            "started_at": STARTED_AT,
            "rekordbox_connected": snapshot["rekordbox_connected"],
            "connection_state": snapshot["connection_state"],
            "provider": snapshot["provider"],
            "rekordbox_version": snapshot["rekordbox_version"],
            "latency_ms": snapshot["latency_ms"],
            "detection_latency_ms": snapshot["detection_latency_ms"],
            "master_switch_latency_ms": snapshot["master_switch_latency_ms"],
            "tempo_master_deck": snapshot["tempo_master_deck"],
            "audible_deck": snapshot["audible_deck"],
            "deck_count": populated,
            "last_event": snapshot["last_event"],
            "compatibility": snapshot["compatibility"],
        }

    @app.get("/api/decks")
    async def api_decks():
        snapshot = bridge_snapshot()
        return {
            "rekordbox_connected": snapshot["rekordbox_connected"],
            "connection_state": snapshot["connection_state"],
            "provider": snapshot["provider"],
            "decks": snapshot["decks"],
            "prepared_track": snapshot["prepared_track"],
            "deck_link_expected": snapshot["deck_link_expected"],
            "deck_link_ready": snapshot["deck_link_ready"],
            "deck_link_detected_count": snapshot["deck_link_detected_count"],
            "deck_link_required_count": snapshot["deck_link_required_count"],
        }

    @app.get("/api/master")
    async def api_master():
        deck = engine.tempo_master_deck
        return {
            "rekordbox_connected": engine.connection_state.value != "DISCONNECTED",
            "connection_state": engine.connection_state.value,
            "provider": engine.provider,
            "tempo_master_deck": deck,
            "audible_deck": engine.audible_deck,
            "master": engine.decks[deck].snapshot() if deck in engine.decks else None,
        }

    # The observation endpoints scan rekordbox's memory, so they exist only where
    # that is possible at all. Elsewhere they are simply absent rather than
    # present-and-failing, which is the honest answer to a request for them.
    if deck_link_supported():

        async def run_observation(request: Request, func, subject, kwargs: dict):
            if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
                raise HTTPException(403, "observation is available only from localhost")
            if request.app.state.ctx.observation_lock.locked():
                raise HTTPException(409, "an observation is already running")
            async with request.app.state.ctx.observation_lock:
                try:
                    return await asyncio.to_thread(func, subject, **kwargs)
                except (OSError, ValueError) as exc:
                    raise HTTPException(400, str(exc)) from exc

        @app.post("/debug/observe/survey")
        async def observe_survey(body: ObservationScan, request: Request):
            try:
                kwargs = body.window_kwargs()
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return await run_observation(request, lambda _, **kw: survey_regions(**kw), None, kwargs)

        @app.post("/debug/observe/text")
        async def observe_text(body: ObservationRequest, request: Request):
            try:
                kwargs = body.as_kwargs()
                needles = body.needle_list()
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return await run_observation(request, find_texts, needles, kwargs)

        @app.post("/debug/observe/pointers")
        async def observe_pointers(body: PointerObservationRequest, request: Request):
            try:
                kwargs = body.as_kwargs()
                targets = body.target_addresses()
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return await run_observation(request, find_pointer_references, targets, kwargs)

    def require_mock(request: Request) -> MockProvider:
        provider = request.app.state.ctx.mock_provider
        if provider is None:
            raise HTTPException(404, "debug endpoints are available only with --mock")
        return provider

    @app.post("/debug/deck/{deck}/load")
    async def debug_load(deck: int, body: DebugLoadRequest, request: Request):
        provider = require_mock(request)
        try:
            await provider.load(
                deck,
                artist=body.artist,
                title=body.title,
                album=body.album,
                track_id=body.track_id,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        await engine.flush_settles()
        return {"ok": True, "deck": engine.decks[deck].snapshot()}

    @app.post("/debug/deck/{deck}/play")
    async def debug_play(deck: int, request: Request):
        provider = require_mock(request)
        try:
            await provider.play(deck)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/debug/deck/{deck}/stop")
    async def debug_stop(deck: int, request: Request):
        provider = require_mock(request)
        try:
            await provider.stop_deck(deck)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/debug/deck/{deck}/jump")
    async def debug_jump(deck: int, body: DebugJumpRequest, request: Request):
        provider = require_mock(request)
        try:
            await provider.jump(deck, body.position)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/debug/master/{deck}")
    async def debug_master(deck: int, request: Request):
        provider = require_mock(request)
        try:
            await provider.set_master(deck)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    return app
