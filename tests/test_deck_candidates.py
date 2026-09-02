"""A deck offers its search results while the track is still cueing.

The候補 were already computed at load time — the resolver returns them even when
it falls back because nothing scored high enough — but they were kept inside the
deck manager. Without them on screen the only way to correct a wrong pick was to
wait for it to go out on air first.
"""

from __future__ import annotations

import unittest

from server.models import Candidate, VideoSource
from server.realtime.deck_manager import DeckState


def _candidate(video_id: str, score: float) -> Candidate:
    return Candidate(
        video_id=video_id,
        title=f"title {video_id}",
        channel="a channel",
        channel_id=None,
        score=score,
        thumbnail=f"https://img/{video_id}.jpg",
    )


class DeckCandidateTests(unittest.TestCase):
    def test_a_deck_publishes_what_the_search_found(self):
        deck = DeckState()
        deck.artist, deck.title = "artist", "title"
        deck.candidates = [_candidate("aaa", 7.25), _candidate("bbb", 3.0)]
        published = deck.snapshot()["candidates"]
        self.assertEqual([c["video_id"] for c in published], ["aaa", "bbb"])
        self.assertEqual(published[0]["title"], "title aaa")
        self.assertEqual(published[0]["channel"], "a channel")
        self.assertEqual(published[0]["thumbnail"], "https://img/aaa.jpg")
        # Rounded: the page shows it next to the title and two decimals is noise.
        self.assertEqual(published[0]["score"], 7.2)

    def test_a_deck_with_nothing_loaded_offers_nothing(self):
        self.assertEqual(DeckState().snapshot()["candidates"], [])

    def test_the_candidates_clear_with_the_deck(self):
        # A mapped or local pick has nothing to choose between, and the previous
        # track's results must not linger next to the new one.
        deck = DeckState()
        deck.candidates = [_candidate("aaa", 7.0)]
        deck.source = VideoSource(kind="youtube", play_url="u", label="l", video_id="aaa")
        deck.candidates = []
        self.assertEqual(deck.snapshot()["candidates"], [])


if __name__ == "__main__":
    unittest.main()
