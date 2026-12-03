"""Check Stage 35 station response after one update from each of two registered starting states."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
SINGLE = runpy.run_path(str(HERE / "check.py"))
RELATIVE_LIMITS = SINGLE["RELATIVE_LIMITS"]
ORIGINALS = {
    "early": ("early-original.csv", "3f5e74362fb2d3a33657e3298522102849a4259f081cb498ba1c52ca6159b138"),
    "mature": ("original.csv", SINGLE["ORIGINAL_SHA256"]),
}


def station(raw):
    row = SINGLE["station_row"](raw)
    mass, energy = SINGLE["mass_energy"](row)
    sides = {}
    for label, suffix in (("rotor", "Out_1[1]"), ("stator", "In_2[1]")):
        normal, tangent, pressure, density = (float(row[key + suffix]) for key in
                                               ("NormalVelocity", "TangentialVelocity", "Pressure", "Density"))
        if not all(math.isfinite(x) for x in (normal, tangent, pressure, density)) or not normal or density <= 0:
            raise ValueError("Invalid station velocity or density for momentum comparison")
        rate = mass[label]
        area = rate / density / normal
        sides[label] = (rate * normal + pressure * area, rate * tangent)

    momentum = {}
    for i, label in enumerate(("axial", "tangential")):
        rotor, stator = sides["rotor"][i], sides["stator"][i]
        scale = max(abs(rotor), abs(stator))
        gap = rotor - stator
        if not scale or not all(math.isfinite(x) for x in (rotor, stator, gap)):
            raise ValueError(f"Unresolved {label} momentum fraction")
        momentum[label] = abs(gap) / scale
    return {"mass_gap_kg_s": mass["signed_gap"], "mass_relative_gap": mass["relative_gap"],
            "energy_gap_W": energy["signed_gap"], "energy_relative_gap": energy["relative_gap"],
            "momentum_relative_gaps": momentum}


def assess(state, raw):
    filename, pin = ORIGINALS[state]
    original = (HERE / filename).read_bytes()
    if hashlib.sha256(original).hexdigest() != pin:
        raise ValueError(f"Registered {state} station input has changed")
    reference, candidate = station(original), station(raw)
    mass_change = abs(reference["mass_gap_kg_s"]) - abs(candidate["mass_gap_kg_s"])
    energy_change = abs(reference["energy_gap_W"]) - abs(candidate["energy_gap_W"])
    mass_inside = candidate["mass_relative_gap"] <= RELATIVE_LIMITS["mass"]
    energy_inside = candidate["energy_relative_gap"] <= RELATIVE_LIMITS["energy"]
    if state == "early":
        response = energy_change >= 1.0 and mass_inside and energy_inside
    else:
        response = energy_change >= 1.0 and mass_change >= 1e-6
    ceilings = {axis: SINGLE["momentum_regression_ceiling"](axis, gap)
                for axis, gap in reference["momentum_relative_gaps"].items()}
    guards = {axis: candidate["momentum_relative_gaps"][axis] <= ceiling for axis, ceiling in ceilings.items()}
    return {"original_sha256": pin, "candidate_sha256": hashlib.sha256(raw).hexdigest(),
            "original": reference, "candidate": candidate, "reduction_in_absolute_mass_gap_kg_s": mass_change,
            "reduction_in_absolute_energy_gap_W": energy_change, "mass_within_limit": mass_inside,
            "energy_within_limit": energy_inside, "resolved_station_response": response,
            "momentum_relative_ceilings": ceilings, "momentum_guards": guards,
            "passed": mass_inside and energy_inside and response and all(guards.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--early", type=Path, help="Early candidate run.csv")
    parser.add_argument("--mature", type=Path, help="Mature candidate run.csv")
    args = parser.parse_args()
    states = {}
    same_file = False
    if args.early and args.mature:
        try:
            same_file = args.early.samefile(args.mature)
        except OSError:
            pass  # Each state reports its own missing or unreadable file below.
    for state in ORIGINALS:
        path = getattr(args, state)
        try:
            if same_file:
                raise ValueError("One file was supplied for both starts; each needs its own native return")
            if path is None:
                raise ValueError(f"Missing --{state} candidate history")
            states[state] = {"assessed": True, **assess(state, path.read_bytes())}
        except (OSError, ValueError, UnicodeError, KeyError, csv.Error, ArithmeticError) as exc:
            states[state] = {"assessed": False, "reason": str(exc)}
    missing = [name for name, state in states.items() if not state["assessed"]]
    failed = [name for name, state in states.items() if state.get("passed") is False]
    passed = None if missing else not failed
    print(json.dumps({"scope": "One-update Stage 35 station comparisons only", "states": states,
                      "unassessed": ["Candidate solver and donor identity", "Independent full-field flux",
                                     "Absolute and relative temperature guards", "Cell residuals and physical wall laws"],
                      "relative_limits": RELATIVE_LIMITS, "passed": passed, "failed_states": failed, "unavailable_states": missing}, indent=2, allow_nan=False))
    return 2 if missing else int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
