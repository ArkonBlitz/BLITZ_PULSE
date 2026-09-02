"""Mac launcher data safety and packaging boundaries, without requiring a Mac."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import mac_main
from scripts.package_mac import audit_analysis, audit_bundle


class MacRuntimeTests(unittest.TestCase):
    def test_user_data_survives_restart_and_templates_are_not_modified(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            resources = base / "app"
            resources.mkdir()
            (resources / "config.example.yaml").write_text("server: {}", encoding="utf-8")
            (resources / ".env.example").write_text("YOUTUBE_API_KEY=", encoding="utf-8")
            data = base / "user data"
            with mock.patch.dict(os.environ, {mac_main.DATA_ENV: str(data)}), mock.patch.object(sys, "_MEIPASS", str(resources), create=True):
                self.assertEqual(mac_main.prepare_runtime(), data.resolve())
                (data / "config.yaml").write_text("my settings", encoding="utf-8")
                (data / "mapping.json").write_text("my mappings", encoding="utf-8")
                mac_main.prepare_runtime()
            self.assertEqual((data / "config.yaml").read_text(), "my settings")
            self.assertEqual((data / "mapping.json").read_text(), "my mappings")
            self.assertFalse((resources / "config.yaml").exists())
            self.assertTrue((data / "videos").is_dir())

    def test_missing_template_does_not_leave_an_empty_config(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "data"
            with mock.patch.dict(os.environ, {mac_main.DATA_ENV: str(data)}), mock.patch.object(sys, "_MEIPASS", temp, create=True):
                with self.assertRaises(FileNotFoundError):
                    mac_main.prepare_runtime()
            self.assertFalse((data / "config.yaml").exists())

    def test_default_data_root_is_outside_the_app(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(Path, "home", return_value=Path(temp)):
                actual = mac_main.prepare_runtime()
                self.assertEqual(actual, Path(temp) / "Library" / "Application Support" / "BLITZ PULSE")

    def test_self_test_cannot_use_real_user_data_by_default(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(sys, "argv", ["app", "--self-test"]), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(mac_main, "prepare_runtime") as prepare:
            with self.assertRaises(SystemExit):
                mac_main.main()
            prepare.assert_not_called()

    def test_frozen_child_reenters_app_with_service_flag(self):
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", "/Applications/BLITZ PULSE.app/Contents/MacOS/BLITZ_PULSE"):
            self.assertEqual(mac_main.service_command(), [sys.executable, "--service"])

    def test_stop_only_signals_the_owned_child_group(self):
        process = mock.Mock(pid=123, **{"poll.return_value": None})
        with mock.patch.object(os, "killpg", create=True) as kill:
            mac_main.stop_service(process)
            kill.assert_called_once_with(123, signal.SIGTERM)
            process.wait.assert_called_once_with(timeout=5)

    def test_no_child_means_no_signal_to_existing_server(self):
        with mock.patch.object(os, "killpg", create=True) as kill:
            mac_main.stop_service(None)
            mac_main.stop_service(mock.Mock(**{"poll.return_value": 0}))
            kill.assert_not_called()

    def test_hung_child_group_is_killed_after_grace_period(self):
        process = mock.Mock(pid=123, **{"poll.return_value": None, "wait.side_effect": [subprocess.TimeoutExpired("app", 5), 0]})
        with mock.patch.object(os, "killpg", create=True) as kill, mock.patch.object(signal, "SIGKILL", 9, create=True):
            mac_main.stop_service(process)
            self.assertEqual(kill.call_args_list, [mock.call(123, signal.SIGTERM), mock.call(123, 9)])


class MacPackageAuditTests(unittest.TestCase):
    def test_analysis_accepts_runtime_and_isolated_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / "Analysis-00.toc"
            manifest.write_text(repr([(str(root / "mac_main.py")), ("server", str(root / "server/main.py"), "PYMODULE"), str(root / ".venv-mac-build/lib/library.py"), str(root / "base_library.zip")]), encoding="utf-8")
            audit_analysis(manifest, root, root / ".venv-mac-build")

    def test_analysis_rejects_development_files_and_personal_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / "Analysis-00.toc"
            for relative in ("scripts/debug.py", "config.yaml", "videos/personal.mp4", "server/private.db", ".venv/lib/old.py"):
                with self.subTest(relative=relative):
                    manifest.write_text(repr([(relative, str(root / relative), "DATA")]), encoding="utf-8")
                    with self.assertRaises(RuntimeError):
                        audit_analysis(manifest, root, root / ".venv-mac-build")

    def test_bundle_rejects_user_settings_before_release(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "config.yaml").write_text("private", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Private data"):
                audit_bundle(root)


if __name__ == "__main__":
    unittest.main()
