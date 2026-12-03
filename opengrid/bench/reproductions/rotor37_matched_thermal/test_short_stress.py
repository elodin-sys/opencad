import copy
import runpy
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = runpy.run_path(str(HERE / "short_stress.py"))


class ShortStressTest(unittest.TestCase):
    def setUp(self):
        self.data = CHECK["paired"]["load_packet"](CHECK["PACKET"], CHECK["PACKET_SHA256"])

    def test_signed_three_update_result(self):
        code, report = CHECK["evaluate"](self.data)
        self.assertEqual((code, report["status"]), (1, "short-window-casing-mismatch"))
        self.assertFalse(report["steady_window_verified"])
        rows = report["updates"]
        self.assertEqual([x["casing_resolved_ratio_sign"]["cooler"] for x in rows], [54, 84, 84])
        self.assertEqual([x["midspan_inside_band"] for x in rows], [74] * 3)
        self.assertTrue(all(x["casing_inside_band"] == 0 and x["casing_change_range_K"][1] < 0 for x in rows))
        self.assertIsNone(rows[1]["stations"]["stock"]["measured_mass_imbalance"])
        self.assertAlmostEqual(rows[-1]["casing_band_gap_K"], 2.373009933, places=6)
        self.assertAlmostEqual(rows[-1]["centered_casing_K"]["candidate"], 375.94043148, places=6)

    def test_require_rank_and_option_off_fixtures(self):
        for key in ("ticks", "parity", "stock"):
            data = copy.deepcopy(self.data)
            if key == "ticks":
                data["roles"]["candidate"]["source"]["active_cpu_ticks"]["3"] = 0
            elif key == "parity":
                data["airfoil"]["arms"]["candidate-off"]["outputs"]["history.csv"] = "a" * 64
            else:
                data["roles"]["stock"]["u1_max_scaled_print_difference"] = .01
            with self.subTest(key=key), self.assertRaises(ValueError):
                CHECK["evaluate"](data)

    def test_mass_and_healthy_station_protection(self):
        for change in ("leak", "middle", "temperature", "drift"):
            data = copy.deepcopy(self.data)
            last = data["roles"]["candidate"]["frames"][-1]
            if change == "leak":
                last["measured_leak_kg_s"] = 1.0
            elif change == "temperature":
                last["field_health"]["minimum_temperature_K"] = 80
            elif change == "drift":
                data["roles"]["stock"]["history_inlet_kg_s"][1] += .02
            else:
                for g in last["groups"]:
                    if g["station"] == "middle" and g["count"]:
                        g["area_T0_sum"] *= .9
            code, report = CHECK["evaluate"](data)
            self.assertEqual((code, bool(report["issues"])), (2, True))

    def test_three_updates_can_never_certify_settling(self):
        for frame in self.data["roles"]["candidate"]["frames"]:
            tin = frame["inlet"]["T0_mass_sum"] / frame["inlet"]["mass"]
            for g in frame["groups"]:
                if g["station"] == "outer" and g["count"]:
                    for w in ("mass", "area"):
                        g[f"{w}_T0_sum"] = 1.284 * tin * g[w]
        code, result = CHECK["evaluate"](self.data)
        self.assertEqual((code, result["status"]), (0, "short-window-casing-in-band"))
        self.assertIsNone(result["score"])
        self.assertFalse(result["steady_window_verified"])


if __name__ == "__main__":
    unittest.main()

