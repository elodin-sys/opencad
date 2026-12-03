import json
import math
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPLAY = runpy.run_path(str(HERE / "radial_outlet.py"))


class RadialOutletReplay(unittest.TestCase):
    def test_original_failure_and_each_paired_effect(self):
        packet = REPLAY["load_packet"]()
        code, result = REPLAY["evaluate"](packet, include_pairs=True)
        self.assertEqual(code, 1)
        self.assertEqual(result["bands"]["outer"]["paired_direction"]["cooler"], 84)
        self.assertEqual(result["bands"]["middle"]["paired_direction"]["warmer"], 74)
        self.assertEqual(result["bands"]["middle"]["radial_experiment"], "overlaps")
        self.assertAlmostEqual(result["bands"]["outer"]["closest_gap_K"], 2.27623032569, places=9)
        self.assertAlmostEqual(result["operating_points"]["stock"]["corrected_inlet_kg_s"], 20.3021551835)
        self.assertAlmostEqual(result["operating_points"]["radial"]["corrected_inlet_kg_s"], 20.3021551662)
        pairs = result["all_definitions"]
        self.assertEqual(len(pairs), 168)
        self.assertEqual(sum(row is None for row in pairs.values()), 10)
        for key, item in packet["pairs"].items():
            if item is not None:
                self.assertEqual(pairs[key]["change_ratio"], item[2] - item[1])
        self.assertFalse(result["steady_window_verified"])
        self.assertIsNone(result["score"])

    def test_in_band_control_and_unmatched_flow(self):
        data = REPLAY["load_packet"]()
        for key, row in data["pairs"].items():
            if row is not None:
                lo, hi = data["rig_interval"][key.split("/")[0]]
                row[2] = (lo + hi) / 2
        self.assertEqual(REPLAY["evaluate"](data)[0], 0)
        data["arms"]["radial"]["inlet_P0_Pa"] *= 1.05
        code, result = REPLAY["evaluate"](data)
        self.assertEqual((code, result["status"]), (2, "operating-controls-unresolved"))

    def test_pressure_reset_native_masses_and_independent_inclusive_limits(self):
        # #156 fixed and rematched field receipts, full annulus in kg/s.
        cases = [
            (20.29867340286942, 20.393789419673954, 0.0473019040096572,
             0.23555289474295957, 0.21979769770683172, False),
            (20.298673409292256, 20.387253663879832, 0.04730190417291555,
             0.2033549167590663, 0.18759972053220209, True),
        ]
        raw = REPLAY["load_packet"]()["arms"]["radial"].copy()
        for inlet, outlet, leak, measured_pct, prescribed_pct, passes in cases:
            raw.update(inlet_mass_kg_s=inlet, outlet_mass_kg_s=outlet, actual_leak_kg_s=leak)
            point = REPLAY["operating_point"](raw)
            self.assertAlmostEqual(100 * point["mass_imbalance_measured_leak"], measured_pct, places=11)
            self.assertAlmostEqual(100 * point["mass_imbalance_prescribed_leak"], prescribed_pct, places=11)
            self.assertEqual(point["balance_pass"], passes)

        limit = 0.0021
        self.assertEqual(REPLAY["MASS_IMBALANCE_LIMIT"], limit)
        raw["minimum_density"] = 1.0
        fields = ("mass_imbalance_measured_leak", "mass_imbalance_prescribed_leak")
        point.update(dict.fromkeys(fields, limit))
        issues = REPLAY["trajectory_issues"]
        self.assertEqual(issues(point, raw, [20.31]), [])
        for field in fields:
            over = {**point, field: math.nextafter(limit, math.inf)}
            reasons = issues(over, raw, [20.31])
            self.assertEqual(len(reasons), 1)
            self.assertIn("above 0.21%", reasons[0])

    def test_missing_or_replaced_middle_selector(self):
        data = REPLAY["load_packet"]()
        needed = "middle/0/5/mass"
        empty = "middle/10/2.5/area"
        data["pairs"][empty], data["pairs"][needed] = data["pairs"][needed], None
        with self.assertRaisesRegex(ValueError, "changed physical support"):
            REPLAY["evaluate"](data)
        del data["pairs"][empty]
        with self.assertRaisesRegex(ValueError, "selectors"):
            REPLAY["evaluate"](data)

    def test_paired_resolution_endpoints(self):
        cutoff = REPLAY["RATIO_RESOLUTION"]
        direction = REPLAY["direction"]
        self.assertEqual(direction(cutoff), "unresolved")
        self.assertEqual(direction(-cutoff), "unresolved")
        self.assertEqual(direction(math.nextafter(cutoff, math.inf)), "warmer")
        self.assertEqual(direction(math.nextafter(-cutoff, -math.inf)), "cooler")

    def test_cli_and_tampered_packet(self):
        with tempfile.TemporaryDirectory() as tmp:
            command = [sys.executable, "-IB", str(HERE / "radial_outlet.py"), "--pairs"]
            child = subprocess.run(command, cwd=tmp, capture_output=True, text=True)
            self.assertEqual(child.returncode, 1, child.stderr)
            self.assertEqual(json.loads(child.stdout)["status"], "single-update-thermal-mismatch")
            corrupt = Path(tmp) / "altered.gz"
            corrupt.write_bytes(REPLAY["FIXTURE"].read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "digest"):
                REPLAY["load_packet"](corrupt)

    def test_measured_trajectory_preserves_terminal_refusal_and_stock_control(self):
        packet = REPLAY["load_packet"](REPLAY["TRAJECTORY"], REPLAY["TRAJECTORY_SHA256"])
        code, result = REPLAY["evaluate_trajectory"](packet, include_pairs=True)
        self.assertEqual((code, result["eligible_updates"]), (1, [6, 11]))
        self.assertEqual(result["scientific_stop"]["update"], 16)
        row = result["observations"]["16"]
        self.assertFalse(row["eligible"])
        self.assertEqual(len(row["issues"]["radial"]), 2)
        self.assertEqual([r["bands"]["outer"]["radial_inside"] for r in result["observations"].values()], [0]*3)
        self.assertEqual([r["bands"]["middle"]["radial_inside"] for r in result["observations"].values()], [74]*3)
        self.assertEqual(sum(v is None for v in row["all_definitions"].values()), 10)
        self.assertAlmostEqual(result["terminal_casing_gap_K"], 2.05823447469)
        radial = row["operating_points"]["radial"]
        self.assertAlmostEqual(radial["corrected_inlet_kg_s"], 20.300197844656)
        self.assertAlmostEqual(radial["mass_imbalance_measured_leak"], 0.002351144454)
        self.assertAlmostEqual(radial["mass_imbalance_prescribed_leak"], 0.002193531466)
        stock = result["independent_stock_U20"]
        self.assertEqual(stock["issues"], [])
        self.assertTrue(stock["eligible_under_current_limits"])
        self.assertEqual(stock["original_issues"], ["corrected inlet outside 20.300–20.320 kg/s"])
        self.assertIsNone(stock["radial_observation"])
        self.assertTrue(stock["within_current_inlet_range"])
        self.assertAlmostEqual(stock["operating_point"]["corrected_inlet_kg_s"], 20.299346509565)
        self.assertFalse(result["steady_window_verified"])
        self.assertIsNone(result["score"])

    def test_two_eligible_contacts_required_and_missing_phase_refused(self):
        packet = REPLAY["load_packet"](REPLAY["TRAJECTORY"], REPLAY["TRAJECTORY_SHA256"])
        for update in ("6", "11"):
            for key, values in packet["phases"][update]["pairs"].items():
                if key.startswith("outer/"):
                    values[2] = sum(packet["rig_interval"]["outer"]) / 2
            code, result = REPLAY["evaluate_trajectory"](packet)
            if update == "6":
                self.assertEqual((code, result["scientific_stop"]["update"]), (1, 16))
            else:
                self.assertEqual((code, result["scientific_stop"]["update"]), (0, 11))
                self.assertFalse(result["observations"]["16"]["eligible"])
                self.assertIsNone(result["score"])
        packet["phases"]["11"]["arms"]["radial"]["inner_iter"] = 5
        with self.assertRaisesRegex(ValueError, "wrong native update"):
            REPLAY["evaluate_trajectory"](packet)
        del packet["phases"]["11"]
        with self.assertRaisesRegex(ValueError, "incomplete matched trajectory"):
            REPLAY["evaluate_trajectory"](packet)


if __name__ == "__main__":
    unittest.main()
