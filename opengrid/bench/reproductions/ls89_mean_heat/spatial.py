"""Replay numerical resolution of public MUR235 blade heat profiles at two successive refinements."""

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from opencad.sim import study
from opencad.sim.series_resolution import series_study

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat.check import mean

FIXTURE = Path(__file__).with_name("spatial-121.json.gz")
FIXTURE_SHA = "709889c46e12e8c0261597fc69a2a9ad6e51b6b9be326763101d7549d2368f10"
LADDERS = {"120": ("0.8", "0.64", "0.512"), "121": ("0.64", "0.512", "0.4096")}
SETTINGS = {"expected": 3, "tolerance": 0.05, "formal_order": 2}


def digest(values, dtype):
    return hashlib.sha256(np.asarray(values, dtype=dtype).tobytes()).hexdigest()


def read_fixture(path=FIXTURE):
    data = gzip.decompress(path.read_bytes())
    if hashlib.sha256(data).hexdigest() != FIXTURE_SHA:
        raise ValueError("Different MUR235 spatial fixture")
    return json.loads(data)


def rows_and_curves(profiles, labels, basis):
    rows, curves = [], {}
    for label in labels:
        record = profiles[label]
        curves[label] = {"x": np.asarray(record[basis]), "y": np.asarray(record["htc"])}
        rows.append({"label": label, "factor": float(label), "cells": record["cells"], "dim": 2,
                     "value": mean(curves[label]), "u_iteration": 0.0, "drift": None})
    return rows, curves


def full_curve(rows, curves):
    result = series_study(rows, curves, **SETTINGS)
    scalar = study(rows, **SETTINGS)
    series = result["series_discretisation"]
    out = {"status": series["status"], "resolved": bool(result["resolved"]),
           "reasons": result["unresolved_because"], "mean_W_m2K": scalar["values"],
           "mean_gci": scalar["gci"], "mean_numerically_resolved": bool(scalar["resolved"])}
    if "x" in series:
        fine = curves[rows[-1]["label"]]
        ordinates = np.interp(series["x"], fine["x"], fine["y"])
        uncertainties = series["u_discretisation"]
        out.update(knots=len(ordinates), unresolved_knots=series["unresolved_stations"],
                   above_tolerance_knots=sum(1 for u, v in zip(uncertainties, ordinates, strict=True)
                                             if u is not None and u > SETTINGS["tolerance"] * abs(v)),
                   undefined_uncertainty_knots=uncertainties.count(None),
                   checked_intervals=len(series.get("intervals_resolved", [])))
    return out


def assess_chart(profiles, labels, basis):
    rows, curves = rows_and_curves(profiles, labels, basis)
    lo = max(c["x"][0] for c in curves.values())
    hi = min(c["x"][-1] for c in curves.values())
    if not lo < 0 < hi:
        raise ValueError("The levels have no shared two-sided blade interval")
    fine = curves[labels[-1]]["x"]
    complete = full_curve(rows, curves)
    out = {"finest_interval_mm": [fine[0], fine[-1]], "common_interval_mm": [lo, hi],
           "missing_from_finest_um": [1000 * (lo - fine[0]), 1000 * (fine[-1] - hi)], "full": complete}
    if lo > fine[0] or hi < fine[-1]:
        clipped = {}
        for label, curve in curves.items():
            x, y = curve["x"], curve["y"]
            knots = np.r_[lo, x[(lo < x) & (x < hi)], hi]
            clipped[label] = {"x": knots, "y": np.interp(knots, x, y)}
        clipped_rows = [dict(row, value=mean(clipped[row["label"]])) for row in rows]
        out["common_only"] = full_curve(clipped_rows, clipped)
    return out


def fixed_sites(profiles, labels, sites):
    rows, curves = rows_and_curves(profiles, labels, "polyline")
    if any(sites[0] < c["x"][0] or sites[-1] > c["x"][-1] for c in curves.values()):
        raise ValueError("A comparison position is outside a native curve")
    interpolated = [np.interp(sites, c["x"], c["y"]) for c in curves.values()]
    estimates = []
    for values in zip(*interpolated, strict=True):
        local = [dict(row, value=float(v)) for row, v in zip(rows, values, strict=True)]
        estimates.append(study(local, **SETTINGS))
    gci = np.array([e["gci"] for e in estimates])
    resolved = np.array([e["resolved"] for e in estimates], dtype=bool)
    above = gci > SETTINGS["tolerance"]
    sides = {}
    for name, mask in (("pressure", sites < 0), ("leading_edge", sites == 0), ("suction", sites > 0)):
        sides[name] = {"stations": int(mask.sum()), "above_tolerance": int(above[mask].sum()),
                       "unresolved": int((~resolved[mask]).sum())}
    return ({"stations": len(sites), "by_side": sides, "above_tolerance": int(above.sum()),
             "unresolved": int((~resolved).sum()), "median_gci_percent": 100 * np.median(gci),
             "p90_gci_percent": 100 * np.percentile(gci, 90),
             "gci_sha256_f64le": digest(gci, "<f8"), "resolved_sha256_u8": digest(resolved, "u1")},
            {"within_5_percent": ~above, "ordinary_resolved": resolved})


def replay(packet):
    profiles, comparison = packet["profiles"], packet["comparison"]
    x = np.asarray(profiles[comparison["level"]][comparison["basis"]])
    lo, hi = comparison["original_common_interval_mm"]
    sites = x[(x >= lo) & (x <= hi)]
    if len(sites) != 393 or digest(sites, "<f8") != comparison["site_sha256"]:
        raise ValueError("Different original polyline comparison sites")
    out = {"case": "LS-89 MUR235", "tolerance": SETTINGS["tolerance"], "ladders": {},
           "comparison_site_sha256_f64le": comparison["site_sha256"]}
    masks = {}
    for name, labels in LADDERS.items():
        fixed, masks[name] = fixed_sites(profiles, labels, sites)
        out["ladders"][name] = {"levels": labels, "historical_393_polyline_sites": fixed,
                                **{b: assess_chart(profiles, labels, b) for b in ("canonical", "polyline")}}
    out["changes_on_393_polyline_sites"] = {}
    for test in masks["120"]:
        old, new = masks["120"][test], masks["121"][test]
        out["changes_on_393_polyline_sites"][test] = {
            "failed_both": int((~old & ~new).sum()), "passed_both": int((old & new).sum()),
            "failed_120_passed_121": int((~old & new).sum()), "passed_120_failed_121": int((old & ~new).sum())}
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", choices=LADDERS, metavar="{120,121}",
                        help="Print the three native heat profiles, both signed arc charts and source hashes.")
    args = parser.parse_args()
    try:
        packet = read_fixture()
        if args.profiles:
            profiles = {key: packet["profiles"][key] for key in LADDERS[args.profiles]}
            print(json.dumps({"condition": packet["condition"], "coordinate_unit": packet["coordinate_unit"],
                              "heat_transfer_unit": packet["unit"], "profiles": profiles}, allow_nan=False))
            sys.exit(0)
        result = replay(packet)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if result["ladders"]["121"]["canonical"]["full"]["resolved"] else 1)
