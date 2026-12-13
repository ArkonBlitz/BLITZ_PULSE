import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, AsyncMock, patch

from fastapi import HTTPException
from server.config import AppConfig, persist_scalar, load_config
from server.detection.base import TrackInfo
from server.matching import niconico
from server.matching.youtube_search import SearchUnavailable
from server.matching.resolver import Resolver
from server.models import Candidate
from server.web.routes_admin import _extract_video_id, _validate_selection


class NicoTests(unittest.IsolatedAsyncioTestCase):
    def test_links(self):
        for url in ("sm9", "nico:sm9", "https://nico.ms/sm9?x=1",
                    "https://www.nicovideo.jp/watch/sm9", "https://sp.nicovideo.jp/watch/sm9"):
            self.assertEqual(_extract_video_id(url), "nico:sm9")
        self.assertEqual(_extract_video_id("https://youtu.be/sm123456789"), "sm123456789")
        for url in ("https://bad.nicovideo.jp/watch/sm9", "sm9/foo", "nico:sm9?x"):
            self.assertIsNone(_extract_video_id(url))

    def test_old_config(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "config.yaml"
            p.write_text("youtube:\n  auto_search_enabled: true # keep\n", encoding="utf8")
            for value in (True, False):
                self.assertTrue(persist_scalar("youtube", "niconico_enabled", value, p))
                self.assertEqual(load_config(p).youtube.niconico_enabled, value)
                self.assertIn("# keep", p.read_text())

    async def test_failure_only_replaces_matching_deck_and_live_source(self):
        from server.realtime.deck_manager import DeckState, DeckStateManager
        from server.models import VideoSource
        source = VideoSource(kind="niconico", label="bad", video_id="nico:sm9")
        alternate = VideoSource(kind="youtube", label="yt", video_id="abcdefghijk")
        state, resolver = AsyncMock(), Mock()
        state.current_source = source
        resolver.after_nico_error.return_value = alternate
        manager = DeckStateManager(AppConfig(), state, resolver, Mock())
        manager._decks = {1: DeckState(source=source), 2: DeckState(source=alternate)}
        await manager.nico_failed(source.video_id)
        self.assertIs(state.current_source, alternate)
        self.assertIs(manager._decks[1].source, alternate)
        self.assertIs(manager._decks[2].source, alternate)
        await manager.nico_failed(source.video_id)
        state.broadcast.assert_awaited_once()

    async def test_preview_required(self):
        ctx = Mock()
        ctx.youtube_client.output_rejected.return_value = False
        for checked in (None, "nico:sm8"):
            with self.assertRaises(HTTPException):
                await _validate_selection(ctx, "nico:sm9", checked)
        await _validate_selection(ctx, "nico:sm9", "nico:sm9")
        ctx.youtube_client.verify.assert_not_called()

    async def test_merge_and_outage(self):
        async def results(prefix):
            return [Candidate(prefix+str(i), "song", "a", None, 20-i) for i in range(20)]
        async def error():
            raise SearchUnavailable("offline")
        hits = await niconico.combined(results("yt"), results("nico:sm"))
        self.assertEqual(len(hits), 20)
        self.assertEqual(sum(c.video_id.startswith("nico:") for c in hits), 10)
        self.assertEqual(len(await niconico.combined(error(), results("nico:sm"))), 20)
        self.assertEqual(len(await niconico.combined(results("yt"), error())), 20)

    async def test_nico_only_and_manual_mapping(self):
        cfg = AppConfig()
        cfg.youtube.niconico_enabled = True
        mapping, local, cache, blocked, client = Mock(), Mock(), AsyncMock(), Mock(), Mock()
        mapping.get.return_value = local.find.return_value = cache.get.return_value = None
        blocked.is_blocked.return_value = client.output_rejected.return_value = client.available = False
        resolver = Resolver(cfg, mapping, local, cache, blocked, client)
        track = TrackInfo("ryo", "メルト", "test")
        with patch.object(niconico.requests, "get") as get, patch.object(niconico, "metadata",
                side_effect=[(False,"ryo"), (True,"ryo"), (True,"ryo")]):
            get.return_value.json.return_value = {"data": [
                {"contentId":"sm1", "title":"メルト"},
                {"contentId":"sm2", "title":"メルト 歌ってみた"},
                {"contentId":"sm3", "title":"メルト オリジナル曲"},
                {"contentId":"sm4", "title":"ryo メルト オリジナル曲"}]}
            source, items = await resolver.resolve(track)
        self.assertEqual((source.kind,source.video_id), ("niconico","nico:sm3"))
        self.assertEqual(len(items), 3)
        self.assertIsNone(items[-1].embeddable)
        cfg.youtube.auto_search_enabled = True
        yt = Candidate("abcdefghijk","ryo メルト","ryo",None,9,embeddable=True)
        self.assertEqual(resolver.after_nico_error("ryo","メルト",items+[yt]).video_id, yt.video_id)
        self.assertEqual(resolver.after_nico_error("ryo","他の曲",items+[yt]).kind, "fallback")
        cfg.youtube.niconico_enabled = False
        mapping.get.return_value = {"type":"niconico","video_id":"nico:sm9"}
        self.assertEqual((await resolver.resolve(track))[0].video_id,"nico:sm9")
        client.verify.assert_not_called()
