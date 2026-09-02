from __future__ import annotations

import json
import unittest
from unittest import mock

from server.config import AppConfig
from server.matching import youtube_scrape
from server.matching.blacklist import Blacklist
from server.matching.youtube_search import manual_query, manual_search, SearchUnavailable


def _video(video_id: str, title: str, channel: str, *, length="4:12", channel_id="UC1"):
    return {
        "videoRenderer": {
            "videoId": video_id,
            "title": {"runs": [{"text": title}]},
            "ownerText": {
                "runs": [
                    {
                        "text": channel,
                        "navigationEndpoint": {"browseEndpoint": {"browseId": channel_id}},
                    }
                ]
            },
            "lengthText": {"simpleText": length} if length else None,
            "shortViewCountText": {"simpleText": "123万 回視聴"},
            "publishedTimeText": {"simpleText": "5 年前"},
            "thumbnail": {"thumbnails": [{"url": f"https://i.ytimg.com/vi/{video_id}/mq.jpg"}]},
        }
    }


def _page(*videos) -> str:
    payload = {
        "contents": {
            "twoColumnSearchResultsRenderer": {
                "primaryContents": {
                    "sectionListRenderer": {
                        "contents": [{"itemSectionRenderer": {"contents": list(videos)}}]
                    }
                }
            }
        }
    }
    return "<html><script>var ytInitialData = " + json.dumps(payload) + ";</script></html>"


class FakeResponse:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code


class ParsingTests(unittest.TestCase):
    """The blob's shape is YouTube's, so parsing has to survive its variations."""

    def _search(self, text, status_code=200, limit=10):
        # The module imports requests inside the call, so the fake goes in
        # sys.modules rather than onto the module object.
        fake_requests = mock.Mock()
        fake_requests.RequestException = Exception
        fake_requests.get.return_value = FakeResponse(text, status_code)
        with mock.patch.dict("sys.modules", {"requests": fake_requests}):
            return youtube_scrape.search("query", limit)

    def test_results_keep_youtubes_own_order(self):
        page = _page(
            _video("aaa", "first", "Channel A"),
            _video("bbb", "second", "Channel B"),
            _video("ccc", "third", "Channel C"),
        )
        results = self._search(page)
        self.assertEqual([r["video_id"] for r in results], ["aaa", "bbb", "ccc"])

    def test_every_displayed_field_is_carried_through(self):
        results = self._search(_page(_video("aaa", "曲名", "公式チャンネル")))
        entry = results[0]
        self.assertEqual(entry["title"], "曲名")
        self.assertEqual(entry["channel"], "公式チャンネル")
        self.assertEqual(entry["channel_id"], "UC1")
        self.assertEqual(entry["length"], "4:12")
        self.assertEqual(entry["views"], "123万 回視聴")
        self.assertTrue(entry["thumbnail"].startswith("https://i.ytimg.com/"))
        self.assertFalse(entry["live"])

    def test_a_renderer_nested_somewhere_new_is_still_found(self):
        # The path to the result list has moved between page versions; the
        # renderers are collected by name so a new wrapper does not break it.
        payload = {"contents": {"someNewShelf": {"items": [_video("aaa", "t", "c")]}}}
        results = self._search(
            "<script>var ytInitialData = " + json.dumps(payload) + ";</script>"
        )
        self.assertEqual(results[0]["video_id"], "aaa")

    def test_a_stream_with_no_duration_is_flagged_live(self):
        results = self._search(_page(_video("aaa", "t", "c", length=None)))
        self.assertTrue(results[0]["live"])

    def test_duplicates_are_collapsed(self):
        results = self._search(_page(_video("aaa", "t", "c"), _video("aaa", "t", "c")))
        self.assertEqual(len(results), 1)

    def test_the_limit_is_respected(self):
        results = self._search(_page(*[_video(f"id{n}", "t", "c") for n in range(20)]), limit=10)
        self.assertEqual(len(results), 10)

    def test_no_results_is_an_answer_not_an_error(self):
        self.assertEqual(self._search(_page()), [])

    def test_a_page_without_the_data_blob_raises(self):
        # "YouTube changed the page" must not look like "no such song".
        with self.assertRaises(youtube_scrape.ScrapeUnavailable):
            self._search("<html>consent interstitial</html>")

    def test_an_http_error_raises(self):
        with self.assertRaises(youtube_scrape.ScrapeUnavailable):
            self._search(_page(_video("aaa", "t", "c")), status_code=429)


class ManualSearchTests(unittest.TestCase):
    def setUp(self):
        self.config = AppConfig()
        self.blacklist = Blacklist(self.config)
        self.blacklist._video_ids = set()
        self.blacklist._channel_ids = set()

    def _entries(self, *ids):
        return [
            {
                "video_id": video_id,
                "title": f"title {video_id}",
                "channel": "Some Channel",
                "channel_id": f"UC{video_id}",
                "thumbnail": f"https://i.ytimg.com/vi/{video_id}/mq.jpg",
                "length": "4:12",
                "views": "1万 回視聴",
                "published": "1 年前",
                "live": False,
            }
            for video_id in ids
        ]

    def _run(self, entries, *, playable=None):
        with mock.patch.object(
            youtube_scrape, "search", return_value=entries
        ), mock.patch.object(
            youtube_scrape, "check_embeddable", return_value=playable or {}
        ):
            return manual_search(self.config, "query", self.blacklist)

    def test_the_search_order_is_not_re_ranked(self):
        """The DJ chose from a numbered list; renumbering it changes what they picked."""
        entries = self._entries("aaa", "bbb", "ccc")
        entries[2]["title"] = "official music video"  # would outrank the others
        result = self._run(entries)
        self.assertEqual([c.video_id for c in result], ["aaa", "bbb", "ccc"])

    def test_blacklisted_videos_are_dropped(self):
        self.blacklist._video_ids = {"bbb"}
        result = self._run(self._entries("aaa", "bbb", "ccc"))
        self.assertEqual([c.video_id for c in result], ["aaa", "ccc"])

    def test_blacklisted_channels_are_dropped(self):
        self.blacklist._channel_ids = {"UCbbb"}
        result = self._run(self._entries("aaa", "bbb"))
        self.assertEqual([c.video_id for c in result], ["aaa"])

    def test_the_configured_count_is_what_comes_back(self):
        self.config.youtube.manual_results = 3
        result = self._run(self._entries(*[f"id{n}" for n in range(12)]))
        self.assertEqual(len(result), 3)

    def test_a_video_that_cannot_be_embedded_is_marked_not_hidden(self):
        # Hiding it would leave the DJ wondering where the obvious hit went.
        result = self._run(self._entries("aaa"), playable={"aaa": False})
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0].embeddable)

    def test_an_unverifiable_video_is_treated_as_playable(self):
        result = self._run(self._entries("aaa"))
        self.assertTrue(result[0].embeddable)

    def test_a_page_that_cannot_be_read_surfaces_as_search_unavailable(self):
        with mock.patch.object(
            youtube_scrape, "search", side_effect=youtube_scrape.ScrapeUnavailable("boom")
        ):
            with self.assertRaises(SearchUnavailable):
                manual_search(self.config, "query", self.blacklist)

    def test_an_empty_query_asks_nothing(self):
        with mock.patch.object(youtube_scrape, "search") as searched:
            self.assertEqual(manual_search(self.config, "   ", self.blacklist), [])
            searched.assert_not_called()


class ResponseShapeTests(unittest.TestCase):
    """The search reply stays a JSON array.

    The admin page is normally left open on a second monitor across restarts,
    so a reply the already-loaded script cannot read is not cosmetic: wrapping
    the list in an object made a stale page report "候補が見つかりませんでした"
    for a search that had returned ten results (observed 2026-09-02, with the
    server logging the query and the browser showing nothing). New fields go on
    the items, where an older script ignores them.
    """

    def _endpoint_source(self) -> str:
        from pathlib import Path

        source = Path(__file__).resolve().parents[1] / "server" / "web" / "routes_admin.py"
        text = source.read_text(encoding="utf-8")
        start = text.index("async def api_mapping_search")
        return text[start : text.index("\nclass ", start)]

    def test_the_endpoint_returns_a_bare_list(self):
        body = self._endpoint_source()
        self.assertIn("return [", body)
        self.assertNotIn('"items": [', body)

    def test_the_page_reads_the_reply_as_a_list(self):
        from pathlib import Path

        script = (
            Path(__file__).resolve().parents[1] / "server" / "web" / "static" / "admin.js"
        ).read_text(encoding="utf-8")
        self.assertIn("const items = await res.json();", script)
        self.assertIn("Array.isArray(items)", script)


class QueryTests(unittest.TestCase):
    def test_the_typed_words_are_the_query(self):
        # The staged, keyword-padded queries exist for the unattended search.
        # Adding "official" behind a reading DJ's back buries what they wanted.
        self.assertEqual(manual_query("supercell", "君の知らない物語"), "supercell 君の知らない物語")

    def test_a_missing_half_does_not_leave_a_stray_space(self):
        self.assertEqual(manual_query("", "君の知らない物語"), "君の知らない物語")
        self.assertEqual(manual_query("supercell", ""), "supercell")


if __name__ == "__main__":
    unittest.main()
