"""Replay the registered healthy-start coarse Stage 35 moving-wall work trial."""
import base64
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile

from stage35_five_update import mature_limiter, mature_peak

PACKET = Path(__file__).with_name("coarse-wall-work-eight.zip")
PACKET_SHA256 = "1644cdc99455f3b8fa98f9757f6f4a7992e97bf7816565a77217c24e43e13b78"
PROBES = {"AP1_T": "2406162", "AP2_T": "2406416", "AP3_T": "2406161"}
HEALTHY = ("529012", "1049721", "1570430")
PRESERVATION_PCT = 0.20


def signed_station_errors(row):
    mass, energy = mature_limiter.mass_energy(row)
    return {name: math.copysign(100 * item["relative_gap"], -item["signed_gap"])
            for name, item in (("mass", mass), ("enthalpy", energy))}


def thermal_pass(probes, zones):
    if set(probes) != set(PROBES.values()) or len(zones) != 2:
        raise ValueError("Expected three wall probes and both terminal zone censuses")
    if any(len(values) != 8 or not all(map(math.isfinite, values)) for values in probes.values()):
        raise ValueError("Expected eight finite temperatures for every wall probe")
    return all(t >= mature_limiter.FLOOR_K for values in probes.values() for t in values) and all(
        z["minimum_K"] >= mature_limiter.FLOOR_K and z["below_floor"] == 0 for z in zones)


def replay(packet=PACKET):
    if hashlib.sha256(packet.read_bytes()).hexdigest() != PACKET_SHA256:
        raise ValueError("Changed Stage 35 wall-work packet")
    reference = mature_limiter.replay_peak()  # Verifies the historical stock fixture and both native minima.
    stock = json.loads(mature_limiter.PEAK_FIXTURE.read_bytes())
    original = stock["arms"]["stock"]
    with ZipFile(packet) as z:
        science_raw, release_raw = z.read("science.json"), z.read("release.json")
        science, release = json.loads(science_raw), json.loads(release_raw)
        audit = json.loads(z.read("independent-01.json"))
        witness, resources = science["witness"], science["resources"]
        baseline, treated = (audit["original_endpoints"][name] for name in ("stock", "candidate"))
        if (audit["original_science_sha256"] != hashlib.sha256(science_raw).hexdigest()
                or audit["registration"] != science["identity"] or audit["registration"]["attempt"] != 241
                or audit["registration"]["release"] != hashlib.sha256(release_raw).hexdigest()
                or [release["input_mesh_and_donors"][f"initial_{i}.dat"]["sha256"] for i in range(2)]
                   != original["initial_zone_sha256"]
                or release["prepared_master_sha256"] != original["run_cfg_sha256"]
                or baseline["native_hashes"] != original["source_sha256"]
                or treated["native_hashes"] != science["candidate"]["terminal_seven_sha256"]
                or witness["elf"] != release["treatment_elf"] or witness["marker"] != "blade1"
                or witness["ranks"] != 8 or resources["code"] != 0 or resources["reason"] is not None):
            raise ValueError("Mismatched trial, stock, input state or native return")

        histories = {}
        for name in mature_peak.HISTORY_FILES:
            raw = z.read(name)
            if hashlib.sha256(raw).hexdigest() != treated["native_hashes"][name]:
                raise ValueError("Different native history " + name)
            _, histories[name] = mature_peak.native_history(raw, 8)
        native_zones = []
        for idx, (scan, other, expected) in enumerate(zip(
                treated["zones"], science["candidate"]["terminal_fields"], original["zones"], strict=True)):
            if (scan["sha256"] != treated["native_hashes"][f"restart_{idx}.dat"] or other["sha256"] != scan["sha256"]
                    or scan["points"] != other["points"] or scan["points"] != expected["points"]
                    or scan["invalid_rows"] or scan["invalid_sst"] or not other["all_exact_original_xyz"]
                    or scan["below_floor"] != other["points_below_100K"]
                    or not 0 <= scan["minimum_native_id"] < scan["points"]
                    or not math.isclose(scan["minimum_K"], other["minima"]["T"], rel_tol=0, abs_tol=2e-10)):
                raise ValueError("Incomplete or inconsistent terminal whole-zone scan")
            native_zones.append({**scan, "below_100K_native_ids": [scan["minimum_native_id"]] if scan["below_floor"] else [],
                                 "rho_mx_my_mz_E_k_le_f64": base64.b64encode(z.read(f"minimum-{idx}.f64le")).decode()})

    rotor, master = histories["history_0.csv"], histories["run.csv"]
    probes = {gid: [float(r[name]) for r in rotor] for name, gid in PROBES.items()}
    if probes != treated["probes_K"] or probes != science["candidate"]["probes_K"]:
        raise ValueError("Probe histories differ from the original readings")
    columns = stock["columns"]
    joined_rows = [{**mr, **rr} for mr, rr in zip(master, rotor, strict=True)]
    candidate_rows = [[row[k] for k in columns] for row in joined_rows]
    signed_planes = {key: item["relative"] for key, item in treated["signed_planes_kg_s"].items()}
    candidate = mature_limiter.peak_arm({"native_rows": candidate_rows, "zones": native_zones,
                                         "signed_annulus_station_kg_s": signed_planes, "limiter": original["limiter"]},
                                        columns)
    end = candidate["U8"]
    signed = [signed_station_errors(r) for r in master]
    for row, original_row in zip(signed, treated["native_between_row_signed_pct"], strict=True):
        if not all(math.isclose(v, original_row[k], rel_tol=0, abs_tol=1e-10) for k, v in row.items()):
            raise ValueError("Native interface history and independent read disagree")

    # The inlet/outlet histories are positive passage flow; each surface measurement is full-annulus relative flow.
    native_end = {name: count * float(master[-1][col]) for name, col, count in [
        ("inlet", "MassFlowIn_1[1]", 36), ("mixout1", "MassFlowOut_1[1]", 36),
        ("mixin2", "MassFlowIn_2[1]", 46), ("outlet", "MassFlowOut_2[1]", 46)]}
    plane_error_pct = {k: 100 * (signed_planes[k] - v) / signed_planes["inlet"] for k, v in native_end.items()}
    healthy = {gid: {var: 100 * (treated["spots"][gid][var] / baseline["spots"][gid][var] - 1)
                     for var in ("RHO", "T", "P")} for gid in HEALTHY}
    largest = max(abs(v) for point in healthy.values() for v in point.values())
    checks = {"thermal": thermal_pass(probes, treated["zones"]), "protected": largest <= PRESERVATION_PCT,
              "terminal_planes_agree": all(abs(v) <= PRESERVATION_PCT for v in plane_error_pct.values()),
              "actual_hub_injection": signed_planes["hub_leak1"] > 0,
              "four_mass_balances": all(v["within_limit"] for v in end["signed_mass_balances"].values()),
              "native_mass": end["interface_mass_pass"], "native_enthalpy": end["interface_energy_pass"]}
    if checks != science["result"]["checks"]:
        raise ValueError("Registered checks disagree with the independent replay")

    original_rows = [dict(zip(columns, values, strict=True)) for values in original["native_rows"]]
    stock_probes = {gid: [float(r[k]) for r in original_rows] for k, gid in PROBES.items() if k in columns}
    if stock_probes != baseline["probes_K"]:
        raise ValueError("Historical stock belongs to a different probe comparison")
    return {"attempt": 241, "passed": all(checks.values()), "checks": checks, "formal_score": None,
            "limits": {**reference["limits"], "protected_change_pct": PRESERVATION_PCT},
            "zones_are_terminal_full_volume_summaries": True, "native_elapsed_s": resources["wall_s"],
            "ranks": witness["ranks"], "donor_minima_K": reference["donor_minima_K"],
            "stock": {"probes_K": stock_probes, "zones": baseline["zones"], "U8_AP3_K": baseline["spots"]["2406161"]["T"],
                      "native_interface_signed_pct": [signed_station_errors(r) for r in original_rows],
                      "U8_signed_mass_balances": reference["arms"]["stock"]["U8"]["signed_mass_balances"]},
            "candidate": {"probes_K": probes, "zones": treated["zones"], "native_interface_signed_pct": signed,
                          "U8_signed_mass_balances": end["signed_mass_balances"],
                          "U8_signed_planes_kg_s": signed_planes, "U8_plane_vs_history_pct_inlet": plane_error_pct,
                          "protected_signed_change_pct": healthy, "largest_protected_abs_pct": largest,
                          "all_blade_observation": audit["observation_on_all_original_blade_vertices"]}}


def display(report, thermal_only):
    print("Stage 35 coarse peak, eight updates from the same healthy donor, moving-wall work enabled.")
    for name in ("stock", "candidate"):
        arm = report[name]
        rotor, stator = arm["zones"]
        last = arm["native_interface_signed_pct"][-1]
        print(f"{name} U8 minima were {rotor['minimum_K']:.5f} K in the rotor and {stator['minimum_K']:.5f} K "
              f"in the stator. The full-volume scans found {rotor['below_floor'] + stator['below_floor']} "
              f"of {rotor['points'] + stator['points']:,} points below 100 K.")
        print(f"  Between-row mass {last['mass']:+.5f}%, enthalpy {last['enthalpy']:+.5f}% (limits ±0.20%). "
              f"Whole-stage mass {arm['U8_signed_mass_balances']['stage']['signed_pct_of_inlet']:+.5f}% (±0.40%).")
    print(f"Registered thermal check {'PASS' if report['checks']['thermal'] else 'FAIL'}. "
          f"The three protected points changed by at most {report['candidate']['largest_protected_abs_pct']:.5f}% "
          f"(limit {PRESERVATION_PCT:.2f}%).")
    print("Combined short diagnostic", "PASS" if report["passed"] else "FAIL")
    if thermal_only:
        print("The exit code reports the thermal check alone.")
