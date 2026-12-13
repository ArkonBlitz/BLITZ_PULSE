from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

import websockets

from server.logging_setup import get_logger

log = get_logger("realtime.bridge_client")

OnEvent = Callable[[dict], Awaitable[None]]
OnConnection = Callable[[bool, str, str | None, str | None], Awaitable[None]]


class BridgeClient:
    """Auto-reconnecting client for the standalone Rekordbox Bridge JSON event stream."""

    def __init__(self, url: str, on_event: OnEvent, on_connection: OnConnection):
        self._url = url
        self._on_event = on_event
        self._on_connection = on_connection
        self._task: asyncio.Task | None = None
        self._running = False
        self.service_connected = False
        self.rekordbox_connected = False
        self.connection_state = "DISCONNECTED"
        self.provider: str | None = None
        self.rekordbox_version: str | None = None
        # Set by the initial bridge snapshot.  A validated Windows layout means
        # this session is MASTER-driven even while the memory provider is still
        # doing its (slow) startup discovery.  Without remembering that intent,
        # a load/history event arriving during discovery could take the legacy
        # path and put a non-MASTER video's source on air.
        self.master_control_expected = False
        self.last_packet_age_ms: float | None = None
        self._warned = False

    @property
    def connected(self) -> bool:
        # Alias kept for the realtime callers that check `.connected`.
        return self.rekordbox_connected

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while self._running:
            try:
                async with websockets.connect(
                    self._url,
                    open_timeout=2,
                    ping_interval=10,
                    ping_timeout=10,
                    max_size=1_000_000,
                ) as socket:
                    self.service_connected = True
                    self._warned = False
                    log.info("connected to Rekordbox Bridge: %s", self._url)
                    async for raw in socket:
                        try:
                            event = json.loads(raw)
                        except (TypeError, json.JSONDecodeError):
                            continue
                        if not isinstance(event, dict):
                            continue
                        await self._update_status(event)
                        if event.get("type") not in ("heartbeat",):
                            await self._on_event(event)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001 - reconnect forever
                if not self._warned:
                    log.warning("Rekordbox Bridge unavailable (%s); retrying", exc)
                    self._warned = True
            finally:
                if self.service_connected or self.rekordbox_connected:
                    self.service_connected = False
                    self.rekordbox_connected = False
                    self.connection_state = "DISCONNECTED"
                    self.provider = None
                    self.rekordbox_version = None
                    self.master_control_expected = False
                    await self._on_connection(False, "DISCONNECTED", None, None)
            if self._running:
                await asyncio.sleep(1.0)

    async def _update_status(self, event: dict) -> None:
        event_type = event.get("type")
        if event_type == "bridge_snapshot":
            connected = bool(event.get("rekordbox_connected"))
            state = str(event.get("connection_state") or "DISCONNECTED")
            provider = event.get("provider")
            version = event.get("rekordbox_version")
            compatibility = event.get("compatibility") or {}
            self.master_control_expected = bool(compatibility.get("ready"))
            self.last_packet_age_ms = event.get("latency_ms")
        elif event_type in ("rekordbox_connected", "rekordbox_disconnected", "heartbeat", "compatibility_changed"):
            if "compatibility" in event:
                self.master_control_expected = bool(event["compatibility"].get("ready"))
            state = str(event.get("connection_state") or "DISCONNECTED")
            connected = state != "DISCONNECTED"
            provider = event.get("provider")
            version = event.get("rekordbox_version")
            if event.get("latency_ms") is not None:
                self.last_packet_age_ms = event.get("latency_ms")
        else:
            return

        changed = (
            connected != self.rekordbox_connected
            or state != self.connection_state
            or provider != self.provider
            or version != self.rekordbox_version
        )
        self.rekordbox_connected = connected
        self.connection_state = state
        self.provider = provider
        self.rekordbox_version = version
        if changed:
            await self._on_connection(connected, state, provider, version)
