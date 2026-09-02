"""A refused search is not the same answer as "nothing matched".

Observed 03:55: every search came back 429, so every track loaded during that
window fell to the fallback and was never looked for again — the only way back
was pressing re-search by hand. "No match" is an answer and repeating it only
burns quota; "the API would not answer" means the question was never asked.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from server.matching import youtube_search
from server.matching.youtube_api import YoutubeApiError
from server.matching.youtube_search import SearchUnavailable, search_candidates


class _Client:
    available = True

    def __init__(self, error: Exception | None, items=None):
        self._error = error
        self._items = items or []
        self.searches = 0

    def wait_for_cooldown(self):
        pass

    def search(self, query, max_results):
        self.searches += 1
        if self._error is not None:
            raise self._error
        return self._items

    def verify(self, video_ids):
        return {video_id: {"embeddable": True} for video_id in video_ids}


def _config():
    return SimpleNamespace(
        youtube=SimpleNamespace(
            auto_accept_score_threshold=6.0,
            max_search_stages=3,
            max_results_per_query=5,
            max_candidates=5,
        )
    )


class _Blacklist:
    def is_blocked(self, video_id, channel_id):
        return False


class SearchUnavailableTests(unittest.TestCase):
    def test_a_cooldown_refusal_does_not_make_a_network_request(self):
        client = _Client(None)
        client.wait_for_cooldown = mock.Mock(side_effect=YoutubeApiError("cool-off active"))
        with self.assertRaises(SearchUnavailable):
            search_candidates(_config(), "artist", "title", _Blacklist(), client)
        self.assertEqual(client.searches, 0)

    def test_a_refused_search_is_raised_not_reported_as_no_match(self):
        client = _Client(YoutubeApiError("YouTube API 429"))
        with self.assertRaises(SearchUnavailable):
            search_candidates(_config(), "artist", "title", _Blacklist(), client)
        # Given up after the first refusal rather than burning the other stages.
        self.assertEqual(client.searches, 1)

    def test_an_empty_answer_is_still_an_answer(self):
        client = _Client(None, items=[])
        found = search_candidates(_config(), "artist", "title", _Blacklist(), client)
        self.assertEqual(found, [])

    def test_a_later_stage_failing_keeps_what_was_already_found(self):
        # Something was answered, so this is not "unavailable".
        item = {
            "id": {"videoId": "abc"},
            "snippet": {"title": "artist title official", "channelTitle": "artist", "channelId": "c"},
        }
        calls = {"n": 0}

        class Flaky(_Client):
            def search(self, query, max_results):
                calls["n"] += 1
                if calls["n"] == 1:
                    return [item]
                raise YoutubeApiError("YouTube API 429")

        with mock.patch.object(youtube_search, "is_playable", lambda *a, **k: True):
            found = search_candidates(_config(), "artist", "title", _Blacklist(), Flaky(None))
        self.assertTrue(found)


if __name__ == "__main__":
    unittest.main()
