from __future__ import annotations

import asyncio
from typing import Any


class EventBus:
    """Small in-memory fan-out bus with bounded queues for slow WebSocket clients."""

    def __init__(self, queue_size: int = 256):
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue] = set()
        self.last_event: dict[str, Any] | None = None

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    async def publish(self, event: dict[str, Any]) -> None:
        self.last_event = event
        for queue in tuple(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(event)

