"""Measure a twelve-update Stage 35 mesh candidate directly from its native return."""

import base64
import json
import math
import re
import struct
from pathlib import Path
from zipfile import ZipFile

from stage35_five_update import check, mature_limiter, mature_peak, measure, two_ring_twelve, wall_work

INPUT_FIELDS = ("initial_0.dat", "initial_1.dat")
MESH = "../mesh.su2"


def anchors():
    # These are actual coordinates in the registered public machine, keyed by original vertex ID.
    with ZipFile(check.checked(two_ring_twelve.PACKET, two_ring_twelve.PACKET_SHA256)) as archive:
        rows = json.loads(archive.read("terminal-rows.json"))[0]["rows"]
        coordinates = {
            gid: struct.unpack_from("<3d", base64.b64decode(raw, validate=True)) for gid, raw in rows.items()
        }
        master = archive.read("run.cfg")
        elf = json.loads(archive.read("issue.json"))["elf"]
    reference = check.read_json(check.checked(check.HERE / "reference.json", check.REFERENCE))
    return coordinates, master, elf, reference["input_sha256"]


def verify_inputs(case, inputs, master, original, transfer, is_stock):
    check.need(inputs.keys() == original.keys(), "Different physical input roster")
    for name in inputs:
        check.checked(case / name, inputs[name])
    check.need((case / "run.cfg").read_bytes() == master, "Different nominal twelve-update master deck")
    for name in ("inlet_leak.dat", "inlet_leak_0.dat", "zone_1_warm.cfg", "zone_2_warm.cfg"):
        check.need(inputs[name] == original[name], "Different nominal physical setting or inlet " + name)
    identity = all(inputs[key] == original[key] for key in (MESH, *INPUT_FIELDS))
    if is_stock:
        check.need(identity, "The U12 stock control uses a different original mesh or donor")
    if identity:
        return
    check.need(transfer is not None, "Missing donor-transfer provenance for the changed mesh")
    check.need(
        transfer["mesh"]["sha256"] == inputs[MESH] and transfer["admissible"] is True,
        "Transfer belongs to a different mesh or failed admission",
    )
    for label, name in zip(("rotor", "stator"), INPUT_FIELDS, strict=True):
        check.need(
            transfer["original"][label]["sha256"] == original[name] and transfer[label]["sha256"] == inputs[name],
            "Different transferred donor or result in " + label,
        )
    settings = transfer["source_case"]
    check.need(
        all(settings[k]["sha256"] == original[k] for k in original.keys() - {MESH, *INPUT_FIELDS}),
        "Different source operating conditions for the transfer",
    )
    errors = transfer["seven_relative_errors"]
    check.need(
        len(errors) == 7
        and all(math.isfinite(v) and abs(v) < 2e-12 for v in errors)
        and transfer["lowest_including_wall_and_continuation_K"] >= check.FLOOR_K
        and min(transfer["minimum_pressure_Pa"]) > 0,
        "Invalid conservative donor-transfer measurements",
    )


def incoming_points(case, log, coordinates, healthy_ids):
    with (case / INPUT_FIELDS[0]).open("rb") as f:
        header = f.read(20)
    check.need(len(header) == 20, "Missing rotor donor header")
    count = struct.unpack("<5i", header)[2]
    field = measure.native(
        case / INPUT_FIELDS[0], measure.stage35_thermal.BASE_FIELDS + measure.stage35_thermal.GRID_VELOCITY, count
    )
    probe_ids = {}
    for index, canonical in enumerate(measure.PROBES, 1):
        observed = set()
        for name in measure.PROBE_FIELDS:
            hits = re.findall(
                rf"Probe AP{index}_{name} is using global point (\d+), distance from target location is ([-+.\deE]+)",
                log,
            )
            check.need(
                len(hits) == 1 and 0 <= float(hits[0][1]) < 1e-11, "Missing or displaced native probe AP" + str(index)
            )
            observed.add(int(hits[0][0]))
        check.need(len(observed) == 1, "Probe state comes from different native vertices")
        probe_ids[str(canonical)] = observed.pop()
    check.need(set(healthy_ids) == set(map(str, measure.HEALTHY)), "Incomplete protected-site mapping")
    mapped = probe_ids | healthy_ids
    check.need(len(set(mapped.values())) == len(mapped), "Duplicate mapped probe or protected site")
    for canonical, node in mapped.items():
        check.need(
            type(node) is int and 0 <= node < count and math.dist(field[node, :3], coordinates[canonical]) < 1e-11,
            "Mismatched physical site " + canonical,
        )
    return probe_ids


def histories(case, outputs, prefix, inputs):
    tables = {}
    if prefix is not None:
        prior, pins, old_inputs = prefix
        check.need(
            old_inputs.keys() == inputs.keys() and all(old_inputs[k] == v for k, v in inputs.items() if k != "run.cfg"),
            "Five-update prefix comes from a different candidate mesh, donor or physics",
        )
        old = check.checked(prior / "run.cfg", old_inputs["run.cfg"]).read_bytes()
        check.need(
            old.count(b"OUTER_ITER= 5\n") == 1
            and old.replace(b"OUTER_ITER= 5\n", b"OUTER_ITER= 12\n") == (case / "run.cfg").read_bytes(),
            "Different five-update prefix master deck",
        )
    for name in check.HISTORIES:
        raw = check.checked(case / name, outputs[name]).read_bytes()
        _, rows = mature_peak.native_history(raw, 12)
        if prefix is not None:
            old = check.checked(prior / name, pins[name]).read_bytes()
            mature_peak.native_history(old, 5)
            check.need(raw.startswith(old), "Different same-candidate five-update native prefix in " + name)
        tables[name] = rows
    return tables


def read_packet(path, pin, *, is_stock=False):
    packet = check.read_json(check.checked(path, pin))
    if "same_mesh_wall_work" in packet:
        from stage35_five_update import two_ring_wall_match

        check.need(not is_stock and "matched_stock_U12" not in packet, "Ambiguous or circular untreated control")
        return packet, two_ring_wall_match.read(path, packet)
    run = path.parent / packet["directory"]
    case = run / "case"

    def record(name, root=run):
        return check.read_json(check.checked(root / name, packet["records"][name]))

    issue = record("issue.json")
    end = record("exit.json")
    resource = record("resource.json", case)
    coords, master, elf, source = anchors()
    inputs = issue["inputs"]
    check.need(
        elf == issue["elf"]
        and resource["epoch"] == issue["epoch"]
        and resource["native_exit"] == end["exit"] == 0
        and end["stop"] is None
        and resource["watchdog"] is None
        and end["completed_rows"] == dict.fromkeys(check.HISTORIES, 12)
        and math.isfinite(end["native_s"])
        and end["native_s"] > 0,
        "Incomplete or mismatched native occurrence",
    )
    ranks = resource["ranks"]
    check.need(
        len(ranks) > 0
        and {str(i) for i in range(len(ranks))} == ranks.keys()
        and len({r["pid"] for r in ranks.values()}) == len(ranks)
        and all(r["sha256"] == elf for r in ranks.values()),
        "Native executable or ranks differ",
    )
    log = check.checked(case / "native.log", packet["records"]["native.log"]).read_text()
    check.need(
        log.count("Exit Success (SU2_CFD)") == 1 and log.count("Read flow solution from: initial.dat.") == 2,
        "Missing native success or two-zone warm start",
    )

    def external(item):
        return check.read_json(check.checked(path.parent / item["path"], item["sha256"]))

    returned = external(packet["native_return"])
    check.need(
        returned["issue_sha256"] == packet["records"]["issue.json"]
        and returned["native_log_sha256"] == packet["records"]["native.log"]
        and returned["native_exit"] == end,
        "Different issued job, solver log or native exit in the return",
    )
    outputs = returned["output_sha256"]
    check.need(outputs.keys() == set(check.RETURNS), "Missing native histories, surfaces or restart volumes")
    transfer = external(packet["transfer"]) if "transfer" in packet else None
    verify_inputs(case, inputs, master, source, transfer, is_stock)
    prefix = None
    if "five_update" in packet:
        item = packet["five_update"]
        prior = path.parent / item["directory"]
        prior_issue = check.read_json(check.checked(prior / "issue.json", item["issue_sha256"]))
        prefix = (prior / "case", item["histories"], prior_issue["inputs"])
    return packet, measure_run(
        case, inputs, outputs, coords, log, len(ranks), end["native_s"], prefix, packet.get("healthy_point_ids")
    )


def measure_run(case, inputs, outputs, coords, log, ranks, elapsed, prefix=None, healthy_ids=None):
    if healthy_ids is None:
        healthy_ids = {str(i): i for i in measure.HEALTHY}
    probes = incoming_points(case, log, coords, healthy_ids)
    for name in ("surface_flow_0.dat", "surface_flow_1.dat"):
        check.checked(case / name, outputs[name])
    tables = histories(case, outputs, prefix, inputs)
    zones, stations, probes_native, healthy_native = measure.measure(
        case,
        outputs,
        expected_counts=None,
        probe_ids=tuple(probes.values()),
        healthy_ids=tuple(healthy_ids.values()),
        cold_sample_limit=30,
    )
    temperatures = {}
    valid_probes = True
    for index, (canonical, actual) in enumerate(probes.items(), 1):
        readings = [{k: float(row[f"AP{index}_{k}"]) for k in measure.PROBE_FIELDS} for row in tables["history_0.csv"]]
        valid_probes = valid_probes and all(check.physical_probe(r) for r in readings)
        for k, current in probes_native[str(actual)].items():
            if math.isfinite(current) and math.isfinite(readings[-1][k]):
                check.need(
                    math.isclose(readings[-1][k], current, rel_tol=2e-5, abs_tol=2e-5),
                    "Native history/terminal disagreement at " + canonical,
                )
        temperatures[canonical] = [r["T"] for r in readings]
    first_index = next(
        (i for i in range(12) if any(values[i] < check.FLOOR_K for values in temperatures.values())), None
    )
    first = (
        None
        if first_index is None
        else {
            "update": first_index + 1,
            "sites_K": {gid: vs[first_index] for gid, vs in temperatures.items() if vs[first_index] < check.FLOOR_K},
        }
    )
    flow = {k: v["relative"] for k, v in stations.items()}
    inlet = flow["inlet"]
    usable_inlet = math.isfinite(inlet) and inlet != 0
    agrees_with_history = usable_inlet and all(
        abs(stations[k]["absolute"] - n * float(tables["run.csv"][-1][key])) / abs(inlet) <= 0.002
        for k, (key, n) in check.STATIONS.items()
    )
    gaps = {
        "rotor": flow["mixout1"] - inlet - flow["hub_leak1"],
        "mixing": flow["mixin2"] - flow["mixout1"],
        "stator": flow["outlet"] - flow["mixin2"],
        "stage": flow["outlet"] - inlet - flow["hub_leak1"],
    }
    pct = {k: 100 * v / inlet if usable_inlet else None for k, v in gaps.items()}
    health = {canonical: healthy_native[str(i)] for canonical, i in healthy_ids.items()}
    checks = {
        "thermal": valid_probes
        and first is None
        and all(
            z["below_floor"] == z["invalid_rows"] == z["invalid_sst_rows"] == 0
            and z["minimum_K"] is not None
            and z["minimum_K"] >= check.FLOOR_K
            for z in zones
        ),
        "finite_native_histories": all(
            math.isfinite(float(value)) for table in tables.values() for row in table for value in row.values()
        ),
        "positive_ports": all(math.isfinite(x) and x > 0 for x in flow.values()),
        "station_history_agreement": agrees_with_history,
        **{k: v is not None and abs(v) <= 100 * mature_limiter.PEAK_BALANCE_LIMIT for k, v in pct.items()},
    }
    return {
        "checks": checks,
        "U12_protected_sites": health,
        "U12_terminal_scans": zones,
        "rotor_probe_K_per_update": temperatures,
        "first_monitored_crossing": first,
        "U12_signed_mass_imbalance_pct": pct,
        "U12_signed_ports_kg_s": flow,
        "same_candidate_U5_prefix_checked": prefix is not None,
        "native_ranks": ranks,
        "native_seconds": elapsed,
        "mesh_sha256": inputs[MESH],
        "initial_sha256": [inputs[k] for k in INPUT_FIELDS],
        "probe_native_ids": probes,
        "healthy_native_ids": healthy_ids,
        "outputs_sha256": outputs,
    }


def verify(path, pin):
    packet, report = read_packet(Path(path), pin)
    protection = None
    stock = report.pop("_verified_control", None)
    if "matched_stock_U12" in packet:
        ref = packet["matched_stock_U12"]
        _, stock = read_packet(Path(path).parent / ref["path"], ref["sha256"], is_stock=True)
    if stock is not None:
        protected = report["U12_protected_sites"]
        delta = {
            gid: {
                k: 100
                * abs(q[k] - stock["U12_protected_sites"][gid][k])
                / max(abs(stock["U12_protected_sites"][gid][k]), 1e-30)
                for k in ("rho", "T", "p")
            }
            for gid, q in protected.items()
        }
        protection = all(v <= wall_work.PRESERVATION_PCT for site in delta.values() for v in site.values())
        report["U12_protected_change_pct"] = delta
    report["U12_matched_stock_protection"] = protection
    failed = [k for k, v in report["checks"].items() if not v]
    if protection is False:
        failed.append("healthy_site_preservation")
    report["failed_checks"] = failed
    report["candidate_twelve_update_pass"] = False if failed else protection
    report["status"] = "fail" if failed else ("pass" if protection else "unavailable")
    if protection is None:
        report["unmeasured"] = ["Untreated original-mesh U12 control for same-update protected-site comparison"]
    report["temperature_floor_K"] = check.FLOOR_K
    report["mass_limit_pct"] = 100 * mature_limiter.PEAK_BALANCE_LIMIT
    report["protected_limit_pct"] = wall_work.PRESERVATION_PCT
    return check.json_numbers(report)
