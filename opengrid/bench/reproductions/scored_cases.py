"""Repeat the official validation arithmetic on sealed solver output without re-solving."""

import argparse
import hashlib
import json
import time
from pathlib import Path

from opencad.truth import manifest, performance, policy

ROOT = Path(__file__).resolve().parents[3]
EDITIONS = {
    "rotor-37": ("m9-as-scored/20261128T185229Z", "88dbe13522a835b34e4dd1490cfc0139e12297b3efc12e6d009276854804ff8a"),
    "ls-89": ("m9-reevaluated/20261128T005837Z", "502e46ec197bd8fcd8c3d97676d3aa2a9806ac048aa886d9de65d6985a114f47"),
}


def verified(path, pin):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError(f"Validation inputs differ from the archived edition: {path}")
    return data


def replay(name, archive=None, pin=None):
    started = time.monotonic()
    archives = ROOT / "results/_archive"
    if archive is None:
        location, pin = EDITIONS[name]
        archive = archives / location
    else:
        archive = Path(archive).resolve(strict=True)
        if not archive.is_relative_to(archives):
            raise ValueError("Use a sealed edition under results/_archive.")

    index = json.loads(verified(archive / "manifest.json", pin))

    identified_case = index.get("case") or index.get("scope", {}).get("case")
    if identified_case != name:
        raise ValueError("The sealed edition belongs to a different case.")

    def artifact_pin(filename):
        key = filename if "case" in index else f"{name}/{filename}"
        return index["files"][key]["sha256"]

    def artifact(filename):
        return json.loads(verified(archive / name / filename, artifact_pin(filename)))

    policy.assert_holdout_access(name, ROOT)
    card, simulation = artifact("scorecard.json"), artifact("simulate.json")
    feedback = artifact("gate_feedback.json")
    pipeline = {key: feedback[key] for key in ("ok", "failed", "summary")}
    if pipeline != card["pipeline_gates"] or sorted(pipeline["failed"]) != sorted(
        gate["id"] for gate in feedback["gates"] if gate["ok"] is False
    ):
        raise ValueError("The archived assembly feedback and scorecard disagree.")
    studies = {key: sim["refinement"] for key, sim in simulation["simulations"].items() if sim.get("refinement")}
    refinement = next(gate for gate in feedback["gates"] if gate["id"] == "refinement")
    if refinement["ok"] != (all(study["ok"] for study in studies.values()) if studies else None):
        raise ValueError("The archived refinement gate differs from the individual mesh studies.")
    case_dir = manifest.case_dir(name)
    verified(case_dir / "manifest.yaml", card["hash_binding"]["manifest_sha256"])
    if card.get("case") != name:
        raise ValueError("The scorecard belongs to a different case.")
    audit_pin = index["terminal_check_sha256"] if "case" in index else index["files"]["terminal-check.json"]["sha256"]
    audit = json.loads(verified(archive / "terminal-check.json", audit_pin))
    if (audit["case"], audit["scored_at"], audit["scorecard"], audit["manifest"]) != (
        name,
        card["scored_at"],
        artifact_pin("scorecard.json"),
        card["hash_binding"]["manifest_sha256"],
    ):
        raise ValueError("The terminal audit refers to a different scorecard or manifest.")
    case = manifest.load_manifest(name)
    if manifest.verify_pins(name, case):
        raise ValueError("The official case manifest did not verify.")
    scored = performance.score(case.performance, simulation["observables"], case_dir)
    expected = [{k: v for k, v in row.items() if k not in {"solver", "model"}} for row in card["performance"]]
    verdict = performance.verdict(card["checks"], scored)
    if expected != scored or verdict != card["verdict"]:
        raise ValueError("The production scorer no longer reproduces the archived score. Inspect the change.")
    required = [
        {k: row.get(k) for k in ("id", "status", "resolved", "ok", "unresolved_because", "z_rms", "z_max")}
        for row in scored
        if row["required"]
    ]
    return {
        "case": name,
        "archive_manifest": pin,
        "terminal_audit": audit["result"],
        "terminal_exit": audit["order113"]["actual_exit"],
        "verdict": verdict,
        "assembly_gates": pipeline,
        "unresolved_mesh_observables": {key: study.get("unresolved") or [] for key, study in studies.items()},
        "identical_rows": len(scored),
        "archived_required_geometry": [{"id": row["id"], "ok": row["ok"]} for row in card["checks"] if row["required"]],
        "required_rows": required,
        "wall_s": time.monotonic() - started,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("stage-35", *EDITIONS))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--manifest-sha256")
    args = parser.parse_args()
    if (args.archive is None) != (args.manifest_sha256 is None) or (args.case not in EDITIONS and args.archive is None):
        parser.error("Supply a sealed archive and its independent manifest SHA-256 together.")
    print(json.dumps(replay(args.case, args.archive, args.manifest_sha256), indent=2, allow_nan=False))
