"""Replay twelve coarse two-ring updates from the same start as the ordinary five-update case."""

import base64
import json
import math
import re
import struct
from pathlib import Path
from zipfile import Path as ZipPath, ZipFile

from stage35_five_update import check, mature_limiter, mature_peak, nominal_pair, startup_schedules, wall_work

PACKET = Path(__file__).with_name("two-ring-through-twelve.zip")
PACKET_SHA256 = "d4046a01b11af5f9bb3ff4649a4d5a277fe9b22ec26a880a0792a0d9f5277592"


def check_start(current, previous, source, audit):
    issued = check.read_json(check.checked(current / "issue.json", audit["issue_sha256"]))
    staged = check.read_json(check.checked(current / "staged.json", issued["sha256_staged"]))
    prior = check.read_json(check.checked(previous / "issue.json", source["issue_sha256"]))
    check.need(
        staged["source_issue"] == source["issue_sha256"]
        and staged["positive_U5"] == audit["identities"]["U5"] == source["native_receipt_sha256"]
        and staged["inputs"] == issued["inputs"]
        and issued["inputs"].keys() == prior["inputs"].keys(),
        "Different #271 starting edition",
    )
    for key, digest in issued["inputs"].items():
        if key != "run.cfg":
            check.need(digest == prior["inputs"][key], "Different #271 input " + key)
    old = check.checked(current / "prior-run.cfg", prior["inputs"]["run.cfg"]).read_bytes()
    new = check.checked(current / "run.cfg", issued["inputs"]["run.cfg"]).read_bytes()
    check.need(
        old.count(b"OUTER_ITER= 5\n") == 1 and new == old.replace(b"OUTER_ITER= 5\n", b"OUTER_ITER= 12\n"),
        "Expected only the requested five-to-twelve update change",
    )
    proc = check.read_json(current / "resource.json")
    exit_record = check.read_json(current / "exit.json")
    log = check.checked(current / "native.log", audit["native_log_sha256"]).read_text()
    registration = check.read_json(current / "registered.json")
    check.need(
        registration["attempt"] == issued["attempt"] == audit["attempt"] == 280
        and registration["canonical_sha256"] == audit["registered_row"]
        and exit_record == audit["native_exit"]
        and exit_record["stop"] is None
        and exit_record["exit"] == 0
        and exit_record["completed_rows"] == dict.fromkeys(check.HISTORIES, 12)
        and proc["epoch"] == issued["epoch"]
        and proc["watchdog"] is None
        and proc["native_exit"] == 0
        and proc["peak_common_window_sched_runtime_ns"] == len(proc["ranks"]) == audit["ranks"] == 8
        and all(row["sha256"] == issued["elf"] == source["elf_sha256"] for row in proc["ranks"].values())
        and log.count("Exit Success (SU2_CFD)") == 1,
        "Incomplete twelve-update native return",
    )
    native_probes = re.findall(
        r"Probe (AP[123]_T) is using global point (\d+), distance from target location is 0$", log, re.M
    )
    check.need(sorted(native_probes) == sorted(wall_work.PROBES.items()), "Different native rotor probe locations")
    return exit_record


def native_histories(current, previous, audit, u5):
    histories = {}
    for name in check.HISTORIES:
        source = check.checked(previous / name, u5["histories"][name]).read_bytes()
        extended = check.checked(current / name, audit["output_sha256"][name]).read_bytes()
        check.need(
            audit["prefix_U1_U5_all_three_byte_exact"][name] == u5["histories"][name] and extended.startswith(source),
            "Different five-update native prefix in " + name,
        )
        _, values = mature_peak.native_history(extended, 12)
        check.need(all(math.isfinite(float(v)) for row in values for v in row.values()), "Nonfinite history in " + name)
        histories[name] = values
    return histories


def terminal_fields(current, audit, u5, histories):
    operands = json.loads((current / "terminal-rows.json").read_bytes())
    zones = audit["terminal_zones"]
    by_zone = []
    for index, (scan, packed, prior) in enumerate(zip(zones, operands, u5["terminal_zones"], strict=True)):
        check.need(
            scan["sha256"] == packed["source_sha256"] == audit["output_sha256"][f"restart_{index}.dat"]
            and scan["points"] == prior["points"],
            "Different full-field source or point count",
        )
        temperatures = {node: mature_peak.temperature(raw, index) for node, raw in packed["rows"].items()}
        minimum = temperatures[str(scan["minimum_native_id"])]
        check.need(
            math.isclose(minimum, scan["minimum_K"], abs_tol=2e-10, rel_tol=0)
            and 0 <= scan["below_floor"] <= scan["points"]
            and (minimum < check.FLOOR_K) == bool(scan["below_floor"]),
            "Inconsistent full-field minimum",
        )
        by_zone.append(temperatures)

    rotor = by_zone[0]
    cold = {str(row["node"]): row["T_K"] for row in audit["rotor_cold_locations_lowest_30"]}
    check.need(
        set(cold) == {node for node, t in rotor.items() if t < check.FLOOR_K}
        and len(cold) == zones[0]["below_floor"]
        and all(math.isclose(rotor[k], t, abs_tol=2e-10, rel_tol=0) for k, t in cold.items()),
        "Cold-site list disagrees with the full rotor scan",
    )
    probes = {gid: [float(row[col]) for row in histories["history_0.csv"]] for col, gid in wall_work.PROBES.items()}
    for gid, values in probes.items():
        check.need(
            values == audit["probe_temperature_K_by_U1_to_U12"][gid]
            and math.isclose(values[-1], rotor[gid], rel_tol=2e-7),
            "Terminal field and native probe history disagree",
        )
    for gid in wall_work.HEALTHY:
        row = struct.unpack("<13d", base64.b64decode(operands[0]["rows"][gid], validate=True))
        rho = row[3]
        protected = audit["protected_U12"][gid]
        check.need(
            math.isclose(rotor[gid], protected["T"], abs_tol=2e-10, rel_tol=0)
            and rho == protected["RHO"]
            and math.isclose(rho * 287.058 * rotor[gid], protected["P"], rel_tol=1e-12),
            "Protected blade state disagrees with the terminal field",
        )
    return zones, probes, cold


def terminal_flow(audit, native):
    stations = audit["U12_flow"]["stations"]
    flow = {k: r["relative_mass_kg_s"] for k, r in stations.items()}
    check.need(
        set(flow) == set(check.STATIONS) | {"hub_leak1"} and all(math.isfinite(x) and x > 0 for x in flow.values()),
        "Invalid signed port reductions",
    )
    inlet, hub = flow["inlet"], flow["hub_leak1"]
    excess = {
        "rotor": flow["mixout1"] - inlet - hub,
        "mixing": flow["mixin2"] - flow["mixout1"],
        "stator": flow["outlet"] - flow["mixin2"],
        "stage": flow["outlet"] - inlet - hub,
    }
    percentages = {k: 100 * v / inlet for k, v in excess.items()}
    for k, v in percentages.items():
        check.need(
            math.isclose(v, 100 * audit["U12_flow"]["signed_balance_fraction"][k], abs_tol=1e-10),
            "Inconsistent signed mass balance at " + k,
        )
    for k, (column, blade_count) in check.STATIONS.items():
        check.need(
            abs(stations[k]["absolute_mass_kg_s"] - blade_count * float(native[column])) / inlet <= 0.002,
            "Native histories and signed stations disagree at " + k,
        )
    return flow, percentages


def replay(packet=PACKET):
    with (
        ZipFile(check.checked(packet, PACKET_SHA256)) as full,
        ZipFile(check.checked(startup_schedules.PACKET, startup_schedules.PACKET_SHA256)) as base,
    ):
        current = ZipPath(full)
        root = ZipPath(base)
        previous = root / "ordinary"
        source = check.read_json(root / "sources.json")["ordinary"]
        audit = check.read_json(current / "observations.json")
        u5 = check.read_json(check.checked(previous / "measurements.json", source["measurements_sha256"]))
        exit_record = check_start(current, previous, source, audit)
        short = nominal_pair.replay(previous, measurements_sha256=source["measurements_sha256"])
        histories = native_histories(current, previous, audit, u5)
        zones, probes, cold = terminal_fields(current, audit, u5, histories)
        flow, balances = terminal_flow(audit, histories["run.csv"][-1])

    first_by_site = {
        gid: next((i for i, t in enumerate(values, 1) if t < check.FLOOR_K), None) for gid, values in probes.items()
    }
    check.need(first_by_site == audit["first_observed_below_100_K_by_probe"], "Different first native probe crossing")
    first_update = min((k for k in first_by_site.values() if k is not None), default=None)
    first_crossing = (
        None
        if first_update is None
        else {
            "update": first_update,
            "sites_K": {k: probes[k][first_update - 1] for k, v in first_by_site.items() if v == first_update},
        }
    )
    stock = mature_limiter.replay_peak()
    original = stock["arms"]["stock"]
    limit = stock["limits"]["signed_mass_balance_pct"]
    thermal = first_crossing is None and all(
        z["below_floor"] == z["invalid_rows"] == z["invalid_sst_rows"] == 0 and z["minimum_K"] >= check.FLOOR_K
        for z in zones
    )
    return {
        "thermal_pass": thermal,
        "candidate_twelve_update_pass": thermal and all(abs(v) <= limit for v in balances.values()),
        "temperature_floor_K": check.FLOOR_K,
        "first_monitored_crossing": first_crossing,
        "first_possible_whole_field_crossing_after_U5": (
            [6, first_update] if short["candidate_thermal_pass"] and first_update is not None else None
        ),
        "rotor_probe_K_per_update": probes,
        "U12_terminal_scans": zones,
        "U12_cold_rotor_sites_K": cold,
        "U12_signed_ports_kg_s": flow,
        "U12_signed_mass_imbalance_pct": balances,
        "U12_mass_checks": {port: abs(value) <= limit for port, value in balances.items()},
        "mass_limit_pct": limit,
        "U12_protected_sites": audit["protected_U12"],
        "U12_matched_stock_protection": None,
        "U5_same_two_ring_mesh": {
            "thermal_pass": short["candidate_thermal_pass"],
            "terminal_scans": u5["terminal_zones"],
            "protected_sites": u5["healthy"],
            "protected_pass": not any(k.startswith("healthy_") for k in short["failed_checks"]),
            "signed_mass_imbalance_pct": short["candidate_signed_mass_imbalance_pct"],
            "native_seconds": u5["candidate_elapsed_s"],
        },
        "original_mesh_U8_control": {
            "first_monitored_crossing": original["first_probe_below_floor"],
            "terminal": original["U8"],
        },
        "native_seconds": exit_record["native_s"],
        "native_ranks": audit["ranks"],
        "scope": "Coarse startup on the two-ring mesh. Only the three native probes were monitored every update. No untreated original-mesh U12 control is available.",
    }
