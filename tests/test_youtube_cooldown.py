"""The search cooldown has to hold under concurrency.

Observed 03:38: two search.list calls logged at the same millisecond, both
answered with 429 rateLimitExceeded. Two tracks were being resolved at once —
both decks preload, and a History row can arrive alongside — and each read the
same "wait 30s", slept the same 30 seconds, and fired together. The cooldown
that exists to prevent exactly that was achieving nothing.
"""

from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace

from server.matching.youtube_api import YoutubeApiClient, YoutubeSearchDeferred


def _client(interval: float) -> YoutubeApiClient:
    config = SimpleNamespace(
        youtube=SimpleNamespace(minimum_search_interval_seconds=interval),
        youtube_api_key=lambda: "key",
    )
    return YoutubeApiClient(config)


class CooldownTests(unittest.TestCase):
    def test_callers_are_spaced_out_rather_than_released_together(self):
        client = _client(0.3)
        client.wait_for_cooldown()  # claims the first slot
        released: list[float] = []

        def call():
            client.wait_for_cooldown()
            released.append(time.monotonic())

        threads = [threading.Thread(target=call) for _ in range(3)]
        started = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertEqual(len(released), 3)
        gaps = [released[0] - started] + [
            released[i] - released[i - 1] for i in range(1, len(released))
        ]
        for gap in gaps:
            self.assertGreaterEqual(gap, 0.25, f"released too close together: {gaps}")

    def test_the_first_caller_is_not_delayed(self):
        client = _client(0.3)
        started = time.monotonic()
        client.wait_for_cooldown()
        self.assertLess(time.monotonic() - started, 0.1)

    def test_the_slot_is_claimed_even_if_the_search_never_happens(self):
        # Claimed on release, not after a successful request: a failed search
        # must still make the next caller queue.
        client = _client(0.3)
        client.wait_for_cooldown()
        started = time.monotonic()
        client.wait_for_cooldown()
        self.assertGreaterEqual(time.monotonic() - started, 0.25)

    def test_rate_limit_opens_a_local_cool_off_window(self):
        client = _client(0)
        delay = client._register_rate_limit()
        self.assertEqual(delay, 120)
        self.assertGreaterEqual(client.retry_after_seconds, 119)
        with self.assertRaises(YoutubeSearchDeferred):
            client.wait_for_cooldown()

    def test_repeated_rate_limits_back_off_exponentially(self):
        client = _client(0)
        self.assertEqual(client._register_rate_limit(), 120)
        self.assertEqual(client._register_rate_limit(), 240)
        self.assertEqual(client._register_rate_limit(), 480)


if __name__ == "__main__":
    unittest.main()
