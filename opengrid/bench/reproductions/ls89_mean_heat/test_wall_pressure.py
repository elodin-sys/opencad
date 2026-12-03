import contextlib
import importlib.util
import io
import json
import math
from pathlib import Path
import tempfile
import unittest


FILE = Path(__file__).with_name("wall_pressure.py")
SPEC = importlib.util.spec_from_file_location("ls89_wall_pressure", FILE)
pressure = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pressure)


class WallPressureTest(unittest.TestCase):
    def run_cli(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = pressure.main(arguments)
        return code, json.loads(output.getvalue())

    def test_original_controls_and_peak_site(self):
        for arm, historical_code, peak in [("off", 0, 0.), ("on", 1, 1.5)]:
            with self.subTest(arm=arm):
                code, result = self.run_cli("--arm", arm)
                self.assertEqual((code, result["status"], result["criterion"]), (0, "PASS", "pointwise-pressure"))
                self.assertEqual(result["blade_nodes"], 316)
                self.assertEqual(result["max_abs_change_Pa"], peak)
                self.assertAlmostEqual(result["limit_Pa"], 0.15187873191533052, places=10)
                historical, archived = self.run_cli("--arm", arm, "--historical")
                self.assertEqual(historical, historical_code)
                self.assertEqual(archived["status"], result["historical_status"])
                self.assertEqual(archived["criterion"], "historical-drift")
                changes = result["pointwise_pressure"]
                self.assertEqual(changes, archived["pointwise_pressure"])
                self.assertEqual((changes["limit_fraction"], changes["nodes_exceeding"], changes["passed"]),
                                 (0.002, 0, True))
                if arm == "on":
                    self.assertEqual([p["node"] for p in result["peak_sites"]], [17698])
                    self.assertEqual(changes["worst_node"], 17513)
                    self.assertAlmostEqual(changes["max_relative_change"], 1.4 / 109326.9, places=15)
                else:
                    self.assertEqual(result["peak_sites"], [])
                    self.assertEqual(changes["max_relative_change"], 0)

    def test_inclusive_boundary_and_next_pressure_on_both_sides(self):
        for edge, direction in [(99.8, -math.inf), (100.2, math.inf)]:
            with self.subTest(edge=edge):
                self.assertTrue(pressure.pointwise_pressure_change([9], [100], [edge])["passed"])
                outside = math.nextafter(edge, direction)
                report = pressure.pointwise_pressure_change([9], [100], [outside])
                self.assertEqual((report["passed"], report["nodes_exceeding"], report["worst_node"]), (False, 1, 9))

    def test_large_local_change_even_when_another_node_moves_more_pascals(self):
        report = pressure.pointwise_pressure_change([30, 11, 4], [100000., 2000., 100.], [100120., 1900., 100.])
        self.assertEqual(report["worst_node"], 11)
        self.assertAlmostEqual(report["max_relative_change"], 0.05)
        self.assertEqual((report["passed"], report["nodes_exceeding"]), (False, 1))

    def test_rejects_malformed_pointwise_data(self):
        for triple in [([], [], []), ([0], [], [99]), ([0], [99], [99, 98]),
                       ([0, 0], [99, 99], [99, 99]), ([0.0], [1], [1]), ([-1], [1], [1]),
                       ([True], [1], [1]), ([[0]], [1], [1]), ([0], [[99]], [99]), (1, 1, 1)]:
            with self.subTest(triple=triple), self.assertRaises(ValueError):
                pressure.pointwise_pressure_change(*triple)
        for p in [0, -1, math.inf, math.nan, True, "100"]:
            for stock, candidate in [(100, p), (p, 100)]:
                with self.subTest(stock=stock, candidate=candidate), self.assertRaises(ValueError):
                    pressure.pointwise_pressure_change([0], [stock], [candidate])

    def test_option_off_must_still_match_exactly(self):
        rows = pressure.load_fixture(pressure.FIXTURE)["rows"]
        rows[0][5] = math.nextafter(rows[0][4], math.inf)
        for historical in (False, True):
            with self.assertRaisesRegex(ValueError, "option-off"):
                pressure.evaluate(rows, "on", historical=historical)

    def test_missing_or_duplicate_node(self):
        rows = pressure.load_fixture(pressure.FIXTURE)["rows"]
        with self.assertRaisesRegex(ValueError, "316"):
            pressure.evaluate(rows[:-1], "on")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            pressure.evaluate(rows[:-1] + rows[0:1], "on")

    def test_damaged_extract_is_invalid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "damaged.gz"
            path.write_bytes(pressure.FIXTURE.read_bytes()[:-10])
            code, result = self.run_cli("--arm", "on", "--fixture", str(path))
            self.assertEqual((code, result["status"]), (2, "INVALID"))


if __name__ == "__main__":
    unittest.main()
