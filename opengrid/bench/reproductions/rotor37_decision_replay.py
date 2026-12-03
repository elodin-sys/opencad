"""Apply today's scalar mesh rules to the November 28 Rotor 37 returns without issuing a score."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from opencad.contract import load_assembly
from opencad.sim.su2 import observable_mesh_study, terminal_flow_check
from opencad.truth.policy import load_policy, shadow_row

ROOT = Path(__file__).resolve().parents[3]
EDITION = Path("results/_archive/m9-as-scored/20261128T185229Z")
MANIFEST_SHA = "88dbe13522a835b34e4dd1490cfc0139e12297b3efc12e6d009276854804ff8a"
LEVELS = ("1", "0.8", "0.64")
CASES = {"choke", "peak", "nearstall"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned(path, expected):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, f"Archived bytes changed: {path.name}")
    return json.loads(raw)


def decision(row, archived, current):
    """For a scored scalar the resolution wrapper masks the legacy verdict but retains z and z_max."""
    for key in ("u_iteration", "u_discretisation", "u_numerical", "gci"):
        require(row[key] == archived[key] == current[key], f"Different numerical uncertainty for {row['id']}")
    require(row["resolved"] is archived["resolved"], "Archived scorer and mesh result disagree")
    require(math.isfinite(row["z"]) and 0 <= row["z"] and 0 < row["z_max"] < math.inf,
            "Missing or invalid archived scalar comparison")
    matched = row["z"] <= row["z_max"]
    original = matched if archived["resolved"] else None
    require(row["ok"] is original and row["status"] == ("scored" if archived["resolved"] else "unresolved"),
            "Archived scalar decision differs from the comparison statistic")
    return {**row, "status": "scored" if current["resolved"] else "unresolved",
            "resolved": current["resolved"], "unresolved_because": current["unresolved_because"],
            "ok": matched if current["resolved"] else None}


def rake_audit(archive, destination):
    """Rebuild only the measurement product in a new results tree. All inputs stay in the signed archive."""
    from opencad.sim import measurement
    from opencad.truth.evidence import measurement_operator

    archive = archive.resolve(strict=True)
    destination = destination.resolve()
    require(not destination.is_relative_to(archive), "Use a fresh audit directory outside the sealed edition")
    files = pinned(archive / "manifest.json", MANIFEST_SHA)["files"]
    relative = Path("rotor-37/sim/rotorRans")
    required = {Path(f"level-{label}") / name for label in LEVELS for name in
                ("mesh.json", "markers.json", "points.npy", *(case + "/surface_flow.dat" for case in CASES))}
    expected = {name: files[(relative / name).as_posix()]["sha256"] for name in required}
    for name, digest in expected.items():
        with (archive / relative / name).open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, f"Changed archived input: {name}")
    destination.mkdir(parents=True, exist_ok=False)
    base = destination / "results/build123d/rotor-37"
    local = base / "sim/rotorRans"
    local.parent.mkdir(parents=True)
    local.symlink_to(archive / relative, target_is_directory=True)
    report = measurement.audit_rotor(destination, "rotor-37", measurement.ROTOR37_RAKE, simulation="rotorRans")
    record = json.loads(report.read_bytes())
    expected_rows = {(label, case) for label in LEVELS for case in CASES}
    require(len(record["rows"]) == len(expected_rows) and
            {(r["level"], r["case"]) for r in record["rows"]} == expected_rows, "Incomplete measurement roster")
    require(record["solution_files"] == {str(local / name): sha for name, sha in expected.items()},
            "Fresh operator record does not bind all original geometry, coordinates and surfaces")
    key = measurement_operator(base)
    require(key["value"] is True, "Fresh measurement operator evidence failed")
    return {"operator": record["operator"]["id"], "version": record["operator"]["version"],
            "operator_sha256": record["operator"]["hash"], "reduction_key": record["reduction_key"],
            "report": str(report.relative_to(destination)), "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
            "cases_checked": len(expected_rows), "bound_original_files": len(expected),
            "exact_measurement_operator": key}


def replay(archive):
    manifest = pinned(archive / "manifest.json", MANIFEST_SHA)
    files = manifest["files"]

    def read(name):
        return pinned(archive / name, files[name]["sha256"])

    card, shadow = read("rotor-37/scorecard.json"), read("shadow.json")
    simulation = read("rotor-37/simulate.json")
    adapter = simulation["simulations"]["rotorRans"]
    prior_audit = read("rotor-37/measurement/nasa-rotor37-18-radius-rake.json")
    prefix = "/results/build123d/"
    historical_differences = sum(
        files[name.split(prefix)[1]]["sha256"] != digest for name, digest in prior_audit["solution_files"].items()
    )
    old_shadow = {row["id"]: row for row in shadow["performance"]}
    policy = load_policy(ROOT / "cfd/validation-policy.yaml")
    require(policy.policy_hash == shadow["policy"]["sha256"], "Shadow policy changed since the original score")
    design = ROOT / "designs/rotor-37/assembly.yaml"
    sim, = [s for s in load_assembly(design).simulations if s.id == "rotorRans"]
    require(tuple(lv.label for lv in sim.levels()) == LEVELS and set(sim.cases) == CASES,
            "Design requests different meshes or operating conditions")
    runs = {(r["case"], r["label"]): r for r in adapter["runs"]}
    require(len(adapter["runs"]) == len(runs) == 9, "Incomplete original three-mesh campaign")
    targets_checked = 0
    for label in LEVELS:
        prefix = f"rotor-37/sim/rotorRans/level-{label}/"
        blade_count = read(prefix + "mesh.json")["blade_count"]
        issued = {r["dir"]: r for r in read(prefix + "cases.json")["cases"]}
        for case in sorted(CASES):
            run = runs[case, label]
            source = prefix + case + "/"
            for name in ("done.json", "history.csv", "surface_flow.dat", "result.json"):
                require(run["result_hashes"][name] == files[source + name]["sha256"], "Native return identity differs")
            result, done = read(source + "result.json"), read(source + "done.json")
            require(done["ranks"] == 368 and done["code"] == result["code"] == 0 and run["status"] == "ok"
                    and all(result[k] == run[k] for k in ("values", "inlet", "outlet", "iterations"))
                    and result["steps"] == done["steps"], "Incomplete or inconsistent original return")
            inlet = abs(result["inlet"]["mass_flow"]) * blade_count
            target = terminal_flow_check(issued[case], blade_count, inlet)
            require((target is None) if case == "choke" else target is not None and target["ok"],
                    "A terminal inlet misses the declared flow condition")
            targets_checked += target is not None

    rows = [r for r in card["performance"] if r["required"]]
    require(len(rows) == len({r["id"] for r in rows}) == 7, "Incomplete required scalar roster")
    results = {}
    for row in rows:
        name, case, quantity = row["id"], row["case"], row["quantity"]
        archived = adapter["refinement"]["observables"][name]
        require(tuple(archived["mesh_levels"]) == LEVELS, "Incomplete archived ladder")
        inputs = []
        for i, label in enumerate(LEVELS):
            run = runs[case, label]
            value = run["values"][quantity]
            require(archived["cells"][i] == run["cells"] and archived["values"][i] == value, "Different raw mesh result")
            require(archived["last"][i] == value, "Archived terminal value differs from the native reduction")
            inputs.append(dict(label=label, factor=float(label), cells=run["cells"], value=value, last=value,
                               **run["numerical"][quantity]))
        study = observable_mesh_study(name, inputs, None, sim.settings, expected=len(LEVELS))
        require(row["prediction"] == inputs[-1]["value"], "Scored finest result differs from the returned scalar")
        updated = decision(row, archived, study)
        require(shadow_row(row, policy, comparisons=len(rows))["decision"] == old_shadow[name]["decision"],
                "Archived shadow disposition differs")
        results[name] = {"original_resolved": row["resolved"], "original_legacy_pass": row["ok"],
                         "original_shadow": old_shadow[name]["decision"], "current_mesh_resolved": study["resolved"],
                         "current_legacy_pass": updated["ok"],
                         "current_shadow": shadow_row(updated, policy, comparisons=len(rows))["decision"],
                         "current_mesh_reasons": study["unresolved_because"]}
    return {"edition_manifest_sha256": MANIFEST_SHA, "scorecard_sha256": files["rotor-37/scorecard.json"]["sha256"],
            "shadow_sha256": files["shadow.json"]["sha256"], "design_sha256": hashlib.sha256(design.read_bytes()).hexdigest(),
            "policy_sha256": policy.policy_hash, "original_official_verdict": card["verdict"],
            "original_native_mesh_check": shadow["evidence"]["keys"]["independent_native_mesh"]["value"],
            "archived_rake_operator_version": prior_audit["operator"]["version"],
            "archived_rake_inputs_different_from_solved_files": historical_differences,
            "complete_original_returns": len(runs), "targeted_final_inlets_checked": targets_checked,
            "required_scalars": results, "new_score_issued": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / EDITION,
                        help="Original November 28 edition directory containing manifest.json")
    parser.add_argument("--rake-audit", type=Path, help="Recompute the current probe audit in a new directory")
    args = parser.parse_args()
    try:
        result = replay(args.archive)
        if args.rake_audit:
            result["fresh_rake_audit"] = rake_audit(args.archive, args.rake_audit)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.exit(2, f"Incomplete evidence: {exc}\n")
