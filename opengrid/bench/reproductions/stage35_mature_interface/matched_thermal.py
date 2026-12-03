"""Reassess the verified two-zone native return from a one-update Stage 35 receiver trial."""

import hashlib
import json
import math
import re
from decimal import Decimal


FLOOR = Decimal("100")
HEALTHY_COOLING = Decimal("0.001")
COLD_COOLING = Decimal("1e-8")
NATIVE_PRODUCTS = ("run.csv", "history_0.csv", "history_1.csv", "surface_flow_0.dat",
                   "surface_flow_1.dat", "restart_0.dat", "restart_1.dat")
DIRECTIONAL_CHECKS = {"mass_and_energy_toward_zero_by_resolution", "physical_signed_confirmation",
                      "axial_and_tangential_not_worse", "all_temperature_controls", "changed_stator"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "Invalid SHA-256")
    return value


def number(value):
    require(type(value) in (int, Decimal) and math.isfinite(float(value)), "Expected a finite native number")
    return Decimal(value)


def vector(values, size):
    require(isinstance(values, list) and len(values) == size, "Incomplete native measurement vector")
    return [number(value) for value in values]


def native_zone(row):
    points, cold = row["points"], row["cold_K"]
    require(type(points) is int and points > 0 and isinstance(cold, dict), "Invalid native zone roster")
    minimum = number(row["min_K"])
    wall = number(row["intersection_min_K"])
    vector(row["physical"], 2)
    require(0 < minimum <= wall + COLD_COOLING and wall > 0, "Invalid whole-zone or wall minimum")
    for key, temperature in cold.items():
        require(isinstance(key, str) and re.fullmatch(r"0|[1-9][0-9]*", key) and int(key) < points,
                "Cold node ID outside the native zone")
        require(0 < number(temperature) < FLOOR, "Cold node outside the sub-100 K roster")
    require((minimum >= FLOOR and not cold) or (cold and minimum == min(cold.values())),
            "Whole-zone minimum disagrees with the cold-node roster")
    return points, minimum, wall, cold


def minimum_guard(before, after):
    healthy = min(before, after) >= FLOOR
    allowance = HEALTHY_COOLING if healthy else COLD_COOLING
    return {"stock_K": float(before), "candidate_K": float(after), "change_K": float(after - before),
            "allowance_K": float(allowance),
            "passed": after >= before - allowance and (before < FLOOR or after >= FLOOR)}


def compare_zone(stock, candidate):
    n, old_min, old_wall, old_cold = native_zone(stock)
    m, new_min, new_wall, new_cold = native_zone(candidate)
    require(n == m, "Stock and candidate zone point counts differ")
    whole, wall = minimum_guard(old_min, new_min), minimum_guard(old_wall, new_wall)
    new_ids = sorted(int(key) for key in new_cold.keys() - old_cold.keys())
    cooled = sorted(int(key) for key in new_cold.keys() & old_cold.keys()
                    if new_cold[key] < old_cold[key] - COLD_COOLING)
    return {"points": n, "whole_zone": whole, "matched_wall": wall,
            "cold_stock": len(old_cold), "cold_candidate": len(new_cold),
            "new_cold_ids": new_ids, "further_cooled_cold_ids": cooled,
            "passed": whole["passed"] and wall["passed"] and not new_ids and not cooled}


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate field or native point ID in the independent report")
    return result


def compare(raw, expected_sha, stock_raw, candidate_raw, stock_station, candidate_station):
    require(hashlib.sha256(raw).hexdigest() == sha(expected_sha), "Independent comparison SHA-256 mismatch")
    report = json.loads(raw, parse_float=Decimal, object_pairs_hook=unique_fields)
    sha(report["epoch"])
    sha(report["owner_receipt_sha256"])
    require(report["original_owner_issued_receipt"] is True, "Missing native owner receipt")
    roles = (("stock", "source_seven_stock_sha256", stock_raw, stock_station),
             ("candidate", "all_output_sha256", candidate_raw, candidate_station))
    for name, field, history, station in roles:
        hashes = report[field]
        for product in NATIVE_PRODUCTS:
            sha(hashes[product])
        require(hashes["run.csv"] == hashlib.sha256(history).hexdigest(), f"Wrong native run.csv for {field}")
        gaps = vector(report[f"{name}_station_mass_axial_tangential_energy"], 4)
        fractions = vector(report[f"{name}_signed_relative_fraction"], 4)
        vector(report[f"{name}_physical"], 2)
        for i, key in ((0, "mass_kg_s"), (3, "enthalpy_flow_W")):
            require(math.isclose(gaps[i], station[key]["signed_gap"], rel_tol=1e-12, abs_tol=1e-12)
                    and math.isclose(abs(fractions[i]), station[key]["relative_gap"], rel_tol=1e-12, abs_tol=1e-15),
                    "Independent station measurement disagrees with its native row")
    vector(report["physical_change"], 2)

    original = report["decision"]
    require(isinstance(original, dict) and DIRECTIONAL_CHECKS <= original.keys()
            and all(type(v) is bool for v in original.values()), "Incomplete native directional gates")
    require(report["directional_pass"] is all(original.values()), "Inconsistent original directional verdict")
    stock, candidate = report["stock_thermal"], report["candidate_thermal"]
    require(isinstance(stock, list) and isinstance(candidate, list) and len(stock) == len(candidate) == 2,
            "Expected one native row per zone in both runs")
    zones = {zone: compare_zone(before, after) for zone, before, after
             in zip(("rotor", "stator"), stock, candidate, strict=True)}
    source, output = report["source_seven_stock_sha256"], report["all_output_sha256"]
    for index in (0, 1):
        key = f"restart_{index}.dat"
        if source[key] == output[key]:
            require(stock[index] == candidate[index], "Identical restart produced contradictory field measurements")
    volume = report["stator_volume"]
    require(type(volume["points"]) is int and volume["points"] == zones["stator"]["points"]
            and type(volume["changed"]) is int and 0 <= volume["changed"] <= volume["points"],
            "Invalid or mismatched stator field roster")
    require(original["changed_stator"] == (volume["changed"] > 0), "Stator response disagrees with native fields")
    installed = report["installed"]
    require(type(installed["mass_energy_reversals"]) is int and installed["mass_energy_reversals"] >= 0,
            "Missing installed flux direction counts")
    limits = [Decimal(v) for v in ("1e-10", "1e-7", "1e-7", "1e-7", "1e-5", "1e-8")]
    closure = [abs(v) < bound for v, bound in zip(vector(installed["after_sum"], 6), limits, strict=True)]
    checks = dict(original, all_temperature_controls=all(row["passed"] for row in zones.values()))
    checks["no_native_flux_reversal"] = installed["mass_energy_reversals"] == 0
    checks["installed_residual_closure"] = all(closure)
    checks["protected_rotor_products_unchanged"] = all(source[name] == output[name]
                                                      for name in ("restart_0.dat", "surface_flow_0.dat", "history_0.csv"))
    return {"scope": "Stage 35 matched one-update receiver comparison", "comparison_sha256": expected_sha,
            "native_output_sha256": {name: output[name] for name in NATIVE_PRODUCTS},
            "historical_directional_pass": report["directional_pass"], "directional_checks": checks,
            "directional_pass": all(checks.values()), "zones": zones, "candidate_station": candidate_station,
            "absolute_100K_floor_passed": {name: row["cold_candidate"] == 0 for name, row in zones.items()},
            "production_eligibility_assessed": False, "passed": all(checks.values()) and candidate_station["passed"]}
