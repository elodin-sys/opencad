"""Check a supplied eight-update native Stage 35 continuation on its original mature donor."""
import argparse
import base64
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update import mature_peak as peak

# Native issue and exit for #187, whose guest preserved the child event but no candidate CSV.
EARLY_ISSUE = "61707061e092b988ce27a0c03ac4f85f50446abca2de58eb41339256da6adff6"
EARLY_EXIT = "87ac1bbe5b7d6c76c5d7662a178c30b100b7c1190770b750197705d6b68ff3dd"
COARSE_MESH = "b645120e8be18c899e34880c10786ca7685bbd1fbecdffc4bf84e39f604907b8"
FLOOR_K = 100.0


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def pin(s):
    need(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s), "Expected SHA-256")
    return s


def read_file(path, expected, limit=2_000_000):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    need(len(raw) <= limit and hashlib.sha256(raw).hexdigest() == pin(expected), "Changed or oversized " + path.name)
    return raw


def scenario(grid):
    if grid == "fine":
        ref = json.loads(read_file(peak.FINE_DONOR, peak.FINE_DONOR_SHA256))
        return ref["mesh_sha256"], ref["points"], ref["donor_sha256"]
    need(grid == "coarse", "Unknown donor")
    rows = json.loads(read_file(peak.EVIDENCE, peak.EVIDENCE_SHA256))["donor"]["zones"]
    return COARSE_MESH, [r["points"] for r in rows], [r["full_native_sha256"] for r in rows]


def operating_point(issue_dir, files):
    decks = []
    for name in ("run.cfg", "zone_1_warm.cfg", "zone_2_warm.cfg"):
        key = "decks/candidate/" + name
        entries = {}
        for line in read_file(issue_dir / key, files[key], 200_000).decode("ascii").splitlines():
            setting, sep, value = line.partition("%")[0].partition("=")
            if sep:
                setting = setting.strip()
                need(setting not in entries, "Duplicate solver setting " + setting)
                entries[setting] = value.strip()
        decks.append(entries)
    master, rotor, stator = decks
    need(master["RESTART_SOL"] == "YES" and int(master["OUTER_ITER"]) == 8
         and master["REF_DIMENSIONALIZATION"] == "DIMENSIONAL" and master["KIND_TURB_MODEL"] == "SST"
         and float(master["GAMMA_VALUE"]) == 1.4 and float(master["GAS_CONSTANT"]) == 287.058,
         "Wrong restart duration or thermodynamic model for the dimensional census")
    def tokens(value):
        return value.strip(" ()").replace(",", " ").split()
    giles = tokens(master["MARKER_GILES"])
    inlet, outlet = giles.index("inlet"), giles.index("outlet")
    need(giles.count("inlet") == giles.count("outlet") == 1 and giles[inlet+1] == "TOTAL_CONDITIONS_PT"
         and list(map(float, giles[inlet+2:inlet+4])) == [101300, 288.2]
         and giles[outlet+1] == "STATIC_PRESSURE_1D" and float(giles[outlet+2]) == 100000
         and tokens(master["CONFIG_LIST"]) == ["zone_1_warm.cfg", "zone_2_warm.cfg"]
         and rotor["GRID_MOVEMENT"] == "ROTATING_FRAME" and stator["GRID_MOVEMENT"] == "NONE"
         and list(map(float, tokens(rotor["ROTATION_RATE"]))) == [0, 0, 1792.70796],
         "Wrong native row or peak operating condition")


def coarse_censuses(physical, donors):
    # This edition returned two scans of each full native output, including the minimum state's actual doubles.
    records = []
    for index, (zone, second) in enumerate(zip(physical["zone"], physical["independent_remote_census"], strict=True)):
        first = zone["census"][1]
        need(zone["source_sha256"] == donors[index] and zone["output_sha256"] == second["sha256"]
             and (first["points"], first["below_100"], first["min_id"]) ==
                 (second["points"], second["below_100"], second["minimum_id"])
             and math.isclose(first["min_K"], second["minimum_K"], rel_tol=0, abs_tol=2e-10),
             "Independent coarse full-zone scans disagree")
        values = second["minimum_raw"]
        packed = base64.b64encode(struct.pack("<" + ("13d" if index == 0 else "10d"), *values)).decode("ascii")
        records.append({"points": first["points"], "invalid_rows": first["invalid"], "cold_count": first["below_100"],
                        "first_cold_ids": first["first_cold"], "sha256": second["sha256"],
                        "minimum": {"id": first["min_id"], "K": second["minimum_K"], "le_f64": packed}})
    return records


def histories(paths, catalog, directory, count):
    need(set(paths) == set(peak.HISTORY_FILES), "Need master, rotor and stator native history")
    nonfinite = []
    for name in peak.HISTORY_FILES:
        info = catalog[name]
        raw = read_file(directory / paths[name], info["sha256"], 200_000)
        need(len(raw) == info["bytes"] and raw.endswith(b"\n"), "Incomplete native history " + name)
        _, rows = peak.native_history(raw, count)
        required = ("PressureOut_2[1]",) if name == "run.csv" else ("rms[Rho]", "rms[RhoE]", "rms[k]", "rms[w]")
        for i, row in enumerate(rows):
            need(all(k in row for k in required) and float(row["Time_Iter"]) == float(row["Inner_Iter"]) == 0,
                 "Invalid native history " + name)
            for key, value in row.items():
                if not math.isfinite(float(value)):
                    nonfinite.append({"stream": name, "update": i + 1, "column": key})
    return nonfinite


def diagnostic_solver(issue, iid, hardware, dispatch, receipt, code):
    stock = pin(hardware["elf_sha256"])
    target = pin(issue["files"]["instrumented/SU2_CFD"])
    binary = hardware["diagnostic_binary"]
    need(binary["path"] == "/case/instrumented/SU2_CFD" and binary["sha256"] == target != stock
         and dispatch["diagnostic_binary_sha256"] == target
         and (dispatch["input_sha256"], dispatch["registration_sha256"], dispatch["vm_uuid"], dispatch["boot_id"])
         == (iid, issue["row"], hardware["vm_uuid"], hardware["boot_id"]), "Crossed diagnostic launch or executable")
    witness = receipt["rank_witness"]
    child = receipt["child"]
    need((receipt["input_sha256"], receipt["row"], receipt["vm_uuid"], receipt["boot_id"], receipt["role"])
         == (iid, issue["row"], hardware["vm_uuid"], hardware["boot_id"], "candidate")
         and receipt["phase"] == ("native_refusal" if code else "native_completed")
         and type(child["rc"]) is int and (child["rc"] != 0) == (code != 0), "Crossed diagnostic child")
    token = hashlib.sha256((pin(dispatch["grant_sha256"]) + hardware["vm_uuid"] + iid).encode()).hexdigest()
    argv = dispatch["argv"]
    env = [v for i,v in enumerate(argv) if i and argv[i-1] == "--env" and v.startswith("OPENCAD_FINE_CHILD_TOKEN=")]
    need(env == ["OPENCAD_FINE_CHILD_TOKEN="+token] and argv[-2:] == ["--registered", issue["row"]]
         and (child if code else witness)["child_token"] == token, "Diagnostic process belongs to a different launch")
    ranks = {str(i) for i in range(368)}
    cpus, processes = witness["active_rank_to_cpu"], witness["rank_executable"]
    inode = binary["device_inode"]
    need(isinstance(inode, list) and len(inode) == 2 and all(type(n) is int and n >= 0 for n in inode)
         and set(cpus) == set(processes) == ranks and all(type(cpu) is int and cpu >= 0 for cpu in cpus.values())
         and all(isinstance(v, list) and len(v) == 3 and all(type(n) is int for n in v)
                 and v[0] > 0 and v[1:] == inode for v in processes.values())
         and len({v[0] for v in processes.values()}) == 368, "Incomplete rank, process or executable proof")
    topology = hardware["linux_cpu_to_socket_core"]
    cores = [topology[str(cpu)] for cpu in cpus.values()]
    need(all(isinstance(core, list) and len(core) == 2 and all(str(n).isdigit() for n in core) for core in cores)
         and len({tuple(map(int, core)) for core in cores}) == 368, "Diagnostic ranks reused a physical core")
    return {"solver_sha256": target, "platform_solver_sha256": stock, "advancing_diagnostic_ranks": len(ranks)}


def verify(packet_path, packet_pin, grid):
    directory = packet_path.parent
    packet = json.loads(read_file(packet_path, packet_pin))
    def record(name):
        ref = packet[name]
        return json.loads(read_file(directory / ref["path"], ref["sha256"]))
    issue, start, process = (record(n) for n in ("issue", "start", "exit"))
    iid = packet["issue"]["sha256"]
    mesh, points, donors = scenario(grid)
    issued, hardware = issue["files"], start["hardware"]
    need(start["issue_sha256"] == iid and issue["row"] == start["row"] and pin(issue["row"]),
         "Start belongs to a different native issue")
    need(issued["mesh.su2"] == mesh and [issued[f"inputs/initial_{i}.dat"] for i in range(2)] == donors
         and [z["sha256"] for z in start["actual_donor"]] == donors
         and [z["points"] for z in start["actual_donor"]] == points, "Wrong mesh or entering rotor/stator fields")
    operating_point((directory / packet["issue"]["path"]).parent, issued)
    code = process["exit"]
    need(type(code) is int and process["container_absent"] is True, "Unavailable native process status")
    result = {"grid": grid, "mesh_sha256": mesh, "donor_sha256": donors, "issue_sha256": iid,
              "solver_sha256": pin(hardware["elf_sha256"]), "process_exit": code, "passed": False,
              "floor_K": FLOOR_K, "formal_score": None}
    diagnostic = "instrumented/SU2_CFD" in issued
    need(diagnostic == ("diagnostic_binary" in hardware) == ("dispatch" in packet),
         "Missing or unexpected diagnostic executable proof")
    if diagnostic:
        child_receipt = record("child")
        dispatch = record("dispatch")
        grant_path = (directory / packet["dispatch"]["path"]).with_name("grant.json")
        grant = json.loads(read_file(grant_path, dispatch["grant_sha256"]))["grant"]
        need((grant["prepared_input_sha256"], grant["registration_entry_sha256"], grant["descriptor_sha256"],
              grant["binary_sha256"], grant["diagnostic_binary_sha256"])
             == (iid, issue["row"], dispatch["job_sha256"], hardware["elf_sha256"], issued["instrumented/SU2_CFD"]),
             "Dispatched authority and platform or child executable disagree")
        result.update(diagnostic_solver(issue, iid, hardware, dispatch, child_receipt, code))
    if code != 0:
        # The container may fail before a solver starts. Require its actual, candidate-specific child failure.
        child = json.loads(process["tail"].strip().splitlines()[-1])["native_refusal"]
        need(child["reason"] == "solver_nonzero" and child["role"] == "candidate" and type(child["rc"]) is int
             and child["rc"] != 0 and type(child["visible_rows"]) is int, "Unavailable candidate solver failure")
        count = child["visible_rows"]
        actual = packet["exit"]["sha256"]
        if "child" in packet:
            receipt = child_receipt if diagnostic else record("child")
            need(diagnostic == ("rank_executable" in receipt.get("rank_witness", {})),
                 "Issued executable and captured process evidence disagree")
            need(receipt["child"] == child and receipt["role"] == "candidate" and receipt["phase"] == "native_refusal"
                 and (receipt["row"], receipt["input_sha256"], receipt["vm_uuid"], receipt["boot_id"]) ==
                     (issue["row"], iid, hardware["vm_uuid"], hardware["boot_id"]), "Crossed native child failure")
            actual = packet["child"]["sha256"]
            if diagnostic:
                need(all(type(child[key]) is int and child[key] == 368 for key in
                         ("expected", "advancing", "unique_cpu", "max_in_window_ranks")),
                     "Diagnostic failure lacked all 368 advancing ranks")
                if "native_log" in packet:
                    info = receipt["files"]["native.log"]
                    need(info["status"] == "complete" and info["source_sha256"] == child["log"]["sha256"]
                         and info["source_bytes"] == child["log"]["n"], "No complete diagnostic child log")
                    raw = read_file(directory / packet["native_log"], info["source_sha256"], 8_000_000)
                    need(len(raw) == info["source_bytes"], "Incomplete diagnostic child log")
                    lines = raw.splitlines()
                    markers = [line for line in lines if line.startswith(b"SU2_NAN_RHS ")]
                    if markers:
                        need(len(markers) == 1 and b"SU2 has diverged (NaN detected)." in lines
                             and any(line.strip() == b'Error in "void CSolver::SetResidual_RMS(const CGeometry*, const CConfig*)":'
                                     for line in lines), "Ambiguous diagnostic or missing original native abort")
                        result["native_rhs_report"] = markers[0].decode("ascii")
            if "histories" in packet:
                catalog = {n: {"bytes": r["source_bytes"], "sha256": r["source_sha256"]}
                           for n, r in receipt["files"].items() if r["status"] == "complete"}
                histories(packet["histories"], catalog, directory, count)
        else:
            need((iid, actual) == (EARLY_ISSUE, EARLY_EXIT), "No native child linked to this issue")
        return {**result, "native_updates_reported": count if count >= 0 else None, "endpoint": None, "native_output_sha256": {"candidate": actual}}

    receipt, end = record("arm"), record("end")
    actual = packet["arm"]["sha256"]
    need(end["arms"]["candidate"] == actual and receipt["arm"] == "candidate"
         and receipt["row"] == end["row"] == start["row"] and end["payload_sha256"] == iid
         and (end["vmuuid"], end["boot_id"]) == (hardware["vm_uuid"], hardware["boot_id"])
         and type(receipt["active"]["code"]) is int and receipt["active"]["code"] == 0, "Incomplete native candidate return")
    active = receipt["active"]
    times = active["rows_elapsed_s"]
    ranks = active["active_rank_to_cpu"]
    if diagnostic:
        witness = child_receipt["rank_witness"]
        need(ranks == witness["active_rank_to_cpu"] and times == witness["rows_elapsed_s"]
             and active["native_log_sha256"] == child_receipt["files"]["native.log"]["source_sha256"],
             "Completed candidate activity differs from its diagnostic process")
    need(ranks and times and pin(active["native_log_sha256"])
         and all(1 <= int(k) <= 8 and 0 <= t <= active["wall_s"] for k, t in times.items()),
         "No native solver activity or growing history from the successful child")
    raw = receipt["physical"]["raw_native"]
    nonfinite = histories(packet["histories"], raw, directory, 8)
    records = receipt["physical"]["zone"] if grid == "fine" else coarse_censuses(receipt["physical"], donors)
    for i, row in enumerate(records):
        info = raw[f"restart_{i}.dat"]
        width = (13, 10)[i]
        need(pin(row["sha256"]) == info["sha256"] and info["bytes"] == 20 + 33 * width + points[i] * width * 8,
             "Full native field and its census differ")
    need([r["points"] for r in records] == points and
         all(type(r["invalid_rows"]) is int and 0 <= r["invalid_rows"] <= r["points"] for r in records),
         "Invalid complete-field census coverage")
    if any(r["invalid_rows"] for r in records):
        return {**result, "native_updates_reported": 8, "endpoint": None,
                "invalid_native_rows_by_zone": [r["invalid_rows"] for r in records],
                "native_output_sha256": {"candidate": actual}}
    zones = peak.fine_census(records, points, FLOOR_K)
    if nonfinite:
        result["nonfinite_native_history"] = nonfinite
    return {**result, "passed": not nonfinite and all(z["minimum_K"] >= FLOOR_K and z["cold_count"] == 0 for z in zones),
            "native_updates_reported": 8, "endpoint": zones, "native_output_sha256": {"candidate": actual}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", required=True, type=Path)
    parser.add_argument("--packet-sha256", required=True)
    parser.add_argument("--grid", choices=("fine", "coarse"), default="fine")
    args = parser.parse_args()
    try:
        result = verify(args.packet, args.packet_sha256, args.grid)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ValueError, struct.error) as exc:
        print(json.dumps({"status": "unavailable", "error": str(exc)}))
        return 2
    print(json.dumps(result, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
