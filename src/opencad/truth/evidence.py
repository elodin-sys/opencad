"""Named producers for the shadow policy's release requirements (`cfd/validation-policy.yaml`).

Each release key gets `{value, producer, reason, detail}`. A key opencad has no facts for stays false with
`reason: no_producer`; a producer never reads a truth reference value (the scorecard rows are read for their
id, required, status and resolved fields only). `flags` is the boolean view `policy.confidence_blockers` reads.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from opencad.truth import native_mesh

KEYS = ("every_required_prediction_resolved", "exact_measurement_operator", "independent_solver_converged",
        "independent_native_mesh", "method_freeze_hash", "untouched_benchmark_after_freeze")


def _key(value: bool, producer: str | None, reason: str | None = None, detail: Any = None) -> dict[str, Any]:
    return {"value": bool(value), "producer": producer, "reason": None if value else (reason or "false"), "detail": detail}


def required_resolved(card: dict[str, Any]) -> dict[str, Any]:
    rows = [r for r in card.get("performance") or [] if r.get("required")]
    open_ = [f"{r.get('id')}: {r.get('status')}" for r in rows if r.get("status") != "scored" or r.get("resolved") is False]
    producer = "scorecard performance rows (status, resolved)"
    if not rows:
        return _key(False, producer, "no_required_prediction", "the scorecard has no required performance row")
    return _key(not open_, producer, "unresolved", open_ or None)


def measurement_operator(results: Path) -> dict[str, Any]:
    """Every operator record the design's measurement audit wrote is complete, is the registered operator's current
    hash, and still binds the solution files it reduced."""
    from opencad.sim.measurement import OPERATORS, ROTOR37_RAKE

    producer = "opencad.sim.measurement audit records (results/<backend>/<design>/measurement)"
    records = []
    for path in sorted((results / "measurement").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("operator"):
            records.append((path, data))
    if not records:
        return _key(False, producer, "no_operator_record", f"no operator record under {results / 'measurement'}")
    problems = []
    for path, data in records:
        op = data["operator"]
        registered = OPERATORS.get(f"{op.get('id')}@{op.get('version')}")
        if not op.get("complete"):
            problems.append(f"{op.get('id')}: incomplete ({'; '.join(op.get('missing') or [])})")
        if registered is None or registered.hash != op.get("hash"):
            problems.append(f"{op.get('id')}: not the registered operator's current hash")
        bound = data.get("solution_files") or {}
        if registered == ROTOR37_RAKE:
            coordinates = {results / "sim/rotorRans" / f"level-{row.get('level')}" / "points.npy"
                           for row in data.get("rows") or []}
            pinned_paths = {Path(path).resolve() for path in bound}
            missing = [p.parent.name for p in coordinates if p.resolve() not in pinned_paths]
            if missing:
                problems.append(f"{op['id']}: missing station-coordinate binding for {', '.join(sorted(missing))}")
        stale = [f for f, h in bound.items()
                 if not Path(f).is_file() or native_mesh.sha256_file(Path(f)) != h]
        if stale:
            problems.append(f"{op.get('id')}: {len(stale)} bound solution file(s) changed since the reduction")
        if not data.get("rows"):
            problems.append(f"{op.get('id')}: no reduction rows in {path.name}")
    return _key(not problems, producer, "operator_not_exact", problems or [d["operator"]["id"] for _, d in records])


def _freeze_state(docs: Path, repo: Path) -> tuple[bool, str, Any]:
    path = docs / "method-freeze.json"
    if not path.is_file():
        return False, "no_freeze", f"no {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("frozen"):
        return False, "not_frozen", data.get("blockers")
    changed = [f for f, h in (data.get("files") or {}).items()
               if not (repo / f).is_file() or native_mesh.sha256_file(repo / f) != h]
    payload = {"schema": data.get("schema"), "files": data.get("files"), "identities": data.get("identities")}
    recomputed = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if changed or recomputed != data.get("freeze_sha256"):
        return False, "freeze_drifted", {"changed_files": changed, "hash_recomputes": recomputed == data.get("freeze_sha256")}
    return True, "", data["freeze_sha256"]


def method_freeze(docs: Path, repo: Path) -> dict[str, Any]:
    ok, reason, detail = _freeze_state(docs, repo)
    return _key(ok, "cfd/method-freeze.json (frozen, file hashes and freeze_sha256 recomputed)", reason, detail)


def untouched_benchmark(docs: Path, repo: Path) -> dict[str, Any]:
    """A benchmark of the holdout registry released against the current, intact method freeze, whose audit records no
    numerical output seen before release."""
    producer = "cfd/holdout-registry.yaml against cfd/method-freeze.json"
    path = docs / "holdout-registry.yaml"
    if not path.is_file():
        return _key(False, producer, "no_registry", f"no {path}")
    ok, why, freeze = _freeze_state(docs, repo)
    rows = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("benchmarks") or {}
    released = [name for name, row in rows.items() if row.get("status") == "released" and row.get("released_at")
                and ok and row.get("release_freeze_sha256") == freeze
                and (row.get("repository_audit") or {}).get("numerical_output_seen") is False]
    detail = released or {name: row.get("status") for name, row in rows.items()}
    return _key(bool(released), producer, "no_released_benchmark" if ok else f"no_released_benchmark ({why})", detail)


def solve_dirs(sim_root: Path, cases: set[str]) -> list[Path]:
    """Finished solves under a simulation's root whose directory is one of the scored prediction cases."""
    out = []
    for d in sorted(p for p in sim_root.rglob("*") if p.is_dir() and p.name in cases):
        try:
            solver = native_mesh.detect_solver(d)
        except native_mesh.NativeMeshError:
            continue
        if native_mesh._finished(d, solver):
            out.append(d)
    return out


def native_mesh_key(card: dict[str, Any], results: Path, **kw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Every finished solve that fed a required prediction: true only when each one's D59 evidence is."""
    producer = "opencad.truth.native_mesh (D59 writer and the scorer's rerun)"
    results = results.resolve()
    wanted: dict[str, set[str]] = {}
    for r in card.get("performance") or []:
        if r.get("required") and r.get("simulation") and r.get("case"):
            wanted.setdefault(r["simulation"], set()).add(r["case"])
    solves = [d for sim, cases in sorted(wanted.items()) for d in solve_dirs(results / "sim" / sim, cases)]
    if not solves:
        return _key(False, producer, "no_solve", f"no finished solve of {sorted(wanted)} under {results / 'sim'}"), []
    cache: dict[str, dict[str, Any]] = {}
    keep = kw.pop("keep_dir", None)
    rows = []
    for i, d in enumerate(solves):
        try:
            ev = native_mesh.evidence(d, cache=cache, keep=(keep / f"transcript-{i:02d}.txt") if keep else None, **kw)
        except native_mesh.NativeMeshError as e:
            ev = {"solve_dir": str(d), "independent_native_mesh": False, "reasons": [{"clause": "record", "reason": "unrecorded",
                                                                                     "detail": str(e)}]}
        rows.append(ev)
    failed = {str(Path(e["solve_dir"]).relative_to(results)): sorted({r["reason"] for r in e["reasons"]})
              for e in rows if not e["independent_native_mesh"]}
    reason = ",".join(sorted({x for v in failed.values() for x in v})) if failed else None
    return _key(not failed, producer, reason, failed or [str(Path(e["solve_dir"]).relative_to(results)) for e in rows]), rows


def assemble(card: dict[str, Any], results: Path, *, docs: Path, repo: Path, native: bool = True,
             **kw: Any) -> dict[str, Any]:
    """The release keys of one scorecard's design. `native=False` leaves `independent_native_mesh` to `rerun_missing`
    without touching a solve; `kw` goes to `native_mesh.evidence` (run, runner, remote, scratch, machine, timeout,
    keep_dir)."""
    keys = {
        "every_required_prediction_resolved": required_resolved(card),
        "exact_measurement_operator": measurement_operator(results),
        "independent_solver_converged": _key(False, None, "no_producer",
                                             "opencad records no converged solve by a second, independent solver"),
        "method_freeze_hash": method_freeze(docs, repo),
        "untouched_benchmark_after_freeze": untouched_benchmark(docs, repo),
    }
    solves: list[dict[str, Any]] = []
    if native:
        keys["independent_native_mesh"], solves = native_mesh_key(card, results, **kw)
    else:
        keys["independent_native_mesh"] = _key(False, "opencad.truth.native_mesh", "rerun_missing", "not evaluated (--no-native)")
    return {"schema": 1, "keys": {k: keys[k] for k in KEYS}, "native_mesh": solves}


def flags(assembled: dict[str, Any]) -> dict[str, bool]:
    return {k: bool(v["value"]) for k, v in assembled["keys"].items()}
