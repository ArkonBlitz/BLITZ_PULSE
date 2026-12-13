from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from server import launcher
from server.config import AppConfig


ROOT = Path(__file__).resolve().parents[1]


def _config_with(*, mapping: str | None = None, blacklist: str | None = None) -> AppConfig:
    config = AppConfig()
    if mapping is not None:
        config.mapping.path = mapping
    if blacklist is not None:
        config.blacklist.path = blacklist
    return config


class PortableBuildTests(unittest.TestCase):
    def test_frozen_launcher_reenters_the_same_executable_for_bridge(self):
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
            sys, "executable", r"C:\BLITZ_PULSE\BLITZ_PULSE.exe"
        ):
            self.assertEqual(
                launcher.bridge_command(),
                [r"C:\BLITZ_PULSE\BLITZ_PULSE.exe", "--bridge"],
            )

    def test_source_launcher_still_uses_python_module_mode(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            self.assertEqual(launcher.bridge_command(), [sys.executable, "-m", "bridge"])

    def test_portable_spec_includes_only_runtime_asset_roots(self):
        spec = (ROOT / "scripts/BLITZ_PULSE.spec").read_text(encoding="utf-8")
        self.assertIn('"server" / "web" / "static"', spec)
        self.assertIn('"bridge" / "layouts"', spec)
        self.assertNotIn('root / "tools"', spec)
        self.assertNotIn('root / "tests"', spec)

    def test_existing_source_package_gate_still_rejects_binaries(self):
        script = (ROOT / "scripts/package_dist.ps1").read_text(encoding="utf-8")
        self.assertIn('$_.Extension -in @(".db", ".log", ".exe", ".dll")', script)

    def test_portable_readme_requires_no_python_setup(self):
        readme = (ROOT / "docs" / "Readme_Portable.txt").read_text(encoding="utf-8")
        self.assertIn("Python のインストールと setup.bat の実行は不要", readme)
        self.assertIn("BLITZ_PULSE.exe", readme)

    def test_portable_readme_explains_upgrading_in_place(self):
        readme = (ROOT / "docs" / "Readme_Portable.txt").read_text(encoding="utf-8")
        self.assertIn("上書き展開", readme)
        self.assertIn("mapping.json", readme)


class UpgradeSafetyTests(unittest.TestCase):
    """Nothing the DJ grows may ship in a package.

    Reported 2026-09-02: extracting a new version over the folder already in use
    replaced the DJ's mapping.json with the empty ``{}`` template both packagers
    were writing into their stage, losing every manual video assignment.
    """

    def test_neither_packager_writes_a_mapping_template(self):
        for script in ("scripts/package_dist.ps1", "scripts/package_portable.ps1"):
            text = (ROOT / script).read_text(encoding="utf-8")
            for line in text.splitlines():
                if line.lstrip().startswith("#"):
                    continue
                self.assertNotIn(
                    'Join-Path $Stage "mapping.json"', line, f"{script}: {line}"
                )
                self.assertNotIn(
                    'Join-Path $Stage "blacklist.json"', line, f"{script}: {line}"
                )

    def test_both_packagers_refuse_a_stage_holding_user_data(self):
        for script in ("scripts/package_dist.ps1", "scripts/package_portable.ps1"):
            text = (ROOT / script).read_text(encoding="utf-8")
            self.assertIn('"mapping.json", "blacklist.json"', text, script)

    def test_a_missing_mapping_file_reads_as_empty_and_is_created_on_save(self):
        from server.matching.mapping_store import MappingStore

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "mapping.json"
            store = MappingStore(_config_with(mapping=str(path)))
            self.assertEqual(store.items(), {})
            self.assertFalse(path.exists())
            store.set("artist", "title", {"video_id": "abc"})
            self.assertTrue(path.exists())
            self.assertEqual(MappingStore(_config_with(mapping=str(path))).items(), store.items())

    def test_a_missing_blacklist_file_reads_as_empty_and_is_created_on_save(self):
        from server.matching.blacklist import Blacklist

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "blacklist.json"
            blacklist = Blacklist(_config_with(blacklist=str(path)))
            self.assertFalse(blacklist.is_blocked("abc"))
            self.assertFalse(path.exists())
            blacklist.add_video("abc")
            self.assertTrue(path.exists())
            self.assertTrue(Blacklist(_config_with(blacklist=str(path))).is_blocked("abc"))


if __name__ == "__main__":
    unittest.main()
