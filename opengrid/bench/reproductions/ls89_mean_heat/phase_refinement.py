"""Numerical replay of public MUR235 wall heat before and after limiter freezing."""

import argparse
import gzip
import hashlib
import itertools
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import mean_grid, spatial, stability

FIXTURE = Path(__file__).with_name("phase-124.json.gz")
FIXTURE_SHA = "ee470e9bcbe7221d3c25115f6ed6478d543ecd81d1170fdebf4a6fb1f34ac7f0"
# One-based first updates after LIMITER_ITER in the two native development decks.
FIRST_FROZEN_UPDATE = {"0.512": 3909, "0.4096": 4885}


def read_fixture(path=FIXTURE):
    raw = gzip.decompress(path.read_bytes())
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError("Different MUR235 phase fixture")
    return json.loads(raw)


def monitor_result(record, endpoints):
    # Original Time_Iter and Outer_Iter were zero; the native Inner_Iter starts at zero.
    columns = record["columns"]
    count = record["rows"]
    if any(len(series) != count for series in columns.values()):
        raise ValueError("Incomplete native monitor column")
    result = stability.assess_stability(
        dict(zip(columns, row, strict=True), Inner_Iter=i, Time_Iter=0, Outer_Iter=0)
        for i, row in enumerate(zip(*columns.values(), strict=True))
    )
    h = np.asarray(columns["HF"])
    changes = abs(np.diff(h)) / np.maximum(abs(h[1:]), 0.1)
    heat = np.convolve(changes, np.ones(stability.WINDOW), mode="valid")
    intervals = result["passing_intervals"]
    return {"source_history_sha256": record["sha256"], "stability": result,
            "passing_intervals": intervals,
            "observations": {u: {"passed": any(first <= u <= last for first, last in intervals),
                                 "heat_movement_percent": 100 * heat[u - stability.WINDOW - 1],
                                 "native_cauchy": {k: columns[k][u - 1] for k in stability.MONITORS}}
                             for u in endpoints}}


def mean_mesh_result(packet, base):
    """Evaluate the design-use mean from every saved canonical profile in the two packets."""
    if packet["same_U2501_fine_sha256"] not in base["0.4096"]["source_sha256"].values():
        raise ValueError("Fine U2501 snapshot does not match the original profile")
    grids = []
    for label in spatial.LADDERS["121"]:
        original = base[label]
        arc = original["canonical"]
        update = 12500 if label == "0.64" else 2501
        checkpoints = {update: spatial.mean({"x": arc, "y": original["htc"]})}
        for later, profile in packet["later_profiles"].get(label, {}).items():
            checkpoints[int(later)] = spatial.mean({"x": arc, "y": profile["htc"]})
        grids.append({"factor": float(label), "cells": original["cells"], "checkpoints": checkpoints,
                      "first_frozen_update": FIRST_FROZEN_UPDATE.get(label)})
    result = mean_grid.assess_mean_grid(*grids)
    return {
        "scope": result["scope"], "coarse_update": result["coarse_update"],
        "engineering_limit": mean_grid.ENGINEERING_LIMIT, "historical_limit": mean_grid.HISTORICAL_LIMIT,
        "engineering_passed": result["engineering_passed"], "historical_passed": result["historical_passed"],
        "unmatched_comparisons": result["diagnostic_count"],
        "matched_comparisons": [
            {"middle_update": pair["middle_update"], "fine_update": pair["fine_update"],
             "pairing": pair["pairing"], "relative_gci": pair["engineering"]["gci"],
             "engineering_passed": pair["engineering"]["resolved"], "historical_passed": pair["historical"]["resolved"]}
            for pair in result["comparisons"] if pair["pairing"] != "unpaired"
        ],
    }


def replay(packet, baseline):
    base = baseline["profiles"]
    mean_mesh = mean_mesh_result(packet, base)
    compare = baseline["comparison"]
    x = np.asarray(base[compare["level"]][compare["basis"]])
    lo, hi = compare["original_common_interval_mm"]
    sites = x[(lo <= x) & (x <= hi)]
    if spatial.digest(sites, "<f8") != compare["site_sha256"]:
        raise ValueError("Different historical comparison coordinates")
    rows = {}
    for middle, fine in itertools.product((2501, 4500), (2501, 4500, 5001, 5476)):
        profiles = base.copy()
        for label, update in (("0.512", middle), ("0.4096", fine)):
            if update != 2501:
                htc = packet["later_profiles"][label][str(update)]["htc"]
                profiles[label] = dict(base[label], htc=htc)
        canonical = spatial.assess_chart(profiles, spatial.LADDERS["121"], "canonical")["full"]
        polyline = spatial.assess_chart(profiles, spatial.LADDERS["121"], "polyline")
        fixed, _ = spatial.fixed_sites(profiles, spatial.LADDERS["121"], sites)
        rows[f"middle_{middle}_fine_{fine}"] = {
            "means_W_m2K": canonical["mean_W_m2K"], "mean_gci": canonical["mean_gci"],
            "mean_resolved": canonical["mean_numerically_resolved"], "canonical_unresolved_knots": canonical["unresolved_knots"],
            "canonical_knots": canonical["knots"], "profile_resolved": canonical["resolved"],
            "polyline_mean_gci": polyline["full"]["mean_gci"], "polyline_full_status": polyline["full"]["status"],
            "polyline_common_unresolved_knots": polyline["common_only"]["unresolved_knots"],
            "historical_393_unresolved": fixed["unresolved"], "historical_393_above_5_percent": fixed["above_tolerance"]}
    return {"case": "LS-89 public MUR235", "coarse_factor_and_updates": [0.64, 12500],
            "whole_blade_mean": mean_mesh,
            "registered_fine_updates": [2501, 4500, 5476], "additional_cadence_update": 5001,
            "frozen_updates_at_middle_U4500_and_fine_U5476": 592, "comparisons": rows,
            "monitors": {"0.512": monitor_result(packet["histories"]["0.512"], [2501, 4500]),
                         "0.4096": monitor_result(packet["histories"]["0.4096"], [2501, 4500, 5001, 5476])}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mean-mesh", action="store_true", help="assess the engineering whole-blade mean")
    args = parser.parse_args()
    try:
        packet = read_fixture()
        baseline = spatial.read_fixture()
        if args.mean_mesh:
            result = mean_mesh_result(packet, baseline["profiles"])
            passed = result["engineering_passed"]
        else:
            result = replay(packet, baseline)
            passed = result["comparisons"]["middle_4500_fine_5476"]["profile_resolved"]
        print(json.dumps(result, indent=2, allow_nan=False))
    except (KeyError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if passed else 1)
