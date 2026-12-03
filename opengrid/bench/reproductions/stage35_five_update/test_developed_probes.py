import io
import json
import sys
from pathlib import Path
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import developed_probes as probes


class DevelopedProbeTests(unittest.TestCase):
    def setUp(self):
        with ZipFile(probes.developed_restart.PACKET) as packet:
            self.sampler = json.loads(packet.read("stock/sampling.json"))
            self.log = packet.read("stock/retained/native.log").decode()
            self.history = packet.read("stock/retained/history_0.csv").decode().splitlines(keepends=True)
        definitions = []
        for point in self.sampler["native_vertex_outputs"].values():
            coords = ", ".join(map(str, point["xyz_m"]))
            for key, quantity in probes.VARIABLES.items():
                definitions.append(f"{point['prefix']}_{key} : Probe{{{quantity}}}[{coords}]")
        self.deck = "CUSTOM_OUTPUTS= '" + "; ".join(definitions) + "'"

    def screen(self, lines, **options):
        return probes.screen(io.StringIO("".join(lines)), self.deck, self.log, self.sampler, **options)

    def test_two_warm_observations_and_first_cold_observation(self):
        warm = self.screen(self.history[:3])
        self.assertEqual((warm["status"], warm["updates_checked"]), ("warm_at_observed_sites", 2))
        cold = self.screen(self.history[:4] + ["a partial trailing row"])
        self.assertEqual(cold["first_cold_update"], 3)
        self.assertAlmostEqual(cold["minimum_observed_K"], 86.07727629)
        self.assertEqual({(v["kind"], v["id"]) for v in cold["cold_sites_on_this_update"]},
                         {("native_vertex", "2406162"), ("original_physical_location", "2406162")})

    def test_planned_window_keeps_stopped_run_and_physical_failure_distinct(self):
        partial = self.screen(self.history[:3], minimum_updates=8)
        self.assertEqual((partial["status"], partial["updates_checked"]), ("incomplete", 2))
        self.assertEqual(self.screen(self.history[:3], minimum_updates=2)["status"], "warm_at_observed_sites")
        self.assertEqual(self.screen(self.history[:4], minimum_updates=8)["status"], "cold")
        with self.assertRaises(ValueError):
            self.screen(self.history, minimum_updates=0)

    def test_rejects_incomplete_or_reordered_healthy_prefix(self):
        for data in (self.history[:1], self.history[:3] + ["incomplete"], self.history[:1] + self.history[2:3]):
            with self.subTest(count=len(data)), self.assertRaises(ValueError):
                self.screen(data)

    def test_additional_instrument_does_not_hide_registered_probes(self):
        self.deck = self.deck.rstrip("'") + "; W99_T : Probe{TEMPERATURE}[0, 0, 0]'"
        self.log += "\nProbe W99_T is using global point 99, distance from target location is 0.0\n"
        self.assertEqual(self.screen(self.history)["first_cold_update"], 3)

    def test_rejects_different_sample_or_assignment(self):
        self.deck = self.deck.replace("Probe{DENSITY}", "Probe{PRESSURE}", 1)
        with self.assertRaises(ValueError):
            self.screen(self.history)
        self.setUp()
        self.log = self.log.replace("Probe W2406162_T is using global point 2406162",
                                    "Probe W2406162_T is using global point 2406161")
        with self.assertRaises(ValueError):
            self.screen(self.history)
