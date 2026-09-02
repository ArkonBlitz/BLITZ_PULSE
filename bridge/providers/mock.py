from __future__ import annotations

import asyncio
import time

from bridge.providers.base import ProviderSink


class MockProvider:
    """Deterministic development provider that uses the same EventEngine as production."""

    name = "mock"

    def __init__(self, sink: ProviderSink, decks: int = 4):
        self._sink = sink
        self._decks = decks
        self._positions = {deck: 0.0 for deck in range(1, decks + 1)}
        self._playing: set[int] = set()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        await self._sink.set_provider_connected(self.name, True, version="mock")
        self._task = asyncio.create_task(self._clock())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self._sink.set_provider_connected(self.name, False)

    async def load(
        self, deck: int, *, artist: str, title: str, album: str = "", track_id: str = ""
    ) -> None:
        self._validate(deck)
        received = time.time()
        for field, value in (
            ("title", title),
            ("artist", artist),
            ("album", album),
            ("track_id", track_id),
        ):
            await self._sink.observe_deck_metadata(
                deck, field, value, source_timestamp=received, received_timestamp=received
            )
        self._positions[deck] = 0.0
        await self._sink.observe_deck_position(
            deck, 0.0, source_timestamp=received, received_timestamp=received
        )

    async def play(self, deck: int) -> None:
        self._validate(deck)
        self._playing.add(deck)

    async def stop_deck(self, deck: int) -> None:
        self._validate(deck)
        self._playing.discard(deck)

    async def set_master(self, deck: int) -> None:
        self._validate(deck)
        now = time.time()
        await self._sink.observe_tempo_master(
            deck, source_timestamp=now, received_timestamp=now
        )

    async def jump(self, deck: int, position: float) -> None:
        self._validate(deck)
        self._positions[deck] = position
        now = time.time()
        await self._sink.observe_deck_position(
            deck, position, source_timestamp=now, received_timestamp=now
        )

    async def _clock(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.02)
                now = time.time()
                for deck in range(1, self._decks + 1):
                    if deck in self._playing:
                        self._positions[deck] += 0.02
                    await self._sink.observe_deck_position(
                        deck,
                        self._positions[deck],
                        source_timestamp=now,
                        received_timestamp=now,
                    )
        except asyncio.CancelledError:
            return

    def _validate(self, deck: int) -> None:
        if deck < 1 or deck > self._decks:
            raise ValueError(f"deck must be 1..{self._decks}")

