from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest import mock

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.matching.resolver import Resolver


class _Mapping:
    def get(self, artist, title):
        return None


class _LocalIndex:
    def find(self, artist, title):
        return None


class _Cache:
    def __init__(self, row=None):
        self.row = row

    async def get(self, artist, title):
        return self.row


class _Client:
    available = True


class ManualYoutubeModeTests(unittest.IsolatedAsyncioTestCase):
    def _resolver(self, cache):
        config = AppConfig()
        config.youtube.auto_search_enabled = False
        return Resolver(config, _Mapping(), _LocalIndex(), cache, object(), _Client())

    async def test_an_unseen_track_is_not_searched_automatically(self):
        resolver = self._resolver(_Cache())
        with mock.patch("server.matching.resolver.search_candidates") as search:
            source, candidates = await resolver.resolve(TrackInfo("artist", "title", "test"))
        search.assert_not_called()
        self.assertEqual(source.kind, "fallback")
        self.assertEqual(candidates, [])
        self.assertEqual(resolver.last_lookup_source, "manual_only")

    async def test_a_previous_youtube_cache_entry_is_still_reused(self):
        cached = {
            "source_type": "youtube",
            "local_path": None,
            "youtube_video_id": "abcdefghijk",
            "youtube_title": "cached title",
            "youtube_channel_name": "cached channel",
            "youtube_last_verified": datetime.now(timezone.utc).isoformat(),
        }
        resolver = self._resolver(_Cache(cached))
        source, candidates = await resolver.resolve(TrackInfo("artist", "title", "test"))
        self.assertEqual(source.kind, "youtube")
        self.assertEqual(source.video_id, "abcdefghijk")
        self.assertEqual(source.label, "cached title")
        self.assertEqual(candidates, [])
        self.assertEqual(resolver.last_lookup_source, "cache")


if __name__ == "__main__":
    unittest.main()
