"""File-only replay for the authenticated startup measurements and ordinary same-donor candidate."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wall_oscillation as replay


class OscillationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name)
        with ZipFile(HERE / "warm21-native.zip") as z:
            for n in replay.MEMBERS:
                (self.case / n).write_bytes(z.read(n))
        self.observation = json.loads((self.case / "observation.json").read_bytes())

    def save(self):
        (self.case / "observation.json").write_text(json.dumps(self.observation))

    def test_genuine_through_fresh_cli(self):
        # Copy exactly the three portable runtime inputs, without the project venv, NumPy or raw solver directory.
        for name in ("wall_oscillation.py", "reference.json", "warm21-native.zip"):
            (self.case / name).write_bytes((HERE / name).read_bytes())
        command = [
            sys.executable,
            "-ISB",
            str(self.case / "wall_oscillation.py"),
            "--json",
            "--candidate",
            str(self.case),
        ]
        data = json.loads(subprocess.check_output(command, cwd=self.case))
        a = data["baseline"]
        self.assertEqual(a, data["candidate"])
        for name, original in zip(
            a["sites"], [166.54658692, 195.132512495, 108.711055025, -35.23963295, -88.066755035]
        ):
            self.assertAlmostEqual(a["sites"][name]["mean_odd_minus_even_K"], original, places=7)
            self.assertEqual(a["sites"][name]["native_reversals_out_of_19"], 19)
            self.assertIsNone(a["sites"][name]["first_observed_below_100K"])
        self.assertAlmostEqual(a["sites"]["AP1_T"]["odd_U201_to_U221_K"], -1.3781, places=4)
        self.assertEqual([z["below_100K"] for z in a["terminal_whole_zones"]], [0, 0])

    def test_flat_and_reduced_candidate(self):
        rows = list(csv.reader(io.StringIO((self.case / "history_0.csv").read_text()), skipinitialspace=True))
        keys = [k.strip() for k in rows[0]]
        for name, scale in (("AP1_T", 0), ("AP2_T", 0.5)):
            idx = keys.index(name)
            rec = self.observation["sites"][name]
            for i, row in enumerate(rows[1:]):
                row[idx] = str(300 + scale * (float(row[idx]) - 300))
                rec["history_K"][i] = float(row[idx])
            rec["terminal_conserved_K"] = float(rows[-1][idx])
        with (self.case / "history_0.csv").open("w", newline="") as stream:
            csv.writer(stream).writerows(rows)
        self.save()
        out = replay.run(self.case)
        s = out["candidate"]["sites"]
        self.assertEqual((s["AP1_T"]["native_reversals_out_of_19"], s["AP1_T"]["mean_odd_minus_even_K"]), (0, 0))
        self.assertAlmostEqual(s["AP2_T"]["mean_odd_minus_even_K"], 97.5662562475)
        self.assertAlmostEqual(
            out["candidate_minus_baseline_K"]["AP2_T"]["mean_absolute_odd_even_gap_K"], -97.5662562475
        )

    def test_missing_and_reordered_updates(self):
        path = self.case / "history_0.csv"
        rows = path.read_bytes().splitlines(keepends=True)
        for altered in (rows[:-1], rows[:4] + [rows[5], rows[4]] + rows[6:], rows + [rows[-1]]):
            path.write_bytes(b"".join(altered))
            with self.assertRaises(ValueError):
                replay.run(self.case)

    def test_wrong_gid_and_duplicate_identity(self):
        path = self.case / "native.log"
        raw = path.read_bytes()
        signal = next(line for line in raw.splitlines(keepends=True) if b"Probe AP1_T is using" in line)
        for altered in (raw.replace(signal, signal.replace(b"8898380", b"8898784")), raw + signal):
            path.write_bytes(altered)
            with self.assertRaisesRegex(ValueError, "probe"):
                replay.run(self.case)

    def test_malformed_population_or_phase(self):
        zones = self.observation["terminal_whole_zones"]
        original = zones[0].copy()
        for altered in (
            {"points": 1},
            {"invalid_rows": -1},
            {"below_floor": 1.5},
            {"below_floor": 1},
            {"invalid_rows": original["points"], "below_floor": 1},
            {"minimum_native_id": original["points"]},
        ):
            zones[0] = {**original, **altered}
            self.save()
            with self.assertRaises(ValueError):
                replay.run(self.case)
        zones[0] = {**original, "minimum_K": 900}
        self.save()
        with self.assertRaisesRegex(ValueError, "population"):
            replay.run(self.case)
        zones[0] = original
        self.observation["scheduled_U201_grid_speed_rad_s"] = 0
        self.save()
        with self.assertRaisesRegex(ValueError, "phase"):
            replay.run(self.case)

    def test_floor_and_amplitude_independent(self):
        s = replay.phase(301.0, [99.0] * 21)
        self.assertEqual(s["mean_absolute_odd_even_gap_K"], 0)
        self.assertEqual(s["first_observed_below_100K"], 202)


if __name__ == "__main__":
    unittest.main()
