"""Evaluate the six registered physical locations from every measured rotor history row."""
import csv
import math
import re

import numpy as np

from stage35_five_update import check

VARIABLES = {"R": "DENSITY", "U": "VELOCITY_X", "V": "VELOCITY_Y", "W": "VELOCITY_Z",
             "T": "TEMPERATURE", "K": "TURB[0]", "O": "TURB[1]"}
PROBE = re.compile(r"^Probe (W\d+_[RUVWTKO]) is using global point (\d+), distance from target location is (\S+)\s*$", re.M)


def verify_log(log, monitors):
    found = {}
    for name, gid, distance in PROBE.findall(log):
        check.need(name not in found, "Duplicate native probe location")
        found[name] = (int(gid), float(distance))
    expected = {f"{p['prefix']}_{key}": int(gid) for gid, p in monitors.items() for key in VARIABLES}
    check.need(found.keys() == expected.keys() and all(found[k] == (gid, 0.0) for k, gid in expected.items()),
               "Native history probes do not match the issued vertices")


def temperatures(row, monitors, sites):
    primitive = {}
    for gid, p in monitors.items():
        r, u, v, w, t, k, omega = (float(row[f"{p['prefix']}_{key}"]) for key in VARIABLES)
        check.need(all(map(math.isfinite, (r, u, v, w, t, k, omega))) and r > 0,
                   "Invalid native operand for physical-location interpolation")
        primitive[int(gid)] = (r, u, v, w, t)
    reads = {}
    for label, site in sites.items():
        gas = np.array([primitive[i] for i in site["nodes"]])
        weights = np.asarray(site["weights"])
        mass = weights * gas[:, 0]
        mass /= mass.sum()
        velocity = gas[:, 1:4]
        average = mass @ velocity
        variance = mass @ np.sum((velocity - average) ** 2, axis=1)
        # The mass-weighted SST energy cancels when subtracting it from interpolated total energy.
        reads[label] = (float(mass @ gas[:, 4] + variance * 0.2 / 287.058), float(weights @ gas[:, 4]))
    return reads, {i: gas[-1] for i, gas in primitive.items()}


def assess(run, returned, sampling, initial, reported, scans):
    issue = check.read_json(check.checked(run / "issue.json", returned["issue_sha256"]))
    custody = check.read_json(check.checked(run / "custody.json", returned["custody"]["sha256"]))
    guest = check.read_json(check.checked(run / "guest-receipt.json", custody["original_guest_receipt_sha256"]))

    def native(name):
        file = custody["files"][name]
        check.need(file["encoding"] == "native" and file["path"] == name
                   and file["sha256"] == guest["files"][name]["sha256"] == returned["native_output_sha256"][name],
                   "Different issued native measurement: " + name)
        return check.checked(run / "retained" / name, file["sha256"])

    deck = check.checked(run / "case/run.cfg", issue["inputs"]["run.cfg"]).read_text()
    (request,) = re.findall(r"^\s*OUTER_ITER\s*=\s*(\d+)\s*$", deck, re.M)
    monitors = sampling["native_vertex_outputs"]
    check.need(sampling["variables"] == VARIABLES and guest["epoch"] == issue["epoch"],
               "Unexpected variables or native return")
    for gid, item in monitors.items():
        check.need(0 <= int(gid) < len(initial) and item["prefix"] == "W" + gid
                   and np.array_equal(item["xyz_m"], initial[int(gid), :3]), "Displaced native observation")
    verify_log(native("native.log").read_text(), monitors)
    sites = sampling["receivers"]
    check.need(
        set(map(str, sampling["direct_probe_ids"])) == sites.keys() == reported.keys()
        and all(sites[gid] == returned["physical_frozen_sites"][gid]["stencil"] for gid in sites),
        "Sampling map differs from the verified physical receiver geometry",
    )
    first_fixed, first_native = {}, {}
    with native("history_0.csv").open() as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        reader.fieldnames = [v.strip() for v in reader.fieldnames]
        check.need(len(reader.fieldnames) == len(set(reader.fieldnames)), "Duplicate native history column")
        count = 0
        for count, row in enumerate(reader, 1):
            check.need(int(row["Outer_Iter"]) == count - 1 and count <= int(request), "Reordered native history")
            fixed, direct = temperatures(row, monitors, sites)
            for gid, (cons, nodal) in fixed.items():
                trace = reported[gid]
                check.need(math.isclose(cons, trace["conservative_K_by_update"][count-1], abs_tol=2e-6, rel_tol=0)
                           and math.isclose(nodal, trace["nodal_temperature_interpolation_K_by_update"][count-1],
                                            abs_tol=2e-6, rel_tol=0), "Unreproduced physical temperature history")
                if cons < check.FLOOR_K:
                    first_fixed.setdefault(gid, count)
            for gid, temp in direct.items():
                if temp < check.FLOOR_K:
                    first_native.setdefault(str(gid), count)
    check.need(count == int(request) > 0 and all(len(t["conservative_K_by_update"]) == count for t in reported.values()),
               "Incomplete requested native updates")
    zone_pass = all(s["points"] == s["finite_rows"] and not (s["invalid_rows"] or s["invalid_sst_rows"] or s["below_floor"])
                    for s in scans)
    return {"passed": zone_pass and not first_fixed and not first_native, "floor_K": check.FLOOR_K,
            "native_updates": count, "completed_zones": scans, "first_below_floor_at_fixed_locations": first_fixed,
            "first_below_floor_at_observed_vertices": first_native}
