from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


def _load_driver():
    path = Path(__file__).resolve().parents[1] / "scripts" / "observe_deck_attribution.py"
    spec = importlib.util.spec_from_file_location("observe_deck_attribution", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_owner_driver():
    path = Path(__file__).resolve().parents[1] / "scripts" / "observe_owner_fields.py"
    spec = importlib.util.spec_from_file_location("observe_owner_fields", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DeckAttributionSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = _load_driver()

    def test_three_repetitions_and_stopped_controls_are_required(self):
        candidates = [
            {"frames_address": "0x1000"},
            {"frames_address": "0x2000"},
        ]

        def phase(label: str, state: str, rising: set[str]) -> dict:
            return {
                "label": label,
                "expected_state": state,
                "observation": {
                    "samples": 12,
                    "candidates": [
                        {
                            "frames_address": candidate["frames_address"],
                            "readable_samples": 12,
                            "consistent_samples": 12,
                            "rising_position": candidate["frames_address"] in rising,
                        }
                        for candidate in candidates
                    ],
                },
            }

        phases = [phase("stopped_0", "stopped", set())]
        for repeat in range(1, 4):
            phases.append(phase(f"deck1_{repeat}", "deck1", {"0x1000"}))
            phases.append(phase(f"stopped_{repeat * 2 - 1}", "stopped", set()))
            phases.append(phase(f"deck2_{repeat}", "deck2", {"0x2000"}))
            phases.append(phase(f"stopped_{repeat * 2}", "stopped", set()))

        report = self.driver.summarize(phases, candidates)
        self.assertTrue(report["series_valid"])
        self.assertEqual(report["deck1_attributed"], 1)
        self.assertEqual(report["deck2_attributed"], 1)
        self.assertEqual(report["stopped_control_trials"], 14)
        self.assertEqual(
            report["uniform_null_expected_candidates_surviving_three_repetitions_per_deck"],
            0.25,
        )
        self.assertEqual(
            [item["attribution"] for item in report["candidates"]],
            ["DECK_1", "DECK_2"],
        )

    def test_a_stopped_riser_is_a_decoy_not_an_instrument_failure(self):
        candidates = [{"frames_address": "0x1000"}]
        phases = [
            {
                "expected_state": "stopped",
                "observation": {
                    "samples": 12,
                    "candidates": [
                        {
                            "frames_address": "0x1000",
                            "readable_samples": 12,
                            "consistent_samples": 12,
                            "rising_position": True,
                        }
                    ],
                },
            }
        ]
        report = self.driver.summarize(phases, candidates)
        self.assertTrue(report["series_valid"])
        self.assertFalse(report["attribution_complete"])
        self.assertEqual(report["stopped_false_positive_hits"], 1)

    def test_an_inconsistent_unresolved_candidate_does_not_erase_valid_attribution(self):
        candidates = [
            {"frames_address": "0x1000"},
            {"frames_address": "0x2000"},
            {"frames_address": "0x3000"},
        ]

        def phase(state: str, rising: str | None) -> dict:
            return {
                "expected_state": state,
                "observation": {
                    "samples": 12,
                    "candidates": [
                        {
                            "frames_address": candidate["frames_address"],
                            "readable_samples": 12,
                            "consistent_samples": (
                                9 if candidate["frames_address"] == "0x3000" else 12
                            ),
                            "rising_position": candidate["frames_address"] == rising,
                        }
                        for candidate in candidates
                    ],
                },
            }

        phases = [phase("stopped", None)]
        for _ in range(3):
            phases.extend(
                [phase("deck1", "0x1000"), phase("stopped", None), phase("deck2", "0x2000")]
            )
        report = self.driver.summarize(phases, candidates)
        self.assertTrue(report["series_valid"])
        self.assertTrue(report["attribution_complete"])

    def test_shared_region_result_is_only_a_hypothesis_when_zero_blocks_can_be_absent(self):
        topology = {
            "candidates": [
                {
                    "candidate_id": 1,
                    "frames_address": "0x1000",
                    "referrers": [
                        {"address": "0x9010", "source_region_base": "0x9000"}
                    ],
                },
                {
                    "candidate_id": 2,
                    "frames_address": "0x2000",
                    "referrers": [
                        {"address": "0x9050", "source_region_base": "0x9000"}
                    ],
                },
                {
                    "candidate_id": 3,
                    "frames_address": "0x3000",
                    "referrers": [
                        {"address": "0x3090", "source_region_base": "0x3000"}
                    ],
                },
            ]
        }
        report = self.driver.predict_from_static_topology(topology)
        self.assertEqual(
            report["status"], "HYPOTHESIS_ONLY_INCOMPLETE_CANDIDATE_SET"
        )
        self.assertFalse(report["candidate_set_complete"])
        self.assertEqual(report["prediction"]["deck1_candidate_id"], 1)
        self.assertEqual(report["prediction"]["deck2_candidate_id"], 2)


class OwnerAnchorSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.owner_driver = _load_owner_driver()
        cls.attribution_driver = _load_driver()

    def test_all_cross_pairs_are_enumerated_before_the_nearest_is_selected(self):
        prediction = {
            "candidate_pair": [6, 7],
            "shared_regions": [
                {"source_region_base": "0x9000", "candidate_ids": [6, 7]}
            ],
        }
        topology = {
            "candidates": [
                {
                    "candidate_id": 6,
                    "referrers": [
                        {
                            "address": "0x9100",
                            "source_region_base": "0x9000",
                            "offset_from_frames": -0x2000,
                        },
                        {
                            "address": "0x9800",
                            "source_region_base": "0x9000",
                            "offset_from_frames": -0x1800,
                        },
                    ],
                },
                {
                    "candidate_id": 7,
                    "referrers": [
                        {
                            "address": "0x9900",
                            "source_region_base": "0x9000",
                            "offset_from_frames": -0x3000,
                        }
                    ],
                },
            ]
        }
        report = self.owner_driver.select_anchors(prediction, topology)
        self.assertEqual(report["cross_pairs_enumerated"], 2)
        self.assertEqual(report["anchors"], ["0x9800", "0x9900"])

    def test_tied_shared_pairs_remain_unresolved(self):
        topology = {
            "candidates": [
                {
                    "candidate_id": candidate_id,
                    "frames_address": f"0x{candidate_id * 0x1000:X}",
                    "referrers": [
                        {
                            "address": f"0x{region + candidate_id * 8:X}",
                            "source_region_base": f"0x{region:X}",
                        }
                        for region in ((0x9000,) if candidate_id < 3 else (0xA000,))
                    ],
                }
                for candidate_id in range(1, 5)
            ]
        }
        self.assertEqual(
            self.attribution_driver.predict_from_static_topology(topology)["status"],
            "UNRESOLVED_TIED_PAIRS",
        )

    def test_a_tied_pair_can_win_only_by_exhausting_its_transport_region(self):
        rows = []
        for candidate_id in range(1, 6):
            source_region = "0x9000" if candidate_id <= 2 else "0xA000"
            transport_region = "0xB000" if candidate_id <= 2 else "0xC000"
            referrers = (
                [
                    {
                        "address": f"0x{0x9000 + candidate_id * 8:X}",
                        "source_region_base": source_region,
                    }
                ]
                if candidate_id <= 4
                else []
            )
            rows.append(
                {
                    "candidate_id": candidate_id,
                    "frames_address": f"0x{candidate_id * 0x1000:X}",
                    "transport_region_base": transport_region,
                    "referrers": referrers,
                }
            )
        report = self.attribution_driver.predict_from_static_topology(
            {"candidates": rows}
        )
        self.assertEqual(
            report["status"], "HYPOTHESIS_ONLY_INCOMPLETE_CANDIDATE_SET"
        )
        self.assertEqual(report["candidate_pair"], [1, 2])
        self.assertEqual(report["prediction"]["deck1_candidate_id"], 1)

    def test_multiple_non_interleaved_referrers_keep_the_ordering(self):
        topology = {
            "candidates": [
                {
                    "candidate_id": 1,
                    "frames_address": "0x1000",
                    "referrers": [
                        {"address": "0x9010", "source_region_base": "0x9000"}
                    ],
                },
                {
                    "candidate_id": 2,
                    "frames_address": "0x2000",
                    "referrers": [
                        {"address": address, "source_region_base": "0x9000"}
                        for address in ("0x9050", "0x9070", "0x9090")
                    ],
                },
            ]
        }
        report = self.attribution_driver.predict_from_static_topology(topology)
        self.assertEqual(
            report["status"], "HYPOTHESIS_ONLY_INCOMPLETE_CANDIDATE_SET"
        )
        self.assertEqual(report["prediction"]["deck1_candidate_id"], 1)
        self.assertEqual(report["prediction"]["deck2_candidate_id"], 2)


if __name__ == "__main__":
    unittest.main()
