"""Apply the ordinary 5% spatial study to the original or replacement public MUR43 blade fields."""
import argparse
import gzip
import hashlib
from itertools import pairwise
import json
from pathlib import Path
import re
import sys
import time

import numpy as np
from opencad.sim import series_interval, series_resolution, study

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "mur43.json.gz"
FIXTURE_SHA = "c50e9745788aa4fae49f1390547175b38d0a76d290e7dd182399db9f2336f654"
OPTIONS = {"expected": 3, "tolerance": 0.05, "formal_order": 2}
ABSOLUTE_TOLERANCE = 0.005
LEVELS = ("1", "0.8", "0.64")
RETURNED = ("run.cfg", "done.json", "started.json", "result.json", "surface_flow.dat")
ORIGINAL_RESULT = (951, 0)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def file_hash(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def verified(path, digest):
    require(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest), f"Invalid SHA-256 for {path}")
    require(file_hash(path) == digest, f"Different bytes at {path}")
    return path


def original(path=FIXTURE):
    data = gzip.decompress(path.read_bytes())
    require(hashlib.sha256(data).hexdigest() == FIXTURE_SHA, "Different attempt-30 native fixture")
    return json.loads(data)


def returned_profile(folder, supplied, native):
    from opencad.sim import su2

    pins = native["inputs"]
    verified(folder / "mesh.su2", pins["mesh.su2"])
    points = np.load(verified(folder / "points.npy", pins["points.npy"]), allow_pickle=False)
    labels = json.loads(verified(folder / "blade_rows.json", pins["blade_rows.json"]).read_bytes())
    rows = {side: np.array(ids) for side, ids in labels.items()}
    meta = json.loads((folder / "mesh.json").read_bytes())
    require(meta["cells"] == native["cells"] and meta["mesh_semantic_sha256"] == native["mesh_semantic_sha256"],
            f"Different mesh on level {native['label']}")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    require(manifest["case_semantic_sha256"] == native["case_semantic_sha256"]
            and meta.get("case_semantic_sha256", manifest["case_semantic_sha256"]) == manifest["case_semantic_sha256"],
            "Different public section")
    enriched = dict(meta, case_semantic_sha256=native["case_semantic_sha256"],
                    blade_coordinate=native["native_coordinate"])
    if "blade_coordinate" in meta:
        require(meta["blade_coordinate"] == enriched["blade_coordinate"], "Different returned wall coordinate")
    su2._check_blade_checkpoint(enriched, folder, pins["mesh.su2"])

    files = {name: verified(folder / "MUR43" / name, supplied[name]) for name in RETURNED}
    done, started, result = (json.loads(files[name].read_bytes()) for name in ("done.json", "started.json", "result.json"))
    require(done["code"] == result["code"] == 0 and started["hash"] == result["hash"]
            and isinstance(started["hash"], str) and re.fullmatch("[a-f0-9]{64}", started["hash"]),
            "Incomplete or mismatched MUR43 native return")
    # Only the enrolled physical operating condition is fixed; a new numerical implementation can return new pressures.
    config = {}
    for line in files["run.cfg"].read_text().splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        if sep:
            config[key.strip()] = value.strip()
    inlet = [v.strip() for v in config["MARKER_GILES"].strip(" ()").split(",")]
    wall = [v.strip() for v in config["MARKER_HEATFLUX"].strip(" ()").split(",")]
    require(inlet[:2] == ["inlet", "TOTAL_CONDITIONS_PT"] and inlet[9:11] == ["outlet", "STATIC_PRESSURE_1D"]
            and tuple(map(float, inlet[2:9])) == (143500, 420, 1, 0, 0, 1, 0)
            and tuple(map(float, inlet[11:])) == (90400, 0, 0, 0, 0, 1, 0)
            and config["FLUID_MODEL"] == "IDEAL_GAS" and float(config["GAMMA_VALUE"]) == 1.4
            and float(config["GAS_CONSTANT"]) == 287.058 and len(wall) == 2 and wall[0] == "blade"
            and float(wall[1]) == 0, "Different registered public operating condition")
    surface, _ = su2.read_tecplot_surface(files["surface_flow.dat"])
    profile = su2.blade_series(surface, enriched, points, rows, float(inlet[2]), float(inlet[3]), None,
                               {"gamma": float(config["GAMMA_VALUE"])})["isentropic_mach"]
    # A side reversal changes the signed leading-edge coordinate and no longer repeats this same-input control.
    require(profile["x"] == native["profile"]["x"], "Different signed blade stations on the candidate return")
    return profile


def candidate(path, digest, fixture):
    index = json.loads(verified(path, digest).read_bytes())
    require((index["case"], index["condition"]) == ("ls-89", "MUR43"), "Different public operating case")
    require([row["label"] for row in index["levels"]] == list(LEVELS), "Need all three native levels in order")
    profiles, receipts = {}, []
    for row, native in zip(index["levels"], fixture["levels"], strict=True):
        folder = (path.parent / row["directory"]).resolve(strict=True)
        profiles[row["label"]] = returned_profile(folder, row["files"], native)
        receipts.append({"level": row["label"], "mesh_sha256": native["inputs"]["mesh.su2"],
                         "surface_sha256": row["files"]["surface_flow.dat"]})
    return profiles, receipts


def assess(fixture, profiles):
    rows, curves = [], []
    for level in fixture["levels"]:
        label = level["label"]
        x, y = (np.asarray(profiles[label][key], dtype=float) for key in ("x", "y"))
        require(x.ndim == 1 and x.shape == y.shape and len(x) >= 2 and np.isfinite(x).all()
                and np.isfinite(y).all() and (np.diff(x) > 0).all() and (y >= 0).all(),
                f"Invalid native Mach curve on level {label}")
        value = float(np.trapezoid(y, x) / (x[-1] - x[0]))
        rows.append(dict(label=label, factor=float(label), cells=level["cells"], dim=2, regions={},
                         value=value, last=value, u_iteration=0.0, drift=None))
        curves.append((x, y))
    decision = series_resolution.series_study(rows, profiles, **OPTIONS)
    local = decision["series_discretisation"]
    require(local["status"] != "unavailable", local.get("reason", "Unsupported spatial ladder"))
    stations = np.asarray(local["x"], float)
    middle = np.interp(stations, curves[-2][0], curves[-2][1])
    finest = np.interp(stations, curves[-1][0], curves[-1][1])
    changes = np.abs(middle - finest)
    limits = np.maximum(OPTIONS["tolerance"] * np.abs(finest), ABSOLUTE_TOLERANCE)
    knots = (changes <= limits).tolist()
    mean = study(rows, **OPTIONS)
    intervals = {"touching_failed_knot": 0, "certified": 0, "uncertified_between_passing_knots": 0}
    for i, (a, b) in enumerate(pairwise(local["x"])):
        if not knots[i] or not knots[i + 1]:
            intervals["touching_failed_knot"] += 1
            continue
        if "intervals_resolved" in local:
            covered = local["intervals_resolved"][i]
        else:
            try:
                covered = series_interval.covered_interval(curves, rows, a, b, decision["ratios"], OPTIONS)
            except (ArithmeticError, ValueError):
                covered = False
        intervals["certified" if covered else "uncertified_between_passing_knots"] += 1
    passed = bool(mean["resolved"] and all(knots))
    reasons = list(mean["unresolved_because"])
    if not all(knots):
        reasons.append(f"finest-pair curve tolerance missed at {knots.count(False)} of {len(knots)} stations")
    return {"status": "passed" if passed else "failed", "tolerance": OPTIONS["tolerance"],
            "absolute_tolerance": ABSOLUTE_TOLERANCE,
            "cells": [row["cells"] for row in rows], "native_points": [len(x) for x, _ in curves],
            "stations": len(knots), "unresolved_stations": knots.count(False),
            "three_level_gci_unresolved_stations": local["resolved"].count(False),
            "finest_pair_max_change": float(changes.max()),
            "interval_certificate": intervals, "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, help="Index of three actual native level returns")
    parser.add_argument("--candidate-sha256", help="Independent SHA-256 of the returned index")
    args = parser.parse_args()
    start = time.monotonic()
    try:
        require((args.candidate is None) == (args.candidate_sha256 is None), "Provide the index and its digest together")
        fixture = original()
        if args.candidate:
            profiles, receipts = candidate(args.candidate, args.candidate_sha256, fixture)
        else:
            profiles = {v["label"]: v["profile"] for v in fixture["levels"]}
            receipts = [{"level": v["label"], "mesh_sha256": v["inputs"]["mesh.su2"],
                         "surface_sha256": v["inputs"]["MUR43/surface_flow.dat"]} for v in fixture["levels"]]
        report = assess(fixture, profiles)
        if not args.candidate:
            require((report["stations"], report["unresolved_stations"]) == ORIGINAL_RESULT,
                    "The original study no longer reproduces")
        report.update(source="candidate" if args.candidate else "enrolled public attempt 30", native_sources=receipts,
                      source_sha256=args.candidate_sha256 or FIXTURE_SHA)
        code = int(report["status"] != "passed")
    except (ArithmeticError, EOFError, OSError, KeyError, IndexError, TypeError, ValueError) as exc:
        report, code = {"status": "unavailable", "reason": str(exc)}, 2
    report.update(official_score_assessed=False, elapsed_seconds=round(time.monotonic() - start, 4))
    print(json.dumps(report, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
