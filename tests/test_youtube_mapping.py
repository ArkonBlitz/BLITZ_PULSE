import unittest
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock, patch
from fastapi import HTTPException
from server.config import AppConfig
from server.detection.base import TrackInfo
from server.matching.resolver import Resolver
from server.matching.youtube_api import YoutubeApiClient, YoutubeApiError, is_playable
from server.matching.youtube_search import search_candidates
from server.web.routes_admin import api_add_mapping, AddMappingRequest, set_auto_search, AutoSearchRequest

OK = {"embeddable": True, "privacy_status": "public"}


class YoutubeMappingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = AppConfig()
        self.cfg.youtube.auto_search_enabled = True
        self.client = YoutubeApiClient(self.cfg)
        self.client._api_key = "test"
        self.client.wait_for_cooldown = Mock()
        self.client.search = Mock(return_value=[
            {"id": {"videoId": f"{i:011d}"}, "snippet": {
                "title": "Artist Song Official Music Video", "channelTitle": "Artist"
            }} for i in range(25)
        ])
        self.client.verify = Mock(side_effect=lambda ids: {i: OK for i in ids})
        self.blacklist = Mock()
        self.blacklist.is_blocked.return_value = False
        self.cache = AsyncMock()
        self.cache.get.return_value = None
        self.mapping = Mock()
        self.mapping.get.return_value = None
        local = Mock()
        local.find.return_value = None
        self.resolver = Resolver(self.cfg, self.mapping, local, self.cache, self.blacklist, self.client)
        self.track = TrackInfo("Artist", "Song", "test")
        self.ctx = SimpleNamespace(config=self.cfg, youtube_client=self.client, mapping=self.mapping,
                                   deck_manager=AsyncMock(), state=SimpleNamespace(current_track=None))
        self.ctx.deck_manager.reresolve_key.return_value = (False, False)
        self.request = Mock()
        self.request.app.state.ctx = self.ctx

    async def test_single_search_twenty_choices_and_one_automatic_cache_entry(self):
        self.cfg.youtube.max_search_stages = 3
        self.cfg.youtube.max_candidates = 5
        self.cfg.youtube.max_results_per_query = 8
        self.client.report_output_error("00000000000", 150)
        source, candidates = await self.resolver.resolve(self.track)
        self.assertEqual(len(candidates), 20)
        self.assertEqual(source.video_id, "00000000001")
        self.assertTrue(all(c.embeddable for c in candidates))
        self.client.search.assert_called_once_with("Artist Song official", 25)
        self.client.verify.assert_called_once()
        self.cache.upsert_youtube.assert_awaited_once()
        self.mapping.set.assert_not_called()

    async def test_wrong_artist_and_title_never_auto_selected(self):
        for row in self.client.search.return_value:
            row["snippet"] = {"title": "Different hit Official Music Video", "channelTitle": "Sony Music"}
        source, candidates = await self.resolver.resolve(self.track)
        self.assertEqual(source.kind, "fallback")
        self.assertEqual(len(candidates), 20)
        self.cache.upsert_youtube.assert_not_awaited()

    async def test_unverified_results_only_for_manual_preview(self):
        self.client.verify.side_effect = YoutubeApiError("unavailable")
        source, candidates = await self.resolver.resolve(self.track)
        self.assertEqual(source.kind, "fallback")
        self.assertIsNone(candidates[0].embeddable)
        self.cache.upsert_youtube.assert_not_awaited()

    def test_blocked_or_omitted_results_are_never_reinstated(self):
        self.client.verify.side_effect = lambda ids: {ids[0]: {**OK, "embeddable": False}}
        self.assertEqual(search_candidates(self.cfg, "Artist", "Song", self.blacklist, self.client), [])

    def test_region_age_and_privacy(self):
        for restriction in ({"allowed_regions":[]}, {"allowed_regions":["US"]},
                            {"blocked_regions":["JP"]}, {"age_restricted":True},
                            {"privacy_status":"private"}, {"upload_status":"deleted"}):
            self.assertFalse(is_playable({**OK, **restriction}))
        self.assertTrue(is_playable({**OK, "allowed_regions":["JP"]}))

    async def test_existing_mapping_untouched_on_error_or_wrong_preview(self):
        self.client.verify.side_effect = lambda ids: {}
        for checked in (None, "12345678901", "abcdefghijk"):
            with self.assertRaises(HTTPException):
                await api_add_mapping(AddMappingRequest(artist="a", title="t", type="youtube",
                    video="https://youtu.be/abcdefghijk", playback_checked_id=checked), self.request)
        self.mapping.set.assert_not_called()
        self.ctx.deck_manager.reresolve_key.assert_not_called()

    async def test_output_error_prevents_mapping_but_transient_error_does_not(self):
        req = AddMappingRequest(artist="a", title="t", type="youtube",
                                video="abcdefghijk", playback_checked_id="abcdefghijk")
        self.client.report_output_error(req.video, 153)
        await api_add_mapping(req, self.request)
        self.mapping.set.assert_called_once()
        self.client.report_output_error(req.video, 101)
        with self.assertRaises(HTTPException):
            await api_add_mapping(req, self.request)
        self.mapping.set.assert_called_once()

    async def test_toggle_off_and_reject_missing_key(self):
        with patch("server.web.routes_admin.persist_scalar", return_value=True):
            await set_auto_search(AutoSearchRequest(enabled=False), self.request)
            self.assertFalse(self.cfg.youtube.auto_search_enabled)
            self.client._api_key = None
            with self.assertRaises(HTTPException):
                await set_auto_search(AutoSearchRequest(enabled=True), self.request)
