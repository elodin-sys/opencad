"""Replay the twelve-update healthy-start Stage 35 moving-wall treatment and its matched eight-update prefix."""
import base64
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile

from stage35_five_update import mature_limiter, mature_peak, wall_work

PACKET = Path(__file__).with_name("coarse-wall-work-twelve.zip")
PACKET_SHA256 = "44c2fd87a2fd64d9d2cc81b60468b3765194d6e9da9b396430b87bc0f7f8291a"
PROBES = {**wall_work.PROBES, "AP4_T": "2406669", "AP5_T": "2406412"}
EXTRA = {f"AP{n}_{k}" for n in (4, 5) for k in ("T", "P", "RHO", "U", "V", "W", "K", "OMEGA")}


def matched_history(older, extended, name):
    _, old = mature_peak.native_history(older, 8)
    _, new = mature_peak.native_history(extended, 12)
    extra = EXTRA if name == "history_0.csv" else set()
    if new[0].keys() != old[0].keys() | extra:
        raise ValueError("Unexpected twelve-update history columns in " + name)
    for previous, current in zip(old, new[:8], strict=True):
        if any(current[k].strip() != value.strip() for k, value in previous.items()):
            raise ValueError("Different eight-update prefix in " + name)
    return new


def first_cold(probes):
    for row in range(12):
        cold = {gid: values[row] for gid, values in probes.items() if values[row] < mature_limiter.FLOOR_K}
        if cold:
            return {"update": row + 1, "sites_K": cold}
    return None


def replay(packet=PACKET, earlier=wall_work.PACKET):
    prior = wall_work.replay(earlier)
    if hashlib.sha256(packet.read_bytes()).hexdigest() != PACKET_SHA256:
        raise ValueError("Changed twelve-update Stage 35 wall-work packet")
    with ZipFile(packet) as z, ZipFile(earlier) as previous:
        meta = json.loads(z.read("evidence.json"))
        audit_raw = z.read("independent.json")
        audit = json.loads(audit_raw)
        old_science = previous.read("science.json")
        older_science = json.loads(old_science)
        if (meta["attempt"] != 242 or meta["previous_registration"] != older_science["identity"]["canonical_sha256"]
                or meta["native_probe_ids"] != [int(gid) for gid in PROBES.values()]
                or meta["previous_science_sha256"] != hashlib.sha256(old_science).hexdigest()
                or meta["source_sha256"]["independent.json"] != hashlib.sha256(audit_raw).hexdigest()
                or meta["witness"]["ranks"] != 8 or meta["witness"]["marker"] != "blade1"
                or meta["witness"]["elf"] != older_science["witness"]["elf"]
                or meta["resource"]["code"] != 0 or meta["resource"]["reason"] is not None):
            raise ValueError("Mismatched registered treatment or native return")
        histories = {}
        for name in mature_peak.HISTORY_FILES:
            raw = z.read(name)
            if hashlib.sha256(raw).hexdigest() != meta["native_sha256"][name]:
                raise ValueError("Changed native history " + name)
            histories[name] = matched_history(previous.read(name), raw, name)
        zones = audit["terminals"]
        for idx, (current, prev, primary) in enumerate(zip(zones, prior["candidate"]["zones"], meta["owner_census"], strict=True)):
            minimum = mature_peak.temperature(base64.b64encode(z.read(f"minimum-{idx}.f64le")), idx)
            if (current["points"] != prev["points"] or current["points"] != primary["points"]
                    or current["sha256"] != meta["native_sha256"][f"restart_{idx}.dat"]
                    or current["sha256"] != primary["sha256"] or current["below_floor"] != primary["points_below_100K"]
                    or not 0 <= current["minimum_native_id"] < current["points"]
                    or not math.isclose(minimum, current["minimum_K"], rel_tol=0, abs_tol=2e-10)
                    or not math.isclose(minimum, primary["minimum_K"], rel_tol=0, abs_tol=2e-10)):
                raise ValueError("Independent full-volume scans or minimum state disagree")

    rotor = histories["history_0.csv"]
    probes = {gid: [float(r[col]) for r in rotor] for col, gid in PROBES.items()}
    if not all(math.isfinite(t) for values in probes.values() for t in values):
        raise ValueError("Invalid native temperature")
    for gid in ("2406669", "2406412"):
        for update in (5, 8):
            if abs(probes[gid][update - 1] - meta["earlier_full_volume_probes_K"][str(update)][gid]) > 2e-5:
                raise ValueError("Added probe does not match its previous complete volume")
    for gid, temperatures in probes.items():
        if not math.isclose(temperatures[-1], audit["conserved_spots"][gid]["T"], rel_tol=2e-7, abs_tol=2e-7):
            raise ValueError("Terminal native probe disagrees with the independent restart")
    first = first_cold(probes)
    # The original register breaks a simultaneous first crossing by native ID.
    registered_first = None
    if first:
        gid = min(first["sites_K"])
        registered_first = [first["update"], gid, first["sites_K"][gid]]
    if registered_first != meta["first_observed_cold"]:
        raise ValueError("Different first cold probe on the native trajectory")
    flow = {name: flux["relative"] for name, flux in audit["five_marker_flows_kg_s"].items()}
    inlet, hub = flow["inlet"], flow["hub_leak1"]
    gaps = {"rotor": flow["mixout1"] - inlet - hub, "mixing": flow["mixin2"] - flow["mixout1"],
            "stator": flow["outlet"] - flow["mixin2"], "stage": flow["outlet"] - inlet - hub}
    balance = {name: 100 * value / inlet for name, value in gaps.items()}
    station = [wall_work.signed_station_errors(r) for r in histories["run.csv"]]
    if (any(abs(balance[k] - v) > 1e-10 for k, v in audit["balances_pct_inlet"].items())
            or any(abs(station[-1][k] - v) > 1e-10 for k, v in audit["native_between_row_signed_pct"].items())):
        raise ValueError("Independent surface and history calculations disagree")
    limits = prior["limits"]
    checks = {"thermal": first is None and all(z["invalid_rows"] == z["invalid_sst_rows"] == z["below_floor"] == 0
                                               and z["minimum_K"] >= limits["temperature_K"] for z in zones),
              "native_mass": abs(station[-1]["mass"]) <= limits["interface_mass_pct"],
              "native_enthalpy": abs(station[-1]["enthalpy"]) <= limits["interface_energy_pct"],
              "four_mass_balances": all(abs(v) <= limits["signed_mass_balance_pct"] for v in balance.values())}
    if (checks["thermal"] != audit["thermal_through_observations"] or checks["four_mass_balances"] != audit["four_balances_0p4"]
            or (checks["native_mass"] and checks["native_enthalpy"]) != audit["native_between_both_0p2"]):
        raise ValueError("Registered short-check outcomes disagree")
    return {"attempt": 242, "passed": all(checks.values()), "checks": checks, "limits": limits,
            "matched_native_prefix_updates": 8, "paired_stock_U12": None, "U12_protected_stock_comparison": None,
            "formal_score": None, "native_elapsed_s": meta["resource"]["wall_s"], "ranks": meta["witness"]["ranks"],
            "U8": {"stock_rotor_minimum_K": prior["stock"]["zones"][0]["minimum_K"],
                   "candidate_zones": prior["candidate"]["zones"], "candidate_thermal_pass": prior["checks"]["thermal"],
                   "candidate_whole_stage_mass_error_pct": prior["candidate"]["U8_signed_mass_balances"]["stage"]["signed_pct_of_inlet"]},
            "candidate": {"probes_K": probes, "first_observed_below_100K": first, "U12_full_volume_summaries": zones,
                          "native_interface_signed_pct": station, "U12_signed_mass_balance_pct_inlet": balance,
                          "U12_relative_plane_flows_kg_s": flow,
                          "U12_protected_observations": {gid: audit["conserved_spots"][gid] for gid in wall_work.HEALTHY}}}


def display(report, thermal_only):
    arm = report["candidate"]
    if "U8" in report:
        print(f"Stage 35 moving-wall work reproduced all eight earlier updates. At U8 the full rotor minimum was "
              f"{report['U8']['candidate_zones'][0]['minimum_K']:.5f} K.")
    else:
        print(f"New Stage 35 twelve-update native return measured on {report['native_ranks']} witnessed ranks.")
    cold = arm["first_observed_below_100K"]
    if cold:
        sites = ", ".join(f"{gid} at {t:.5f} K" for gid, t in cold["sites_K"].items())
        print(f"The first measured crossing occurred at U{cold['update']} on {sites}.")
    else:
        print("All five measured probe histories cleared 100 K through U12.")
    rotor, stator = arm["U12_full_volume_summaries"]
    print(f"At U12 the full-volume minima were {rotor['minimum_K']:.5f} K in the rotor and "
          f"{stator['minimum_K']:.5f} K in the stator, with {rotor['below_floor'] + stator['below_floor']} "
          f"of {rotor['points'] + stator['points']:,} points below 100 K.")
    last = arm["native_interface_signed_pct"][-1]
    print(f"Between-row mass {last['mass']:+.5f}%, enthalpy {last['enthalpy']:+.5f}% (±0.20%). "
          f"Whole-stage mass {arm['U12_signed_mass_balance_pct_inlet']['stage']:+.5f}% (±0.40%).")
    print("The matched stock record ends at U8. Stock-relative effects at U12 are unknown.")
    print("Thermal check", "PASS" if report["checks"]["thermal"] else "FAIL")
    print("Combined short diagnostic", "PASS" if report["passed"] else "FAIL")
    if thermal_only:
        print("The exit code reports the thermal check alone.")
