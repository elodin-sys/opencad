"""Replay the single-row search controller and the public Rotor 37 terminal flow admission."""
from __future__ import annotations

import ast
import contextlib
import gzip
import hashlib
import io
import json
import math
import os
import re
import runpy
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "public-rotor37-operating-point.json.gz"
FIXTURE_SHA = "c401a9404de6c18b9e9953e51bc16de79c797657e7e42680f47c0c5f344905c0"
WITNESS_SHA = "775fd9acec445d2adf27d0a68e349228501b44dfa95614c375d2f35610430944"


def station_check(admit, cfg, blades, result):
    flow = abs(result["inlet"]["mass_flow"]) * blades
    if result["code"] != 0 or not math.isfinite(flow) or not math.isclose(flow, result["values"]["mass_flow"], rel_tol=1e-12):
        raise ValueError("Incomplete terminal or inconsistent Rotor 37 inlet flow.")
    return admit(cfg, blades, flow)


def station_checks(candidate):
    raw = gzip.decompress(FIXTURE.read_bytes())
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError("Original Rotor 37 inputs differ from the enrolled files.")
    packet = json.loads(raw)
    original = packet["witness"].encode()
    if hashlib.sha256(original).hexdigest() != WITNESS_SHA:
        raise ValueError("The historical scorecard witness differs.")
    witness = json.loads(original)
    verified = {}
    for name in ("cases.json", "mesh.json", "peak/result.json", "nearstall/result.json"):
        record = packet["files"][name].encode()
        expected = witness["verified_archived_inputs"]["package/case/rotorRans/level-1/" + name]
        if hashlib.sha256(record).hexdigest() != expected:
            raise ValueError(f"Original Rotor 37 file differs: {name}")
        verified[name] = json.loads(record)

    # Evaluate the implementation shipped in the checkout, with the standard library alone.
    path = HERE.parents[2] / "src/opencad/sim/su2.py"
    tree = ast.parse(path.read_bytes())
    function, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "terminal_flow_check"]
    namespace = {"Any": Any}
    exec(compile(ast.Module([function], type_ignores=[]), str(path), "exec"), namespace)
    admit = namespace["terminal_flow_check"]
    guest, = [ast.literal_eval(n.value).encode() for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "DRIVER" for t in n.targets)]
    guest_sha = hashlib.sha256(guest).hexdigest()
    cases = {c["dir"]: c for c in verified["cases.json"]["cases"]}
    blades = verified["mesh.json"]["blade_count"]
    stations = {}
    for name in ("peak", "nearstall"):
        cfg, result = cases[name], verified[name + "/result.json"]
        if not cfg["run"]:
            raise ValueError(f"Missing original issued case: {name}")
        stations[name] = station_check(admit, cfg, blades, result)
    prior = witness["scorecard_row_metadata"]
    old_pass = (witness["simulation_ok"] is True and witness["adapter_status"] == "ok" and witness["returned_levels"] == 3
                and prior == {"id": "temperatureRatioStall", "case": "nearstall", "required": True,
                              "status": "scored", "resolved": True, "ok": True} and "nearstall" in witness["operating_point_error"])
    historical = {"archive": packet["archive"], "level": "1", "blade_count": blades, "original_warning": witness["operating_point_error"],
            "original_score_row": prior, "scorecard_sha256": witness["verified_archived_inputs"]["scorecard.json"],
            "archive_manifest_sha256": witness["archive_manifest_sha256"], "original_warning_and_pass_reproduced": old_pass,
            "current_terminal_admission": stations,
            "passed": old_pass and stations["peak"]["ok"] is True and stations["nearstall"]["ok"] is False}

    if candidate is None:
        return historical, None, guest_sha
    # Compare a new ordinary level with the original public commands. A rewritten case list alone cannot relabel a return.
    metadata = json.loads((candidate / "mesh.json").read_bytes())
    if metadata["blade_count"] != blades or metadata["passage"] != "rotor":
        raise ValueError("Expected the public Rotor 37 single-row mesh.")
    manifest = json.loads((candidate / "cases.json").read_bytes())
    current = {c["dir"]: c for c in manifest["cases"]}
    if len(current) != len(manifest["cases"]):
        raise ValueError("Duplicate candidate cases.")
    measured = {}
    for name in ("peak", "nearstall"):
        cfg = current[name]
        if any(cfg[k] != cases[name][k] for k in ("target", "tolerance")):
            raise ValueError(f"The candidate changes the public target or search tolerance: {name}")
        case_dir = candidate / name
        result, started, done = [json.loads((case_dir / f"{role}.json").read_bytes()) for role in ("result", "started", "done")]
        if not re.fullmatch(r"[a-f0-9]{64}", result["hash"]) or result["hash"] != started["hash"] or done["code"] != 0:
            raise ValueError(f"Incomplete or mismatched candidate return: {name}")
        if (done["outlet_pressure"] != result["outlet_pressure"] or not math.isfinite(done["outlet_pressure"])
                or done["steps"] != result["steps"] or not any(s["code"] == 0 and s["stalled"] is False for s in done["steps"])):
            raise ValueError(f"The candidate completion and reduced result use different pressure trials: {name}")
        measured[name] = station_check(admit, cfg, blades, result)
        if measured[name] != result["target_flow"]:
            raise ValueError(f"Candidate raw inlet flow and recorded admission disagree: {name}")
    return historical, {"cases": measured, "all_within_final_band": all(m["ok"] for m in measured.values())}, guest_sha


def replay(driver, folder, module, flow, budget, *, omit_restart=False):
    """Intercept MPI before execution. Constant history and binary fields are structural controller inputs."""
    case = folder / "probe"
    case.mkdir(parents=True)
    deck = ("SOLVER= RANS\nITER= 8000\nCFL_NUMBER= 1\n"
            "MARKER_GILES= (outlet, STATIC_PRESSURE_1D, 101000, 0, 0, 0, 0, 1, 1)\n")
    for name in ("case.cfg", "warm.cfg"):
        (case / name).write_text(deck)
    setting = {"dir": "probe", "run": True, "target": 1.0, "tolerance": .002, "p_hint": None, "p_start": 101000.,
               "dp": 2000., "dp_hint": 1000., "dp_max": 3500., "ramp": 0, "max_steps": budget, "step_iterations": 8,
               "settle": 1, "final_corrections": 0}
    (folder / "cases.json").write_text(json.dumps({"cases": [setting]}))
    requests = []

    def substitute(argv, **kwargs):
        if argv[:4] != ["mpirun", "-np", "8", "SU2_CFD"] or len(argv) != 5 or kwargs["cwd"] != "probe":
            raise RuntimeError(f"Unexpected native request: {argv}")
        path = case / argv[-1]
        text = path.read_text()
        p = float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", text)[1])
        n = int(re.search(r"^ITER= ([0-9]+)$", text, re.M)[1])
        requests.append({"deck": argv[-1], "pressure_pa": p, "updates": n})
        if argv[-1] != "step.cfg" or p != setting["p_start"]:
            raise module["NextRequest"]
        (case / "history.csv").write_text("MassFlowIn_1,MassFlowOut_1\n" + (f"{flow},{flow}\n" * n))
        if not omit_restart:
            (case / "restart.dat").write_bytes(module["fixture_restart"](0, len(requests)))
        return module["Completed"]()

    error = None
    with (
        contextlib.chdir(folder),
        contextlib.redirect_stdout(io.StringIO()),
        patch.dict(os.environ, {"OPENCAD_RANKS": "8"}),
        patch.object(subprocess, "Popen", substitute),
    ):
        try:
            runpy.run_path(str(driver), run_name="__main__")
        except module["NextRequest"]:
            pass
        except ValueError as exc:
            if not omit_restart or "fresh complete history and restart" not in str(exc):
                raise
            error = str(exc)
    done_path = case / "done.json"
    complete = json.loads(done_path.read_bytes()) if done_path.is_file() else {}
    unresolved = complete.get("unresolved", {})
    recovered = None
    if link := unresolved.get("restart_manifest"):
        path = case / link["path"]
        if path.is_symlink() or not path.resolve().is_relative_to(case.resolve()):
            raise ValueError("The preserved search manifest is outside its case.")
        evidence = json.loads(module["checked"](path, link["sha256"]))
        if set(evidence["files"]) != {"restart.dat", "step.cfg", "history.csv"}:
            raise ValueError("Incomplete single-row pressure recovery.")
        for name, record in evidence["files"].items():
            if len(module["checked"](path.parent / name, record["sha256"])) != record["bytes"]:
                raise ValueError(f"Changed preserved artifact: {name}")
        selected = evidence["selection_index"]
        if evidence["measurement"] != complete["steps"][selected] or evidence["role"] != "search_restart_only":
            raise ValueError("The recovery is not bound to its measured short trial.")
        recovered = evidence["commanded_pressure_pa"]
    return {"requests": requests, "case_code": complete.get("code"), "recovered_pressure_pa": recovered,
            "pending_pressure_pa": unresolved.get("pending_pressure_pa"), "error": error}


def check(candidate=None):
    started = time.monotonic()
    station, returned, guest_sha = station_checks(candidate)
    lib = runpy.run_path(str(HERE / "stage35_search.py"))
    with tempfile.TemporaryDirectory(prefix="opengrid-single-row-") as td:
        root = Path(td)
        original, current, edition = lib["driver_pair"](root, checkout_sha256=guest_sha)
        tests = {}
        for name, measured, remaining in (("exhausted", 1.1, 1), ("accepted", 1.0, 1), ("budget_remaining", 1.1, 2)):
            tests[name] = {role: replay(driver, root / name / role, lib, measured, remaining)
                           for role, driver in (("original", original), ("current", current))}
        missing = replay(current, root / "missing", lib, 1.1, 1, omit_restart=True)
        old_sha, new_sha = (lib["digest"](path.read_bytes()) for path in (original, current))
    old, new = tests["exhausted"]["original"], tests["exhausted"]["current"]
    old_long = {"deck": "run.cfg", "pressure_pa": 103000., "updates": 8000}
    accepted = {"deck": "run.cfg", "pressure_pa": 101000., "updates": 8000}
    next_short = {**old_long, "deck": "step.cfg", "updates": 8}
    correct = (old["requests"][-1] == old_long and new["requests"] == old["requests"][:-1] and new["case_code"] == 5
               and new["recovered_pressure_pa"] == 101000. and new["pending_pressure_pa"] == 103000.
               and all(tests[name]["current"] == tests[name]["original"] and tests[name]["current"]["requests"][-1] == last
                       for name, last in (("accepted", accepted), ("budget_remaining", next_short)))
               and bool(missing["error"]) and len(missing["requests"]) == 1 and missing["recovered_pressure_pa"] is None)
    return {"screen": "Rotor 37 public terminal flow and single-row pressure search", "historical_terminal": station,
            "controller": {"data": "manufactured solver returns", "old_driver_sha256": old_sha, "current_driver_sha256": new_sha,
                           "current_source": edition, "checks": tests, "missing_native_restart": missing, "passed": correct},
            **({"candidate_terminal": returned} if returned is not None else {}),
            "screen_passed": correct and station["passed"] and (returned is None or returned["all_within_final_band"]),
            "native_processes_launched": 0, "wall_s": time.monotonic() - started}
