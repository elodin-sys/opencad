"""Regression controls for the two public hub inlet profiles."""

import copy
import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("rotor37_hub_profile", HERE / "reproduce.py")
case = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(case)


class HubProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = case.read_bundle(HERE / "profiles.json.gz")

    def test_four_authentic_profiles(self):
        original = case.run(self.bundle, "original", {})
        corrected = case.run(self.bundle, "corrected", {})
        self.assertEqual(original["verdict"], "FAIL")
        self.assertEqual(corrected["verdict"], "PASS")
        for name, expected in (("coarse", 0.0498888046671673), ("middle", 0.0498360392688127)):
            self.assertEqual(original["grids"][name]["verdict"], "FAIL")
            self.assertAlmostEqual(original["grids"][name]["mass_flow_kg_s"], expected, places=13)
            self.assertEqual(corrected["grids"][name]["verdict"], "PASS")
            self.assertAlmostEqual(corrected["grids"][name]["mass_flow_kg_s"], 0.0505, places=13)

    def test_external_profile_matches_by_coordinate(self):
        grid = self.bundle["grids"]["coarse"]
        lines = grid["published"]["corrected"]["profile"].splitlines()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inlet_leak.dat"
            path.write_text("\n".join(lines[:4] + lines[4:][::-1]) + "\n", encoding="ascii")
            result = case.run(self.bundle, "original", {"coarse": path})
        self.assertEqual(result["grids"]["coarse"]["verdict"], "PASS")
        self.assertEqual(result["grids"]["middle"]["verdict"], "FAIL")

    def test_missing_duplicate_and_changed_turbulence(self):
        grid = self.bundle["grids"]["middle"]
        lines = grid["published"]["corrected"]["profile"].splitlines()
        row = lines[4].split()
        changed_sa = " ".join([*row[:-1], str(float(row[-1]) + 1)])
        controls = (
            (lines[:-1], "wrong marker, node count, or field count"),
            (lines[:-1] + [lines[4]], "duplicate or unmatched profile node"),
            (lines[:4] + [changed_sa] + lines[5:], "injection mask or SA variable changed"),
        )
        for body, reason in controls:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                case.evaluate(grid, "\n".join(body).encode("ascii"))

    def test_signed_normal_or_fixture_corruption_refused(self):
        grid = copy.deepcopy(self.bundle["grids"]["coarse"])
        grid["inward_dual_areas_m2"][0][0] += 1e-8
        with self.assertRaisesRegex(ValueError, "disagree with actual quadrilaterals"):
            case.recompute_normals(grid)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.json.gz"
            path.write_bytes((HERE / path.name).read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "fixture SHA-256 mismatch"):
                case.read_bundle(path)


if __name__ == "__main__":
    unittest.main()
