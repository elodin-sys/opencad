"""Read the native seventh wall update on the two-ring mesh and its three probe histories."""
import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path

from stage35_five_update import first_crossing

HERE = Path(__file__).resolve().parent
TRACE = "2f4c7427d557bda43f7eb3c3e013c28ccb2d1faf7b99fc49266aba6bf04c0505"
PROBES = {"AP1": "2406162", "AP2": "2406416", "AP3": "2406161"}
PHASES = ("wall-pre", "wall-post", "assembled", "solved", "accepted")
require = first_crossing.require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def history_prefix(original, observed):
    require(observed == b"".join(original.splitlines(keepends=True)[:8]),
            "Observed native records differ from the untreated seven-update history")
    reader = csv.DictReader(io.StringIO(observed.decode("ascii")), skipinitialspace=True)
    reader.fieldnames = [s.strip() for s in reader.fieldnames]
    rows = list(reader)
    require(len(rows) == 7, "Incomplete observed history")
    return rows


def point(label, gid, phases, history):
    records = [phases[k]["rows"][gid] for k in PHASES]
    require(all(row["global"] == int(gid) for row in records), "Different native point")
    before, reset, assembled, solved, accepted = records
    require(before["old"] == before["u"] == reset["u"] == assembled["u"] == solved["u"]
            and reset["old"] == assembled["old"] == solved["old"],
            "Wall trace mixes the working gas and the implicit update base")
    require(all(row["grid_velocity"] == before["grid_velocity"] for row in records),
            "Blade speed changed within one update")
    samples = [{key: float(r[f"{label}_{key}"]) for key in ("RHO", "U", "V", "W", "K", "T")}
               for r in history[-2:]]
    trace = dict(wall_pre_U=before["u"], wall_post_Old=reset["old"], accepted_U=accepted["u"],
                 wall_velocity_m_s=reset["grid_velocity"], solved_direction=phases["solved"]["directions"][gid],
                 relaxation=accepted["alpha"])
    values = first_crossing.wall_row(trace, before["grid_velocity"], *samples)
    return {"global_id": int(gid), **values}


def replay():
    from stage35_five_update import two_ring_twelve

    raw = (HERE / "two-ring-wall-row.zip").read_bytes()
    original = two_ring_twelve.PACKET.read_bytes()
    require(digest(raw) == TRACE and digest(original) == two_ring_twelve.PACKET_SHA256,
            "Different archived wall trace or untreated run")
    with zipfile.ZipFile(io.BytesIO(raw)) as trace, zipfile.ZipFile(io.BytesIO(original)) as reference:
        source = json.loads(trace.read("sources.json"))
        audit = json.loads(trace.read("result.json"))
        issue = json.loads(trace.read("issue.json"))
        require(audit["issue"] == digest(trace.read("issue.json"))
                and issue["registered"] == digest(trace.read("registered.json"))
                and issue["sources"] == digest(trace.read("sources.json"))
                and source["issue280"] == digest(reference.read("issue.json"))
                and source["inputs"] == json.loads(reference.read("issue.json"))["inputs"],
                "Different issued case, native mesh or starting fields")
        files = {}
        for name, pin in audit["native_files"].items():
            data = trace.read("case/" + name)
            require(digest(data) == pin, f"Native digest differs for {name}")
            files[name] = data
        tables = {n: history_prefix(reference.read(n), files[n])
                  for n in ("run.csv", "history_0.csv", "history_1.csv")}
    require(audit["active_ranks"] == 8 and source["elf"] == audit["elf"]
            and files["binary.sha256"].split()[0].decode() == source["elf"],
            "Native executable or rank count differs")
    sites = {}
    for rank in range(8):
        done = json.loads(files[f"row-done-{rank}.json"])
        require(done["rank"] == rank and done["exit"] == [0], "Missing rank completion")
        owner, *events = [json.loads(x) for x in files[f"row-rank-{rank}.jsonl"].splitlines()]
        require(owner["rank"] == rank and owner["kind"] == "ownership", "Invalid native owner")
        for label, gid in PROBES.items():
            if gid not in owner["owned"]:
                continue
            require(label not in sites and tuple(e["phase"] for e in events) == PHASES
                    and all((e["rank"], e["zone"], e["outer"]) == (rank, 0, 6) for e in events),
                    "Missing, duplicated or unrelated native wall events")
            sites[label] = point(label, gid, {e["phase"]: e for e in events}, tables["history_0.csv"])
    require(sites.keys() == PROBES.keys(), "Missing native temperature probe")
    floor = first_crossing.FLOOR_K
    return {"status": "pass" if all(s["next_accepted_K"] >= floor for s in sites.values()) else "fail",
            "completed_native_updates": 7, "matched_untreated_histories": 3,
            "floor_K": floor, "probes": sites}
