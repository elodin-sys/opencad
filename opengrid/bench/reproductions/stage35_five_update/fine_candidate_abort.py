"""Replay Stage 35's captured fine-peak candidate failure against the earlier stock history."""
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import Path

from stage35_five_update import mature_peak

PACKET = Path(__file__).with_name("fine-peak-candidate-189.zip")
PACKET_SHA256 = "273a8da728be77d5cd90385a45c2b37ea8e27b100bab8eb788a5508a190c06f4"
SETTLEMENT = "e2b6c6579f0bb5dc257bbfbf92c49732e904504ea0d9cd396928b53f6f9e2d02"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(packet=PACKET):
    require(hashlib.sha256(packet.read_bytes()).hexdigest() == PACKET_SHA256, "Changed fine candidate capture")
    with zipfile.ZipFile(packet) as archive:
        def read_json(name):
            return json.loads(archive.read(name))

        entry = read_json("registered-189.json")
        issue = read_json("input/issue.json")
        start = read_json("captured/start.json")
        receipt = read_json("captured/diagnostic/receipt.json")
        evidence = read_json("scientific-result.json")
        capture = read_json("candidate-capture.json")
        child = receipt["child"]
        require(entry["attempt"] == 189 and entry["calibration"] == issue["row"] == start["row"] == receipt["row"]
                and entry["release"] == issue["source_release"]
                and start["issue_sha256"] == receipt["input_sha256"] == hashlib.sha256(archive.read("input/issue.json")).hexdigest()
                and capture == evidence["capture"] and capture["capture_verified"]
                and hashlib.sha256(archive.read("candidate-capture.json")).hexdigest() == evidence["capture_sha256"]
                and hashlib.sha256(archive.read("captured/verified.json")).hexdigest() == capture["verified.json"]
                and capture["native_exit"] == child["rc"] == read_json("native-exit.json")["exit"] == 1
                and evidence["settlement"]["sha256"] == SETTLEMENT and evidence["formal_score"] is None
                and receipt["role"] == child["role"] == "candidate" and issue["stock_same_boot"] is False,
                "Unverified registered candidate failure or stock provenance")

        streams = {}
        log = ""
        for name, record in receipt["files"].items():
            raw = archive.read("captured/diagnostic/" + name)
            require(record["status"] == "complete" and len(raw) == record["source_bytes"] == record["kept_bytes"]
                    and hashlib.sha256(raw).hexdigest() == record["source_sha256"] == record["kept_sha256"],
                    f"Incomplete original {name}")
            if name == "native.log":
                log = raw.decode("utf-8")
                continue
            witness = receipt["rank_witness"]["streams_at_exit"][name]
            require(witness["sha256"] == record["source_sha256"], f"{name} differs from its child-exit witness")
            columns = {"PressureOut_2[1]"} if name == "run.csv" else {"rms[Rho]", "rms[k]", "rms[w]"}
            reader = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
            header = [key.strip() for key in next(reader, [])]
            require(len(header) == len(set(header)) and columns <= set(header), f"Invalid {name} columns")
            rows = [dict(zip(header, map(float, row), strict=True)) for row in reader]
            counters = [(r["Time_Iter"], r["Outer_Iter"], r["Inner_Iter"]) for r in rows]
            require(counters == [(0, i, 0) for i in range(4)] and child["visible_rows"] == 4
                    and all(math.isfinite(x) for r in rows for x in r.values()),
                    f"Expected four complete finite rows in {name}")
            streams[name] = rows
    require(set(streams) == set(mature_peak.HISTORY_FILES), "Missing master, rotor or stator history")
    site = re.search(r'Error in "(void CSolver::SetResidual_RMS\([^"]+\))":\s*-+\s*SU2 has diverged \(NaN detected\)\.', log)
    reporter = re.search(r"MPI_ABORT was invoked on rank (\d+) in communicator MPI_COMM_WORLD\s+with errorcode 1\.", log)
    require(site and reporter and log.count("Barth-Jespersen slope-limiting method.") == 2,
            "Missing native limiter, residual failure site or MPI abort")
    probes = re.findall(r"^Probe AP(\d+)_T is using global point (\d+), distance from target location is 0$", log, re.M)
    ranks = receipt["rank_witness"]["active_rank_to_cpu"]
    cores = {tuple(start["hardware"]["linux_cpu_to_socket_core"][str(cpu)]) for cpu in ranks.values()}
    require(set(map(int, ranks)) == set(range(368)) and len(cores) == child["advancing"] == 368,
            "Missing native active-rank or distinct physical-core witness")

    donor = mature_peak.fine_temperature("donor", 100.0)
    stock = mature_peak.fine_temperature("stock", 100.0)
    with zipfile.ZipFile(mature_peak.FINE_HISTORIES) as previous:
        prior_start = json.loads(previous.read("start.json"))
        stock_ref = hashlib.sha256(previous.read("partial-stock-status.json")).hexdigest()
    require(stock_ref == issue["stock_reference_sha256"] == capture["stock_reference_sha256"]
            and prior_start["hardware"]["boot_id"] != start["hardware"]["boot_id"] == receipt["boot_id"]
            and prior_start["hardware"]["elf_sha256"] == start["hardware"]["elf_sha256"]
            and prior_start["issue_sha256"] == issue["original_issue_sha256"]
            and donor["full_native_sha256"] == [z["sha256"] for z in start["actual_donor"]]
            == [issue["files"][f"inputs/initial_{z}.dat"] for z in range(2)]
            and probes == [(str(i), gid) for i, gid in enumerate(donor["original_tips"], 1)],
            "Candidate and stock do not bind the same donor, executable and probe locations")

    updates = []
    for i, row in enumerate(streams["history_0.csv"]):
        candidate = {gid: row[f"AP{n}_T"] for n, gid in probes}
        updates.append({"update": i + 1, "candidate_tip_K": candidate,
                        "stock_tip_K": {gid: stock["original_tips"][gid]["eight_readings_K"][i] for _, gid in probes},
                        "candidate_stator_outlet_Pa": streams["run.csv"][i]["PressureOut_2[1]"]})
    return {"status": "observed_native_failure", "grid": "fine", "attempt": 189, "calibration": entry["calibration"],
            "settlement_sha256": SETTLEMENT, "capture_sha256": evidence["capture_sha256"],
            "full_native_log_sha256": receipt["files"]["native.log"]["source_sha256"],
            "donor_updates": donor["original_updates"], "donor_tip_K": {gid: s["terminal_K"] for gid, s in donor["original_tips"].items()},
            "stock_attempt": 187, "stock_reference_sha256": stock_ref, "same_boot_stock": False,
            "native_exit": child["rc"], "native_seconds": child["wall_s"], "active_ranks": child["advancing"],
            "distinct_physical_cores": len(cores), "mpi_abort_reporter_rank": int(reporter.group(1)),
            "diagnostic": "SU2 has diverged (NaN detected).", "detection_site": site.group(1),
            "originating_zone": None, "originating_equation": None, "all_printed_rows_finite": True,
            "last_printed_rms": {name: {k: v for k, v in streams[file][-1].items() if k.startswith("rms[")}
                                 for name, file in (("rotor", "history_0.csv"), ("stator", "history_1.csv"))},
            "updates": updates,
            "whole_zone_endpoint": None, "formal_score": None}
