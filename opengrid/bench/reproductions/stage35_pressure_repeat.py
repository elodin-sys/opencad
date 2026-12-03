"""Decide whether to repeat the fine Stage 35 pressure validation from two short native returns."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import re
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOW = runpy.run_path(str(HERE / "stage35_pressure_window.py"))
START = runpy.run_path(str(HERE / "stage35_final_start.py"))
SCOPE = "stage-35/0.64/peak/100000-Pa/final-discharge"
MESH = "48287a042712b6e014f7ab4945a68ce4456129a0fd1feb4eb084e343611f8dee"
WINDOWS = {"final-start": (0, 26), "late": (8339, 44)}
EVIDENCE_ERRORS = (OSError, EOFError, StopIteration, KeyError, IndexError, ValueError, TypeError, csv.Error)


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def is_sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def checked(data, pin):
    need(is_sha(pin) and hashlib.sha256(data).hexdigest() == pin, "Evidence does not match its independent digest")
    return data


def positive_flows(raw):
    table = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    header = [col.strip() for col in next(table)]
    names = ("MassFlowIn_1[1]", "MassFlowOut_2[1]")
    need(all(header.count(col) == 1 for col in names), "Expected positive-flow control columns from both zones")
    inlet, outlet = (header.index(col) for col in names)
    values = [(float(row[inlet]), float(row[outlet])) for row in table]
    need(all(math.isfinite(v) for pair in values for v in pair), "Nonfinite native flow")
    return len(values), all(min(pair) > 0 for pair in values)


def window(raw, name, first):
    original_first, count = WINDOWS[name]
    need(raw.endswith(b"\n"), "Truncated native history")
    n, healthy = positive_flows(raw)
    need(n == count, f"{name} needs exactly {count} complete native rows")
    result = WINDOW["check"](io.StringIO(raw.decode("ascii")), first, count)
    bad = [original_first + r["outer"] - first for r in result["out_of_band"]]
    return {
        "reference_range": [original_first, original_first + count - 1],
        "out_of_band_at": bad,
        "worst_error_Pa": result["largest_absolute_error_Pa"],
        "positive_inlet_and_outlet": healthy,
        "passed": not bad and healthy,
    }


def original():
    return {
        name: window(checked(gzip.decompress(source["FIXTURE"].read_bytes()), source["NATIVE_SHA256"]), name, first)
        for (name, (first, _)), source in zip(WINDOWS.items(), (START, WINDOW), strict=True)
    }


def artifact(folder, name, pin):
    return json.loads(checked((folder / name).read_bytes(), pin))


def entering(origin, name):
    if name == "final-start":
        need(
            origin["schema"] == "opencad.public-final-entrance/1"
            and origin["identity"]["slot"] == "0.64/peak"
            and origin["mesh_sha256"] == MESH
            and origin["command"] == ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"],
            "Wrong final entrance",
        )
        files = [origin["files"][f"zone{i}.bin"] for i in range(2)]
    else:
        need(origin["rows"] == 8339 and origin["issue_id"] and origin["boot_id"], "Wrong late checkpoint origin")
        files = [origin["files"][f"restart_{i}.dat"] for i in range(2)]
    need(
        [item["bytes"] for item in files] == [977359481, 611669870]
        and all(is_sha(item["sha256"]) for item in files)
        and files[0]["sha256"] != files[1]["sha256"],
        "Expected a complete fine rotor and stator pair",
    )
    return {f"initial_{i}.dat": item["sha256"] for i, item in enumerate(files)}


def native_receipt(folder, target, returned, expected_elf, count, *, stopped=False):
    """Read the existing D133 short-phase records and rehash their exact native history."""
    phase = artifact(folder, "phase-plan.json", target["phase_plan_sha256"])
    permit = artifact(folder, "phase-permit.json", returned["phase-permit.json"])
    occurrence = artifact(folder, "occurrence.json", permit["occurrence_sha256"])
    active = artifact(folder, "active-ranks.json", returned["active-ranks.json"])
    need(
        permit["phase_plan_sha256"] == target["phase_plan_sha256"]
        and permit["mode"] == phase["phase"] == "short"
        and phase["steps"] == count
        and phase["pressure_pa"] == 100000
        and phase["solver_sha256"] == expected_elf
        and phase["runtime_image"] == permit["image"] == occurrence["image"]
        and active["issue_id"] == occurrence["issue_id"] == permit["issue_id"] == target["issue_id"]
        and active["boot_id"] == occurrence["boot_id"]
        and active["boot_id"]
        and is_sha(occurrence["physical_issue_sha256"])
        and active["mpi_ranks"] == list(range(368))
        and active["rank_activity"]["cpu_active_ranks"] == 368,
        "Phase, issue, rank activity or executable differs",
    )
    if stopped:
        return phase, (permit, occurrence)
    native = artifact(folder, "native-receipt.json", returned["native-receipt.json"])
    need(
        native["steps"] == count
        and native["pressure_pa"] == phase["pressure_pa"]
        and native["solver_sha256"] == expected_elf
        and native["runtime_image"] == phase["runtime_image"]
        and native["issue_id"] == target["issue_id"]
        and native["boot_id"] == occurrence["boot_id"]
        and native["plan_sha256"] == occurrence["physical_issue_sha256"]
        and type(native["code"]) is int
        and native["code"] == 0,
        "Phase, issue, ranks, executable or native return differs",
    )
    history = native["files"]["history.csv"]
    raw = checked((folder / "case/history.csv").read_bytes(), history["sha256"])
    need(len(raw) == history["bytes"], "Wrong returned history size")
    return phase, raw


def native_window(folder, name, plan, target, returned, master):
    origin = artifact(folder, "origin.json", target["origin_sha256"])
    fields = entering(origin, name)
    count = WINDOWS[name][1]
    stopped = "short-pressure-result/entry-return.json" in returned
    need(not stopped or name == "late", "The failure-only guest covers the late pressure window")
    phase, outcome = native_receipt(folder, target, returned, plan["solver_sha256"], count, stopped=stopped)
    shortened, n = re.subn(
        rb"(?m)^(OUTER_ITER[ \t]*=[ \t]*)[0-9]+([ \t]*)(?=\r?$)",
        rb"\g<1>" + str(count).encode() + rb"\2",
        master,
    )
    inputs = phase["input_sha256"]
    need(
        n == 1
        and hashlib.sha256(shortened).hexdigest() == inputs["case/run.cfg"] == phase["first"]["decks"]["master"]
        and phase["first"]["command"] == ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"]
        and phase["first"]["consumed"] == fields
        and all(inputs["case/" + key] == val for key, val in fields.items())
        and inputs["mesh.su2"] == MESH
        and all(inputs["case/" + k] == v for k, v in plan["physical_inputs"].items()),
        f"Wrong physical inputs or entering fields for {name}",
    )
    if stopped:
        reader = runpy.run_path(str(HERE / "stage35_pressure_exclusion.py"))
        return fields, reader["verify"](folder, target, returned, origin, fields, master, phase, *outcome)
    return fields, window(outcome, name, 0)


def candidate(folder, plan_pin, handback_pin):
    """Use a prospective coordinator plan and the independent receiver's hashes of actual native artifacts."""
    plan = artifact(folder, "plan.json", plan_pin)
    handback = artifact(folder, "handback.json", handback_pin)
    master = checked((folder / "master.cfg").read_bytes(), plan["master_sha256"])
    need(
        plan["scope"] == SCOPE
        and is_sha(plan["solver_sha256"])
        and set(plan["physical_inputs"]) == {"zone_1_warm.cfg", "zone_2_warm.cfg", "inlet_leak.dat", "inlet_leak_0.dat"}
        and all(is_sha(v) for v in plan["physical_inputs"].values())
        and isinstance(plan["shorts"], dict)
        and bool(plan["shorts"])
        and plan["shorts"].keys() <= WINDOWS.keys()
        and isinstance(handback["shorts"], dict)
        and handback["shorts"].keys() <= plan["shorts"].keys()
        and handback["plan_sha256"] == plan_pin
        and all(isinstance(s["issue_id"], str) and s["issue_id"] for s in plan["shorts"].values())
        and re.search(rb"outlet,\s*STATIC_PRESSURE_1D,\s*100000(?:\.0*)?\s*,", master)
        and re.findall(rb"(?m)^RESTART_SOL\s*=\s*(\w+)\s*$", master) == [b"YES"],
        "Wrong scope, physical master, or short roster",
    )
    reports = {}
    unavailable = {}
    pairs = []
    for name in WINDOWS:
        if name not in plan["shorts"]:
            unavailable[name] = "Window not enrolled in this prospective plan"
            continue
        if name not in handback["shorts"]:
            unavailable[name] = "No independently collected return"
            continue
        try:
            pair, reports[name] = native_window(
                folder / name, name, plan, plan["shorts"][name], handback["shorts"][name], master
            )
            pairs.append(pair)
        except EVIDENCE_ERRORS as exc:
            unavailable[name] = str(exc) or type(exc).__name__
    if len(pairs) == 2:
        need(pairs[0] != pairs[1], "Both windows used the same entering pair")
    return reports, unavailable


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--candidate", type=Path, help="Directory of independently reviewed short native returns")
    parser.add_argument("--plan-sha256", help="Independently registered physical plan for the proposed repeat")
    parser.add_argument("--handback-sha256", help="Independent receiver's digest of both short handbacks")
    args = parser.parse_args(argv)
    report = {"scope": SCOPE, "ordinary_or_spending_authorized": False, "case_score_assessed": False}
    try:
        if args.candidate is None:
            need(args.plan_sha256 is None and args.handback_sha256 is None, "Candidate directory required")
            results, unavailable = original(), {}
            report["source"] = "original completed fine peak"
        else:
            results, unavailable = candidate(args.candidate, args.plan_sha256, args.handback_sha256)
            report.update(
                source="matched native shorts", plan_sha256=args.plan_sha256, handback_sha256=args.handback_sha256
            )
        failed = any(not result["passed"] for result in results.values())
        early = results.get("final-start")
        report.update(
            pressure_repeat_eligible=not failed and not unavailable,
            healthy_25_pressure_prefix_preserved=(
                all(i >= 25 for i in early["out_of_band_at"]) if early is not None else None
            ),
            windows=results,
        )
        if unavailable:
            report["unavailable_windows"] = unavailable
        code = 2 if unavailable else 0
        if failed:
            code = 1
    except EVIDENCE_ERRORS as exc:
        report.update(pressure_repeat_eligible=False, unavailable=str(exc) or type(exc).__name__)
        code = 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
