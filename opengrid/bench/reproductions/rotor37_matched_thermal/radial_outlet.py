"""Replay one Rotor 37 outlet-pressure intervention from its public, paired station readings."""
import argparse
import gzip
import hashlib
import json
import math
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
THERMAL = runpy.run_path(str(HERE / "reproduce.py"))
RIG = THERMAL["RIG"]
EMPTY_MIDDLE = THERMAL["EMPTY_MIDDLE"]
require = THERMAL["require"]
positive = THERMAL["positive"]
mass_balance_in_range = THERMAL["mass_balance_in_range"]
MASS_IMBALANCE_LIMIT = THERMAL["MASS_IMBALANCE_LIMIT"]
FIXTURE = HERE / "public-radial-outlet.json.gz"
FIXTURE_SHA256 = "a9382e64acc1ad6180776957c16a318a27557aacd9a9143265b055b2a910320c"
TRAJECTORY = HERE / "public-outlet-trajectory.json.gz"
TRAJECTORY_SHA256 = "3aceffc2bed54548e65b3ce2413b72aaa9f06274e13124f9fa45b764e76ee7db"
RATIO_RESOLUTION = 4e-6
PRESCRIBED_LEAK = 0.050500
# The original signed #153/#154 stop used these flow and imbalance limits.
TRAJECTORY_ORIGINAL_MASS_LIMIT = 0.002
TRAJECTORY_ORIGINAL_FLOW_RANGE = (20.300, 20.320)
CURRENT_FLOW_RANGE = (THERMAL["MATCHED_FLOW_MIN_KG_S"], THERMAL["MATCHED_FLOW_MAX_KG_S"])


def load_packet(path=FIXTURE, expected_sha256=FIXTURE_SHA256):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, "archived station packet digest mismatch")
    return json.loads(gzip.decompress(raw))


def operating_point(arm, update=1):
    inlet = positive(arm["inlet_mass_kg_s"])
    outlet = positive(arm["outlet_mass_kg_s"])
    inlet_t0 = positive(arm["inlet_T0_K"])
    corrected = inlet * math.sqrt(inlet_t0 / 288.2) * 101325 / positive(arm["inlet_P0_Pa"])
    balance = abs(inlet + positive(arm["actual_leak_kg_s"]) - outlet) / inlet
    prescribed_balance = abs(inlet + PRESCRIBED_LEAK - outlet) / inlet
    low, high = map(positive, arm["temperature_range_K"])
    error = THERMAL["number"](arm["field_surface_ratio_error"])
    require(arm["native_ranks"] == 8 and arm["inner_iter"] == update - 1 and arm["field_points"] == 1848447,
            "wrong native update, rank count or field size")
    require(arm["station_faces"] == [8448, 8448] and 0 <= error <= 1e-6, "unverified station readback")
    return {
        "corrected_inlet_kg_s": corrected,
        "inlet_outlet_mass_kg_s": [inlet, outlet],
        "actual_hub_leak_kg_s": arm["actual_leak_kg_s"],
        "signed_inlet_plus_leak_minus_outlet_kg_s": inlet + arm["actual_leak_kg_s"] - outlet,
        "mass_imbalance_measured_leak": balance,
        "mass_imbalance_prescribed_leak": prescribed_balance,
        "inlet_total_temperature_K": inlet_t0,
        "outlet_total_temperature_K": positive(arm["outlet_T0_K"]),
        "outlet_static_pressure_Pa": positive(arm["outlet_static_Pa"]),
        "whole_field_temperature_K": [low, high],
        "maximum_field_surface_ratio_difference": error,
        "flow_in_band": THERMAL["flow_in_band"](corrected),
        "mass_imbalance_limit": MASS_IMBALANCE_LIMIT,
        "balance_pass": mass_balance_in_range(balance) and mass_balance_in_range(prescribed_balance),
        "field_health_pass": 100 <= low <= high < 1000,
    }


def direction(delta):
    if delta < -RATIO_RESOLUTION:
        return "cooler"
    if delta > RATIO_RESOLUTION:
        return "warmer"
    return "unresolved"


def paired_bands(pairs, operating, include_pairs):
    expected = {f"{band}/{shift}/{width:g}/{weight}" for band in RIG for shift in range(-10, 11)
                for width in (2.5, 5.) for weight in ("mass", "area")}
    require(set(pairs) == expected, "incomplete or unexpected strip selectors")
    stock_t0 = operating["stock"]["inlet_total_temperature_K"]
    radial_t0 = operating["radial"]["inlet_total_temperature_K"]
    readings = {}
    bands = {}
    for band, rig in RIG.items():
        original, candidate, differences, kelvin, unavailable = [], [], [], [], []
        counts = dict(cooler=0, warmer=0, unresolved=0)
        for key, row in pairs.items():
            label, shift, width, _ = key.split("/")
            if label != band:
                continue
            empty = band == "middle" and (int(shift), float(width)) in EMPTY_MIDDLE
            require((row is None) == empty, f"changed physical support for {key}")
            if empty:
                readings[key] = None
                unavailable.append(key)
                continue
            faces, stock, radial = row
            require(type(faces) is int and faces > 0, f"invalid shared face count for {key}")
            original.append(positive(stock))
            candidate.append(positive(radial))
            change = radial - stock
            delta_t = radial * radial_t0 - stock * stock_t0
            counts[direction(change)] += 1
            differences.append(change)
            kelvin.append(delta_t)
            if include_pairs:
                readings[key] = {"faces": faces, "stock_ratio": stock, "radial_ratio": radial,
                                 "change_ratio": change, "change_K": delta_t}
        interval = [min(candidate), max(candidate)]
        bands[band] = {
            "valid": len(candidate), "unsupported": sorted(unavailable), "paired_direction": counts,
            "stock_inside": sum(rig[0] <= ratio <= rig[1] for ratio in original),
            "radial_inside": sum(rig[0] <= ratio <= rig[1] for ratio in candidate),
            "stock_experiment": THERMAL["compare"]([[min(original), max(original)]], band),
            "stock_ratio_range": [min(original), max(original)], "radial_ratio_range": interval,
            "change_ratio": [min(differences), max(differences)], "change_K": [min(kelvin), max(kelvin)],
            "experimental_ratio_range": rig, "radial_experiment": THERMAL["compare"]([interval], band),
            "closest_gap_K": max(0, interval[0] - rig[1], rig[0] - interval[1]) * radial_t0,
        }
    return bands, readings


def evaluate(data, include_pairs=False):
    require(data["schema"] == "opengrid.rotor37.radial-outlet-pair/1" and data["rig_interval"] == RIG,
            "wrong study or experimental intervals")
    require(set(data["arms"]) == {"stock", "radial"}, "missing arm")
    operating = {role: operating_point(arm) for role, arm in data["arms"].items()}
    bands, readings = paired_bands(data["pairs"], operating, include_pairs)

    controls_pass = all(arm["flow_in_band"] and arm["balance_pass"] and arm["field_health_pass"]
                        for arm in operating.values())
    if not controls_pass:
        status, code = "operating-controls-unresolved", 2
    elif any(b["radial_experiment"] != "overlaps" for b in bands.values()):
        status, code = "single-update-thermal-mismatch", 1
    else:
        status, code = "single-update-intervals-overlap", 0
    result = {"status": status, "updates_per_arm": 1, "paired_ratio_resolution": RATIO_RESOLUTION,
              "bands": bands, "operating_points": operating, "steady_window_verified": False, "score": None}
    if include_pairs:
        result["all_definitions"] = readings
    return code, result


def trajectory_issues(point, raw, native_flow, flow_range=CURRENT_FLOW_RANGE, mass_limit=MASS_IMBALANCE_LIMIT):
    reasons = []
    low, high = flow_range
    if not low <= point["corrected_inlet_kg_s"] <= high:
        reasons.append(f"corrected inlet outside {low:.3f}–{high:.3f} kg/s")
    if not mass_balance_in_range(point["mass_imbalance_prescribed_leak"], mass_limit):
        reasons.append(f"prescribed-leak mass imbalance above {mass_limit:.2%}")
    if not mass_balance_in_range(point["mass_imbalance_measured_leak"], mass_limit):
        reasons.append(f"measured leak-inclusive imbalance above {mass_limit:.2%}")
    if not point["field_health_pass"] or THERMAL["number"](raw["minimum_density"]) <= 0:
        reasons.append("unhealthy whole-volume gas")
    if max(native_flow) - min(native_flow) > THERMAL["MAX_FLOW_SPREAD_KG_S"]:
        reasons.append("native inlet width above 0.010 kg/s")
    return reasons


def evaluate_trajectory(data, include_pairs=False):
    require(data["schema"] == "opengrid.rotor37.radial-outlet-trajectory/1" and data["rig_interval"] == RIG,
            "wrong trajectory or experimental intervals")
    phases = (6, 11, 16)
    runs = data["runs"]
    require(set(runs) == {"stock", "radial"} and set(data["phases"]) == {str(u) for u in phases},
            "incomplete matched trajectory")
    for role, terminal, attempt in (("stock", 20, 153), ("radial", 16, 154)):
        run = runs[role]
        require(run["enrollment"]["attempt"] == attempt and run["total_updates"] == terminal
                and len(run["native_inlet_kg_s"]) == terminal and run["native_rc"] == 0
                and run["ranks"] == 8 and run["native_stop"] is None
                and run["prefix_max_scaled_differences"] == [0, 0, 0], "unmatched original trajectory")
        for flow in run["native_inlet_kg_s"]:
            positive(flow)
    observations = {}
    eligible = []
    stop = None
    prior_contact = False
    for u in phases:
        sample = data["phases"][str(u)]
        require(set(sample["arms"]) == set(runs), "missing paired arm")
        op = {role: operating_point(raw, u) for role, raw in sample["arms"].items()}
        bands, readings = paired_bands(sample["pairs"], op, include_pairs)
        issues = {}
        for role, raw in sample["arms"].items():
            issues[role] = trajectory_issues(op[role], raw, runs[role]["native_inlet_kg_s"][:u])
            if bands["middle"][role + "_experiment"] != "overlaps":
                issues[role].append("protected middle lost original rig interval")
        flow_split = op["radial"]["corrected_inlet_kg_s"] - op["stock"]["corrected_inlet_kg_s"]
        if abs(flow_split) > 0.010:
            issues["radial"].append("paired corrected flow split above 0.010 kg/s")
        accepted = stop is None and not any(issues.values())
        outer = bands["outer"]
        contact = (accepted and outer["radial_experiment"] == "overlaps"
                   and outer["stock_experiment"] != "overlaps" and outer["paired_direction"]["cooler"] == outer["valid"])
        if accepted:
            eligible.append(u)
        if stop is None and any(issues.values()):
            stop = {"update": u, "status": "physical-control-failed", "reasons": issues}
        elif stop is None and contact and prior_contact:
            stop = {"update": u, "status": "two-consecutive-matched-casing-contacts"}
        prior_contact = contact
        obs = {"eligible": accepted, "bands": bands, "operating_points": op, "issues": issues,
               "casing_contact": contact, "corrected_flow_difference_kg_s": flow_split}
        if include_pairs:
            obs["all_definitions"] = readings
        observations[str(u)] = obs

    control = operating_point(data["stock_u20"], 20)
    stock_checks = control, data["stock_u20"], runs["stock"]["native_inlet_kg_s"]
    stock_issues = trajectory_issues(*stock_checks)
    original_issues = trajectory_issues(
        *stock_checks, flow_range=TRAJECTORY_ORIGINAL_FLOW_RANGE, mass_limit=TRAJECTORY_ORIGINAL_MASS_LIMIT
    )
    stock_flow = control["corrected_inlet_kg_s"]
    status = stop["status"] if stop else ("single-provisional-casing-contact" if prior_contact else "no-sustained-casing-contact")
    return (0 if status == "two-consecutive-matched-casing-contacts" else 1), {
        "status": status, "eligible_updates": eligible, "scientific_stop": stop, "observations": observations,
        "terminal_casing_gap_K": observations["16"]["bands"]["outer"]["closest_gap_K"],
        "native_radial_updates_completed": runs["radial"]["total_updates"], "paired_ratio_resolution": RATIO_RESOLUTION,
        "original_inlet_range_kg_s": list(TRAJECTORY_ORIGINAL_FLOW_RANGE),
        "original_mass_imbalance_limit": TRAJECTORY_ORIGINAL_MASS_LIMIT,
        "independent_stock_U20": {
            "operating_point": control, "issues": stock_issues, "radial_observation": None,
            "original_issues": original_issues, "eligible_under_current_limits": not stock_issues,
            "current_inlet_range_kg_s": list(CURRENT_FLOW_RANGE),
            "within_current_inlet_range": THERMAL["flow_in_band"](stock_flow),
        },
        "steady_window_verified": False, "score": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", action="store_true", help="also print every supported and empty selector")
    parser.add_argument("--trajectory", action="store_true", help="replay the matched U6, U11 and U16 observations")
    args = parser.parse_args()
    try:
        if args.trajectory:
            code, result = evaluate_trajectory(load_packet(TRAJECTORY, TRAJECTORY_SHA256), args.pairs)
        else:
            code, result = evaluate(load_packet(), args.pairs)
    except (OSError, ValueError, TypeError, KeyError, EOFError, OverflowError) as error:
        code, result = 2, {"status": "invalid-input", "reason": str(error), "score": None}
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
