"""Outlet-pressure support in a completed SU2 search journal, for study reporting only."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _read(path):
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def _support(steps, target, tolerance, passages):
    """Only successful, settled and unstalled visits can support either endpoint."""
    bounds = {}
    hits = []
    band = target * tolerance
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or type(step.get("code")) is not int or step["code"] != 0:
            continue
        if step.get("settled") is not True or step.get("stalled") is not False:
            continue
        pressure, flow, drift = (step.get(k) for k in ("p", "mass_flow", "drift"))
        if not all(_finite(x) for x in (pressure, flow, drift)) or min(pressure, flow) <= 0 or drift < 0:
            continue
        if abs(flow - target) <= band:
            hits.append(index)
        low, high = bounds.get(pressure, (math.inf, -math.inf))
        bounds[pressure] = min(low, flow - drift), max(high, flow + drift)

    # All repeated visits at an endpoint must agree, including their measured drift.
    # The closest preceding above-band pressure gives the tightest pair for each low-flow point.
    preceding = None
    best = None
    for pressure, (low, high) in sorted(bounds.items()):
        if low > target + band:
            preceding = pressure
        elif high < target - band and preceding is not None:
            candidate = (pressure - preceding, preceding, pressure)
            if best is None or candidate < best:
                best = candidate
    bracket = None
    if best is not None:
        _, lower, higher = best
        bracket = {"lower_pressure_pa": lower, "higher_pressure_pa": higher,
                   "low_pressure_min_flow_minus_drift_kg_s": bounds[lower][0] * passages,
                   "high_pressure_max_flow_plus_drift_kg_s": bounds[higher][1] * passages}
    return {"in_band_step_indices": hits, "settled_distinct_pressures": len(bounds), "pressure_bracket": bracket}


def observation(level: Path, case: str, run: dict, requested_flow, requested_tolerance) -> dict:
    """Join the returned journal to the issued controls before interpreting a fresh or cached result."""
    try:
        done, done_sha = _read(level / case / "done.json")
        result_hashes = run.get("result_hashes")
        if not isinstance(result_hashes, dict) or done_sha != result_hashes.get("done.json"):
            raise ValueError("journal identity is missing or differs from the returned result")
        issued, cases_sha = _read(level / "cases.json")
        matching = [c for c in issued["cases"] if c["dir"] == case]
        # A later mixed batch can overwrite cases.json and mark a cached case run=false.
        if len(matching) != 1 or matching[0].get("run") is not True:
            raise ValueError("original issued search controls are unavailable")
        issued_case = matching[0]
        if issued_case.get("fixed") is not None or issued_case.get("p_out") is not None:
            raise ValueError("issued case had a prescribed outlet pressure")
        target, tolerance = issued_case["target"], issued_case["tolerance"]
        mesh, mesh_sha = _read(level / "mesh.json")
        kind = mesh["passage"]
        if kind == "stage":
            passages = mesh["zones"][0]["blade_count"]
        elif kind == "rotor":
            passages = mesh["blade_count"]
        else:
            raise ValueError("mesh lacks a rotating passage with a known annulus flow scale")
        if type(passages) is not int or passages <= 0 or not all(_finite(x) and x > 0 for x in (target, tolerance)):
            raise ValueError("invalid passage count or issued search controls")
        if not _finite(requested_flow) or requested_flow / passages != target or float(requested_tolerance) != tolerance:
            raise ValueError("current flow target or tolerance differs from the issued controls")
        steps = done["steps"]
        if not isinstance(steps, list):
            raise TypeError("search steps are unavailable")
        pressure = done.get("outlet_pressure")
        return {"status": "observed", "target_kg_s": target * passages, "tolerance_fraction": tolerance,
                "recorded_outlet_pressure_pa": pressure if _finite(pressure) and pressure > 0 else None,
                "input_sha256": {"cases.json": cases_sha, "mesh.json": mesh_sha, "done.json": done_sha},
                "control_source": "Co-located issued cases.json row marked run and first-row blade count from mesh.json. "
                                  "The adapter's result hash independently identifies only done.json.",
                **_support(steps, target, tolerance, passages)}
    except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        return {"status": "unknown", "reason": str(exc)}


def describe(observed: dict) -> str:
    if observed["status"] == "unknown":
        return f"pressure search unknown ({observed['reason']})"
    hits = observed["in_band_step_indices"]
    count = observed["settled_distinct_pressures"]
    pair = observed["pressure_bracket"]
    bracket = (f"Measured pressure bracket {pair['lower_pressure_pa']:.9g} to {pair['higher_pressure_pa']:.9g} Pa including flow drift."
               if pair else "No pressure bracket observed after allowing for flow drift.")
    pressure = observed["recorded_outlet_pressure_pa"]
    outlet = f", recorded outlet {pressure:.9g} Pa" if pressure is not None else ""
    return (f"Flow target {observed['target_kg_s']:.7g} kg/s ±{100 * observed['tolerance_fraction']:.4g}%. "
            f"In-band steps (zero-based) {hits}. {count} distinct settled {'pressure' if count == 1 else 'pressures'}{outlet}. "
            f"{bracket}")
