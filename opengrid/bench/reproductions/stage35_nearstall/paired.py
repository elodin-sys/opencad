"""Verify a prospectively registered 20-update comparison from a captured Stage 35 abort."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import struct
import sys
from decimal import Decimal
from pathlib import Path
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_nearstall.check import MESH_SHA256, replay, require

LEDGER = HERE.parents[3] / "truth/calibration-log.yaml"
ROLES = ("stock_high", "candidate_high", "stock_healthy", "candidate_healthy")
WINDOW, RANKS = 20, 368
POINTS = (2541800, 1952157)
STOCK = "e0e8e2aa723911ab4ed2a836c6dbe9f47f2ff4243d3e2c79908d53697e236c66"
INLET = "7e6d2976bda778f5fa7764db3651048eca400dc662432c22dcd1bd68efd79813"
FILES = ("log.su2", "run.csv", "history_0.csv", "history_1.csv")
VOLUMES = ("restart_0.dat", "restart_1.dat")
CAPTURE = ("log.su2", "native-master.csv", "native-rotor.csv", "native-stator.csv")
ZONES = ("zone_1_warm.cfg", "zone_2_warm.cfg")
CAPTURE_DRIVER = "b4121f3d50575d02d03f926dff34e72b91b97716d8db60244fec077271361a9a"
ZONE_PINS = (
    "fd8d4005826461edfb3a610ea8a46035b382b39c76c91f27ecf9cb2097464d12",
    "618d23a7707e7b52fe5ee987fbc1596cd14dc8b41ddecb5c41ed78d2096c5712",
)
PEAK_ROTOR = "eeec15318dd95315a582030cce5fa294af94810719360582672cc8eea2343ca0"
PEAK_INLET = "807e02048bf4ae4b83af8b5c5d2dc1feef92d711b71a2e120464a2fd2a030712"


def boundary_edition(state, zones, inlets):
    if tuple(zones) == ZONE_PINS and tuple(inlets) == (INLET, INLET):
        return "November near-stall rotor and leakage"
    if state == "healthy" and tuple(zones) == (PEAK_ROTOR, ZONE_PINS[1]) and tuple(inlets) == (PEAK_INLET, PEAK_INLET):
        return "November peak rotor and leakage"
    raise ValueError("Different or crossed November stage rotor, stator and leakage inputs")


DIRECT_MASTERS = {
    "neighbor": "882837a3665365e0d1958c732af591d5fbed4c56c0459b41e5db68c2ad13d2fd",
    "ramped": "e1fe55b0816f4a35b82170a2eeab6b0f01c820870c75c74290c07f09dc0cb437",
}
ARGV = ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"]


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(s):
    require(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s), "Invalid SHA-256")
    return s


def pinned(root, ref):
    path = root / ref["path"]
    require(path.is_file() and sha(path) == digest(ref["sha256"]), f"Changed or missing {path}")
    return path


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Duplicate JSON keys")
        return obj

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def source_order(rows, chain):
    """Each source issue and its independently sealed return occupies a distinct earlier ledger entry."""
    indices = []
    for key, digest_ in chain:
        matches = [i for i, row in enumerate(rows) if row.get("case") == "stage-35" and row.get(key) == digest_]
        require(len(matches) == 1, "Missing or unordered independent source issue or return")
        indices.append(matches[0])
    require(indices == sorted(set(indices)), "Missing or unordered independent source issue or return")


def authority(profile, comparison, ledger, ordinary_issues=(), source_chain=()):
    """Both records come from the normal coordinator ledger, never the input packet."""
    enrolled = sealed = None
    earlier = set()
    import yaml

    try:
        rows = yaml.safe_load(ledger.read_bytes())["entries"]
    except yaml.YAMLError as exc:
        raise ValueError("Invalid coordinator ledger") from exc
    for i, row in enumerate(rows):
        if row.get("case") != "stage-35":
            continue
        if "stage35_ordinary_source_issue_sha256" in row and enrolled is None:
            earlier.add(digest(row["stage35_ordinary_source_issue_sha256"]))
        if row.get("stage35_nearstall_profile_sha256") == profile:
            require(enrolled is None and not row.get("stage35_nearstall_comparison_sha256"), "Ambiguous profile")
            enrolled = i
            entry_sha = hashlib.sha256(
                json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str).encode()
            ).hexdigest()
        if row.get("stage35_nearstall_comparison_sha256") == comparison:
            require(
                enrolled is not None and sealed is None and row.get("source_profile_sha256") == profile,
                "Missing independent return after profile",
            )
            sealed = i
    require(enrolled is not None and sealed is not None and enrolled < sealed, "No registered profile and return")

    require(
        set(ordinary_issues) <= earlier,
        "Ordinary source issue was not independently registered before the comparison profile",
    )
    source_order(rows[:enrolled], source_chain)
    return entry_sha


def csv_rows(raw, required, limit):
    rows = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True, strict=True)
    header = [v.strip() for v in next(rows, ())]
    require(
        len(header) == len(set(header)) and set(header) >= required | {"Time_Iter", "Outer_Iter", "Inner_Iter"},
        "Incomplete or duplicated native history columns",
    )
    out = []
    for i, values in enumerate(rows):
        require(i < limit and len(values) == len(header), "Long, malformed or truncated history")
        row = dict(zip(header, map(float, values)))
        require(
            (row["Time_Iter"], row["Outer_Iter"], row["Inner_Iter"]) == (0, i, 0),
            "Crossed, duplicate or skipped coupled update",
        )
        out.append(row)
    require(out, "No finite starting row")
    return header, out


def observed(log, histories, code, limit, cfl, configured_updates):
    text = log.decode("utf-8", errors="strict")
    require(
        type(code) is int
        and code >= 0
        and text.count("Begin Solver") == 1
        and [int(x) for x in re.findall(r"(?m)^\s*(\d+) grid points before partitioning\.", text)] == list(POINTS)
        and [float(x) for x in re.findall(r"Courant-Friedrichs-Lewy number:\s*([^\s]+)", text)] == cfl
        and re.findall(r"Transferring using a mixing-plane interface from donor zone (\d+) to target zone (\d+)", text)
        == [("1", "0"), ("0", "1")],
        "Wrong mesh, CFL, coupled stage or solver occurrence",
    )
    configured = [int(n) for n in re.findall(r"Maximum number of solver outer iterations:\s*(\d+)\.", text)]
    require(
        configured and all(n == configured_updates for n in configured),
        "Native executable loaded a different update count",
    )
    coupled = ("MassFlowIn_1[1]", "MassFlowOut_1[1]", "MassFlowIn_2[1]", "MassFlowOut_2[1]", "PressureOut_2[1]")
    gas = {"rms[Rho]", "rms[RhoU]", "rms[RhoV]", "rms[RhoW]", "rms[RhoE]", "rms[k]", "rms[w]"}
    tables = [csv_rows(raw, required, limit) for raw, required in zip(histories, (set(coupled), gas, gas), strict=True)]
    rows = [t[1] for t in tables]
    m, r, s = map(len, rows)
    require(m <= s <= r <= m + 1, "Unmatched zones or stale master history")
    tail = text.split("Begin Solver", 1)[1]
    table = re.search(r"\|\s*Outer_Iter\s*\|\s*rms\[Rho\]\[0\]\s*\|\s*rms\[Rho\]\[1\]\s*\|", tail)
    require(table is not None, "Missing two-zone native residual table")
    # Only parse this table's three-column rows. Output can print less often than it writes CSV.
    numbers = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    lines = re.findall(rf"(?m)^\|\s*(\d+)\s*\|\s*({numbers})\s*\|\s*({numbers})\s*\|\s*$", tail[table.end() :])
    indices = [int(a[0]) for a in lines]
    require(indices and indices[0] == 0 and indices == sorted(set(indices)) and indices[-1] < m, "Unbound summary rows")
    for line, i in zip(lines, indices):
        for zone, number in enumerate(line[1:], 1):
            printed = Decimal(number)
            # Six displayed decimals normally bind both source CSVs despite their higher printed precision.
            require(
                printed.as_tuple().exponent <= -4
                and abs(rows[zone][i]["rms[Rho]"] - float(printed))
                <= float(Decimal(5).scaleb(printed.as_tuple().exponent - 1)) + 1e-9,
                "Native log and rotor/stator histories disagree",
            )
    aborts = re.findall(
        r"MPI_ABORT was invoked on rank (\d+) in communicator MPI_COMM_WORLD\s+with errorcode (\d+)\.", tail
    )
    nan = "CSolver::SetResidual_RMS(" in tail and "SU2 has diverged (NaN detected)." in tail and "Error Exit" in tail
    ok = "Exit Success (SU2_CFD)" in tail
    if code:
        require(
            nan and aborts and all(0 <= int(a) < RANKS and int(b) != 0 for a, b in aborts) and not ok and m < limit,
            "No bounded native residual-NaN abort",
        )
    else:
        require(ok and not nan and not aborts and m == s == r, "Incomplete or contradictory native success")
    finite = all(math.isfinite(v) for table_rows in rows for row in table_rows for v in row.values())
    positive = all(row[k] > 0 for row in rows[0] for k in coupled)
    require(all(math.isfinite(rows[z][0]["rms[Rho]"]) for z in (1, 2)), "Missing finite initial residual")
    return {
        "rows": [m, r, s],
        "last_completed_outer": m - 1,
        "first_residual_abort": bool(code),
        "completed": not code and finite and positive,
        "all_finite": finite,
        "positive_flow_pressure": positive,
        "printed_outer": indices,
        "reporter_ranks": [int(a) for a, _ in aborts],
        "columns": [t[0] for t in tables],
    }


def master(raw, pressure, shorten=False):
    simple = {}
    for line in raw.decode("ascii").splitlines():
        line = line.partition("%")[0].strip()
        if "=" in line:
            k, v = [x.strip() for x in line.split("=", 1)]
            require(k not in simple, "Duplicated configuration setting")
            simple[k] = v
    require(
        simple["MESH_FILENAME"] == "../mesh.su2"
        and simple["SOLUTION_FILENAME"] == "initial.dat"
        and simple["INLET_FILENAME"] == "inlet_leak.dat"
        and simple["RESTART_SOL"] == "YES"
        and simple["MULTIZONE"] == "YES"
        and [v.strip() for v in simple["CONFIG_LIST"].strip("()").split(",")] == list(ZONES)
        and simple["KIND_TURB_MODEL"] == "SST",
        "Unmatched startup, zone order or load files",
    )
    tokens = [v.strip() for v in simple["MARKER_GILES"].strip("()").split(",")]
    require(
        tokens.count("outlet") == 1
        and tokens[tokens.index("outlet") + 1] == "STATIC_PRESSURE_1D"
        and Decimal(tokens[tokens.index("outlet") + 2]) == Decimal(format(pressure, ".9g")),
        "Wrong physical pressure",
    )
    count = int(simple["OUTER_ITER"])
    require(count >= WINDOW if shorten else count == WINDOW, "Wrong update bound")
    require(float(simple["CFL_NUMBER"]) == 10 and simple["CFL_ADAPT"] == "YES", "Different startup CFL")
    shortened = re.sub(rb"(?m)^(\s*OUTER_ITER\s*=\s*)\d+(?=\s*(?:%[^\r\n]*)?$)", rb"\g<1>20", raw)
    return shortened, count, simple.get("RAMP_OUTLET", "NO") == "YES"


def volume(path, zone, stamp):
    require(stamp["bytes"] == path.stat().st_size and sha(path) == digest(stamp["sha256"]), "Entering field changed")
    with path.open("rb") as f:
        magic, nvar, npoint, z1, z2 = struct.unpack("<5i", f.read(20))
        names = (
            [f.read(33).split(b"\0", 1)[0].decode("ascii").strip('"') for _ in range(nvar)] if 0 < nvar < 100 else []
        )
    require(
        magic == 535532
        and npoint == POINTS[zone]
        and z1 == z2 == 0
        and len(names) == len(set(names)) == nvar
        and {"x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"} <= set(names)
        and stamp["bytes"] == 20 + 33 * nvar + 8 * nvar * npoint,
        "Incomplete native two-zone start",
    )
    return stamp["sha256"]


def thermal_fields(paths, pair):
    from stage35_thermal import BASE_FIELDS, GRID_VELOCITY, scan

    out = []
    for z, (path, h) in enumerate(zip(paths, pair, strict=True)):
        x = scan(path, h, BASE_FIELDS + (() if z else GRID_VELOCITY))
        require(x["points"] == POINTS[z], "Different native zone point count")
        out.append(x)
    return out


def source_thermal(paths, pair, healthy):
    thermal = thermal_fields(paths, pair)
    for z, x in enumerate(thermal):
        require(not x["invalid_rows"], "Invalid native source volume")
        if healthy:
            require(not x["below_floor"], f"Cold incoming healthy source: zone {z} minimum {x['minimum_K']:.9g} K")
    return thermal


def source(root, spec, state, ordinary_issues=()):
    """Consume the real first-failure receiver and bulk members, never an excerpt or a 'matched' flag."""
    if spec.get("kind") == "stopped-search-final":
        from stage35_nearstall import split_source

        return split_source.intake(root, spec, state, ordinary_issues)
    if spec.get("kind") == "ordinary-checkpoint":
        from stage35_nearstall.ordinary_source import intake

        return intake(sys.modules[__name__], root, spec, state, ordinary_issues)
    require("kind" not in spec or spec["kind"] == "public-capture", "Unknown source receiver")
    where = pinned(root, spec["receipt"])
    packet = where.parent
    receipt = read(where)
    capture = read(pinned(packet, {"path": "capture.json", "sha256": receipt["packet_sha256"]}))
    occpath = pinned(root, spec["occurrence"])
    occ = read(occpath)
    rank = read(pinned(root, spec["rank_proof"]))
    issued = capture["issued"]
    guard = rank["guest"]
    first = guard["first_guard"]
    native = guard["first_native"]
    require(
        receipt["schema"] == "stage35.public-capture-readback/1"
        and receipt["zero_ordinary_cases"] is True
        and capture["schema"] == "stage35.public-native-capture/1"
        and capture["pair_kind"] == "exact-start"
        and capture["native_code"] == receipt["native_exit"]
        and capture["attempt"] == 0
        and capture["diagnostic_exit"] == 86,
        "No independent capture of the first native attempt",
    )
    require(
        occ["machine"] == "stage-35"
        and occ["simulation"] == "stageRans"
        and issued["mesh_sha256"] == MESH_SHA256
        and occ["files"]["mesh.su2"] == MESH_SHA256
        and issued["ranks"] == RANKS
        and issued["elf_sha256"] == STOCK
        and occ["files"]["drive.py"] == issued["driver_sha256"] == CAPTURE_DRIVER
        and issued["case"] == "public-load-probe"
        and issued["slot"] == "1/public-load-probe"
        and issued["classification"] == "public-native-diagnostic"
        and issued["ordinary_credit"] == 0
        and issued["role"]
        in (("registered-search", "ramped") if state == "high" else ("neighbor", "registered-search"))
        and capture["argv"] in [ARGV, ARGV[:-1] + ["step.cfg"]]
        and capture["zones"] == list(ZONES),
        "Irrelevant captured case",
    )
    require(
        receipt["occurrence_sha256"] == sha(occpath) == issued["occurrence_sha256"] == guard["occurrence_sha256"]
        and guard["packet_sha256"] == receipt["packet_sha256"]
        and rank["independent_live_census"] is True
        and first["allowed"] is True
        and first["expected"] == RANKS
        and first["exported_ranks"] == str(RANKS)
        and first["mode"] == "ordinary"
        and first["argv"] in [ARGV, ARGV[:-1] + ["step.cfg"]]
        and all(guard[k] == occ[k] == issued[k] == native[k] for k in ("issue_id", "boot_id", "vm_uuid"))
        and all(first[k] == issued[k] for k in ("issue_id", "boot_id", "case"))
        and occ["slot"] == issued["slot"] == native["slot"]
        and first["first_native_decks"] == native["decks"] == occ["first_native_decks"]
        and all(occ["files"][issued["case"] + f"/initial_{j}.dat"] == v for j, v in enumerate(issued["pair"]))
        and native["initial_files_consumed"]
        == first["first_input_fields"]
        == {f"initial_{i}.dat": h for i, h in enumerate(issued["pair"])},
        "Unwitnessed or crossed source occurrence",
    )
    stamps = capture["files"]
    keys = set(CAPTURE) | {"pair-0.bin", "pair-1.bin", "master.cfg", "rotor.cfg", "stator.cfg"}
    require(
        set(stamps) == keys
        and set(capture["native_error"]) >= {"bytes", "sha256"}
        and all(capture["native_error"][k] == stamps["log.su2"][k] for k in ("bytes", "sha256")),
        "Incomplete original raw return",
    )
    for n in keys - {"pair-0.bin", "pair-1.bin"}:
        path = packet / n
        require(
            path.stat().st_size == stamps[n]["bytes"] and sha(path) == digest(stamps[n]["sha256"]),
            "Changed captured member " + n,
        )
    pair = [volume(packet / f"pair-{i}.bin", i, stamps[f"pair-{i}.bin"]) for i in (0, 1)]
    thermal = source_thermal([packet / f"pair-{i}.bin" for i in (0, 1)], pair, True) if state == "healthy" else None
    origin = capture["origin"]
    require(
        pair == origin["hashes"]
        and len(set(pair)) == 2
        and (
            (origin["kind"] == "issued-pair" and pair == issued["pair"])
            or (origin["kind"] == "one-successful-native-call" and 0 < origin["serial"] < capture["serial"])
        ),
        "Unidentified native producer",
    )
    require(
        [stamps[n]["sha256"] for n in ("rotor.cfg", "stator.cfg")] == [issued["zone_decks"][n] for n in ZONES]
        and all(
            issued["zone_decks"][n] == occ["first_native_decks"][role] for n, role in zip(ZONES, ("rotor", "stator"))
        )
        and all(occ["files"][issued["case"] + "/" + n] == INLET for n in ("inlet_leak.dat", "inlet_leak_0.dat")),
        "Crossed zone or applied inlet",
    )
    require(
        tuple(stamps[n]["sha256"] for n in ("rotor.cfg", "stator.cfg")) == ZONE_PINS,
        "Foreign public rotor/stator decks",
    )
    if issued["role"] in DIRECT_MASTERS:
        require(
            issued["master_sha256"] == stamps["master.cfg"]["sha256"] == DIRECT_MASTERS[issued["role"]],
            "Foreign direct load probe",
        )
    raw = (packet / "master.cfg").read_bytes()
    short, configured, ramped = master(raw, spec["pressure_pa"], True)
    measured = observed(
        (packet / CAPTURE[0]).read_bytes(),
        [(packet / n).read_bytes() for n in CAPTURE[1:]],
        capture["native_code"],
        20 if state == "high" else 8000,
        [10.0, 10.0],
        configured,
    )
    require(
        measured["first_residual_abort"] if state == "high" else measured["completed"] and measured["rows"][0] >= 20,
        "Captured source lacks the required abort or running control",
    )
    inputs = {
        "mesh.su2": MESH_SHA256,
        "run.cfg": hashlib.sha256(short).hexdigest(),
        **dict(zip(ZONES, [stamps[n]["sha256"] for n in ("rotor.cfg", "stator.cfg")])),
        **{f"initial_{i}.dat": v for i, v in enumerate(pair)},
        "inlet_leak.dat": INLET,
        "inlet_leak_0.dat": INLET,
    }
    first_search_final = (
        issued["role"] == "registered-search"
        and capture["argv"] == ARGV
        and origin["kind"] == "one-successful-native-call"
        and origin.get("argv") == ARGV[:-1] + ["step.cfg"]
        and digest(origin["master_sha256"])
        and not ramped
    )
    return {
        "first_unramped_search_final": bool(first_search_final),
        "ramped": ramped,
        "receipt_sha256": sha(where),
        "source_issue_id": issued["issue_id"],
        "inputs": inputs,
        "columns": measured["columns"],
        "source_rows": measured["rows"],
        "source_image": occ["image"],
        "source_pair": pair,
        **({"thermal": thermal} if thermal is not None else {}),
    }


def arm(directory, name, refs, profile, profile_sha, entry_sha, src):
    issue_path = pinned(directory, refs["issue"])
    ret_path = pinned(directory, refs["return"])
    i, r = read(issue_path), read(ret_path)
    healthy_role = name.endswith("_healthy")
    monitored_outputs = FILES + (VOLUMES if healthy_role else ())
    collected_outputs = monitored_outputs if r["native_exit_code"] == 0 else FILES
    program = profile["programs"][name.split("_")[0]]
    occ = profile["occurrences"][name]
    expected = {
        "role": name,
        "occurrence_id": occ,
        "profile_sha256": profile_sha,
        "calibration_entry_sha256": entry_sha,
        "source_receipt_sha256": src["receipt_sha256"],
        "argv": ARGV,
        "ranks": RANKS,
        "updates": WINDOW,
        "max_seconds": profile["max_seconds"],
        "elf_sha256": program,
        "pressure_pa": profile["states"][name.split("_")[1]]["pressure_pa"],
        "cfl": [10, 10],
        "image": src["source_image"],
    }
    require(
        i["schema"] == "opengrid.stage35-nearstall-issue/1"
        and r["schema"] == "opengrid.stage35-nearstall-return/1"
        and all(i[k] == v and r[k] == v for k, v in expected.items())
        and r["issue_sha256"] == sha(issue_path)
        and r["independent_receiver_sha256"] == profile["independent_receiver_sha256"]
        and all(i[k] == r[k] and bool(i[k]) for k in ("vm_uuid", "boot_id"))
        and i["inputs_sha256"] == r["loaded_inputs_sha256"] == src["inputs"]
        and i["expected_empty_outputs"] == list(monitored_outputs)
        and r["observed_fresh_outputs"] == list(collected_outputs)
        and r["rank_elf_sha256"] == {str(j): program for j in range(RANKS)}
        and type(r["native_launches"]) is int
        and r["native_launches"] == 1
        and type(r["retries"]) is int
        and r["retries"] == 0
        and r["stop_reason"] is None
        and 0 < r["native_seconds"] <= profile["max_seconds"],
        "Crossed or incomplete native issue, loaded inputs, ranks, runtime, first attempt or return",
    )
    paths = refs["files"]
    require(
        set(paths) == set(collected_outputs) and r["outputs_sha256"] == {k: v["sha256"] for k, v in paths.items()},
        "Missing or replaced native outputs",
    )
    files = [pinned(directory, paths[n]) for n in FILES]
    result = observed(
        files[0].read_bytes(), [p.read_bytes() for p in files[1:]], r["native_exit_code"], WINDOW, [10.0, 10.0], WINDOW
    )
    require(result.pop("columns") == src["columns"], "Different or abbreviated native pressure/residual history schema")
    # Successful short runs always execute exactly 20 updates. A genuine NaN has a finite common prefix.
    require(
        result["first_residual_abort"] or result["rows"] == [WINDOW] * 3,
        "An early stop is not a bounded 20-update control",
    )
    if healthy_role and r["native_exit_code"] == 0:
        log = files[0].read_text()
        outputs = [directory / paths[n]["path"] for n in VOLUMES]
        for n, p in zip(VOLUMES, outputs, strict=True):
            require(
                p.is_file()
                and p.name == n
                and not p.is_symlink()
                and re.search(r"(?m)^\|SU2 binary restart\s*\|" + re.escape(n) + r"\s*\|", log),
                "No bound native final volume write for " + n,
            )
        thermal = thermal_fields(outputs, [digest(paths[n]["sha256"]) for n in VOLUMES])
        result["thermal"] = thermal
        result["thermal_passed"] = all(x["invalid_rows"] == x["below_floor"] == 0 for x in thermal)
    return result | {
        "issue_sha256": sha(issue_path),
        "return_sha256": sha(ret_path),
        "native_log_sha256": sha(files[0]),
        "occurrence_id": occ,
        "input_sha256": src["inputs"],
        "native_exit_code": r["native_exit_code"],
        "native_seconds": r["native_seconds"],
    }, files[0].resolve()


def assess(path, pin, *, ledger=LEDGER):
    require(sha(path) == digest(pin), "Changed comparison")
    c = read(path)
    if c.get("schema") == "opencad.stage35.nearstall_signature/1":
        historic = replay(path, "nearstall")
        return 2, {
            "status": "unavailable",
            "passed": False,
            "ordinary_credit": False,
            "archive": historic,
            "reason": "Historical first abort is authenticated. Its two entering volumes and original three CSVs were not retained; no bounded candidate comparison.",
        }
    require(
        c["schema"] == "opengrid.stage35-nearstall-comparison/1" and set(c["roles"]) == set(ROLES),
        "Four distinct arms required",
    )
    pf = pinned(path.parent, c["profile"])
    h = sha(pf)
    profile = read(pf)
    ordinary_issues = {
        s["occurrence"]["sha256"] for s in profile["states"].values() if s.get("kind") == "ordinary-checkpoint"
    }
    source_chain = ()
    if profile["states"].get("high", {}).get("kind") == "stopped-search-final":
        from stage35_nearstall import split_source

        source_chain = split_source.ledger_chain(profile["states"]["high"])
        ordinary_issues.update(v for k, v in source_chain if k == split_source.ISSUE_KEY)
    entry_sha = authority(h, pin, ledger, ordinary_issues, source_chain)
    require(
        profile["schema"] == "opengrid.stage35-nearstall-profile/1"
        and profile["case"] == "stage-35"
        and profile["mesh_sha256"] == MESH_SHA256
        and profile["updates"] == WINDOW
        and profile["ranks"] == RANKS
        and profile["programs"]["stock"] == STOCK
        and digest(profile["programs"]["candidate"]) != STOCK
        and math.isfinite(profile["max_seconds"])
        and profile["max_seconds"] > 0
        and set(profile["states"]) == {"high", "healthy"}
        and set(profile["occurrences"]) == set(ROLES)
        and len(set(profile["occurrences"].values())) == 4
        and all(str(UUID(v)) == v for v in profile["occurrences"].values()),
        "Ineligible Stage 35 public comparison profile",
    )
    digest(profile["independent_receiver_sha256"])
    high, low = [profile["states"][k]["pressure_pa"] for k in ("high", "healthy")]
    require(math.isfinite(high) and math.isfinite(low) and high > low > 0, "Operating points are not distinct")
    origins = {k: source(pf.parent, s, k, ordinary_issues) for k, s in profile["states"].items()}
    require(
        origins["high"]["source_issue_id"] != origins["healthy"]["source_issue_id"]
        and not {v["source_issue_id"] for v in origins.values()} & set(profile["occurrences"].values())
        and origins["high"].get("producer_issue_id")
        not in (origins["healthy"]["source_issue_id"], *profile["occurrences"].values())
        and origins["high"]["source_image"] == origins["healthy"]["source_image"]
        and re.fullmatch(r".+@sha256:[0-9a-f]{64}", origins["high"]["source_image"]),
        "Source occurrences, native runtime or replay roles crossed",
    )
    results = {}
    logs = set()
    for n in ROLES:
        result, rawlog = arm(path.parent, n, c["roles"][n], profile, h, entry_sha, origins[n.split("_")[1]])
        require(rawlog not in logs, "Shared native transcript across occurrences")
        logs.add(rawlog)
        results[n] = result
    summary = {
        "roles": results,
        "native_output_sha256": {n: v["native_log_sha256"] for n, v in results.items()},
        "profile_sha256": h,
        "comparison_sha256": pin,
        "source_sha256": {k: s["receipt_sha256"] for k, s in origins.items()},
        "source_rows": {k: s["source_rows"] for k, s in origins.items()},
        "source_thermal": {k: s["thermal"] for k, s in origins.items() if "thermal" in s},
        "source_boundary": {
            k: boundary_edition(
                k, [s["inputs"][n] for n in ZONES], [s["inputs"][n] for n in ("inlet_leak.dat", "inlet_leak_0.dat")]
            )
            for k, s in origins.items()
        },
        "candidate_elf_sha256": profile["programs"]["candidate"],
        "mesh_sha256": MESH_SHA256,
        "ranks": RANKS,
        "updates": WINDOW,
        "ordinary_credit": False,
    }
    if all("thermal" in results[k] for k in ("stock_healthy", "candidate_healthy")):
        summary["healthy_endpoint_minimum_change_K"] = [
            candidate["minimum_K"] - original["minimum_K"]
            if candidate["minimum_K"] is not None and original["minimum_K"] is not None
            else None
            for original, candidate in zip(
                results["stock_healthy"]["thermal"], results["candidate_healthy"]["thermal"], strict=True
            )
        ]
    archive = replay(HERE / "evidence.json", "nearstall")["same_grid_cases"]
    summary.update(
        historical_selected_pressure_pa=archive["nearstall"]["outlet_pressure_pa"],
        historical_peak_pressure_pa=archive["peak"]["outlet_pressure_pa"],
        archived_entering_pair_available=False,
        fresh_first_unramped_search_final=origins["high"]["first_unramped_search_final"],
        fresh_high_ramped=origins["high"]["ramped"],
        selected_pressures_pa=[high, low],
        applied_pressures_pa=[float(format(p, ".9g")) for p in (high, low)],
        calibration_entry_sha256=entry_sha,
    )
    if (
        high != archive["nearstall"]["outlet_pressure_pa"]
        or low != archive["peak"]["outlet_pressure_pa"]
        or not origins["high"]["first_unramped_search_final"]
        or origins["healthy"]["ramped"]
    ):
        return 2, summary | {
            "status": "diagnostic_only",
            "passed": False,
            "reason": "The preserved comparison differs from the nominal first unramped final or its peak control",
        }
    if (
        not results["stock_high"]["first_residual_abort"]
        or not results["stock_healthy"]["completed"]
        or not results["stock_healthy"]["thermal_passed"]
    ):
        return 2, summary | {
            "status": "unavailable",
            "passed": False,
            "reason": "Matched original fails to establish the high abort and finite, thermally healthy low control",
        }
    passed = (
        all(results[n]["completed"] for n in ("candidate_high", "candidate_healthy"))
        and results["candidate_healthy"]["thermal_passed"]
    )
    return int(not passed), summary | {
        "status": "verified_public_nearstall_repair" if passed else "observed_scientific_failure",
        "passed": passed,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--comparison-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        code, result = assess(args.comparison, args.comparison_sha256)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        struct.error,
        csv.Error,
        AttributeError,
        ArithmeticError,
        ImportError,
    ) as e:
        code, result = 2, {"status": "unavailable", "passed": False, "reason": str(e), "ordinary_credit": False}
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
