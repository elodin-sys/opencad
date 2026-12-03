"""Replay six fixed LS-89 MUR235 heat windows through native update 50."""

import argparse
import gzip
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from opencad.sim import study

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import check, window

CONTROL = "ls-89/MUR235/mean-heat-through-fifty"
REGISTRATION = "b23b6434691e7b743033fe580d19d438739f5266c31e47bed2398da9eaa1e5b2"
FIXTURE = Path(__file__).with_name("trajectory-106.json.gz")
FIXTURE_SHA256 = "ade43b99813f852dedf133a1a0d2801140d8f606218c80ed973337579a289ad7"
ENDS = (25, 30, 35, 40, 45, 50)
UPDATES = tuple(range(21, 51))


def historical():
    raw = check.checked(window.FIXTURE, window.FIXTURE_SHA256).read_bytes()
    return json.loads(gzip.decompress(raw))


def health_passes(h):
    check.need(type(h["points"]) is int and h["points"] > 0 and all(
        type(h[k]) in (int, float) and math.isfinite(h[k]) for k in (
            "min_density", "min_temperature_K", "max_temperature_K", "min_k", "min_omega",
            "wall_max_speed_m_s", "max_mass_fraction", "min_station_mass_kg_s")
    ), "Missing native health measurements")
    return (h["min_density"] > 0 and h["max_temperature_K"] >= h["min_temperature_K"] > 0
            and h["min_k"] >= 0 and h["min_omega"] > 0 and h["wall_max_speed_m_s"] == 0
            and h["min_station_mass_kg_s"] > 0 and 0 <= h["max_mass_fraction"] <= 0.005)


def evaluate(packet, *, candidate=None):
    check.need(packet["control"] == CONTROL and packet["registration_sha256"] == REGISTRATION
               and packet["unit"] == check.UNIT and packet["updates"] == list(UPDATES), "Wrong heat trajectory")
    baseline = historical()
    check.need(set(packet["levels"]) == set(window.LEVEL_NAMES), "Incomplete mesh ladder")
    results = {}
    for arm in window.ARM_NAMES:
        records = {end: [] for end in ENDS}
        health = {}
        seconds = []
        measured_health = {}
        for grid in window.LEVEL_NAMES:
            level = packet["levels"][grid]
            old = baseline["levels"][grid]
            check.need(set(level["arms"]) == set(window.ARM_NAMES) and level["cells"] == old["cells"]
                       and level["factor"] == old["factor"], "Wrong mesh or heat arms")
            prospective = candidate is not None and arm == "guarded"
            branch = candidate[grid]["branch"] if prospective else level["arms"][arm]
            check.need((prospective or branch["role"] == grid + ("-on" if arm == "guarded" else "-off"))
                       and all(re.fullmatch(r"[a-f0-9]{64}", branch[k]) for k in
                               ("return_sha256", "issue_sha256", "history_sha256", "restart_sha256")), "Wrong native source")
            means = branch["mean_heat_W_m2_K"]
            check.need(len(means) == len(UPDATES) and all(type(v) in (int, float)
                       and math.isfinite(v) and v > 0 for v in means), "Incomplete native heat observations")
            flux = old["arms"][arm]["signed_heat_flux_W_m2"]
            prefix = [check.mean({"x": old["signed_arc_mm"], "y": np.abs(flux[str(u)]) / (413.3 - 301.15)})
                      for u in baseline["updates"]]
            if not prospective:
                check.need(np.allclose(means[:5], prefix, atol=1e-9, rtol=0), "Original heat prefix differs")
            health[grid] = health_passes(branch["health"])
            seconds.append(branch["native_seconds"])
            measured_health[grid] = branch["health"]
            for end in ENDS:
                start = end - 4 - UPDATES[0]
                records[end].append({"label": grid, "factor": level["factor"], "dim": 2, "cells": level["cells"],
                                     "value": float(np.mean(means[start:start + 5]))})
        windows = []
        for end, rows in records.items():
            s = study(rows, expected=3, tolerance=window.MEAN_HEAT_GCI_LIMIT, formal_order=2,
                      mesh_spread_limit=window.NONMONOTONE_SPREAD_LIMIT)
            check.need(s["gci"] is not None and math.isfinite(s["gci"]), "Invalid native mesh uncertainty")
            windows.append({"first_update": end - 4, "last_update": end, "means_W_m2_K": s["values"],
                            "relative_gci": s["gci"], "observed_order": s["order"], "convergence": s["convergence"],
                            "passed": s["resolved"], "reasons": s["unresolved_because"]})
        name = "candidate" if candidate is not None and arm == "guarded" else arm
        results[name] = {"windows": windows, "field_health_passed": health, "measured_health": measured_health,
                         "native_seconds": seconds,
                        "additional_windows_passed": sum(w["passed"] for w in windows[1:]),
                        "through_fifty_passed": all(w["passed"] for w in windows) and all(health.values()),
                        "last_minus_first_window_W_m2_K": [b-a for a, b in zip(windows[0]["means_W_m2_K"],
                                                                                 windows[-1]["means_W_m2_K"])]}
    return {"control": CONTROL, "relative_gci_limit": window.MEAN_HEAT_GCI_LIMIT, "results": results,
            "terminal_blade_pressure": {g: (candidate or packet["levels"])[g]["terminal_blade_pressure"]
                                        for g in window.LEVEL_NAMES}}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--arm", choices=window.ARM_NAMES, default=None, help="historical arm used for exit status (default guarded); both are reported")
    p.add_argument("--fixture", type=Path, default=FIXTURE,
                   help="heat observations; use --candidate with native returns to qualify a new repair")
    p.add_argument("--sha256", default=FIXTURE_SHA256)
    p.add_argument("--native-root", type=Path, help="also recalculate the extract from the original OpenCAD archive")
    p.add_argument("--candidate", type=Path, help="separately issued three-grid native candidate manifest")
    p.add_argument("--candidate-sha256", help="independently recorded digest of that candidate manifest")
    args = p.parse_args(argv)
    try:
        packet = json.loads(gzip.decompress(check.checked(args.fixture, args.sha256).read_bytes()))
        check.need(bool(args.candidate) == bool(args.candidate_sha256), "Candidate path and digest must be supplied together")
        candidate = None
        if args.candidate:
            from ls89_mean_heat.trajectory_candidate import measure
            check.need(args.native_root and args.arm is None, "New native candidate needs --native-root and its own exit status")
            check.need(args.sha256 == FIXTURE_SHA256, "Prospective comparison requires the original stock fixture")
            candidate, sources = measure(args.candidate, args.candidate_sha256, args.native_root, packet)
        elif args.native_root:
            from ls89_mean_heat.trajectory_native import extract
            check.need(extract(args.native_root) == packet, "Native extraction differs from the replay")
        from ls89_mean_heat import trajectory_pressure

        result = evaluate(packet, candidate=candidate)
        arm = "candidate" if candidate is not None else args.arm or "guarded"
        passed = result["results"][arm]["through_fifty_passed"]
        result["exit_criterion"] = "heat_windows_and_field_health"
        if candidate is not None:
            result["candidate_sources"] = sources
            pressure = trajectory_pressure.native(args.native_root, packet, sources)
            passed = passed and pressure["passed"]
            result["candidate_passed"] = passed
            result["exit_criterion"] = "candidate_heat_windows_field_health_and_matched_pressure"
        elif args.sha256 == FIXTURE_SHA256:
            pressure = trajectory_pressure.historical(packet)
            if args.native_root:
                check.need(trajectory_pressure.native(args.native_root, packet) == pressure,
                           "Native blade pressure differs from the recorded comparison")
        else:
            pressure = {"passed": None, "reason": "This heat fixture has no authenticated paired pressure measurements."}
        result["matched_blade_pressure"] = pressure
        if args.native_root:
            from ls89_mean_heat import trajectory_energy
            result["terminal_passage_heat"] = trajectory_energy.native(
                args.native_root, packet, sources if candidate is not None else None)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if passed else 1
    except (OSError, ArithmeticError, ValueError, EOFError, KeyError, IndexError, TypeError) as error:
        print(json.dumps({"control": CONTROL, "error": str(error)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
