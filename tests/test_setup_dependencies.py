from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from scripts.setup_dependencies import requirements_digest, sanitized_path, supported_python


class SetupDependenciesTests(unittest.TestCase):
    def test_requirements_digest_changes_with_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "requirements.txt"
            path.write_text("one==1\n", encoding="utf-8")
            first = requirements_digest(path)
            path.write_text("two==2\n", encoding="utf-8")
            self.assertNotEqual(first, requirements_digest(path))

    def test_sanitized_path_removes_only_rust_installations(self):
        parts = [
            r"C:\Windows\System32",
            r"C:\Users\tester\.cargo\bin",
            r"C:\Users\tester\.rustup\toolchains\stable\bin",
            r"C:\Program Files\Python311",
        ]
        result = sanitized_path(os.pathsep.join(parts)).split(os.pathsep)
        self.assertEqual(result, [parts[0], parts[3]])

    def test_setup_batch_uses_idempotent_installer(self):
        setup = (Path(__file__).resolve().parents[1] / "setup.bat").read_text(
            encoding="utf-8"
        )
        self.assertIn(r'scripts\setup_dependencies.py', setup)
        self.assertNotIn("-m pip install --upgrade pip", setup)
        self.assertTrue(all(ord(char) < 128 for char in setup))
        self.assertIn("Python 3.14 is not supported", setup)

    def test_supported_python_is_64_bit_311_through_313(self):
        self.assertTrue(supported_python((3, 11), 64))
        self.assertTrue(supported_python((3, 13), 64))
        self.assertFalse(supported_python((3, 10), 64))
        self.assertFalse(supported_python((3, 14), 64))
        self.assertFalse(supported_python((3, 13), 32))

    def test_installer_refuses_source_builds(self):
        installer = (
            Path(__file__).resolve().parents[1] / "scripts/setup_dependencies.py"
        ).read_text(encoding="utf-8")
        self.assertIn('"--only-binary=:all:"', installer)

    def test_start_batch_repairs_an_interrupted_setup(self):
        start = (Path(__file__).resolve().parents[1] / "start.bat").read_text(
            encoding="ascii"
        )
        self.assertIn(r'"%PYEXE%" scripts\setup_dependencies.py', start)
        self.assertIn("Dependency setup failed", start)


if __name__ == "__main__":
    unittest.main()
