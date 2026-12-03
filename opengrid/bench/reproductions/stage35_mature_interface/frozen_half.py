"""Replay the registered Stage 35 half-target station checks on two frozen gas matrices per start."""

import hashlib
import json
import math
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
SINGLE = runpy.run_path(str(HERE / "check.py"))
RELATIVE_LIMITS = SINGLE["RELATIVE_LIMITS"]
FIXTURE_SHA256 = "dfd7f668bb6d0f68b39b56d90c18c735ace3eba4b4fdc7af4bef4435a622c936"


def assess(sides, original, startup):
    rotor, stator = sides["rotor_out"], sides["stator_in"]
    if len(rotor) != 6 or len(stator) != 6 or not all(map(math.isfinite, [*rotor, *stator])):
        raise ValueError("Expected two finite six-component physical station vectors")
    if min(rotor[0], stator[0], rotor[4], stator[4]) <= 0:
        raise ValueError("Expected positive full-annulus mass and enthalpy transport")
    gaps = [r - s for r, s in zip(rotor, stator)]
    scales = [max(abs(r), abs(s)) for r, s in zip(rotor, stator)]
    if min(scales) == 0:
        raise ValueError("Undefined station gap fraction")
    fractions = [gap / scale for gap, scale in zip(gaps, scales)]
    guards = {"mass": abs(fractions[0]) <= RELATIVE_LIMITS["mass"], "energy": abs(fractions[4]) <= RELATIVE_LIMITS["energy"]}
    for index, axis in ((1, "axial"), (2, "tangential")):
        ceiling = SINGLE["momentum_regression_ceiling"](axis, original[axis + "_fraction"])
        guards[axis] = abs(fractions[index]) <= ceiling
    recovery = abs(original["power_gap_W"]) - abs(gaps[4])
    if startup:
        guards["recovered_1_W"] = recovery >= 1.0
    return {"signed_gaps": gaps, "signed_relative_gaps": fractions,
            "reduction_in_absolute_energy_gap_W": recovery, "guards": guards, "passed": all(guards.values())}


def replay(path=HERE / "frozen-half-target.json"):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Frozen station fixture has changed")
    data = json.loads(raw)
    states = {}
    for state in ("mature", "startup"):
        source = data[state]
        modes = {mode: assess(source["signed_station_vectors"][mode], source["matched_original_50"],
                              startup=state == "startup") for mode in ("initial_k", "predictor_k")}
        states[state] = {"attempt": source["attempt"], "registration_sha256": source["registration_sha256"],
                         "modes": modes, "passed": all(result["passed"] for result in modes.values())}
    return {"scope": "Stage 35 fixed half target, frozen gas station measurements only",
            "component_order": data["component_order"], "relative_limits": RELATIVE_LIMITS, "states": states,
            "both_starts_passed": all(result["passed"] for result in states.values()),
            "coupled_validation_assessed": False}


def main():
    try:
        result = replay()
    except (OSError, ValueError) as exc:
        print(json.dumps({"assessed": False, "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["both_starts_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
