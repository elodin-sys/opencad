"""File-only regression for choosing and preserving the best completed pressure correction."""

import contextlib
import gzip
import hashlib
import io
import json
import os
import re
import runpy
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from opencad.sim import su2


def run_correction(directory, driver, corrected_flow, *, first_flow=1.003, fail=False, retry_once=False, attempts=1):
    directory.mkdir(exist_ok=True)
    case = directory / "rotor"
    case.mkdir()
    cfg = "SOLVER= RANS\nITER= 40\nCFL_NUMBER= 1.0\nMARKER_GILES= (outlet, STATIC_PRESSURE_1D, 101000, 0, 0, 0, 0, 1, 1)\n"
    for name in ("case.cfg", "warm.cfg"):
        (case / name).write_text(cfg)
    setting = {
        "dir": "rotor",
        "run": True,
        "target": 1.0,
        "tolerance": 0.002,
        "p_start": 101000.0,
        "dp": 2000.0,
        "dp_max": 3500.0,
        "ramp": 0,
        "max_steps": 4,
        "step_iterations": 8,
        "settle": 1,
        "final_corrections": attempts,
    }
    (directory / "cases.json").write_text(json.dumps({"cases": [setting]}))
    (directory / "drive.py").write_text(driver)
    calls = []

    class NativeReturn:
        def __init__(self, exit_code):
            self.returncode = exit_code

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def wait(self, timeout=None):
            return self.returncode

    def native(command, *, cwd, stdout, stderr):
        assert command[:4] == ["mpirun", "-np", "2", "SU2_CFD"] and cwd == "rotor"
        name = command[-1]
        deck = (case / name).read_text()
        pressure = float(re.search(r"STATIC_PRESSURE_1D, ([0-9.eE+\-]+)", deck)[1])
        n = int(re.search(r"^ITER= (\d+)$", deck, re.MULTILINE)[1])
        correction = name == "run.cfg" and n != 40
        m = (
            (corrected_flow if correction else first_flow)
            if name == "run.cfg"
            else (1.01 if pressure == 101000.0 else 1.0)
        )
        if correction and isinstance(corrected_flow, list):
            m = corrected_flow[sum(c["correction"] for c in calls)]
        calls.append({"deck": name, "pressure": pressure, "rows": n, "mass": m, "correction": correction})
        i = len(calls)
        hist = "MassFlowIn_1,MassFlowOut_1\n" + f"{m},{m}\n" * n
        (case / "history.csv").write_text(hist)
        (case / "history_0.csv").write_text(str(pressure))
        if correction:
            (case / "history_1.csv").write_text(str(pressure))
        # Stamp every row with a distinct pressure/occurrence so stale and mixed outputs are visible.
        (case / "surface_flow.dat").write_text(str(pressure))
        (case / "restart.dat").write_bytes(
            struct.pack("<5i", 535532, 1, 1, 0, 0) + b"x".ljust(33, b"\0") + struct.pack("<d", i)
        )
        print(pressure, file=stdout, flush=True)
        bad = fail or (retry_once and sum(s["correction"] for s in calls) == 1)
        return NativeReturn(int(correction and bad))

    with (
        contextlib.chdir(directory),
        contextlib.redirect_stdout(io.StringIO()),
        patch.dict(os.environ, {"OPENCAD_RANKS": "2"}),
        patch.object(subprocess, "Popen", native),
    ):
        runpy.run_path(str(directory / "drive.py"), run_name="__main__")
    result = json.loads((case / "done.json").read_text())
    pressure = float(re.search(r"STATIC_PRESSURE_1D, ([0-9.eE+\-]+)", (case / "run.cfg").read_text())[1])
    initial = (case / "initial.dat").read_bytes()
    return {
        "done": result,
        "calls": calls,
        "deck_pressure": pressure,
        "surface_pressure": float((case / "surface_flow.dat").read_text()),
        "log_pressure": float((case / "log.su2").read_text()),
        "final_flow": float((case / "history.csv").read_text().splitlines()[-1].split(",")[0]),
        "seed_occurrence": struct.unpack("<d", initial[-8:])[0],
        "row_history_pressure": float((case / "history_0.csv").read_text()),
        "correction_only_file": (case / "history_1.csv").exists(),
    }


@pytest.mark.parametrize(
    "flow,fail,retry,retained,expected_retries",
    [
        (1.009, False, False, 1.003, 0),
        (1.003, False, False, 1.003, 0),
        (float("nan"), False, False, 1.003, 0),
        (0.999, False, False, 0.999, 0),
        (0.999, False, True, 0.999, 1),
        (0.999, True, False, 1.003, 0),
    ],
)
def test_final_correction_keeps_better_flow_and_its_native_files(
    tmp_path, flow, fail, retry, retained, expected_retries
):
    row = run_correction(tmp_path, su2.DRIVER, flow, fail=fail, retry_once=retry)
    d = row["done"]
    keep_old = retained == 1.003
    assert d["code"] == 0 and d["retries"] == expected_retries and d["cfl_scale"] == 0.5**expected_retries
    finals = [call for call in row["calls"] if call["deck"] == "run.cfg"]
    assert len(finals) == (4 if fail else 2 + int(retry))
    accepted = finals[0] if keep_old else finals[-1]
    assert row["final_flow"] == retained
    assert d["outlet_pressure"] == pytest.approx(accepted["pressure"], rel=1e-12)
    assert row["deck_pressure"] == row["surface_pressure"] == row["log_pressure"] == accepted["pressure"]
    assert row["seed_occurrence"] == (3 if keep_old else 4)
    assert row["row_history_pressure"] == accepted["pressure"]
    assert row["correction_only_file"] == (not keep_old)
    trial = d["corrections"][-1]["trial"]
    assert trial["accepted"] == (not keep_old) and trial["code"] == int(fail)


def test_in_band_final_needs_no_correction(tmp_path):
    row = run_correction(tmp_path, su2.DRIVER, 1.009, first_flow=1.001)
    assert row["final_flow"] == 1.001 and not any(call["correction"] for call in row["calls"])


def test_second_pressure_correction_cannot_replace_an_improved_first_return(tmp_path):
    row = run_correction(tmp_path, su2.DRIVER, [1.003, 1.020], first_flow=1.007, attempts=2)
    accepted, rejected = row["done"]["corrections"]
    assert accepted["trial"]["accepted"] and not rejected["trial"]["accepted"]
    assert row["final_flow"] == 1.003
    assert row["done"]["outlet_pressure"] == pytest.approx(accepted["trial"]["p"], rel=1e-12)
    assert row["deck_pressure"] == row["log_pressure"] == row["row_history_pressure"] == row["surface_pressure"]
    assert row["seed_occurrence"] == 4


def test_leaking_rotor_pressure_search_uses_the_upstream_meter(tmp_path, monkeypatch):
    native = Path(__file__).resolve().parents[1] / "opengrid/bench/reproductions/rotor37_restart_history/pressure-hold.csv.gz"
    history = gzip.decompress(native.read_bytes())
    assert hashlib.sha256(history).hexdigest() == "9559221b47bdf3ee5b57f03044d7b341b8e3385065a16fc5ad3b8220d734e8b9"
    (tmp_path / "history.csv").write_bytes(history)
    (tmp_path / "cases.json").write_text('{"cases":[]}')
    driver = tmp_path / "drive.py"
    driver.write_text(su2.DRIVER)
    monkeypatch.chdir(tmp_path)
    flow = runpy.run_path(str(driver))["flow"]
    leak = {"row": 1, "kgs": 0.0505 / 36}
    measured, drift, stalled = flow(tmp_path, leak=leak)
    # Independent last-quarter means from the fine 137,000 Pa, 303-update public run.
    inlet, outlet = 20.50375194816, 20.589615094752
    assert 36 * measured == pytest.approx(inlet, abs=1e-10)
    assert 36 * drift == pytest.approx(abs(inlet + 0.0505 - outlet), abs=1e-10)
    assert not stalled and 36 * measured < 20.52 < (inlet + outlet - 0.0505) / 2
    assert flow(tmp_path, leak=leak, rows=[1.0]) == pytest.approx((measured, drift, stalled))
    assert 36 * flow(tmp_path)[0] == pytest.approx((inlet + outlet) / 2, abs=1e-10)

    case = {"p0": 101325, "p_out": None, "mdot_passage": 20.52 / 36}
    prior = su2.single_row_key_text("deck", case, SimpleNamespace(settings={}))
    active = SimpleNamespace(settings={"hub_leakage": {"mass_flow_kgs": 0.0505}})
    assert su2.solve_key("mesh", su2.single_row_key_text("deck", case, active)) != su2.solve_key("mesh", prior)
    assert su2.single_row_key_text("deck", {**case, "p_out": 137000}, active) == "deck"
