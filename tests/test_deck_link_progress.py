"""The pages say "still looking" instead of looking broken.

Deck discovery takes about half a minute at startup. Until it finished the
decks were blank and the controls did nothing, with no way to tell that from a
fault — and the "recognition complete" dialog only appeared after a manual
refresh, because finishing was not itself something the page heard about.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine


class DeckLinkProgressTests(unittest.IsolatedAsyncioTestCase):
    def _engine(self, *, expected: bool) -> EventEngine:
        engine = EventEngine(EventBus(), decks=2, settle_seconds=0.0)
        engine.deck_link_expected = expected
        return engine

    async def test_it_reports_looking_before_the_decks_are_found(self):
        engine = self._engine(expected=True)
        snapshot = engine.snapshot()
        self.assertTrue(snapshot["deck_link_expected"])
        self.assertFalse(snapshot["deck_link_ready"])

    async def test_connection_alone_is_not_recognition_complete(self):
        engine = self._engine(expected=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        snapshot = engine.snapshot()
        self.assertFalse(snapshot["deck_link_ready"])
        self.assertEqual(snapshot["deck_link_detected_count"], 1)
        self.assertEqual(snapshot["deck_link_required_count"], 2)

    async def test_it_reports_done_after_two_decks_are_observed(self):
        engine = self._engine(expected=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(2, 0.0)
        snapshot = engine.snapshot()
        self.assertTrue(snapshot["deck_link_ready"])
        self.assertEqual(snapshot["deck_link_detected_count"], 2)

    async def test_nothing_is_promised_where_deck_link_cannot_run(self):
        # macOS, no administrator rights, an unsupported rekordbox: the banner
        # must not sit there for ever waiting for something that is not coming.
        engine = self._engine(expected=False)
        self.assertFalse(engine.snapshot()["deck_link_expected"])

    async def test_every_event_carries_the_state(self):
        # The second first-position sample is itself a progress event, so the
        # page learns recognition is complete without a refresh.
        engine = self._engine(expected=True)
        queue = engine.bus.subscribe()
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(2, 0.0)
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        event = events[-1]
        self.assertEqual(event["type"], "deck_link_progress")
        self.assertTrue(event["deck_link_expected"])
        self.assertTrue(event["deck_link_ready"])
        self.assertEqual(event["deck_link_detected_count"], 2)

    async def test_disconnect_clears_current_recognition_progress(self):
        engine = self._engine(expected=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(2, 0.0)
        await engine.set_provider_connected("direct_memory", False, degraded=True)
        snapshot = engine.snapshot()
        self.assertFalse(snapshot["deck_link_ready"])
        self.assertEqual(snapshot["deck_link_detected_count"], 0)

    async def test_reconnect_recounts_decks_even_with_old_position_baselines(self):
        engine = self._engine(expected=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(2, 0.0)
        await engine.set_provider_connected("direct_memory", False, degraded=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(2, 0.0)
        self.assertTrue(engine.snapshot()["deck_link_ready"])

    def test_admin_waits_for_true_readiness_and_explains_two_decks(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / "server/web/static/admin.js").read_text(encoding="utf-8")
        page = (root / "server/web/static/admin.html").read_text(encoding="utf-8")
        self.assertIn('recognitionDialogShown || !state.deck_link_ready', script)
        self.assertIn("Deck 1とDeck 2を順番にMASTERへ切り替えてください", script)
        self.assertIn("Deck 1・2の両方を確認できました", page)


if __name__ == "__main__":
    unittest.main()
