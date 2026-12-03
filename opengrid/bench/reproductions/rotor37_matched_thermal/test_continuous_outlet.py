import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
READ = runpy.run_path(str(HERE / "continuous_outlet.py"))
RADIAL = READ["radial"]


class ContinuousOutletTest(unittest.TestCase):
    def setUp(self):
        self.data = RADIAL["load_packet"](READ["PACKET"], READ["PACKET_SHA256"])
        self.stock = RADIAL["load_packet"](RADIAL["TRAJECTORY"], RADIAL["TRAJECTORY_SHA256"])

    def test_actual_cli_compares_all_three_states(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = subprocess.run([sys.executable, "-IB", str(HERE / "continuous_outlet.py")],
                                  cwd=directory, capture_output=True, text=True)
        result = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, result["status"]), (1, "observed-casing-mismatch"))
        self.assertEqual(result["boundary"]["calls"], 35)
        self.assertLess(result["boundary"]["maximum_forward_error_Pa"], 3e-10)
        for phase, gap_K in zip(("6", "11", "16"), (2.09140546944, 2.22655238535, 2.11309882055)):
            row = result["observations"][phase]
            self.assertEqual(row["issues"], [])
            for name in ("stock", "fixed_radial"):
                bands = row["comparisons"][name]["bands"]
                self.assertEqual((bands["outer"]["radial_inside"], bands["middle"]["radial_inside"]), (0, 74))
                self.assertEqual(len(bands["middle"]["unsupported"]), 10)
                self.assertAlmostEqual(bands["outer"]["closest_gap_K"], gap_K)
                direction = "cooler" if name == "stock" else "warmer"
                self.assertEqual(bands["outer"]["paired_direction"][direction], 84)
        row = result["observations"]["16"]
        self.assertAlmostEqual(row["achieved_minus_command_Pa"], 15.8227)
        self.assertAlmostEqual(100 * row["operating_point"]["mass_imbalance_measured_leak"], 0.0024359169083)
        self.assertAlmostEqual(100 * row["operating_point"]["mass_imbalance_prescribed_leak"], 0.0133257374623)
        self.assertTrue(row["comparisons"]["stock"]["operating_point"]["balance_pass"])
        self.assertFalse(row["comparisons"]["fixed_radial"]["operating_point"]["balance_pass"])
        self.assertFalse(result["steady_window_verified"])
        self.assertIsNone(result["score"])

    def test_positive_and_unhealthy_candidate(self):
        for phase in ("6", "11"):
            for key, sample in self.data["phases"][phase]["samples"].items():
                if key.startswith("outer/"):
                    sample[1] = sum(self.stock["rig_interval"]["outer"]) / 2
        self.assertEqual(READ["evaluate"](self.data, self.stock)[0], 0)
        self.data["phases"]["11"]["arm"]["outlet_mass_kg_s"] *= 1.01
        code, result = READ["evaluate"](self.data, self.stock)
        self.assertEqual((code, result["status"]), (1, "operating-controls-failed"))

    def test_witness_and_phase_mismatch(self):
        calls = self.data["owners"]["4"]["calls"]
        calls[2]["anchor_Pa"] += 1
        with self.assertRaisesRegex(ValueError, "owners disagree"):
            READ["evaluate"](self.data, self.stock)
        for owner in self.data["owners"].values():
            del owner["calls"][2]
        with self.assertRaisesRegex(ValueError, "reordered native boundary"):
            READ["evaluate"](self.data, self.stock)
        self.setUp()
        self.data["phases"]["16"]["arm"]["inner_iter"] = 10
        with self.assertRaisesRegex(ValueError, "wrong native update"):
            READ["evaluate"](self.data, self.stock)


if __name__ == "__main__":
    unittest.main()
