"""Exercise the archived matched-flow thermal diagnosis and its portable admission gates."""

import copy
import hashlib
import json
import math
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "reproduce.py"


class MatchedThermalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = runpy.run_path(str(SCRIPT))
        cls.assess = staticmethod(case["assess"])
        cls.original = case["baseline"]()

    def test_measured_condition_and_casing_mismatch(self):
        result = self.assess(self.original)
        self.assertEqual(result["status"], "thermal-mismatch")
        self.assertIsNone(result["score"])
        self.assertEqual(result["decision_indices"], [160, 200, 240, 242])
        self.assertEqual(result["thermal_comparison"], {"outer": "hotter", "middle": "overlaps"})
        self.assertEqual(len(self.original["history_inlet_kg_s"]), 243)
        self.assertEqual(len(self.original["pressure_first25_pa"]), 25)
        self.assertEqual([row["index"] for row in result["checkpoints"]], [40, 80, 120, 160, 200, 240, 242])
        accepted = [row for row in result["checkpoints"] if row["index"] in result["decision_indices"]]
        for row in accepted:
            self.assertGreater(row["bounds"]["outer"][0], result["rig_bounds"]["outer"][1])
            self.assertLessEqual(row["bounds"]["middle"][0], result["rig_bounds"]["middle"][1])
            self.assertGreaterEqual(row["bounds"]["middle"][1], result["rig_bounds"]["middle"][0])
        self.assertAlmostEqual(accepted[-1]["flow"], 20.302174, places=5)
        self.assertAlmostEqual(accepted[-1]["bounds"]["outer"][0], 1.300837, places=5)
        source = next(row for row in self.original["checkpoints"] if row["index"] == 160)
        for station, expected in (("outer", 42), ("middle", 37)):
            groups = [g for g in source["groups"] if g["station"] == station]
            self.assertEqual(len(groups), 42)
            self.assertEqual(sum(g["count"] > 0 for g in groups), expected)

    def test_exact_pressure_cutoff_and_off_flow_refuse_thermal_verdict(self):
        cutoff = copy.deepcopy(self.original)
        cutoff["pressure_first25_pa"][24] = 138441.8858
        self.assertEqual(self.assess(cutoff)["status"], "condition-unresolved")
        off_flow = copy.deepcopy(self.original)
        for i in range(160, 241):
            off_flow["history_inlet_kg_s"][i] += 0.10 * (i % 2)
        self.assertEqual(self.assess(off_flow)["status"], "condition-unresolved")

    def test_target_band_includes_both_endpoints_but_drift_keeps_its_own_limit(self):
        in_band = runpy.run_path(str(SCRIPT))["flow_in_band"]
        self.assertTrue(in_band(20.299))
        self.assertTrue(in_band(20.321))
        self.assertTrue(in_band(20.299346509564888))  # Measured stock at update 20.
        self.assertFalse(in_band(math.nextafter(20.299, -math.inf)))
        self.assertFalse(in_band(math.nextafter(20.321, math.inf)))

        drifting = copy.deepcopy(self.original)
        drifting["history_inlet_kg_s"][160:241] = [20.305 + 0.0105 * (i % 2) for i in range(81)]
        result = self.assess(drifting)
        window = next(row for row in result["windows"] if row["indices"] == [160, 240])
        self.assertTrue(window["in_band"])
        self.assertFalse(window["stable"])
        self.assertEqual(result["status"], "condition-unresolved")

    def test_prescribed_imbalance_limits_the_window_and_terminal_field(self):
        for index in (160, 242):
            for imbalance, expected in ((0.00205, "thermal-mismatch"), (0.0022, "condition-unresolved")):
                with self.subTest(index=index, imbalance=imbalance):
                    data = copy.deepcopy(self.original)
                    row = next(r for r in data["checkpoints"] if r["index"] == index)
                    inlet = row["inlet"]["mass"]
                    row["outlet"]["mass"] = inlet * (1 + imbalance) + 0.0505 / 36
                    row["field_health"]["leak_adjusted_balance"] = imbalance
                    if index == data["checkpoints"][-1]["index"]:
                        data["terminal"]["health"]["leak_adjusted_balance"] = imbalance
                    self.assertEqual(self.assess(data)["status"], expected)

    def test_synthetic_temperatures_exercise_only_the_decision_rules(self):
        # The raw candidate CLI never accepts this manufactured compact measurement.
        overlapping = copy.deepcopy(self.original)
        for row in overlapping["checkpoints"]:
            t_in = row["inlet"]["T0_mass_sum"] / row["inlet"]["mass"]
            for group in row["groups"]:
                if group["station"] == "outer":
                    group["area_T0_sum"] = group["area"] * t_in * 1.284
                    group["mass_T0_sum"] = group["mass"] * t_in * 1.284
        result = self.assess(overlapping)
        self.assertEqual(result["status"], "thermal-agreement")
        self.assertIsNone(result["score"])
        for row in overlapping["checkpoints"]:
            row["inlet"]["P0_energy_sum"] *= 1.01
        self.assertEqual(self.assess(overlapping)["status"], "condition-unresolved")

    def test_one_dissenting_strip_leaves_thermal_comparison_unresolved(self):
        differing = copy.deepcopy(self.original)
        last = differing["checkpoints"][-1]
        group = next(g for g in last["groups"] if g["station"] == "outer" and g["offset_pct"] != 0)
        t_in = last["inlet"]["T0_mass_sum"] / last["inlet"]["mass"]
        group["area_T0_sum"] = group["area"] * t_in * 1.284
        result = self.assess(differing)
        self.assertEqual(result["status"], "thermal-unresolved")
        self.assertEqual(result["thermal_comparison"]["outer"], "inconsistent")

    def test_missing_duplicate_and_nonfinite_native_inputs(self):
        def remove_window_pressure(bundle):
            bundle["pressure_first25_pa"].pop()

        def corrupt_temperature_sum(bundle):
            group = next(g for g in bundle["checkpoints"][0]["groups"] if g["count"] > 0)
            group["mass_T0_sum"] = float("nan")

        def replace_a_strip_with_a_duplicate(bundle):
            groups = bundle["checkpoints"][0]["groups"]
            groups[-1] = copy.deepcopy(groups[0])

        def remove_numbered_field(bundle):
            row = next(r for r in bundle["checkpoints"] if r["index"] == 160)
            row["field_health"] = None

        def remove_terminal_field(bundle):
            bundle["checkpoints"][-1]["field_health"] = None

        for damage in (remove_window_pressure, corrupt_temperature_sum, replace_a_strip_with_a_duplicate,
                       remove_numbered_field, remove_terminal_field):
            with self.subTest(damage=damage.__name__):
                bad = copy.deepcopy(self.original)
                damage(bad)
                with self.assertRaises(ValueError):
                    self.assess(bad)

    def test_driver_accepts_only_the_single_scoped_occurrence_change(self):
        extractor = runpy.run_path(str(HERE / "extract.py"))
        check = extractor["check_driver"]
        original_id = extractor["ORIGINAL_OCCURRENCE"]
        new_id = "ee4f5195-d36a-4e65-8ac5-ba810ef08d1d"
        original = f"def stop(p):\n    wait_numbered(p,'{original_id}')\n".encode("ascii")
        alternate = original.replace(original_id.encode("ascii"), new_id.encode("ascii"))
        with patch.dict(check.__globals__, {"DRIVER": hashlib.sha256(original).hexdigest()}):
            check(original, original_id)
            check(alternate, new_id)
            for content in (alternate + b" ", alternate + alternate, original):
                with self.subTest(content=content), self.assertRaises(ValueError):
                    check(content, new_id)

    def test_corrupted_real_fixture_cannot_supply_a_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "public-native.json.gz"
            original = bytearray((HERE / fixture.name).read_bytes())
            original[len(original) // 2] ^= 1
            fixture.write_bytes(original)
            private_script = Path(directory) / "reproduce.py"
            private_script.write_bytes(SCRIPT.read_bytes())
            reader = runpy.run_path(str(private_script))
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                reader["baseline"]()

    def test_cli_archived_failure_and_incomplete_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            actual = subprocess.run([sys.executable, "-IB", str(SCRIPT)], cwd=directory,
                                    capture_output=True, text=True, timeout=25, check=False)
            self.assertEqual(actual.returncode, 1, actual.stderr)
            self.assertEqual(json.loads(actual.stdout)["status"], "thermal-mismatch")
            incomplete = subprocess.run([sys.executable, "-IB", str(SCRIPT), "--candidate-run", directory,
                                         "--elf-sha256", "a" * 64], cwd=directory,
                                        capture_output=True, text=True, timeout=25, check=False)
            self.assertEqual(incomplete.returncode, 2, incomplete.stderr)
            self.assertEqual(json.loads(incomplete.stdout)["status"], "invalid-input")


if __name__ == "__main__":
    unittest.main()
