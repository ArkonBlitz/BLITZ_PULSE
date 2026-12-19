from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from server.config import AppConfig, RESOURCE_ROOT, load_config
from server.detection.base import TrackInfo
from server.detection.manager import DetectionManager
from server.logging_setup import get_logger, setup_logging
from server.matching.blacklist import Blacklist
from server.matching.cache_db import CacheDB
from server.matching.local_videos import LocalVideoIndex
from server.matching.mapping_store import MappingStore
from server.matching.normalize import track_key
from server.matching.resolver import Resolver
from server.matching.youtube_api import YoutubeApiClient
from server.models import Candidate, VideoSource
from server.nowplaying_writer import NowPlayingWriter
from server.open_pages import open_pages_in_background
from server.paths import ensure_data_folders
from server.realtime.bridge_client import BridgeClient
from server.realtime.fx_clock import run_fx_clock
from server.realtime.deck_manager import DeckStateManager
from server.state import AppState
from server.web.routes_admin import router as admin_router
from server.web.routes_output import router as output_router

log = get_logger("main")

_toggle_label = ["A", "B"]


def build_app(config: AppConfig) -> FastAPI:
    ensure_data_folders()
    state = AppState()
    if config.bridge.auto_left_deck in (1, 2):
        state.auto_left_deck = config.bridge.auto_left_deck
        state.read_apple_titles = config.bridge.read_master_buttons and config.bridge.read_apple_titles
        state.flx4_swapped = state.auto_left_deck == 2
        state.side_lock = "pending"
    mapping = MappingStore(config)
    local_index = LocalVideoIndex(config)
    cache = CacheDB(config)
    blacklist = Blacklist(config)
    youtube_client = YoutubeApiClient(config)
    nowplaying_writer = NowPlayingWriter(config)
    state.youtube_api_configured = youtube_client.available

    toggle_state = {"i": 0}

    async def apply_source(source: VideoSource, candidates: list[Candidate], action: str) -> None:
        label = _toggle_label[toggle_state["i"] % 2]
        toggle_state["i"] += 1
        log.info("Player %s Loading (%s): %s", label, action, source.label)

        state.current_source = source
        state.normalized_key = None
        state.manual = action == "Manual fallback"
        state.manual_output = False
        state.candidates = candidates
        state.status = "ready"

        log.info("Player %s Ready", label)
        await state.broadcast(
            {
                "type": "play",
                "manual": state.manual,
                "source": {
                    "kind": source.kind,
                    "play_url": source.play_url,
                    "label": source.label,
                    "video_id": source.video_id,
                    "channel_name": source.channel_name,
                },
                "crossfade_ms": config.video.crossfade_ms,
            }
        )
        log.info("Crossfade -> %s", label)
        await state.broadcast_state()

    async def on_track_change(track: TrackInfo, generation: int | None = None) -> None:
        if generation is None:
            generation = deck_manager.stop_generation
        elif generation != deck_manager.stop_generation:
            return
        state.current_track = track
        state.status = "searching"
        nowplaying_writer.write(track)
        await state.broadcast_state()

        try:
            source, candidates = await resolver.resolve(track)
            error = None
        except Exception as exc:  # noqa: BLE001 - never let a search failure kill playback
            log.exception("resolve() failed, using fallback")
            error = str(exc)
            source, candidates = resolver.fallback_source(), []

        if state.current_track is not track or generation != deck_manager.stop_generation:
            return
        state.last_youtube_error = error
        state.last_cache_result = resolver.last_lookup_source
        await apply_source(source, candidates, "auto")

    # Resolving a track can take half a minute: an unmapped one waits out the
    # YouTube search cooldown. Awaiting that inline in the bridge event handler
    # stalled every event behind it — a deck load took fifteen seconds to reach
    # the admin page, and the master switch with it. Resolution is background
    # work, so it runs as a task and the event stream keeps moving.
    background: set[asyncio.Task] = set()

    def spawn_track_change(track: TrackInfo) -> None:
        task = asyncio.create_task(on_track_change(track, deck_manager.stop_generation))
        background.add(task)
        task.add_done_callback(background.discard)

    def deck_link_is_driving(event: dict) -> bool:
        """Whether MASTER is deciding what plays, rather than track identity.

        Identity alone must not change the video once deck link is live. It
        arrives when a track is *loaded*, so acting on it put the next track on
        screen the instant it was loaded onto a deck — before the DJ had done
        anything with it. With deck link the identity's job is to tell a deck
        what it is holding, so the video can be prepared and then switched by
        the MASTER change. Without deck link it is still the only signal there
        is, and it keeps driving the video as before.
        """
        return event.get("provider") == "direct_memory" or bool(
            bridge_client is not None and bridge_client.master_control_expected
        )

    async def on_invalidated(track: TrackInfo) -> None:
        if state.current_track is None:
            return
        if track_key(track.artist, track.title) != track_key(state.current_track.artist, state.current_track.title):
            return  # a different song is already playing; nothing to repair
        log.info("self-healing invalidated cache entry for currently playing track")
        current = state.current_track
        generation = deck_manager.stop_generation
        source, candidates = await resolver.resolve(track)
        if (state.current_track is not current or state.status == "stopped"
                or generation != deck_manager.stop_generation):
            return
        await apply_source(source, candidates, "self-heal")

    async def on_recent_tracks_change(tracks: list[TrackInfo]) -> None:
        state.recent_tracks = tracks
        await state.broadcast_state()

    resolver = Resolver(config, mapping, local_index, cache, blacklist, youtube_client, on_invalidated)

    # --- Realtime pipeline: independent Bridge → deck preload → master switch ---
    deck_manager = DeckStateManager(config, state, resolver, nowplaying_writer)

    async def on_bridge_connection(
        connected: bool,
        connection_state: str,
        provider: str | None,
        rekordbox_version: str | None,
    ) -> None:
        if not connected:
            state.deck_link_ready = False
            state.deck_link_detected_count = 0
            state.link_last_packet_ms = None
            state.tempo_master_deck = state.audible_deck = None
            if state.auto_left_deck:
                state.side_lock = "pending"
        state.link_connected = connected
        state.connection_state = connection_state
        state.provider = provider
        state.rekordbox_version = rekordbox_version
        await state.broadcast_state()

    async def on_bridge_event(event: dict) -> None:
        event_type = event.get("type")
        state.last_bridge_event = event
        if event.get("detection_latency_ms") is not None:
            state.last_detection_latency_ms = event["detection_latency_ms"]
        if "prepared_track" in event:
            # A loaded track still waiting for a deck. Carried on every event so
            # the admin page shows it appear and disappear as it happens.
            state.prepared_track = event["prepared_track"]
        if event_type == "bridge_snapshot":
            # A new Bridge can start with empty decks. Retire stale playback
            # before a fresh lock can reveal the previous session's video.
            decks = event.get("decks") or {}
            for raw_deck, old in list(state.decks.items()):
                if (old.get("title") or old.get("playing")) and not (decks.get(str(raw_deck)) or {}).get("track"):
                    await deck_manager.on_play_state(int(raw_deck), False)
                    await deck_manager.on_deck_track_cleared(int(raw_deck))
        if "side_lock" in event:
            state.side_lock = event["side_lock"]
        if "deck_link_ready" in event:
            state.deck_link_expected = bool(event.get("deck_link_expected"))
            state.deck_link_ready = bool(event.get("deck_link_ready"))
            state.deck_link_detected_count = int(event.get("deck_link_detected_count") or 0)
            state.deck_link_required_count = int(event.get("deck_link_required_count") or 2)
            # Push it: discovery finishing is not otherwise an event the page
            # would hear about, and waiting for the next track change to learn
            # it is what made people reach for refresh.
            await state.broadcast_state()

        if event_type == "bridge_snapshot":
            state.connection_state = event.get("connection_state") or "DISCONNECTED"
            state.provider = event.get("provider")
            state.rekordbox_version = event.get("rekordbox_version")
            state.tempo_master_deck = event.get("tempo_master_deck")
            state.audible_deck = event.get("audible_deck")
            state.link_last_packet_ms = event.get("latency_ms")
            state.last_detection_latency_ms = event.get("detection_latency_ms")

            # Warm every loaded deck first. If BLITZ PULSE starts mid-set, process the active
            # master last so it either uses the just-started preload or takes the cold path.
            decks = event.get("decks") or {}
            for raw_deck, deck_state in decks.items():
                track = deck_state.get("track") if isinstance(deck_state, dict) else None
                if not track:
                    continue
                deck = int(raw_deck)
                await deck_manager.on_deck_track(
                    deck,
                    track.get("artist", ""),
                    track.get("title", ""),
                    track.get("album", ""),
                )
                await deck_manager.on_play_state(
                    deck,
                    bool(deck_state.get("playing")),
                    deck_state.get("position"),
                )
            master = event.get("tempo_master_deck")
            await deck_manager.on_tempo_master_changed(master)
            if master is not None:
                master_state = decks.get(str(master)) or {}
                track = master_state.get("track") or {}
                if master_state.get("playing") and track.get("title"):
                    await deck_manager.on_master_track(
                        track.get("artist", ""),
                        track["title"],
                        deck_num=int(master),
                        album=track.get("album", ""),
                    )
            last_event = event.get("last_event") or {}
            if last_event.get("type") == "history_track_detected" and not deck_link_is_driving(event):
                track = last_event.get("track") or {}
                if track.get("title"):
                    spawn_track_change(
                        TrackInfo(
                            artist=track.get("artist", ""),
                            title=track["title"],
                            source="rekordbox_history",
                        )
                    )
            await state.broadcast_state()
            return

        if event_type == "apple_track_detected":
            track = event["track"]
            await deck_manager.on_identity_track(
                track["artist"], track["title"], source=event["identity_source"]
            )
        elif event_type == "deck_track_loaded":
            track = event.get("track") or {}
            await deck_manager.on_deck_track(
                int(event["deck"]),
                track.get("artist", ""),
                track.get("title", ""),
                track.get("album", ""),
            )
        elif event_type == "deck_track_cleared":
            await deck_manager.on_deck_track_cleared(int(event["deck"]))
        elif event_type in ("deck_play_started", "deck_play_stopped"):
            await deck_manager.on_play_state(
                int(event["deck"]),
                event_type == "deck_play_started",
                event.get("position"),
            )
        elif event_type == "decks_swapped":
            pair = event.get("decks") or [1, 2]
            await deck_manager.on_decks_swapped(int(pair[0]), int(pair[1]))
        elif event_type == "tempo_master_changed":
            deck = event.get("deck")
            await deck_manager.on_tempo_master_changed(int(deck) if deck is not None else None)
        elif event_type == "master_track_changed":
            track = event.get("track") or {}
            await deck_manager.on_master_track(
                track.get("artist", ""),
                track.get("title", ""),
                deck_num=int(event["deck"]),
                album=track.get("album", ""),
            )
        elif event_type == "history_track_detected":
            track = event.get("track") or {}
            if track.get("title"):
                if deck_link_is_driving(event):
                    await deck_manager.on_identity_track(
                        track.get("artist", ""),
                        track["title"],
                        track.get("album", ""),
                    )
                else:
                    spawn_track_change(
                        TrackInfo(
                            artist=track.get("artist", ""),
                            title=track["title"],
                            source="rekordbox_history",
                        )
                    )
        elif event_type in ("rekordbox_connected", "rekordbox_disconnected"):
            await on_bridge_connection(
                event.get("connection_state") != "DISCONNECTED",
                event.get("connection_state") or "DISCONNECTED",
                event.get("provider"),
                event.get("rekordbox_version"),
            )
        else:
            await state.broadcast_state()

    bridge_client = (
        BridgeClient(config.realtime.bridge_url, on_bridge_event, on_bridge_connection)
        if config.realtime.enabled
        else None
    )

    async def on_detected_track(track: TrackInfo) -> None:
        """A track named by the History database or by audio recognition.

        These are late by design. History records a *play*, about six seconds
        after it starts, and confirmation adds a couple more — so under deck
        link one of them frequently describes a track the DJ has already mixed
        out of. Handing it to ``on_track_change`` changes the video, which is
        how a song nobody had loaded appeared on screen: observed 2026-09-02 at
        07:09:46, when MASTER had moved to the other deck five seconds earlier
        and the previous song's video was put back up over it.

        The bridge's own event paths have always been guarded this way. This one
        was not, because the detector calls straight through to the callback, so
        the only place left where identity alone could still move the picture
        was also the slowest and least reliable one.

        With deck link driving, identity's job is to tell a deck what it is
        holding, so the video can be prepared and MASTER can decide when it goes
        up. Without deck link this is the only signal there is, and it keeps
        driving the video exactly as before.

        "Deck link driving" is the same test ``deck_link_is_driving`` applies to
        the bridge's own events, and it has to be: this originally checked only
        ``master_control_expected``, which is set from the compatibility flag on
        a bridge snapshot and was observed False while MASTER was plainly
        working. On 2026-09-02 at 22:25:15 that let History re-publish the song
        already on screen, restarting its video fourteen seconds in.
        """
        if bridge_client is not None and (
            bridge_client.provider == "direct_memory"
            or bridge_client.master_control_expected
        ):
            await deck_manager.on_identity_track(track.artist, track.title, "", source=track.source)
            return
        await on_track_change(track)

    # --- Fallback pipeline: history DB / audio recognition, idle while the link is healthy ---
    detection_manager = DetectionManager(
        config,
        on_detected_track,
        on_recent_tracks_change,
        # Only a fully CONNECTED bridge may silence audio recognition. A DEGRADED
        # bridge is running on the History database, whose newest row is the last
        # track *played* — at startup that is whatever was played hours ago, and
        # it would otherwise be published as now-playing with the one detector
        # that could correct it switched off.
        suppressed=lambda: bridge_client is not None
        and bridge_client.connection_state == "CONNECTED",
    )

    def _fallback_exists(config) -> bool:
        """Whether there is actually a fallback video to show."""
        directory = config.fallback.directory
        if directory:
            folder = config.resolve_path(directory)
            if folder.is_dir() and any(item.is_file() for item in folder.iterdir()):
                return True
        video = config.fallback.video
        return bool(video) and config.resolve_path(video).is_file()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await cache.init()
        if state.auto_left_deck:
            # Keep the same MIDI input through OBS reloads and the gap between
            # the startup pairing client and the first output connection.
            from server.realtime.flx4 import FaderInput
            app.state.ctx.faders = FaderInput()
            app.state.ctx.faders.users += 1
            app.state.ctx.faders.poll()
        if bridge_client is not None:
            await bridge_client.start()
        fx_clock = asyncio.create_task(run_fx_clock(state, config.realtime.bridge_url))
        task = asyncio.create_task(detection_manager.run())
        # Printed here rather than only in start.bat: by the time the server is
        # ready the startup banner has scrolled away behind the log lines, and
        # the OBS address is the one thing needed before a set can begin.
        base = f"http://{config.server.host}:{config.server.port}"
        log.info("BLITZ PULSE server ready")
        log.info("  OBS Browser Source : %s/output", base)
        log.info("  管理画面            : %s/admin", base)
        # Something on screen from the start. The fallback was only ever reached
        # when a *detected* track had no video, so before the first track of the
        # night the output was plain black — which reads as "OBS is broken"
        # rather than "nothing is playing yet".
        if state.current_source is None and _fallback_exists(config):
            # Checked rather than assumed: fallback_source() always hands back a
            # source, so without a file behind it the page would be pointed at a
            # 404 and stay just as black, only harder to explain.
            await apply_source(resolver.fallback_source(), [], "idle fallback")
        try:
            yield
        finally:
            if state.auto_left_deck:
                app.state.ctx.faders.users -= 1
                app.state.ctx.faders.close()
            fx_clock.cancel()
            await asyncio.gather(fx_clock, return_exceptions=True)
            detection_manager.stop()
            if bridge_client is not None:
                await bridge_client.stop()
            task.cancel()

    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def disable_ui_cache(request, call_next):
        """Never mix a new admin/output page with an old cached script."""
        response = await call_next(request)
        if request.url.path in ("/admin", "/output") or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    app.state.ctx = SimpleNamespace(
        config=config,
        state=state,
        resolver=resolver,
        mapping=mapping,
        cache=cache,
        blacklist=blacklist,
        local_index=local_index,
        youtube_client=youtube_client,
        apply_source=apply_source,
        detection_manager=detection_manager,
        on_track_change=on_track_change,
        deck_manager=deck_manager,
        bridge_client=bridge_client,
        link_provider=bridge_client,
    )

    app.include_router(output_router)
    app.include_router(admin_router)

    static_dir = RESOURCE_ROOT / "server" / "web" / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    config.resolve_path(config.local_video.directory).mkdir(parents=True, exist_ok=True)

    # Dynamic route instead of a StaticFiles mount: the admin UI can change
    # local_video.directory at runtime, and this always serves from the current setting.
    @app.get("/media/local/{file_path:path}")
    async def local_media(file_path: str):
        directory = config.resolve_path(config.local_video.directory)
        full_path = (directory / file_path).resolve()
        if directory not in full_path.parents or not full_path.is_file():
            raise HTTPException(404)
        return FileResponse(full_path)

    if config.fallback.directory:
        fb_dir = config.resolve_path(config.fallback.directory)
        fb_dir.mkdir(parents=True, exist_ok=True)
        app.mount("/media/fallback_dir", StaticFiles(directory=fb_dir), name="media_fallback_dir")

    @app.get("/media/fallback.mp4")
    async def fallback_video():
        # FileResponse on a missing path raises RuntimeError → unhandled 500 that spams the
        # log. The fallback video is optional (may not be provided), so degrade to a clean 404;
        # the output page just shows the black stage instead of a broken player.
        path = config.resolve_path(config.fallback.video)
        if not path.is_file():
            raise HTTPException(404, "fallback video not configured")
        return FileResponse(path)

    @app.get("/")
    async def root():
        return {"ok": True, "output": "/output", "admin": "/admin"}

    return app


def main() -> None:
    config = load_config()
    setup_logging(config)
    app = build_app(config)
    # Started before uvicorn takes the thread: it waits for the ports to answer
    # before opening anything, so starting it early only means it is already
    # watching. Deliberately not inside build_app, which the portable self-test
    # also calls — that would open two tabs during packaging.
    open_pages_in_background(config)
    uvicorn.run(app, host=config.server.host, port=config.server.port, log_config=None)


if __name__ == "__main__":
    main()
