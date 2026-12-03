"""Replay the two recorded Stage 35 search boundaries through a supplied guest driver."""
import contextlib
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import runpy
import subprocess
from unittest.mock import patch
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
PIN = "cdf9fc5348404a791081d36f8784377b0e1ed0e7b4e74bcb9ded9ece3fc1d497"


def verify(value, message):
    if not value:
        raise ValueError(message)


def replay(driver, root, grid, case_name, restart):
    """Replay pressure choices using archived flow/drift summaries and small structural fields."""
    raw = (HERE / "pressure-trials.zip").read_bytes()
    verify(hashlib.sha256(raw).hexdigest() == PIN, "Stage 35 pressure trial fixture differs")
    case = root / case_name
    case.mkdir(parents=True)
    with ZipFile(io.BytesIO(raw)) as z:
        prefix = f"{grid}/{case_name}/"
        settings = next(c for c in json.loads(z.read(grid + "/cases.json"))["cases"] if c["dir"] == case_name)
        original = json.loads(z.read(prefix + "done.json"))
        steps = json.loads(z.read(prefix + "search.json"))["steps"]
        verify(steps == original["steps"], "Original search and completion disagree")
        for name in ("case.cfg", "warm.cfg", "final.cfg", "zone_1_warm.cfg", "zone_2_warm.cfg"):
            (case / name).write_bytes(z.read(prefix + name))
    source = root / "source"
    source.mkdir()
    for zone in (0, 1):
        (source / f"restart_{zone}.dat").write_bytes(restart(zone, 0))
    settings.pop("settle_stop", None)  # the final is intercepted before the first native instruction
    (root / "cases.json").write_text(json.dumps({"cases": [
        {"dir": "source", "run": False, "p_out": steps[0]["start"]}, settings,
    ]}))
    trial_index = pass_index = retry = 0
    final = None

    class FinalRequest(Exception):
        pass

    class Return:
        def __init__(self, code):
            self.returncode = code

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def wait(self, timeout=None):
            return self.returncode

    def native(argv, **kw):
        nonlocal trial_index, pass_index, retry, final
        verify(argv[:4] == ["mpirun", "-np", "368", "SU2_CFD"] and kw["cwd"] == case_name, "Unexpected process")
        deck = (case / argv[4]).read_text()
        pressure = float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", deck)[1])
        iterations = int(re.search(r"^OUTER_ITER= ([0-9]+)$", deck, re.M)[1])
        if argv[4] == "run.cfg":
            verify(trial_index == len(steps), "Final requested before all measured pressure decisions")
            final = {"pressure_pa": pressure, "updates": iterations}
            raise FinalRequest()
        verify(argv[4] == "step.cfg" and trial_index < len(steps), "Unexpected pressure trial")
        s = steps[trial_index]
        verify(pressure == float("%.9g" % s["p"]) and iterations == settings["step_iterations"],
               "Driver requested a different short pressure or iteration count")
        if s["code"] != 0:
            # The archive records the terminal exit for this pressure. Model failed retries with that exit.
            retry += 1
            if retry == 3:
                trial_index += 1
                retry = 0
            return Return(s["code"])
        # Constant rows give the recorded inlet mean and row imbalance. Intermediate native CSVs were discarded.
        mi = s["mass_flow"]
        first_out = mi + settings["leak"]["kgs"] + s["drift"]
        second = mi / settings["row_scales"][1]
        with (case / "step.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Outer_Iter", "MassFlowIn_1[0]", "MassFlowOut_1[0]", "MassFlowIn_2[1]", "MassFlowOut_2[1]"])
            writer.writerows((i, mi, first_out, second, second) for i in range(8))
        for zone in (0, 1):
            (case / f"restart_{zone}.dat").write_bytes(restart(zone, trial_index + 1))
        pass_index += 1
        if pass_index == s["passes"]:
            trial_index += 1
            pass_index = 0
        return Return(0)

    with (contextlib.chdir(root), contextlib.redirect_stdout(io.StringIO()),
          patch.dict(os.environ, {"OPENCAD_RANKS": "368"}), patch.object(subprocess, "Popen", native)):
        try:
            runpy.run_path(str(driver), run_name="__main__")
        except FinalRequest:
            pass
    observed = json.loads((case / "search.json").read_bytes())
    verify(trial_index == len(steps) == len(observed["steps"]), "Trial count differs")
    for measured, actual in zip(steps, observed["steps"]):
        for key in ("p", "start", "passes", "settled", "stalled", "code"):
            verify(actual[key] == measured[key], f"Recorded {key} changed in pressure replay")
        for key in ("mass_flow", "drift"):
            verify(actual[key] == measured[key] or
                   (measured[key] is not None and math.isclose(actual[key], measured[key], abs_tol=1e-14)),
                   f"Recorded {key} changed in pressure replay")
    if final:
        verify(final["pressure_pa"] == float("%.9g" % original["outlet_pressure"]), "Final pressure differs")
    recovered_step = None
    link = observed.get("restart_manifest")
    if link:
        record = case / link["path"]
        verify(hashlib.sha256(record.read_bytes()).hexdigest() == link["sha256"], "Changed recovery manifest")
        kept = json.loads(record.read_bytes())
        recovered_step = max(i for i, s in enumerate(steps) if not s["stalled"])
        verify(kept["selection_index"] == recovered_step and kept["measurement"] == observed["steps"][recovered_step],
               "Saved pressure step differs")
        for zone in (0, 1):
            name = f"restart_{zone}.dat"
            data = (record.parent / name).read_bytes()
            verify(data == restart(zone, recovered_step + 1) and hashlib.sha256(data).hexdigest() == kept["files"][name]["sha256"],
                   "Returned restart is not from the last usable pressure")
    done = json.loads((case / "done.json").read_bytes()) if (case / "done.json").is_file() else {}
    stopped = (final is None and done.get("code") == 5 and done.get("outlet_pressure") is None
               and observed.get("reason") == "target_beyond_numerical_boundary" and recovered_step is not None)
    return {"trials": len(steps), "final_requested": final, "stopped_at_numerical_boundary": stopped,
            "retained_trial_zero_based": recovered_step, "original_final_exit": original["code"],
            "original_final_retries": original["retries"]}


def check(driver, root, restart):
    comparisons = {f"{grid}/{case}": replay(driver, root / grid / case, grid, case, restart)
                   for grid in ("level-1", "level-0.8") for case in ("nearstall", "peak")}
    passed = all(row["stopped_at_numerical_boundary"] if name.endswith("/nearstall")
                 else row["final_requested"] is not None for name, row in comparisons.items())
    return {"passed": passed, "fixture_sha256": PIN, "cases": comparisons}
