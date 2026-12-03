"""Exercise the public stationary-cascade reader on excerpts and new returns."""

import csv
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import native_stop


@pytest.mark.parametrize("name, iteration, passed", [("cold", 64, False), ("adiabatic", 1651, True), ("heated", 4499, False)])
def test_pinned_examples(name, iteration, passed):
    result = subprocess.run([sys.executable, "-IB", native_stop.__file__, "--example", name], capture_output=True, text=True)
    report = json.loads(result.stdout)
    assert result.returncode == (0 if passed else 1)
    assert report["matches_requested_policy"] and report["eligible"]
    assert report["iteration"] == iteration and report["passed"] is passed
    assert ("HF" in report["fields"]) == (name != "adiabatic")


def test_external_return_checks_complete_history_and_applied_policy(tmp_path):
    cfg = """MARKER_ANALYZE= (outlet)
MARKER_MONITORING= (blade)
MARKER_HEATFLUX= (blade, 0.0)
CONV_FIELD= (SURFACE_MASSFLOW, FORCE_X, FORCE_Y)
CONV_STARTITER= 2
CONV_CAUCHY_ELEMS= 2
CONV_CAUCHY_EPS= 1e-7
"""
    path = tmp_path / "run.cfg"
    path.write_text(cfg)
    labels = [f"Cauchy[{name}]" for name in ("Avg_Massflow", "CFx", "CFy")]
    log = ("Begin convergence monitoring at iteration 2.\nCauchy series min. value: 1e-07.\n"
           "Number of Cauchy elements: 2.\nSolver Exit\nAll convergence criteria satisfied.\n"
           + "".join(f"| {label} | 0 | < 1e-07 | Yes |\n" for label in labels))
    (tmp_path / "native.log").write_text(log)

    def write_history(indices):
        with (tmp_path / "history.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Inner_Iter", *labels])
            for index in indices:
                value = 1 if index == 0 else 0
                writer.writerow([index, *([value] * len(labels))])

    write_history([2])
    assert not native_stop.read_run(tmp_path)["passed"]
    write_history([0, 1, 2])
    assert native_stop.read_run(tmp_path)["passed"]
    path.write_text(cfg.replace("1e-7", "1e-8"))
    assert not native_stop.read_run(tmp_path)["matches_requested_policy"]
    path.write_text(cfg.replace("(blade)", "(inlet)"))
    with pytest.raises(ValueError):
        native_stop.read_run(tmp_path)
    path.write_text(cfg.replace("MARKER_HEATFLUX= (blade, 0.0)", "MARKER_ISOTHERMAL= (blade, 300)"))
    with pytest.raises(ValueError):
        native_stop.read_run(tmp_path)
