from __future__ import annotations

import unittest
from pathlib import Path

import yaml


class ConfigExampleTests(unittest.TestCase):
    def test_distributed_config_example_is_valid_yaml(self) -> None:
        root = Path(__file__).resolve().parents[1]
        raw = yaml.safe_load(
            (root / "config.example.yaml").read_text(encoding="utf-8")
        )

        self.assertIsInstance(raw, dict)
        self.assertTrue(raw["youtube"]["enabled"])
        self.assertFalse(raw["youtube"]["auto_search_enabled"])
        self.assertEqual(raw["youtube"]["max_results_per_query"], 25)
        self.assertEqual(raw["youtube"]["max_candidates"], 20)
        self.assertEqual(raw["youtube"]["manual_results"], 20)
