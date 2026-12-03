"""Replay the public Rotor 37 matched-flow thermal check, or read a new native return."""

import argparse
import gzip
import hashlib
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE_SHA256 = "95d45a1e996374279d654158e5da1bdf8475379e67b2e5c54b020a6003fae0ce"
SCHEMA = "opengrid.rotor37.matched-thermal-native/1"
MESH = "50a26d7ef2db19f38a04e72e482bda72711ac616d7b16bcefe513336f80872f8"
RIG = {
    "outer": [1.2749792482932196, 1.2925389998819627],
    "middle": [1.2598648664085077, 1.2773614109637548],
}
EMPTY_MIDDLE = {(-7, 2.5), (-6, 2.5), (8, 2.5), (9, 2.5), (10, 2.5)}
MATCHED_FLOW_MIN_KG_S = 20.299
MATCHED_FLOW_MAX_KG_S = 20.321
MAX_FLOW_SPREAD_KG_S = 0.010
MASS_IMBALANCE_LIMIT = 0.0021


def flow_in_band(flow):
    return MATCHED_FLOW_MIN_KG_S <= flow <= MATCHED_FLOW_MAX_KG_S


def mass_balance_in_range(imbalance, limit=MASS_IMBALANCE_LIMIT):
    return 0 <= imbalance <= limit


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "missing scientific input SHA-256"
    )
    return value


def number(value):
    require(type(value) in (int, float) and math.isfinite(value), "invalid native numeric measurement")
    return value


def positive(value):
    require(number(value) > 0, "nonpositive physical input")
    return value


def baseline():
    fixture = (HERE / "public-native.json.gz").read_bytes()
    require(hashlib.sha256(fixture).hexdigest() == FIXTURE_SHA256, "bundled public data digest mismatch")
    return json.loads(gzip.decompress(fixture))


def snapshot(sample):
    index = sample["index"]
    require(type(index) is int and index >= 0, "invalid surface update index")
    digest(sample["surface_sha256"])
    mass = positive(sample["inlet"]["mass"])
    outlet = positive(sample["outlet"]["mass"])
    tin = positive(sample["inlet"]["T0_mass_sum"]) / mass
    pin = (positive(sample["inlet"]["P0_energy_sum"]) / mass) ** 3.5
    flow = 36 * mass * math.sqrt(tin / 288.2) * 101325 / pin
    balance = abs(36 * (mass - outlet) + 0.0505) / (36 * mass)
    stats = {band: [] for band in RIG}
    ratios = {}
    used = set()
    for group in sample["groups"]:
        band, width = group["station"], number(group["width_pct"])
        offset = number(group["offset_pct"]) * 5
        n = round(offset)
        key = (band, n, width)
        require(
            band in RIG
            and width in (2.5, 5)
            and abs(offset - n) < 1e-8
            and -10 <= n <= 10
            and key not in used,
            "duplicate or unregistered radial strip",
        )
        used.add(key)
        empty = band == "middle" and (n, width) in EMPTY_MIDDLE
        require(type(group["count"]) is int and group["count"] >= 0, "invalid native face count")
        if empty:
            require(
                group["count"] == 0
                and all(number(group[name]) == 0 for name in ("mass", "area", "mass_T0_sum", "area_T0_sum")),
                "data on a strip without coarse-mesh faces",
            )
            continue
        require(0 < group["count"] <= 8448, "missing occupied station strip")
        mass_ratio = positive(group["mass_T0_sum"]) / (positive(group["mass"]) * tin)
        area_ratio = positive(group["area_T0_sum"]) / (positive(group["area"]) * tin)
        stats[band].extend([mass_ratio, area_ratio])
        if n == 0:
            ratios[f"{band}_{width:g}"] = mass_ratio
    require(
        len(stats["outer"]) == 84 and len(stats["middle"]) == 74 and len(ratios) == 4,
        "incomplete native radial or weighting coverage",
    )
    field = sample["field_health"]
    expected_field = index % 160 == 0
    if field is not None:
        digest(field["restart_sha256"])
        require(field["points"] == 1848447, "unexpected full-field point count")
        tfloor, tmax = number(field["minimum_temperature_K"]), number(field["maximum_temperature_K"])
        require(tfloor <= tmax, "invalid native temperature range")
        field_balance = number(field["leak_adjusted_balance"])
        require(
            field_balance >= 0 and abs(field_balance - balance) < 2e-6,
            "conserved and surface mass balances disagree",
        )
        healthy_field = (
            tfloor >= 100
            and tmax < 1000
            and number(field["minimum_density_kg_m3"]) > 0
            and mass_balance_in_range(field_balance)
        )
    else:
        require(not expected_field, "missing numbered full-field health")
        healthy_field = None
    return {
        "index": index,
        "flow": flow,
        "balance": balance,
        "ratios": ratios,
        "bounds": {b: [min(v), max(v)] for b, v in stats.items()},
        "healthy_field": healthy_field,
        "surface_sha256": sample["surface_sha256"],
    }


def compare(bounds, band):
    lo, hi = RIG[band]
    if all(x[0] > hi for x in bounds):
        return "hotter"
    if all(x[1] < lo for x in bounds):
        return "colder"
    if all(x[0] <= hi and x[1] >= lo for x in bounds):
        return "overlaps"
    return "inconsistent"


def spread(values):
    return max(values) - min(values)


def evaluate(bundle):
    require(bundle["schema"] == SCHEMA, "unsupported native return")
    identity = bundle["identity"]
    require(
        identity["mesh_sha256"] == MESH
        and identity["fixed_pressure_Pa"] == 138805.228
        and identity["ranks"] == 8
        and len(set(identity["rank_pids"].values())) == 8,
        "wrong mesh, applied pressure or rank roster",
    )
    for key in (
        "elf_sha256",
        "donor_sha256",
        "deck_sha256",
        "case_row_sha256",
        "hub_profile_sha256",
        "release_sha256",
        "registration_sha256",
    ):
        digest(identity[key])
    sources = bundle["sources"]
    for name in (
        "issue.json",
        "rank-start.json",
        "guest.json",
        "exit.json",
        "peak/history.csv",
        "peak/step.cfg",
        "single-pass.json",
        "pressure-response.json",
    ):
        digest(sources[name])
    require(sources["peak/step.cfg"] == identity["deck_sha256"], "inconsistent executed deck")
    pressure = [positive(v) for v in bundle["pressure_first25_pa"]]
    require(len(pressure) == 25, "missing signed 25-row outlet response")
    native = [positive(v) for v in bundle["history_inlet_kg_s"]]
    require(25 <= len(native) <= 321, "incomplete or excessive native trajectory")
    end = len(native) - 1
    samples = [snapshot(x) for x in bundle["checkpoints"]]
    wanted = sorted(set(range(40, end + 1, 40)) | {end})
    require(
        [s["index"] for s in samples] == wanted and bundle["terminal"]["index"] == end,
        "missing numbered or terminal surface",
    )
    require(samples[-1]["healthy_field"] is not None, "missing conserved terminal field")
    final_field = bundle["checkpoints"][-1]["field_health"]
    require(
        bundle["terminal"]["restart_sha256"] == final_field["restart_sha256"]
        and bundle["terminal"]["health"] == final_field,
        "inconsistent terminal full-field custody",
    )
    regular = [s for s in samples if s["index"] % 40 == 0]
    result = {
        "status": "condition-unresolved",
        "reasons": [],
        "checkpoints": samples,
        "windows": [],
        "decision_indices": [],
        "rig_bounds": RIG,
        "mass_imbalance_limit": MASS_IMBALANCE_LIMIT,
        "thermal_comparison": {},
        "score": None,
    }
    if min(pressure[20:25]) <= 138441.8858:
        result["reasons"].append("The prescribed increase did not clear the signed 25-row pressure test.")
        return result
    selected = None
    matched = False
    for i in range(2, len(regular)):
        trio = regular[i - 2 : i + 1]
        start, stop = trio[0]["index"], trio[-1]["index"]
        flows = [s["flow"] for s in trio]
        flow_change = spread(flows)
        native_change = spread(native[start : stop + 1])
        thermal_change = max(spread([s["ratios"][k] for s in trio]) for k in trio[0]["ratios"])
        healthy = all(mass_balance_in_range(s["balance"]) and s["healthy_field"] is not False for s in trio)
        stable = (healthy and flow_change <= MAX_FLOW_SPREAD_KG_S
                  and native_change <= MAX_FLOW_SPREAD_KG_S and thermal_change <= 0.001)
        matched = all(flow_in_band(v) for v in flows)
        same_side = max(flows) < MATCHED_FLOW_MIN_KG_S or min(flows) > MATCHED_FLOW_MAX_KG_S
        result["windows"].append(
            {
                "indices": [start, stop],
                "corrected_flow_change": flow_change,
                "native_inlet_change": native_change,
                "max_strip_change": thermal_change,
                "healthy": healthy,
                "stable": stable,
                "in_band": matched,
            }
        )
        if stable and (matched or same_side):
            selected = trio
            break
    if selected is None or not matched:
        result["reasons"].append(
            f"No first steady window within {MATCHED_FLOW_MIN_KG_S:.3f}–{MATCHED_FLOW_MAX_KG_S:.3f} kg/s."
        )
        return result
    stop = selected[-1]["index"]
    if stop < 320:
        request = bundle["decision_request"]
        require(
            request is not None
            and request["reason"] == "direct-nominal-flow"
            and request["inner"] == stop
            and request["surface_sha256"] == selected[-1]["surface_sha256"]
            and end > stop,
            "native stop differs from first qualifying matched window",
        )
    else:
        require(bundle["decision_request"] is None and end == 320, "unexpected natural-stop custody")
    observations = selected + ([samples[-1]] if end != stop else [])
    if (
        not samples[-1]["healthy_field"]
        or not mass_balance_in_range(samples[-1]["balance"])
        or not flow_in_band(samples[-1]["flow"])
        or spread([s["flow"] for s in observations]) > MAX_FLOW_SPREAD_KG_S
        or any(spread([s["ratios"][k] for s in observations]) > 0.001 for k in selected[0]["ratios"])
    ):
        result["reasons"].append("The final native field did not confirm the healthy matched window.")
        return result
    result["decision_indices"] = [s["index"] for s in observations]
    contrasts = {b: compare([s["bounds"][b] for s in observations], b) for b in RIG}
    result["thermal_comparison"] = contrasts
    if any(c in ("hotter", "colder") for c in contrasts.values()):
        result.update(
            status="thermal-mismatch",
            reasons=[
                f"{b} is consistently {v} than the rig envelope."
                for b, v in contrasts.items()
                if v in ("hotter", "colder")
            ],
        )
    elif all(c == "overlaps" for c in contrasts.values()):
        result.update(
            status="thermal-agreement",
            reasons=["Both station ranges overlap the rig bounds at every matched observation."],
        )
    else:
        result.update(
            status="thermal-unresolved", reasons=["The time-separated thermal comparisons disagree."]
        )
    return result


def assess(bundle):
    try:
        return evaluate(bundle)
    except (KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError(f"incomplete or invalid native measurements: {error}") from error


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--short-stress", action="store_true", help="replay the registered three-update QCR comparison")
    cli.add_argument("--candidate-run", type=Path, help="directory with actual native return and receipts")
    cli.add_argument("--elf-sha256", help="independently known candidate executable identity")
    args = cli.parse_args()
    if (args.candidate_run is None) != (args.elf_sha256 is None):
        cli.error("--candidate-run and --elf-sha256 are required together")
    if args.short_stress and args.candidate_run is not None:
        cli.error("--short-stress reads the fixed public three-update comparison")
    try:
        if args.short_stress:
            import runpy

            replay = runpy.run_path(str(HERE / "short_stress.py"))["replay"]
            code, result = replay()
            print(json.dumps(result, allow_nan=False))
            return code
        if args.candidate_run is None:
            data = baseline()
        else:
            digest(args.elf_sha256)
            spec = importlib.util.spec_from_file_location("matched_native_extract", HERE / "extract.py")
            reader = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(reader)
            data = reader.extract(args.candidate_run.resolve(), expected_elf=args.elf_sha256)
        result = assess(data)
        if args.candidate_run is not None:
            output = {"peak/history.csv": data["sources"]["peak/history.csv"]}
            for sample in data["checkpoints"]:
                index = sample["index"]
                output[f"surface-{index}"] = sample["surface_sha256"]
                if sample.get("field_health"):
                    output[f"restart-{index}"] = sample["field_health"]["restart_sha256"]
            result["native_output_sha256"] = output
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        print(json.dumps({"status": "invalid-input", "reasons": [str(error)], "score": None}))
        return 2
    print(json.dumps(result, allow_nan=False))
    return {"thermal-agreement": 0, "thermal-mismatch": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
