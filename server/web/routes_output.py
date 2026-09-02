from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from server.logging_setup import get_logger

log = get_logger("web.output")
router = APIRouter()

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
                        "source": snapshot["source"],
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
    except WebSocketDisconnect:
        pass
    finally:
        await state.unregister(ws)
        log.info("output client gone: %s (%d left)", viewer, state.client_count)


def _json(payload: dict) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False)
