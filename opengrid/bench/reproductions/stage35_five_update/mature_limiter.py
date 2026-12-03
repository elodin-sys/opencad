"""Replay the archived Stage 35 settled-choke and warm-search peak limiter comparisons."""

import argparse
import base64
import csv
import hashlib
import io
import json
import math
import struct
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_mature_interface.check import RELATIVE_LIMITS, mass_energy
from stage35_pressure_window import check as check_pressure
from stage35_five_update import fine_candidate_abort, mature_peak

FIXTURE = HERE / "mature-limiter.json"
FIXTURE_SHA256 = "2181721c50dc4519a65e79d3b1aee5ef1c9b9c7ef0df5a24f7b69a67a753afd3"
SETTLED_HISTORIES = HERE / "settled-choke-pressure.zip"
PEAK_FIXTURE = HERE / "peak-limiter.json"
PEAK_FIXTURE_SHA256 = "d5661e87fedd2a923dc9765f518e8ad706a645f97ee8851320de4e5a0c11c2c7"
PEAK_BALANCE_LIMIT = 0.004
PEAK_FLOW_KG_S = 20.82
PEAK_FLOW_TOLERANCE = 0.002
FLOOR_K = 100.0


def minimum(record):
    # Six consecutive native doubles at the vertex identified by the original whole-zone scan.
    raw = base64.b64decode(record["rho_mx_my_mz_E_k_le_f64"], validate=True)
    rho, mx, my, mz, energy, k = struct.unpack("<6d", raw)
    if rho <= 0 or not all(map(math.isfinite, (rho, mx, my, mz, energy, k))):
        raise ValueError("Invalid dimensional SST state")
    pressure = 0.4 * (energy - (mx * mx + my * my + mz * mz) / (2 * rho) - rho * k)
    temperature = pressure / (rho * 287.058)
    if not math.isclose(temperature, record["minimum_K"], rel_tol=0, abs_tol=2e-11):
        raise ValueError("Native row disagrees with the archived whole-zone minimum")
    if (temperature < FLOOR_K) != bool(record["below_100K_native_ids"]):
        raise ValueError("Temperature and archived cold-vertex list disagree")
    return temperature


def endpoint(arm, updates):
    row = arm["terminal_native_columns"]
    if int(row["Outer_Iter"]) + 1 != updates or len(arm["zones"]) != 2:
        raise ValueError("Expected both zones and the terminal row at the specified update")
    rotor, stator = map(minimum, arm["zones"])
    mass, energy = mass_energy(row)
    return {
        "rotor_minimum_K": rotor,
        "stator_minimum_K": stator,
        "thermal_pass": min(rotor, stator) >= FLOOR_K,
        "interface_mass_gap_pct": 100 * mass["relative_gap"],
        "interface_mass_pass": mass["within_limit"],
        "interface_energy_gap_pct": 100 * energy["relative_gap"],
        "interface_energy_pass": energy["within_limit"],
        "stator_minus_rotor_kg_s": -mass["signed_gap"],
        "stator_minus_rotor_W": -energy["signed_gap"],
    }


def settled_source(fixture):
    data = fixture.read_bytes()
    if hashlib.sha256(data).hexdigest() != FIXTURE_SHA256:
        raise ValueError("The archived settled-choke fixture has changed")
    return json.loads(data)


def replay(fixture=FIXTURE):
    source = settled_source(fixture)
    pairs = {n: {role: endpoint(arm, int(n)) for role, arm in arms.items()}
             for n, arms in source["saved_pairs"].items()}
    exploratory = source["exploratory_U51"]
    return {
        "scope": "Original coarse settled-choke donor. Separate native runs to 8 and 51 updates.",
        "limiters": source["paired_limiters"],
        "operating_conditions": source["operating_conditions"],
        "limits": {"temperature_K": FLOOR_K, "interface_mass_pct": 100 * RELATIVE_LIMITS["mass"],
                   "interface_energy_pct": 100 * RELATIVE_LIMITS["energy"]},
        "entering_rotor_minimum_K": source["settled_donor_minima_K"][0],
        "candidate_at_2_rotor_minimum_K": source["settled_U2_candidate_rotor_minimum_K"],
        "saved_endpoints": pairs,
        "exploratory_at_51": {
            **exploratory,
            "temperature_and_station_within_preservation_screen": max(
                exploratory["largest_paired_station_flow_change_pct"],
                *(abs(v) for v in exploratory["off_tip_temperature_change_pct_by_native_id"].values()),
            ) <= exploratory["preservation_screen_pct"],
        },
    }


def replay_settled_pressure(histories=SETTLED_HISTORIES):
    """Replay the shortest failing prefix and summarize the complete recorded pressure histories."""
    source = settled_source(FIXTURE)
    arms = {}
    with zipfile.ZipFile(histories) as archive:
        if sorted(archive.namelist()) != ["candidate.csv", "stock.csv"]:
            raise ValueError("Expected the two archived settled pressure histories")
        for role, receipt in source["saved_pairs"]["51"].items():
            with archive.open(role + ".csv") as stream:
                full_history = stream.read(100_001)
            if len(full_history) > 100_000 or hashlib.sha256(full_history).hexdigest() != receipt["history_sha256"]:
                raise ValueError(f"The {role} history differs from its original 51-update receipt")
            text = full_history.decode("ascii")
            window = check_pressure(io.StringIO(text), first=0, count=12)
            complete = check_pressure(io.StringIO(text), first=0, count=51)
            pressures = [float(row["PressureOut_2[1]"]) for row in
                         csv.DictReader(io.StringIO(text), skipinitialspace=True)]
            if len(pressures) != complete["native_rows"]:
                raise ValueError("Expected exactly 51 native outlet readings")
            complete["final_pressure_Pa"] = pressures[-1]
            complete["mean_absolute_error_Pa"] = math.fsum(
                abs(value - complete["target_Pa"]) for value in pressures
            ) / len(pressures)
            first = next(iter(window["out_of_band"]), None)
            if first is not None:
                first = {
                    "update": first["outer"] + 1,
                    "outer": first["outer"],
                    "pressure_Pa": window["target_Pa"] + first["signed_error_Pa"],
                    "command_error_Pa": first["signed_error_Pa"],
                    "beyond_band_Pa": abs(first["signed_error_Pa"]) - window["tolerance_Pa"],
                }
            arms[role] = {"limiter": source["paired_limiters"][role], "history_sha256": receipt["history_sha256"],
                          "first_excursion": first, "engineering_window": window, "complete_history": complete}
    return {"scope": "First failing 12-update window and both complete 51-update settled coarse choke histories.",
            "steady_terminal_window_assessed": False, "operating_conditions": source["operating_conditions"]["settled51"],
            "arms": arms}


def peak_arm(arm, columns):
    rows = [dict(zip(columns, values, strict=True)) for values in arm["native_rows"]]
    if [int(row["Outer_Iter"]) for row in rows] != list(range(8)):
        raise ValueError("Expected all eight consecutive native peak updates")
    updates = []
    first_cold = None
    for update, row in enumerate(rows, start=1):
        mass, energy = mass_energy(row)
        probes = {name: float(row[name]) for name in ("AP1_T", "AP2_T")}
        if not all(map(math.isfinite, probes.values())):
            raise ValueError("Invalid native tip temperature")
        for probe, value in probes.items():
            if first_cold is None and value < FLOOR_K:
                first_cold = {"update": update, "probe": probe, "temperature_K": value}
        updates.append({"update": update, "tip_K": probes, "interface_mass_gap_pct": 100 * mass["relative_gap"],
                        "interface_energy_gap_pct": 100 * energy["relative_gap"]})

    # All five signed station fluxes are original whole-annulus integrations of the U8 fields.
    f = arm["signed_annulus_station_kg_s"]
    inlet = f["inlet"]
    gaps = {"rotor": f["mixout1"] - inlet - f["hub_leak1"], "mixing": f["mixin2"] - f["mixout1"],
            "stator": f["outlet"] - f["mixin2"], "stage": f["outlet"] - inlet - f["hub_leak1"]}
    balances = {k: {"signed_kg_s": v, "signed_pct_of_inlet": 100 * v / inlet,
                    "within_limit": abs(v) <= PEAK_BALANCE_LIMIT * inlet} for k, v in gaps.items()}
    terminal = endpoint({"terminal_native_columns": rows[-1], "zones": arm["zones"]}, len(rows))
    terminal.update({"rotor_and_stator_minimum_native_ids": [z["minimum_native_id"] for z in arm["zones"]],
                     "signed_mass_balances": balances, "inlet_kg_s": inlet,
                     "inlet_target_pass": abs(inlet - PEAK_FLOW_KG_S) <= PEAK_FLOW_TOLERANCE * PEAK_FLOW_KG_S})
    return {"limiter": arm["limiter"], "updates": updates, "first_probe_below_floor": first_cold, "U8": terminal}


def replay_peak(fixture=PEAK_FIXTURE):
    raw = fixture.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PEAK_FIXTURE_SHA256:
        raise ValueError("The archived peak fixture has changed")
    source = json.loads(raw)
    stock, candidate = (source["arms"][role] for role in ("stock", "candidate"))
    if stock["initial_zone_sha256"] != candidate["initial_zone_sha256"] or len(stock["initial_zone_sha256"]) != 2:
        raise ValueError("Expected identical original rotor and stator donor fields")
    return {"scope": "Original coarse peak warm search. Two tip probes at every update and full zones at entry and U8.",
            "operating_conditions": source["operating_conditions"], "donor_minima_K": source["donor_minima_K"],
            "rotor_native_probe_ids": source["rotor_native_probe_ids"],
            "limits": {"temperature_K": FLOOR_K, "interface_mass_pct": 100 * RELATIVE_LIMITS["mass"],
                       "interface_energy_pct": 100 * RELATIVE_LIMITS["energy"], "signed_mass_balance_pct": 100 * PEAK_BALANCE_LIMIT,
                       "peak_inlet_kg_s": PEAK_FLOW_KG_S, "peak_inlet_tolerance_pct": 100 * PEAK_FLOW_TOLERANCE},
            "arms": {role: peak_arm(arm, source["columns"]) for role, arm in source["arms"].items()},
            "candidate_host": source["candidate_host"]}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--peak", action="store_true", help="Replay the eight-update peak limiter pair from attempts 179–180.")
    modes.add_argument("--mature-peak", action="store_true", help="Replay recovery from the 8,000-update mature coarse peak field.")
    modes.add_argument("--mature-peak-temperature", choices=("donor", "stock", "candidate"), metavar="ARM",
                       help="Check the 100 K whole-zone floor on the mature peak donor or a returned arm.")
    parser.add_argument("--grid", choices=("coarse", "fine"), default="coarse",
                        help="Grid for --mature-peak-temperature (default coarse).")
    modes.add_argument("--settled-pressure", action="store_true", help="Replay the first settled-choke pressure excursion and both complete 51-update histories.")
    modes.add_argument("--fine-candidate-capture", nargs="?", const=fine_candidate_abort.PACKET, type=Path, metavar="ZIP",
                       help="Replay the captured four-update fine candidate failure from attempt 189.")
    args = parser.parse_args()
    if args.grid == "fine" and not (args.mature_peak_temperature or args.fine_candidate_capture):
        parser.error("--grid fine requires --mature-peak-temperature ARM or --fine-candidate-capture")
    try:
        if args.fine_candidate_capture:
            result = fine_candidate_abort.replay(args.fine_candidate_capture)
            print(json.dumps(result, indent=2, allow_nan=False))
            raise SystemExit(1)
        if args.grid == "fine":
            result = mature_peak.fine_temperature(args.mature_peak_temperature, FLOOR_K)
        elif args.mature_peak or args.mature_peak_temperature:
            result = mature_peak.replay(FLOOR_K, PEAK_BALANCE_LIMIT)
        elif args.settled_pressure:
            result = replay_settled_pressure()
        else:
            result = replay_peak() if args.peak else replay()
    except (ValueError, OSError, KeyError, struct.error, zipfile.BadZipFile) as error:
        print(json.dumps({"status": "unavailable", "reason": str(error)}))
        raise SystemExit(2)
    if args.mature_peak_temperature:
        if args.grid == "fine":
            checked = result
        elif args.mature_peak_temperature == "donor":
            checked = {"grid": "coarse", "arm": "donor", "update": 8000, "floor_K": FLOOR_K,
                       "zones": result["donor_zones"], "original_tips_K": result["donor_tips_K"],
                       "temperature_pass": all(zone["cold_count"] == 0 for zone in result["donor_zones"]),
                       "full_native_sha256": result["donor_full_native_sha256"]}
        else:
            arm = result["arms"][args.mature_peak_temperature]
            checked = {"arm": args.mature_peak_temperature, "update": 8, "floor_K": FLOOR_K,
                       "zones": arm["terminal_zones"], "temperature_pass": arm["terminal_whole_zone_thermal_pass"],
                       "census_source": result["whole_zone_counts_source"], "receipt_sha256": arm["receipt_sha256"]}
        print(json.dumps(checked, indent=2, allow_nan=False))
        raise SystemExit(int(not checked["temperature_pass"]))
    print(json.dumps(result, indent=2, allow_nan=False))
    if args.mature_peak:
        arm = result["arms"]["candidate"]
        checks = (arm["terminal_whole_zone_thermal_pass"], arm["terminal_interface"]["mass_pass"],
                  arm["terminal_interface"]["energy_pass"], arm["terminal_whole_stage"]["within_limit"],
                  arm["early_outlet_pressure"]["pressure_window_passed"])
        raise SystemExit(int(not all(checks)))
    if args.settled_pressure:
        raise SystemExit(int(not result["arms"]["candidate"]["engineering_window"]["pressure_window_passed"]))
    if args.peak:
        candidate = result["arms"]["candidate"]
        final = candidate["U8"]
        if (candidate["first_probe_below_floor"] or not final["inlet_target_pass"]
                or not all(gap["within_limit"] for gap in final["signed_mass_balances"].values())):
            raise SystemExit(1)
    else:
        final = result["saved_endpoints"]["51"]["candidate"]
    raise SystemExit(0 if all(final[k] for k in ("thermal_pass", "interface_mass_pass", "interface_energy_pass")) else 1)
