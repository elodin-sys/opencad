"""Run directly with Python or with the repository's regular test suite."""
import importlib.util
import hashlib
import json
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location("stage35_restart_history", Path(__file__).with_name("check.py"))
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)


class RestartHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = history.fixture()
        cls.reference = cls.samples["uninterrupted"]

    def test_authentic_continuous_and_resumed_histories(self):
        for role, counts in (("original", [56, 25, 7]), ("carried", [24, 13, 6])):
            report = history.compare(self.reference, self.samples[role])
            self.assertEqual([r["mismatches"] for r in report["histories"].values()], counts)
            self.assertEqual(report["physical_columns"], 98)
            self.assertFalse(report["full_state_assessed"])
        report = history.compare(self.reference, self.reference, self_check=True)
        self.assertTrue(report["histories_exact"])
        self.assertEqual(report["source"], "uninterrupted reference self-check")

    def test_missing_or_exchanged_histories(self):
        partial = dict(self.samples["carried"])
        del partial["history_1.csv"]
        with self.assertRaises(ValueError):
            history.compare(self.reference, partial)
        swapped = {**self.samples["carried"], "history_1.csv": self.samples["carried"]["history_0.csv"]}
        with self.assertRaisesRegex(ValueError, "columns"):
            history.compare(self.reference, swapped)

    def test_original_native_donor_state_example(self):
        directory = Path(__file__).parent / "examples" / "donor-state"
        manifest = (directory / "provenance.json").read_bytes()
        self.assertEqual(hashlib.sha256(manifest).hexdigest(),
                         "d43104c54bfc32b97f9242f5acffba010d6bc0fc199ec3ede48edb4ca37ecf98")
        records = json.loads(manifest)
        native = {name: (directory / name).read_bytes() for name in history.HISTORIES}
        self.assertEqual({n: hashlib.sha256(b).hexdigest() for n,b in native.items()}, records["native_csv_sha256"])
        measured = history.compare(self.reference, {n: b.decode("ascii") for n,b in native.items()})
        self.assertEqual([v["mismatches"] for v in measured["histories"].values()], [2, 0, 1])
        self.assertFalse(measured["histories_exact"])

    def test_turbulence_checkpoint_reproduces_uninterrupted_native_history(self):
        directory = Path(__file__).parent / "examples" / "turbulence-checkpoint"
        meta = (directory / "provenance.json").read_bytes()
        self.assertEqual(hashlib.sha256(meta).hexdigest(), "fe163ac8287335f5f34314a5e08e5412f6ea45c1e29e6b9e200d9e18d8272076")
        record = json.loads(meta)
        native = {n: (directory / n).read_bytes() for n in history.HISTORIES}
        self.assertEqual({n: hashlib.sha256(b).hexdigest() for n, b in native.items()},
                         record["native_csv_sha256"])
        result = history.compare(self.reference, {n: b.decode("ascii") for n, b in native.items()})
        self.assertEqual(result["physical_columns"], 98)
        self.assertEqual(result["mismatches"], 0)
        self.assertFalse(result["full_state_assessed"])
        self.assertGreater(record["original_mass_discrepancy_fraction"], record["absolute_stage_limit_fraction"])

    def test_exact_decimals_and_strict_local_counters(self):
        head = "Time_Iter,Outer_Iter,Inner_Iter,Pressure\n"
        reference = dict.fromkeys(history.HISTORIES, head + "0,0,0,8\n0,1,0,1.000000000000000001\n")
        returned = dict.fromkeys(history.HISTORIES, head + "0,0,0,1.000000000000000000\n")
        self.assertEqual(history.compare(reference, returned)["mismatches"], 3)
        for line in ("0,1,0,1", "0,0,1,1", "1,0,0,1", "0,0,0,nan", "0,0,0,invalid"):
            bad = {**returned, "run.csv": head + line + "\n"}
            with self.assertRaises(ValueError):
                history.compare(reference, bad)


if __name__ == "__main__":
    unittest.main()

