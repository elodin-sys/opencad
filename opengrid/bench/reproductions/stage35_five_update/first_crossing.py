"""Replay the first whole-stage mass and moving-wall temperature failures on the coarse mesh."""
import csv
import hashlib
import io
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update.fine_candidate_abort import require
from stage35_five_update.mature_limiter import FLOOR_K, PEAK_BALANCE_LIMIT
from stage35_wall_diffusion.gas_rows import CV, SST_K

PACKET = "1ae0cd68a0f23b97f8a7f0a83caf719516881c8bf256ae8003e28342a43526eb"
EARLY_MASS = "d46f2916e414da7b2adc4bf71cf2e1d4cc13f4463c3c3517059e01ba65538d42"


def checked_json(name, digest):
    data = (HERE / name).read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, "Changed first-crossing input: " + name)
    return json.loads(data)


def temperature(state):
    rho, mx, my, mz, energy = state
    require(rho > 0, "Nonpositive gas density")
    kinetic = sum((m / rho) ** 2 for m in (mx, my, mz)) / 2
    return float((energy / rho - kinetic - SST_K) / CV)


def wall_row(trace, wall, previous_probe, accepted_probe):
    entering, captured_old, accepted = (trace[k] for k in ("wall_pre_U", "wall_post_Old", "accepted_U"))
    require(trace["wall_velocity_m_s"] == wall, "different measured wall velocity")
    projected = [entering[0], *(entering[0] * v for v in wall), entering[4]]
    require(projected == captured_old, "old wall state does not match the native momentum setter")
    direction = trace["solved_direction"]
    require(len(direction) == len(projected), "Truncated native update direction")
    predicted = [v + trace["relaxation"] * d for v, d in zip(projected, direction)]
    require(predicted == accepted, "linear update does not recover the native accepted state")
    for state, probe in ((entering, previous_probe), (accepted, accepted_probe)):
        require(probe["K"] == float(SST_K), "different measured wall turbulence energy")
        values = (state[0], *(m / state[0] for m in state[1:4]), temperature(state))
        require(all(math.isclose(v, probe[k], rel_tol=1e-8, abs_tol=1e-8)
                       for v, k in zip(values, ("RHO", "U", "V", "W", "T"))),
                   "conserved state belongs to a different native probe or update")
    before, imposed, end = map(temperature, (entering, projected, accepted))
    return {"entering_accepted_K": before, "wall_old_implied_K": imposed, "next_accepted_K": end,
            "change_at_wall_assignment_K": imposed - before, "change_during_gas_update_K": end - imposed}


def stage_mass(stations):
    return (stations["outlet"] - stations["inlet"] - stations["hub_leak1"]) / stations["inlet"]


def early_mass(packet, donor):
    states = packet["states"]
    require([s["update"] for s in states] == [0, 1, 2], "missing or reordered stock mass update")
    require(states[0]["rotor_stator_sha256"] == [donor["initial_0.dat"], donor["initial_1.dat"]],
            "different coarse mass-replay donor")
    rows = []
    for state in states:
        outward = state["outward_relative_kg_s"]
        # Source face normals point outward. Intake and hub injection enter the annulus.
        flow = {"inlet": -outward["inlet"], "hub_leak1": -outward["hub_leak1"], "outlet": outward["outlet"]}
        require(all(math.isfinite(v) and v > 0 for v in flow.values()), "invalid measured station flow")
        ratio = stage_mass(flow)
        require(round(100 * ratio, 6) == round(state["independent_stage_pct"], 6),
                "station flows disagree with independently published mass percentage")
        minima = state["rotor_stator_minimum_K"]
        require(len(minima) == 2 and all(math.isfinite(v) for v in minima), "missing native zone minimum")
        rows.append({"update": state["update"], "signed_relative_kg_s": flow, "signed_stage_mass_pct": 100 * ratio,
                     "stage_mass_within_limit": abs(ratio) <= PEAK_BALANCE_LIMIT, "rotor_stator_minimum_K": minima,
                     "both_zones_at_least_floor": min(minima) >= FLOOR_K})
    return rows


def terminal(minima, below, stations):
    ratio = stage_mass(stations)
    return {"archived_rotor_stator_minima_K": minima, "archived_counts_below_floor": below,
            "both_zones_at_least_floor": min(minima) >= FLOOR_K and below == [0, 0],
            "signed_stage_mass_pct": 100 * ratio, "stage_mass_within_limit": abs(ratio) <= PEAK_BALANCE_LIMIT}


def replay(*, cap_sensor=False):
    packet = checked_json("first-crossing.json", PACKET)
    ref = checked_json("reference.json", packet["companion_sha256"]["reference.json"])
    stock, trace = ref["stock"], packet["trace"]
    mass_rows = early_mass(checked_json("early-mass.json", EARLY_MASS), ref["input_sha256"])
    require((trace["zone"], trace["rank"], trace["outer_iteration"]) == (0, 7, 4)
               and trace["seven_original_returns"]
               and trace["rotor_history_sha256"] == stock["seven_returns"]["history_0.csv"]
               and trace["rotor_field_sha256"] == stock["seven_returns"]["restart_0.dat"]
               and packet["sources"]["enabled_37_receipt"]["sha256"] == ref["historical_37"]["on"]["sha256"]["receipt.json"],
               "different native occurrence")
    window = checked_json("original-probe-window.json", packet["companion_sha256"]["original-probe-window.json"])
    raw = window["history_csv"].encode("ascii")
    require(window["original_input_sha256"] == ref["input_sha256"]["initial_0.dat"]
            and hashlib.sha256(raw).hexdigest() == trace["rotor_history_sha256"], "different original history or donor")
    reader = csv.DictReader(io.StringIO(window["history_csv"]), skipinitialspace=True)
    reader.fieldnames = [k.strip() for k in reader.fieldnames]
    history = list(reader)
    ids = trace["probe_ids"]
    require([float(row["Outer_Iter"]) for row in history] == list(range(5)), "different native update sequence")
    first = next((i for i, row in enumerate(history, 1) if any(float(row[k + "_T"]) < FLOOR_K for k in ids)), None)
    require(first == 5 and all(p["T"] >= FLOOR_K for p in window["incoming_probes"].values()), "different first crossing")
    sites = {}
    for label, gid in ids.items():
        key = str(gid)
        samples = [{v: float(row[f"{label}_{v}"]) for v in ("T", "RHO", "U", "V", "W", "K")}
                   for row in history[-2:]]
        sites[label] = {"global_id": gid, **wall_row(trace["rows"][key], window["wall_velocity_m_s"][key], *samples)}
    changed = packet["enabled_37"]
    comparison = terminal(changed["minimum_K"], changed["below_floor"], changed["signed_relative_kg_s"])
    comparison["apex_accepted_K"] = changed["terminal_apex_K"]
    comparison["U2_measured_hub_leak_kg_s"] = None
    comparison["U2_mass_evidence"] = "Four intermediate wall-work station monitors omitted the actual hub injection."
    comparison["largest_protected_blade_change_pct"] = 100 * max(
        value for point in changed["healthy_relative_differences"].values() for value in point.values())
    result = {"last_healthy_update": first - 1, "first_failed_accepted_update": first, "temperature_floor_K": FLOOR_K,
            "stock_native_rows": sites, "whole_stage_mass_limit_pct": 100 * PEAK_BALANCE_LIMIT,
            "stock_U0_to_U2": mass_rows,
            "first_failed_stock_mass_update": next((r["update"] for r in mass_rows if not r["stage_mass_within_limit"]), None),
            "stock_terminal": terminal(stock["terminal_minimum_K"], stock["terminal_below_100K"], stock["signed_stations"]),
            "wall_work_37_terminal": comparison,
            "scope": "Original coarse U4000 donor, five native updates. Whole-volume counts, minima and station integrals are archived reductions."}
    if cap_sensor:
        from stage35_five_update.cap_sensor import replay as cap_replay
        return cap_replay(result, window, ref)
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--two-ring", action="store_true",
                      help="Replay the observed wall operation and accepted seventh update on the two-ring mesh.")
    mode.add_argument("--cap-sensor", action="store_true",
                        help="Check the proposed face bounds immediately before the original fifth-update failure.")
    args = parser.parse_args()
    if not (args.cap_sensor or args.two_ring):
        print(json.dumps(replay(), indent=2, allow_nan=False))
    else:
        try:
            if args.two_ring:
                from stage35_five_update import two_ring_wall_row
                report = two_ring_wall_row.replay()
            else:
                report = replay(cap_sensor=True)
        except (OSError, ValueError, KeyError, IndexError, TypeError, csv.Error, OverflowError) as exc:
            print(json.dumps({"status":"unavailable", "reason":str(exc)}))
            raise SystemExit(2)
        print(json.dumps(report, indent=2, allow_nan=False))
        raise SystemExit(0 if report["status"] == "pass" else 1)
