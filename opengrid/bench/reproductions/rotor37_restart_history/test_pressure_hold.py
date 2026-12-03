import gzip
import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pressure_hold_test_reader", HERE / "pressure_hold.py")
hold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hold)


class PressureHoldTests(unittest.TestCase):
    def test_original_history_and_prefix(self):
        raw = gzip.decompress((HERE / "pressure-hold.csv.gz").read_bytes())
        report = hold.replay(raw, archived=True)
        self.assertTrue(report["original_prefix_bytes_equal"])
        self.assertEqual((report["native_rows"], report["held_rows"], report["status"]), (303, 2, "below_target"))
        self.assertEqual(report["first_below"], {"update": 302, "per_passage_token": "0.5696912517",
                         "lower_kg_s": "20.50888505940", "upper_kg_s": "20.50888506300"})
        lines = raw.splitlines(keepends=True)
        self.assertEqual(hold.replay(b"".join(lines[:302]))["status"], "partial")  # U301
        self.assertEqual(hold.replay(b"".join(lines[:303]))["status"], "below_target")  # U302

    def test_healthy_and_rounding_limited_manufactured_windows(self):
        above = "0.5700000001"
        raw = gzip.decompress((HERE / "pressure-hold.csv.gz").read_bytes())
        lines = raw.splitlines(keepends=True)[:302]  # through U301; the following rows are manufactured
        columns, rows = hold.history.rows(b"".join(lines).decode("ascii"), "healthy prefix")
        for update in range(302, 502):
            fields = rows[-1] | {"Inner_Iter": str(update - 1), "MassFlowIn_1": above}
            lines.append((",".join(fields[c] for c in columns) + "\n").encode("ascii"))
        self.assertEqual(hold.replay(b"".join(lines[:-1]))["status"], "partial")
        self.assertEqual(hold.replay(b"".join(lines))["status"], "full_above_target")
        coarse = hold.classify([above] * 199 + ["0.5700000000"])
        self.assertEqual((coarse["status"], coarse["first_uncertain"]["update"]), ("rounding_uncertain", 501))
        self.assertEqual(hold.classify(["0.5700", "0.5699999999"])["first_below"]["update"], 303)
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            hold.classify(["NaN"])

    def test_malformed_row_and_changed_original_prefix_are_refused(self):
        raw = gzip.decompress((HERE / "pressure-hold.csv.gz").read_bytes())
        lines = raw.splitlines(keepends=True)
        bad_prefix = list(lines)
        bad_prefix[1] = bad_prefix[1].replace(b"-8.865170008", b"-8.865170009", 1)
        self.assertNotEqual(bad_prefix, lines)
        with self.assertRaisesRegex(ValueError, "reference prefix"):
            hold.replay(b"".join(bad_prefix))
        with self.assertRaisesRegex(ValueError, "incomplete row"):
            hold.replay(b"".join(lines[:-1]) + b"0,0,302\n")
        with self.assertRaisesRegex(ValueError, "truncated"):
            hold.replay(raw.rstrip(b"\n"))


if __name__ == "__main__":
    unittest.main()
