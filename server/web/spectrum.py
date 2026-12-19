"""Loopback spectrum for local renderers. No recording or mic fallback."""
import asyncio
import sys
import threading
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

router = APIRouter()


def bands(samples, rate=48000):
    import numpy as np

    data = np.asarray(samples, dtype=float)
    if data.ndim == 1:
        data = data[:, None]
    n = len(data)
    power = np.abs(np.fft.rfft(data * np.hanning(n)[:, None], axis=0)).max(axis=1) * 4 / n
    # Log bands with at least one FFT bin per range.
    edges = np.maximum(np.arange(49) + 1, np.rint(np.geomspace(40, 16000, 49) * n / rate).astype(int))
    bins = np.maximum.reduceat(power[:edges[-1]], edges[:-1])
    return np.clip((20 * np.log10(bins + 1e-8) + 72) / 72, 0, 1).round(3).tolist()


def capture(device_name, stopped, publish):
    try:
        if sys.platform != "win32":
            return
        import soundcard as sc
        devices = [d for d in sc.all_microphones(include_loopback=True) if d.isloopback]
        if device_name:
            device = next(d for d in devices if device_name.casefold() in d.name.casefold())
        else:
            speaker = sc.default_speaker()
            device = next(d for d in devices if d.id == speaker.id)
        with device.recorder(samplerate=48000) as recorder:
            while not stopped.is_set():
                publish(bands(recorder.record(numframes=2048)))
    except Exception:
        return
    finally:
        publish(None)


@router.websocket("/ws/spectrum")
async def spectrum(ws: WebSocket):
    origin = urlsplit(ws.headers.get("origin", ""))
    if (not ws.client or ws.client.host not in ("127.0.0.1", "::1")
            or origin.hostname not in ("localhost", "127.0.0.1", "::1")
            or origin.netloc != ws.headers.get("host")):
        await ws.close(code=1008)
        return
    await ws.accept()
    ctx = ws.app.state.ctx
    def selected():
        visual = ctx.state.live_fx.get("visual")
        if visual == "random":
            visual = ctx.state.visual_settings()["resolved_visual"]
        return visual == "spectrum"

    if not selected():
        await ws.close()
        return
    stopped = threading.Event()
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue(maxsize=1)

    def put(value):
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(value)

    def publish(value):
        if not stopped.is_set():
            loop.call_soon_threadsafe(put, value)

    thread = threading.Thread(target=capture, daemon=True,
                              args=(ctx.config.recognition.loopback_device, stopped, publish))
    thread.start()
    try:
        while selected():
            frame = await asyncio.wait_for(queue.get(), timeout=3)
            if frame is None:
                await ws.send_json({"error": "loopback"})
                break
            await ws.send_json(frame)
    except (asyncio.TimeoutError, WebSocketDisconnect, OSError):
        pass
    finally:
        stopped.set()
        if ws.application_state == WebSocketState.CONNECTED:
            await ws.close()
