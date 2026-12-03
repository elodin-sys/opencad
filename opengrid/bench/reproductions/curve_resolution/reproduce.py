"""Reproduce cancellation in the LS-89 surface-profile mesh check on a manufactured curve."""
import csv
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
from textwrap import dedent, indent
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from opencad import sim
from opencad.truth import performance

SU2 = ROOT / "src/opencad/sim/su2.py"
CANDIDATE = HERE / "series_resolution.py"
PINS = {
    "criteria": (HERE / "criteria.json", "8d5b09abed8b9d0dcb48d325832ab95dabaea79115ba3fb81b6c02241847441a"),
    "study": (ROOT / "src/opencad/sim/__init__.py", "e22fad912e2bdae6cae96ec66043cdc26d98592823b85b4687232d7d0352f749"),
    "scorer": (ROOT / "src/opencad/truth/performance.py", "d08dddb7c4e93709b1b89de224fd2afab81c7c999958a2ab1758c724114d27f7"),
    "candidate": (CANDIDATE, "56d4f24678a21aef888f0f3a21375b0011f9354bc6d679f5fd21ac74876b0e63"),
    "candidate_patch": (HERE / "su2-overlay.patch", "4e35d945da7dfbf2dc111bd9bd545dc59a2443402e8d9f98732a33939fac65e0"),
}
ROW_SHA = "9d0cc47a442f01dc93fba0a987d0e2e50bc97be12e8118e548cbb34b2df7d934"
OUTPUT_SHA = "386cafb6d90a485ea04029041c0ffaaab53cbd9c88037bfff609ee67685ccc02"


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def source_block(source, first, last):
    if source.count(first) != 1 or source.count(last) != 1:
        raise ValueError("ambiguous production output source")
    return source[source.index(first):source.index(last)]


def surface_row(source):
    """Run the adapter's real trapezoidal average and level-record construction on a supplied profile."""
    body = source_block(source, '                        xs, ys = np.asarray(ser[qty]', '                elif qty in SCALARS:')
    if hashlib.sha256(body.encode()).hexdigest() != ROW_SHA:
        raise ValueError("Historical SU2 surface-mean record changed")
    code = ("def collect(ser, qty, o, lv, meta, dim, n_it):\n    rows = {}\n" +
            indent(dedent(body), "    ") + "    return rows[o.id][0]\n")
    scope = {"np": np}
    exec(compile(code, str(SU2), "exec"), scope)
    return scope["collect"]


def output_block(source, name):
    body = source_block(source, '    tol = float(s.get("refinement_tolerance", 0.05))', '    worst = max(balances, default=None)')
    globals_ = {n: getattr(sim, n) for n in ("study", "predict", "FORMAL_ORDER")}
    exec(compile("def produce(rows, series, obs, levels, s):\n" + body + "    return out\n", name, "exec"), globals_)
    return globals_["produce"]


def make_ladder(x, amplitude, bias, c, collect):
    curves, rows = {}, []
    for label, h, cells in zip(("coarse", "middle", "fine"), c["coarse_to_fine_h"], c["cell_counts_2d"], strict=True):
        y = 1.0 + amplitude * h ** 2 * (np.ones_like(x) if bias else np.cos(2 * np.pi * x))
        curves[label] = {"x": x.tolist(), "y": y.tolist()}
        level = SimpleNamespace(label=label, factor=h)
        rows.append(collect({"curve": curves[label]}, "curve", SimpleNamespace(id="curve"), level, {"cells": cells}, 2, 1))
    return rows, curves


def score(pred, kind, tmp, criteria):
    spec = SimpleNamespace(id="curve", quantity="manufactured curve", unit="1", case="public-manufactured", status="available",
                           required=True, evidence="A", split="development", digitized=False, x_column=0, y_column=1, skip=1,
                           u_input=0., uncertainty=criteria["synthetic_measurement_uncertainty"],
                           z_max=criteria["synthetic_score_threshold_rms_z"], tolerance=None, series=kind + ".csv")
    row = performance.score([spec], {"curve": pred}, tmp)[0]
    return {**{k: row[k] for k in ("status", "points", "rms_error", "z_rms", "ok")}, "verdict": performance.verdict([], [row])}


def evaluate(old, new, records, tmp, criteria, collect):
    x = np.linspace(*criteria["domain"], criteria["fixed_profile_stations"])
    for ref, xs in (("dense", x), ("sparse", criteria["sparse_comparison"])):
        with (tmp / (ref + ".csv")).open("w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["station", "exact"])
            wr.writerows((xt, 1.0) for xt in xs)
    levels = criteria["coarse_to_fine_h"]
    tol = criteria["relative_numerical_tolerance"]
    settings = {"refinement_tolerance": tol, "formal_order": criteria["formal_order"]}
    observation = SimpleNamespace(id="curve", unit="1", case="public-manufactured")
    large = criteria["unresolved_example_amplitude"]
    data = {}
    for label, amplitude, bias in (("cancelling", large, False), ("small", criteria["resolved_example_amplitude"], False),
                                   ("constant", 0., False), ("uniform", large, True)):
        rows, curves = make_ladder(x, amplitude, bias, criteria, collect)
        args = ({"curve": rows}, {"curve": curves}, [observation], levels, settings)
        prev, cand = old(*args)["curve"], new(*args)["curve"]
        assert prev["series"] == cand["series"] == curves["fine"]
        truth = np.abs(np.asarray(curves["fine"]["y"]) - 1)
        sg = cand["series_discretisation"]
        us = np.array(sg["u_discretisation"])
        assert sg["x"] == x.tolist() and np.all(us + 2e-14 >= truth)
        data[label] = dict(
            oracle_resolved=bool(np.all(truth <= tol)), finest_max_abs_error=float(max(truth)),
            finest_rms_error=float(np.sqrt(np.mean(truth ** 2))), oracle_failed_stations=int(np.count_nonzero(truth > tol)),
            mean_by_mesh=[r["value"] for r in rows], prior_resolved=prev["resolved"],
            prior_u_numerical=prev["u_numerical"], candidate_resolved=cand["resolved"],
            candidate_max_pointwise_spatial_u=float(max(us)), candidate_unresolved_stations=sg["unresolved_stations"],
            min_pointwise_u_minus_true_error=float(min(us - truth)), compared_stations=len(x),
            scores={arm: {k: score(pred, k, tmp, criteria) for k in ("dense","sparse")} for arm,pred in (("old",prev),("private",cand))})
        assert cand["resolved"] == data[label]["oracle_resolved"]
    cancel = data["cancelling"]
    assert cancel["prior_resolved"] and cancel["prior_u_numerical"] == 0 and not cancel["candidate_resolved"]
    assert cancel["mean_by_mesh"] == [1.0, 1.0, 1.0]
    assert (cancel["oracle_failed_stations"], cancel["candidate_unresolved_stations"], len(x)) == (47, 51, 65)
    assert np.isclose(cancel["finest_max_abs_error"], .05) and np.isclose(cancel["candidate_max_pointwise_spatial_u"], .0625)
    assert [cancel["scores"]["old"][k]["verdict"] for k in ("dense", "sparse")] == ["FAIL", "PASS"]
    assert all(cancel["scores"]["private"][k]["verdict"] == "INCOMPLETE" for k in ("dense","sparse"))
    for label, expected in (("small", "PASS"), ("constant", "PASS"), ("uniform", "INCOMPLETE")):
        assert data[label]["prior_resolved"] == data[label]["candidate_resolved"] == (expected == "PASS")
        for arm in data[label]["scores"].values():
            assert all(score["verdict"] == expected for score in arm.values())
    rows, curves = make_ladder(x, large, False, criteria, collect)
    mean = sim.study(rows, expected=3, tolerance=tol, formal_order=2)
    missing = deepcopy(curves)
    for k in ("x", "y"):
        missing["coarse"][k] = missing["coarse"][k][1:]
    duplicate = deepcopy(curves)
    duplicate["coarse"]["x"][1] = duplicate["coarse"]["x"][0]
    controls = {}
    for name, order, series in (("cycled_levels", rows[1:] + rows[:1], curves), ("missing_support", rows, missing),
                                ("duplicate_coordinate", rows, duplicate)):
        res = records.qualify(order, series, mean, expected=3, tolerance=tol, formal_order=2)
        assert res["resolved"] is False and res["series_discretisation"]["status"] == "unavailable"
        controls[name] = res["series_discretisation"]["reason"]
    return data, controls


def run():
    """Return JSON-compatible original, candidate and control measurements for the fixed experiment."""
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled so all fixture checks execute")
    if not hasattr(np, "trapezoid"):
        raise RuntimeError("The historical SU2 trapezoidal integration needs NumPy 2 or later")
    start = perf_counter()
    hashes = {k: digest(p) for k,(p,_) in PINS.items()}
    if any(hashes[k] != expected for k,(_,expected) in PINS.items()):
        raise ValueError("changed source or prior criterion")
    if any(Path(mod.__file__).resolve() != PINS[key][0] for mod, key in ((sim, "study"), (performance, "scorer"))):
        raise ValueError("The imported simulation and scoring helpers must belong to this checkout")
    criteria = json.loads((HERE / "criteria.json").read_bytes())
    spec = importlib.util.spec_from_file_location("opencad.sim.series_resolution", CANDIDATE)
    records = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(records)
    source = SU2.read_text()
    body = source_block(source, '    tol = float(s.get("refinement_tolerance", 0.05))', '    worst = max(balances, default=None)')
    if hashlib.sha256(body.encode()).hexdigest() != OUTPUT_SHA:
        historical = (HERE / "historical-output.txt").read_text()
        if hashlib.sha256(historical.encode()).hexdigest() != OUTPUT_SHA:
            raise ValueError("Historical SU2 profile-output block changed")
        source = source.replace(body, historical, 1)
    # This pinned two-hunk patch contains only additions. Apply each hunk at its exact
    # context in memory so unrelated adapter changes can move it to a different line.
    candidate = source
    for hunk in re.split(r"^@@ .*? @@\n", (HERE / "su2-overlay.patch").read_text(), flags=re.M)[1:]:
        lines = hunk.splitlines(keepends=True)
        before = "".join(line[1:] for line in lines if line.startswith(" "))
        after = "".join(line[1:] for line in lines)
        if candidate.count(before) != 1:
            raise ValueError("Historical SU2 patch context changed")
        candidate = candidate.replace(before, after, 1)
    collect = surface_row(source)
    with tempfile.TemporaryDirectory(dir=HERE) as td, patch.dict(sys.modules, {spec.name: records}):
        data, controls = evaluate(output_block(source, "original-verbatim"), output_block(candidate, "candidate-verbatim"),
                                  records, Path(td), criteria, collect)
    return {"study": "manufactured solely, no native or experimental input",
            "source_sha256": {**hashes, "su2": digest(SU2), "surface_row_block": ROW_SHA, "original_output_block": OUTPUT_SHA},
            "historical_output_from": "current adapter" if hashlib.sha256(body.encode()).hexdigest() == OUTPUT_SHA else "historical-output.txt",
            "patched_su2_sha256": hashlib.sha256(candidate.encode()).hexdigest(), "experiment": data,
            "invalid_mesh_controls": controls, "verified_calculation_s": perf_counter() - start}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, allow_nan=False))
