from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from server.config import AppConfig
from server.matching.local_videos import LocalVideoIndex


class LocalVideoIndexTests(unittest.TestCase):
    def test_new_video_is_found_without_manual_refresh(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            config = AppConfig()
            config.local_video.directory = str(directory)
            index = LocalVideoIndex(config)

            self.assertIsNone(index.find("Artist", "Song"))
            video = directory / "Artist - Song.mp4"
            video.touch()

            # Simulate the short automatic refresh interval elapsing before the
            # next track is resolved.
            index._last_refresh -= 3.0
            self.assertEqual(index.find("Artist", "Song"), video)

