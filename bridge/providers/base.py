from __future__ import annotations

from typing import Protocol


class ProviderSink(Protocol):
    async def invalidate_deck(self, deck: int) -> None: ...

    async def observe_provider_packet(
        self, provider: str, *, received_timestamp: float | None = None
    ) -> None: ...

    async def observe_history_track(
        self,
        artist: str,
        title: str,
        *,
        source: str = "history",
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None: ...

    async def observe_deck_metadata(
        self,
        deck: int,
        field: str,
        value: str,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None: ...

    async def observe_deck_position(
        self,
        deck: int,
        position: float,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None: ...

    async def observe_master_metadata(
        self,
        field: str,
        value: str,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None: ...

    async def observe_master_position(
        self,
        position: float,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
    ) -> None: ...

    async def swap_deck_labels(self, first: int = 1, second: int = 2) -> None: ...

    async def observe_tempo_master(
        self,
        deck: int | None,
        *,
        source_timestamp: float | None = None,
        received_timestamp: float | None = None,
        force: bool = False,
        reset_identity: bool = False,
    ) -> None: ...

    async def set_provider_connected(
        self,
        provider: str,
        connected: bool,
        *,
        degraded: bool = False,
        received_timestamp: float | None = None,
        version: str | None = None,
    ) -> None: ...


class RekordboxProvider(Protocol):
    name: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...
