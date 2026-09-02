from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import paths


class IsolatedProgramData(unittest.TestCase):
    """Never let a test write the machine's real pointer.

    ``prepare_data_root`` records its result under ``%ProgramData%``, which is
    the point of it — and a test that calls it without redirecting that first
    repoints the DJ's own installation at a temporary folder that is deleted
    seconds later. That happened: a run of this file left the pointer aimed at
    ``…\\Temp\\tmpXXXX\\chosen`` and the next launch would have asked for a data
    folder again. Anything that can write the pointer subclasses this.
    """

    def setUp(self):
        self._sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(self._sandbox.cleanup)
        patcher = mock.patch.dict(
            "os.environ",
            {"ProgramData": self._sandbox.name, "ALLUSERSPROFILE": self._sandbox.name},
            clear=False,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_sandbox_is_where_the_pointer_goes(self):
        self.assertTrue(str(paths.pointer_path()).startswith(self._sandbox.name))


class PointerTests(IsolatedProgramData):
    """Where the chosen data folder is remembered.

    It has to survive the one event it exists for: the install folder being
    replaced by a new version. So it lives in neither the install folder nor the
    data folder.
    """

    def test_the_pointer_lives_under_program_data(self):
        with mock.patch.dict("os.environ", {"ProgramData": r"C:\ProgramData"}, clear=False):
            self.assertEqual(
                paths.pointer_path(),
                Path(r"C:\ProgramData") / "BLITZ PULSE" / "data_root.json",
            )

    def test_a_written_pointer_reads_back(self):
        with tempfile.TemporaryDirectory() as root:
            chosen = Path(root) / "chosen"
            chosen.mkdir()
            with mock.patch.dict("os.environ", {"ProgramData": root}, clear=False):
                self.assertTrue(paths.write_pointer(chosen))
                self.assertEqual(paths.read_pointer(), chosen)

    def test_a_pointer_to_a_folder_that_is_gone_reads_as_nothing(self):
        # Recreating it silently somewhere the DJ is not looking is how a
        # mapping goes missing a second time. Better to ask again.
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.dict("os.environ", {"ProgramData": root}, clear=False):
                paths.write_pointer(Path(root) / "deleted")
                self.assertIsNone(paths.read_pointer())

    def test_a_corrupt_pointer_reads_as_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.dict("os.environ", {"ProgramData": root}, clear=False):
                target = paths.pointer_path()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("not json", encoding="utf-8")
                self.assertIsNone(paths.read_pointer())


class ResolutionTests(IsolatedProgramData):
    def test_the_environment_override_wins(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.dict(
                "os.environ", {paths.DATA_ROOT_ENV: root}, clear=False
            ):
                self.assertEqual(paths.resolve_data_root(), Path(root).resolve())

    def test_a_source_checkout_ignores_the_pointer(self):
        """A developer's repository is where their data belongs, pointer or not."""
        with tempfile.TemporaryDirectory() as root:
            chosen = Path(root) / "chosen"
            chosen.mkdir()
            environment = {"ProgramData": root}
            with mock.patch.dict("os.environ", environment, clear=False), mock.patch.object(
                sys, "frozen", False, create=True
            ):
                paths.write_pointer(chosen)
                self.assertEqual(paths.resolve_data_root(), paths.install_root())

    def test_a_frozen_build_without_a_pointer_keeps_the_old_behaviour(self):
        with tempfile.TemporaryDirectory() as root:
            environment = {"ProgramData": root}
            environment.pop(paths.DATA_ROOT_ENV, None)
            with mock.patch.dict("os.environ", environment, clear=False), mock.patch.object(
                sys, "frozen", True, create=True
            ), mock.patch.object(
                sys, "executable", str(Path(root) / "BLITZ_PULSE.exe")
            ):
                self.assertEqual(paths.resolve_data_root(), Path(root).resolve())

    def test_a_frozen_build_follows_the_pointer(self):
        with tempfile.TemporaryDirectory() as root:
            chosen = Path(root) / "chosen"
            chosen.mkdir()
            with mock.patch.dict(
                "os.environ", {"ProgramData": root}, clear=False
            ), mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
                sys, "executable", str(Path(root) / "install" / "BLITZ_PULSE.exe")
            ):
                paths.write_pointer(chosen)
                self.assertEqual(paths.resolve_data_root(), chosen.resolve())


class MigrationTests(IsolatedProgramData):
    """An upgrade must not be the moment a DJ discovers their mapping is gone."""

    def _install(self, root: Path) -> Path:
        install = root / "install"
        (install / "data").mkdir(parents=True)
        (install / "videos").mkdir(parents=True)
        (install / "logs").mkdir(parents=True)
        (install / "mapping.json").write_text('{"a": 1}', encoding="utf-8")
        (install / "config.yaml").write_text("server:\n  port: 8765\n", encoding="utf-8")
        (install / "data" / "cache.db").write_bytes(b"sqlite")
        (install / "videos" / "clip.mp4").write_bytes(b"video")
        (install / "logs" / ".gitkeep").write_text("", encoding="utf-8")
        return install

    def test_existing_files_are_copied_into_the_new_folder(self):
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            destination = Path(root) / "chosen"
            destination.mkdir()
            copied = paths.migrate_existing_data(install, destination)
            self.assertIn("mapping.json", copied)
            self.assertIn("config.yaml", copied)
            self.assertEqual(
                (destination / "mapping.json").read_text(encoding="utf-8"), '{"a": 1}'
            )
            self.assertTrue((destination / "data" / "cache.db").is_file())
            self.assertTrue((destination / "videos" / "clip.mp4").is_file())

    def test_the_originals_are_left_alone(self):
        # Copy, never move: a failure part-way must leave a working install.
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            destination = Path(root) / "chosen"
            paths.prepare_data_root(destination, migrate_from=install)
            self.assertTrue((install / "mapping.json").is_file())

    def test_nothing_already_in_the_new_folder_is_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            destination = Path(root) / "chosen"
            destination.mkdir()
            (destination / "mapping.json").write_text('{"newer": true}', encoding="utf-8")
            copied = paths.migrate_existing_data(install, destination)
            self.assertNotIn("mapping.json", copied)
            self.assertEqual(
                (destination / "mapping.json").read_text(encoding="utf-8"),
                '{"newer": true}',
            )

    def test_migrating_a_folder_onto_itself_does_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            self.assertEqual(paths.migrate_existing_data(install, install), [])

    def test_placeholders_are_not_carried_over(self):
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            destination = Path(root) / "chosen"
            paths.prepare_data_root(destination, migrate_from=install)
            self.assertFalse((destination / "logs" / ".gitkeep").exists())

    def test_the_folders_the_dj_fills_are_created(self):
        """Where does fallback.mp4 go?

        ``assets`` had no folder in a chosen data root, so there was nowhere
        obvious to put the fallback video and nothing to suggest the place
        existed. A missing fallback is a black rectangle on screen,
        indistinguishable from a switch that failed.
        """
        with tempfile.TemporaryDirectory() as root:
            destination = Path(root) / "chosen"
            paths.prepare_data_root(destination)
            for name in ("assets", "videos", "data", "logs", "output"):
                self.assertTrue((destination / name).is_dir(), name)

    def test_an_existing_root_gains_the_folders_on_start(self):
        with tempfile.TemporaryDirectory() as root:
            existing = Path(root) / "already-chosen"
            existing.mkdir()
            paths.ensure_data_folders(existing)
            self.assertTrue((existing / "assets").is_dir())

    def test_preparing_a_root_records_it(self):
        with tempfile.TemporaryDirectory() as root:
            install = self._install(Path(root))
            destination = Path(root) / "chosen"
            with mock.patch.dict("os.environ", {"ProgramData": root}, clear=False):
                paths.prepare_data_root(destination, migrate_from=install)
                payload = json.loads(paths.pointer_path().read_text(encoding="utf-8"))
            self.assertEqual(payload["data_root"], str(destination))


class ConfigWiringTests(unittest.TestCase):
    def test_the_install_root_and_the_data_root_are_separate(self):
        from server import config

        # The template ships with the program; config.yaml belongs to the DJ.
        self.assertTrue(str(config.CONFIG_PATH).startswith(str(config.REPO_ROOT)))
        self.assertTrue(hasattr(config, "INSTALL_ROOT"))

    def test_user_paths_resolve_against_the_data_root(self):
        from server.config import AppConfig, REPO_ROOT

        self.assertEqual(
            AppConfig().resolve_path("mapping.json"), (REPO_ROOT / "mapping.json").resolve()
        )


if __name__ == "__main__":
    unittest.main()
