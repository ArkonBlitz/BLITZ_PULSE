import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from bridge.compatibility import inspect_compatibility
from server.realtime.bridge_client import BridgeClient

ROOT = Path(__file__).resolve().parents[1]


class Compatibility730Tests(unittest.IsolatedAsyncioTestCase):
    def test_730_without_its_own_layout_stays_on_load(self):
        with tempfile.TemporaryDirectory() as temp:
            report = inspect_compatibility(
                Path(temp), expected_version="7.2.18", active_version="7.3.0.0123",
                installed_versions=("7.2.18",), deck_link=True,
            )
        self.assertEqual(report.target_version, "7.3.0")
        self.assertFalse(report.ready)
        self.assertIn("ロード", report.message)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_shipped_config_selects_running_layout_across_restart(self):
        from bridge import app
        from server.config import AppConfig
        config = AppConfig()
        config.bridge.expected_rekordbox_version = "7.2.18"
        for active in ("7.2.18", "7.3.0"):
            with patch.object(app, "running_version", return_value=active):
                ctx = app.build_bridge_app(config).state.ctx
                memory = ctx.providers[0]
                self.assertTrue(ctx.engine.deck_link_expected)
                self.assertTrue(memory.discovery_enabled)
                layout = memory._load_layout()
                self.assertEqual(layout["rekordbox_version"], active)
                self.assertEqual(set(layout["provides"]), {
                    "master_transport_block", "master_position_seconds",
                })
                self.assertEqual(set(layout["does_not_provide"]), {
                    "play_state", "track_identity", "deck_number",
                })

    def test_unknown_process_cannot_claim_master(self):
        report = inspect_compatibility(
            ROOT, expected_version="7.2.18", installed_versions=("7.2.18",),
            deck_link=True, require_running=True,
        )
        self.assertFalse(report.ready)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_version_change_before_first_scan_prevents_region_access(self):
        from bridge import observation
        process = MagicMock()
        process.__enter__.return_value = process
        with patch.object(observation, "ReadOnlyWindowsProcess", return_value=process), \
             patch.object(observation, "product_version", return_value="7.3.0"):
            with self.assertRaisesRegex(RuntimeError, "version mismatch"):
                observation.find_self_referential_slots(deltas=[8], expected_version="7.2.18")
        process.readable_regions.assert_not_called()
        process.read.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    async def test_live_change_stops_discovery_and_releases_load_events(self):
        from bridge import app
        from server.config import AppConfig
        config = AppConfig()
        config.bridge.expected_rekordbox_version = "7.2.18"
        client = BridgeClient("", AsyncMock(), AsyncMock())
        with patch.object(app, "running_version", return_value="7.2.18") as version:
            bridge = app.build_bridge_app(config)
            ctx = bridge.state.ctx
            memory = ctx.providers[0]
            self.assertTrue(memory.discovery_enabled)
            queue = ctx.bus.subscribe()
            client.master_control_expected = True
            for provider in ctx.providers:
                provider.start = AsyncMock()
                provider.stop = AsyncMock()
            version.return_value = "7.3.1"
            async with bridge.router.lifespan_context(bridge):
                event = await asyncio.wait_for(queue.get(), 4)
                await client._update_status(event)
                self.assertFalse(client.master_control_expected)
                self.assertFalse(memory.discovery_enabled)
                self.assertFalse(ctx.engine.deck_link_expected)
                self.assertEqual(client.rekordbox_version, "7.3.1")
                await ctx.engine.set_provider_connected("file_access", True, degraded=True)
                await ctx.engine.observe_history_track("Artist", "Title", source="load")
                self.assertEqual(ctx.bus.last_event["type"], "history_track_detected")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_trial_uses_only_the_selected_position_and_detects_quorum_loss(self):
        from scripts.verify_master_provider import _describe
        readings = [(0, (1, {1: 120.5, 2: 90})), (1, (1, {1: 121.5, 2: 90}))]
        report = _describe(readings)
        self.assertTrue(report["resolved"])
        self.assertEqual(report["rate"], 1)
        self.assertNotIn("120.5", str(report))
        self.assertFalse(_describe(readings + [(2, (None, {1: 122.5}))])["resolved"])
        self.assertFalse(_describe(readings + [(2, (2, {2: 90}))])["resolved"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_confirmation_samples_are_outside_the_measurement_window(self):
        from scripts import verify_master_provider as trial
        provider = MagicMock()
        provider._poll.side_effect = [(1, {1: 1})] * 2 + [(2, {2: 10})] * 3
        with patch.object(trial.time, "sleep"), patch.object(
            trial.time, "monotonic", side_effect=[0, 0, 0, 1, 1, 2]
        ):
            report = trial._describe(trial._sample(provider, 2))
        self.assertTrue(report["resolved"])
        self.assertEqual(report["master_block"], "0x2")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_730_never_accepts_a_renamed_layout(self):
        from bridge.providers.direct_memory import DirectMemoryProvider
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            layouts = root / "bridge" / "layouts"
            layouts.mkdir(parents=True)
            (layouts / "7.3.0.json").write_bytes((ROOT / "bridge/layouts/7.2.18.json").read_bytes())
            provider = DirectMemoryProvider(MagicMock(), rekordbox_version="7.3.0", root=root)
            self.assertIsNone(provider._load_layout())
