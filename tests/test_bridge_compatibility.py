from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bridge.compatibility import inspect_compatibility


class CompatibilityTests(unittest.TestCase):
    def test_7_2_18_without_validated_layout_stays_in_observation(self):
        with tempfile.TemporaryDirectory() as temp:
            report = inspect_compatibility(
                Path(temp),
                expected_version="7.2.18",
                installed_versions=("7.2.18",),
                deck_link=True,
            )
        self.assertEqual(report.state, "OBSERVATION_REQUIRED")
        self.assertFalse(report.ready)

    def test_a_platform_without_memory_access_says_so_instead_of_not_installed(self):
        # macOS. A validated layout and an installed rekordbox are both present,
        # so every other branch would report success; the platform is the reason
        # deck link cannot run, and that is what the diagnostic has to say.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            layouts = root / "bridge" / "layouts"
            layouts.mkdir(parents=True)
            (layouts / "7.2.18.json").write_text(
                json.dumps(
                    {
                        "format": "blitzpulse-rekordbox-layout-v1",
                        "rekordbox_version": "7.2.18",
                        "validated": True,
                    }
                ),
                encoding="utf-8",
            )
            report = inspect_compatibility(
                root,
                expected_version="7.2.18",
                installed_versions=("7.2.18",),
                deck_link=False,
            )
        self.assertEqual(report.state, "PLATFORM_UNSUPPORTED")
        self.assertFalse(report.ready)
        self.assertIn("ロードした瞬間", report.message)

    def test_only_independent_validated_layout_becomes_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            layouts = root / "bridge" / "layouts"
            layouts.mkdir(parents=True)
            (layouts / "7.2.18.json").write_text(
                json.dumps(
                    {
                        "format": "blitzpulse-rekordbox-layout-v1",
                        "rekordbox_version": "7.2.18",
                        "validated": True,
                    }
                ),
                encoding="utf-8",
            )
            report = inspect_compatibility(
                root,
                expected_version="7.2.18",
                installed_versions=("7.2.18",),
                deck_link=True,
            )
        self.assertEqual(report.state, "READY")
        self.assertTrue(report.ready)

    def test_wrong_version_layout_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            layouts = root / "bridge" / "layouts"
            layouts.mkdir(parents=True)
            (layouts / "7.2.18.json").write_text(
                json.dumps(
                    {
                        "format": "blitzpulse-rekordbox-layout-v1",
                        "rekordbox_version": "7.2.17",
                        "validated": True,
                    }
                ),
                encoding="utf-8",
            )
            report = inspect_compatibility(
                root,
                expected_version="7.2.18",
                installed_versions=("7.2.18",),
                deck_link=True,
            )
        self.assertEqual(report.state, "OBSERVATION_REQUIRED")
        self.assertFalse(report.ready)


if __name__ == "__main__":
    unittest.main()
