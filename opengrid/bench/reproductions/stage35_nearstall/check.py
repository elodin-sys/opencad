"""Replay the public November 27 Stage 35 native abort and its same-grid finite control."""

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVIDENCE_SHA256 = "14bae1aeca3f8fde203dfa188157012fc0e7c75897f30f3f95a33ac096706120"
MESH_SHA256 = "b645120e8be18c899e34880c10786ca7685bbd1fbecdffc4bf84e39f604907b8"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked_sources(path, archive):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == EVIDENCE_SHA256, "Unrecognized or incomplete historical evidence.")
    packet = json.loads(raw)
    sources = packet["sources"]
    if archive is not None:
        for name, record in sources.items():
            with (archive / name).open("rb") as stream:
                digest = hashlib.sha256()
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                require(digest.hexdigest() == record["sha256"], f"Changed source {name}")
                for item in record["excerpts"].values():
                    stream.seek(item["offset"])
                    expected = item["text"].encode("utf-8")
                    require(stream.read(len(expected)) == expected, f"Excerpt is not at its source offset in {name}")
    return sources


def residual_row(line):
    _, index, rotor, stator, _ = line.strip().split("|")
    values = [float(rotor), float(stator)]
    require(all(math.isfinite(v) for v in values), "Expected the original printed finite density residuals.")
    return int(index), values


def replay(path, case, archive=None):
    sources = checked_sources(path, archive)

    def excerpt(name, label):
        return sources[name]["excerpts"][label]["text"]

    mesh = json.loads("{" + excerpt("manifest.json", "coarse_mesh").strip().rstrip(",") + "}")
    require(mesh == {"frozen_mesh_cells": 4380059, "frozen_mesh_sha256": MESH_SHA256}, "Different coarse grid.")
    slots = json.loads("{" + excerpt("manifest.json", "case_map") + "}")
    cases = {}
    for name in ("nearstall", "peak"):
        definition = json.loads("{" + excerpt("level-1/cases.json", name) + "}")
        require(definition == {"dir": name, "held": False, "run": True}, "The public operating point changed.")
        done = json.loads(excerpt(f"level-1/{name}/done.json", "configuration") + "}")
        require(all(done[k] == slots[name][k] for k in ("code", "ranks", "retries")), "Completion/mesh roster mismatch.")
        source = f"level-1/{name}/log.su2" + (".0" if name == "nearstall" else "")
        x = sources[source]["excerpts"]
        counts = [int(x[k]["text"].split()[0]) for k in ("rotor_points", "stator_points")]
        cfl = [float(x[k]["text"].split(":")[-1]) for k in ("cfl_rotor", "cfl_stator")]
        require(counts == [2541800, 1952157] and done["ranks"] == 368 and cfl == [10, 10], "Native mesh or run mismatch.")
        outer, first = residual_row(x["first"]["text"])
        require(outer == 0, "Missing first printed values.")
        cases[name] = {
            "outlet_pressure_pa": done["outlet_pressure"],
            "case_exit_code": done["code"],
            "first_printed_rotor_stator_log10_density_residual": first,
            "native_log_sha256": sources[source]["sha256"],
        }

    timeline = []
    for key in ("start", "retry"):
        event = json.loads(excerpt("level-1/monitor.jsonl", key))
        snap = event["snapshot"]
        require(event["job"] == "level-1" and event["metadata"]["cells"] == 4380059
                and snap["case"] == "nearstall" and snap["config"] == "run.cfg", "Different monitor occurrence.")
        require(snap["files"]["history"]["path"] == "nearstall/history.csv", "Unexpected history file.")
        timeline.append(snap)
    start, retry = timeline
    require((start["attempt"], retry["attempt"]) == (0, 1) and start["iteration"] == 1499, "Missing retry boundary.")
    # The start snapshot still describes the 1,500-row preceding search. Both fixed-width files include a header.
    width, remainder = divmod(start["files"]["history"]["size"], int(start["iteration"]) + 2)
    require(remainder == 0 and width == 1314, "Unverified product history width.")
    records, remainder = divmod(retry["files"]["history"]["size"], width)
    rows = records - 1
    ended = retry["files"]["history"]["mtime"]
    stop = retry["files"]["progress"]["mtime"]
    require(remainder == 0 and 0 <= stop - ended < 2 and start["files"]["progress"]["mtime"] < ended
            and rows == 14 and int(retry["iteration"]) == rows - 1, "No authenticated short first attempt.")

    failed_log = sources["level-1/nearstall/log.su2.0"]["excerpts"]
    mpi = re.fullmatch(r"MPI_ABORT was invoked on rank (\d+) in communicator MPI_COMM_WORLD\nwith errorcode (\d+)\.\n",
                       failed_log["mpi"]["text"])
    require(mpi is not None and tuple(map(int, mpi.groups())) == (39, 1)
            and "CSolver::SetResidual_RMS(" in failed_log["site"]["text"]
            and "SU2 has diverged (NaN detected)." in failed_log["nan"]["text"]
            and "Error Exit" in failed_log["nan"]["text"] and cases["nearstall"]["case_exit_code"] == 1,
            "Missing native NaN/abort signature.")
    cases["nearstall"].update(status="observed_native_nan", reporter_rank=int(mpi[1]), written_rows=rows,
                             last_written_outer=rows - 1, first_bad_point_or_equation=None)
    peak_log = sources["level-1/peak/log.su2"]["excerpts"]
    last, last_residual = residual_row(peak_log["last"]["text"])
    require(last == 7999 and cases["peak"]["case_exit_code"] == 0
            and "Exit Success (SU2_CFD)" in peak_log["success"]["text"], "Missing real finite control termination.")
    cases["peak"].update(status="completed_native_control", last_printed_outer=last,
                         last_printed_rotor_stator_log10_density_residual=last_residual)
    require(cases["nearstall"]["outlet_pressure_pa"] == 142686.411328125
            and cases["peak"]["outlet_pressure_pa"] == 100000, "Different operating-state provenance.")
    return {"assessment": cases[case]["status"], "case": case, "same_grid_cases": cases,
            "mesh_sha256": MESH_SHA256, "mesh_cells": 4380059, "ranks": 368,
            "archive_source_bytes_checked": archive is not None, "native_restart_replayed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("nearstall", "peak"), default="nearstall")
    parser.add_argument("--evidence", type=Path, default=HERE / "evidence.json",
                        help="Use another copy of the pinned excerpt packet.")
    parser.add_argument("--archive", type=Path, help="Also check the original files and excerpt offsets in this archive.")
    args = parser.parse_args()
    try:
        result = replay(args.evidence, args.case, args.archive)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"assessment": "unverified", "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 1 if result["assessment"] == "observed_native_nan" else 0


if __name__ == "__main__":
    sys.exit(main())
