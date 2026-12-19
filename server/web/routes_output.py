from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from server.logging_setup import get_logger
from server.realtime.flx4 import FaderInput
from server.web.spectrum import router as spectrum_router

log = get_logger("web.output")

router = APIRouter()
router.include_router(spectrum_router)

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _viewer(agent: str) -> str:
    """Name the thing that asked for the page, for the log.

    "It works in Chrome but not in OBS" is impossible to act on without knowing
    whether OBS reached the page at all. OBS's browser is Chromium too, so the
    only thing separating them is this.
    """
    lowered = agent.lower()
    if "obs" in lowered:
        return "OBS"
    if "edg/" in lowered:
        return "Edge"
    if "chrome" in lowered:
        return "Chrome"
    if "firefox" in lowered:
        return "Firefox"
    return agent[:60] or "unknown"


@router.get("/output")
async def output_page(request: Request):
    log.info("output page requested by %s", _viewer(request.headers.get("user-agent", "")))
    return FileResponse(_STATIC_DIR / "output.html")


@router.websocket("/ws/faders")
async def fader_socket(ws: WebSocket):
    await ws.accept()
    ctx = ws.app.state.ctx
    if not hasattr(ctx, "faders"):
        ctx.faders = FaderInput()
    reader = ctx.faders
    reader.users += 1
    previous = None
    last_sent = 0.0
    last_play = reader.play_sequence
    try:
        if ws.query_params.get("output") == "1":
            idle = ctx.resolver.fallback_source()
            await ws.send_json({"type": "standby", "source": {
                "kind": idle.kind, "play_url": idle.play_url, "label": idle.label,
            }})
        while True:
            reader.poll()
            if ws.query_params.get("pair") == "1":
                for at, side, sequence in tuple(reader.play_presses):
                    if sequence > last_play:
                        last_play = sequence
                        await ws.send_json({"type": "physical-play", "at": at, "side": side})
            current = (reader.status, *reader.levels)
            now = time.monotonic()
            if current != previous or now - last_sent >= 1:
                await ws.send_json({"type": "faders", "status": current[0], "levels": current[1:]})
                previous, last_sent = current, now
            await asyncio.sleep(1 / 30)
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        reader.users -= 1
        if not reader.users:
            reader.close()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    state = ws.app.state.ctx.state
    await ws.accept()
    await state.register(ws)
    viewer = _viewer(ws.headers.get("user-agent", ""))
    log.info("output client connected: %s (%d now attached)", viewer, state.client_count)
    try:
        snapshot = state.snapshot()
        await ws.send_text(_json(snapshot))
        # And then the video that is on air, as a play. The snapshot arrives as
        # type "state", which the output page reads for its own bookkeeping and
        # nothing else — it starts playing on "play" or "switch". A page opened
        # mid-set therefore stayed black until the next track change, which is
        # why the same URL showed video in a browser that had been open since
        # the last switch and nothing in one added afterwards.
        if snapshot.get("source"):
            await ws.send_text(
                _json(
                    {
                        "type": "play",
                        "key": snapshot.get("key"),
                        "source": snapshot["source"],
                        "manual": snapshot.get("manual", False),
                        "manual_output": snapshot.get("manual_output", False),
                        # No fade: there is nothing to fade from on a fresh page.
                        "crossfade_ms": 0,
                    }
                )
            )
            log.info("sent the current video to the new %s client", viewer)
        while True:
            # The page reports what it actually did with each switch. Without it
            # the log ends at "Crossfade Started" and everything after that —
            # which layer won, whether one was rebuilt, whether the switch was
            # skipped — is invisible from here, and an OBS browser source has no
            # console anyone can open mid-set. Text only, and only from the
            # local output page.
            message = await ws.receive_text()
            if message and message.startswith("video:"):
                log.info("[%s] %s", viewer, message[6:][:300])
                nico = re.fullmatch(r"video:nico-error (nico:(?:sm|so|nm)[0-9]{1,12})", message)
                if nico:
                    ws.app.state.ctx.youtube_client.report_output_error(nico[1], 0)
                    await ws.app.state.ctx.deck_manager.nico_failed(nico[1])
                failure = re.fullmatch(r"video:yt-error ([a-zA-Z0-9_-]{11}) (100|101|150)", message)
                if failure:
                    ws.app.state.ctx.youtube_client.report_output_error(
                        failure[1], int(failure[2])
                    )
    except WebSocketDisconnect:
        pass
    finally:
        await state.unregister(ws)
        log.info("output client gone: %s (%d left)", viewer, state.client_count)


def _json(payload: dict) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False)
