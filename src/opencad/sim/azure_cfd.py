"""Stage CAD inputs for an Azure guest that prepares, solves and reduces a CFD case."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from opencad.sim import failed, unavailable

SOLVERS = {"su2", "openfoam", "openfoam_sliding"}
MOUNT = Path("/opencad-job")
RECEIPT = "cfd-result.json"
PINNED_IMAGE = re.compile(r"[^\s@]+@sha256:[a-f0-9]{64}\Z")


def file_sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision(package: Path) -> str:
    """Identify the Python sources, including uncommitted adapter changes, without archiving them per job."""
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*.py")):
        digest.update(path.relative_to(package).as_posix().encode() + b"\0")
        digest.update(bytes.fromhex(file_sha(path)))
    return digest.hexdigest()


def describe(sim: Any, cases: dict, *, image: str, source: str) -> dict:
    return {"schema": 1, "source_sha256": source, "image": image, "solver": sim.solver,
            "simulation": sim.model_dump(mode="json"), "case_ids": [case for case in sim.cases if case in cases]}


def transfer_file(src: Path, target: Path, *, max_bytes: int = 128 * 1024 * 1024) -> None:
    if not src.is_file() or src.stat().st_size > max_bytes:
        raise ValueError(f"Missing or oversized CAD or recipe input: {src.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, target)


def packet(root: Path, sim: Any, obs: list, geometry: Any, cases: dict, image: str) -> str:
    request = describe(sim, cases, image=image, source=revision(Path(__file__).resolve().parents[1]))
    actual = geometry.actx
    request.update(assembly=actual.name, backend=actual.backend_id, contract=geometry.contract.model_dump(mode="json"),
                   observables=[value.model_dump(mode="json") for value in obs],
                   cases={key: value.model_dump(mode="json") for key, value in cases.items()}, parts={})
    transfer_file(actual.contract_path, root / "design/assembly.yaml")
    for part in geometry.contract.parts:
        name = part.name
        path = geometry.step(name)
        if path.is_file():
            transfer_file(path, root / "assembly/export/bodies" / f"{name}.step")
        contract = geometry.part_contract(name)
        if contract is not None:
            request["parts"][name] = contract.model_dump(mode="json")
    for filename in ("domains.json", "export/placements.json"):
        path = actual.results_dir / filename
        if path.is_file():
            transfer_file(path, root / "assembly" / filename)
    if sim.solver == "openfoam" and not sim.settings.get("blade_rows"):
        for fv in getattr(geometry.contract, "fluid_volumes", None) or ():
            body = getattr(fv, "body", None)
            if not body:
                continue
            path = actual.results_dir / "boundaries" / f"{body}.stl"
            if path.is_file():
                transfer_file(path, root / "assembly" / "boundaries" / f"{body}.stl")
    if operator := sim.settings.get("operator_path"):
        source = (actual.design_dir / operator).resolve(strict=True)
        if not source.is_relative_to(actual.design_dir.resolve()):
            raise ValueError("Remote observation operator must be inside the design inputs")
        transfer_file(source, root / "design" / source.relative_to(actual.design_dir.resolve()), max_bytes=1024 * 1024)
        request["simulation"]["settings"]["operator_path"] = source.relative_to(actual.design_dir.resolve()).as_posix()
    if machine := sim.settings.get("azure_sliding_machine"):
        source = (actual.design_dir / machine).resolve(strict=True)
        if not source.is_relative_to(actual.design_dir.resolve()):
            raise ValueError("The sliding machine recipe must be inside the design inputs")
        request["sliding_machine"] = plain_machine_inputs(source, root / "design")
    if tables := sim.settings.get("edge_elements_csv"):
        mapping = json.loads(tables) if isinstance(tables, str) else tables
        if not isinstance(mapping, dict) or not all(isinstance(value, str) for value in mapping.values()):
            raise ValueError("edge_elements_csv must map row names to design-relative CSV files")
        for relative in mapping.values():
            source = (actual.design_dir / relative).resolve(strict=True)
            if Path(relative).is_absolute() or not source.is_relative_to(actual.design_dir.resolve()):
                raise ValueError("Edge element tables must be inside the design inputs")
            transfer_file(source, root / "design" / source.relative_to(actual.design_dir.resolve()), max_bytes=1024 * 1024)
    files = sorted(path for path in root.rglob("*") if path.is_file())
    request["inputs"] = {path.relative_to(root).as_posix(): file_sha(path) for path in files}
    path = root / "request.json"
    path.write_text(json.dumps(request, sort_keys=True, allow_nan=False), encoding="utf-8")
    return file_sha(path)


def plain_machine_inputs(source: Path, output: Path) -> str:
    """Copy only the MachineSpec's row recipes and their original geometry inputs."""
    from opencad.sim.azure_machine import copy_machine

    return copy_machine(source, output, transfer_file)


def evidence_option(settings, name, default):
    value = settings.get(name, default)
    return json.loads(value) if isinstance(value, str) else value


def run_seconds(settings: dict[str, Any]) -> int:
    """The guest's solver time limit, which the study states explicitly (or via OPENCAD_AZURE_RUN_SECONDS)."""
    if "azure_run_seconds" in settings:
        limit = settings["azure_run_seconds"]
    elif raw := os.environ.get("OPENCAD_AZURE_RUN_SECONDS", "").strip():
        try:
            limit = int(raw)
        except ValueError as exc:
            raise ValueError("Set azure_run_seconds to the run's time limit in seconds") from exc
    else:
        limit = None
    if type(limit) is not int or limit < 1:
        raise ValueError("Set azure_run_seconds to the run's time limit in seconds")
    return limit


def json_safe(value: Any) -> tuple[Any, int]:
    """Replace non-finite floats before a bounded receipt is encoded."""
    if isinstance(value, float) and not math.isfinite(value):
        return None, 1
    if isinstance(value, dict):
        out, count = {}, 0
        for key, item in value.items():
            out[key], found = json_safe(item)
            count += found
        return out, count
    if isinstance(value, list):
        out, count = [], 0
        for item in value:
            clean, found = json_safe(item)
            out.append(clean)
            count += found
        return out, count
    if isinstance(value, tuple):
        clean, count = json_safe(list(value))
        return clean, count
    return value, 0


def keep_receipts(root, destination, request_sha):
    from opencad.sim.remote_artifact_guest import DURABLE_LIMIT

    stored = destination / f"{request_sha}-{root.name.removeprefix('request-')}"
    stored.mkdir()
    for filename in ("compact-handback.json", "compact-handback"):
        source = root / filename
        if source.exists():
            source.rename(stored / filename)
    available = DURABLE_LIMIT - sum(path.stat().st_size for path in stored.rglob("*") if path.is_file())
    for filename in ("remote.json", "log.azure"):
        source = root / filename
        if source.is_file() and source.stat().st_size <= available:
            available -= source.stat().st_size
            source.rename(stored / filename)
    monitor = root / "monitor.jsonl"
    limit = min(64 * 1024, available)
    if limit > 0 and monitor.is_file():
        with monitor.open("rb") as stream:
            start = max(0, monitor.stat().st_size - limit)
            stream.seek(start)
            data = stream.read(limit)
        tail = data.split(b"\n", 1)[-1] if start else data
        (stored / "monitor-tail.jsonl").write_bytes(tail)
        available -= len(tail)
    # the launcher's failure evidence (watchdog host facts, the serial console tail), while it fits the durable limit
    diagnostics = root / "diagnostics"
    for source in sorted(diagnostics.iterdir()) if diagnostics.is_dir() else ():
        if source.is_file() and source.stat().st_size <= available:
            available -= source.stat().st_size
            (stored / "diagnostics").mkdir(exist_ok=True)
            source.rename(stored / "diagnostics" / source.name)
    return stored


def local_requested() -> bool:
    """OPENCAD_LOCAL_CFD=1 runs managed CFD through the adapter's own local container path (a diagnostic on this host or a
    Prism machine); unset, every CFD job goes to the managed Azure worker."""
    return os.environ.get("OPENCAD_LOCAL_CFD", "").strip() == "1"


def _parallel_mode(settings: dict[str, Any]) -> str:
    raw = settings.get("azure_parallel")
    if raw is None:
        raw = os.environ.get("OPENCAD_AZURE_PARALLEL", "auto")
    if isinstance(raw, bool):
        return "auto" if raw else "off"
    mode = str(raw).strip().lower()
    if mode not in ("auto", "cases", "levels", "off", "none", "false", "0"):
        raise ValueError(f"azure_parallel must be auto, cases, levels or off, not {raw!r}")
    return "off" if mode in ("off", "none", "false", "0") else mode


def _abort_on_failure(settings: dict[str, Any]) -> bool:
    if "azure_abort_on_failure" in settings:
        return bool(settings["azure_abort_on_failure"])
    raw = os.environ.get("OPENCAD_AZURE_ABORT_ON_FAILURE", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _parallel_units(sim: Any, obs: list, cases: dict, *, restore: list, retain: list) -> tuple[str, list[tuple[str, Any, list, dict]]] | None:
    """Split an independent multi-level or multi-case SU2 study into parallel Azure VM jobs; a single-level OpenFOAM study over
    several operating cases into one job per case (a multi-level OpenFOAM ladder stays one job)."""
    settings = sim.settings
    mode = _parallel_mode(settings)
    if sim.solver not in ("su2", "openfoam") or mode == "off":
        return None
    if restore or retain or any(settings.get(k) for k in ("restart_case", "restart_from", "warm_start", "held", "adaptive_terminal_case")):
        return None
    if not hasattr(sim, "model_copy") or not hasattr(sim, "refinement"):
        return None
    if sim.solver == "openfoam":
        return _openfoam_case_units(sim, obs, cases) if mode in ("auto", "cases") else None
    levels = sim.levels()
    raw_levels = list(getattr(sim, "refinement", None) or [1.0])
    if len(raw_levels) != len(levels):
        raw_levels = [lv.factor for lv in levels]
    case_ids = [c for c in sim.cases if c in cases]
    if not case_ids:
        case_ids = [None]
    effective = "cases" if mode in ("auto", "cases") else "levels"
    units: list[tuple[str, Any, list, dict]] = []
    if effective == "cases" and len(levels) * len(case_ids) > 1:
        for raw_lv, lv in zip(raw_levels, levels):
            for cid in case_ids:
                sub_cases = [cid] if cid is not None else []
                sub_obs = [o for o in obs if o.case in (cid, None)]
                sub_case_map = {cid: cases[cid]} if cid is not None and cid in cases else {}
                sub_sim = sim.model_copy(update={"refinement": [raw_lv], "cases": sub_cases,
                                                 "outputs": [o.id for o in sub_obs]})
                tag = f"L{lv.label}-{cid or 'all'}"
                units.append((tag, sub_sim, sub_obs, sub_case_map))
        return "cases", units
    if len(levels) > 1:
        for raw_lv, lv in zip(raw_levels, levels):
            sub_sim = sim.model_copy(update={"refinement": [raw_lv]})
            units.append((f"L{lv.label}", sub_sim, obs, cases))
        return "levels", units
    return None


def _openfoam_case_units(sim: Any, obs: list, cases: dict) -> tuple[str, list[tuple[str, Any, list, dict]]] | None:
    """One Azure job per operating case of a single-level OpenFOAM simulation (each runs its own smoke and level)."""
    if not hasattr(sim, "model_copy") or len(sim.levels()) != 1:
        return None
    case_ids = [c for c in sim.cases if c in cases]
    if len(case_ids) < 2:
        return None
    units = []
    for cid in case_ids:
        sub_obs = [o for o in obs if o.case in (cid, None)]
        sub_sim = sim.model_copy(update={"cases": [cid], "outputs": [o.id for o in sub_obs]})
        units.append((f"case-{cid}", sub_sim, sub_obs, {cid: cases[cid]}))
    return "cases", units


def merge_openfoam_cases(sim: Any, obs: list, sub_entries: list[dict[str, Any]], *, mode: str,
                         aborted_reason: str | None = None) -> dict[str, Any]:
    """Combine one-case OpenFOAM Azure receipts into the single-job result shape: observables and runs of every case, the worst
    mass balance, no ladder (one level)."""
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    observables: dict[str, Any] = {}
    balances: list[dict[str, Any]] = []
    template: dict[str, Any] | None = None
    for entry in sub_entries:
        res = entry.get("result")
        if not isinstance(res, dict):
            errors.append(f"{entry['tag']}: {entry.get('error') or 'no receipt'}")
            continue
        runs.extend(res.get("runs") or [])
        if res.get("status") != "ok":
            errors.append(f"{entry['tag']}: {res.get('error') or res.get('reason') or res.get('status')}")
            continue
        template = template or res
        errors.extend(res.get("errors") or [])
        observables.update({k: v for k, v in (res.get("observables") or {}).items() if k not in observables or v.get("status") == "ok"})
        if (mb := (res.get("conservation") or {}).get("mass_balance")) and mb.get("value") is not None:
            balances.append(mb)
    azure_summary = {"parallel": mode, "aborted": bool(aborted_reason), **({"abort_reason": aborted_reason} if aborted_reason else {}),
                     "jobs": [entry["azure"] for entry in sub_entries]}
    if template is None:
        return failed(aborted_reason or "; ".join(errors) or "no parallel Azure OpenFOAM sub-job succeeded", runs=runs,
                      azure=azure_summary)
    for o in obs:
        observables.setdefault(o.id, {"status": "unavailable", "unit": o.unit, "case": o.case})
    conservation = {}
    if balances:
        worst = max(balances, key=lambda mb: mb["value"])
        conservation["mass_balance"] = {**worst, "ok": all(mb.get("ok") for mb in balances) and len(balances) == len(sub_entries)}
    return {
        "status": "failed" if aborted_reason else "ok",
        **({"error": f"Azure parallel sweep aborted: {aborted_reason}"} if aborted_reason else {}),
        "solver": template.get("solver"),
        "model": template.get("model"),
        "observables": observables,
        "runs": runs,
        "errors": errors,
        "conservation": conservation,
        "refinement": None,
        "assumptions": template.get("assumptions"),
        "azure": azure_summary,
    }


def _subjob_abort_reason(tag: str, root: Path, request_sha: str, outcome: dict[str, Any]) -> str | None:
    """Return a concise reason to abort the whole parallel sweep when a sub-job hits a fatal or wasted-work condition."""
    if outcome.get("code") == 130:
        return None
    if outcome.get("code") not in (0, None):
        return f"{tag}: remote exit {outcome.get('code')} ({outcome.get('error') or 'worker failed'})"
    receipt = root / "compact-handback" / RECEIPT
    if not receipt.is_file():
        return f"{tag}: missing CFD receipt"
    try:
        payload = json.loads(receipt.read_text(encoding="utf-8"))
        res = payload.get("result") if payload.get("request_sha256") == request_sha else None
    except (OSError, json.JSONDecodeError):
        return f"{tag}: unreadable CFD receipt"
    if not isinstance(res, dict):
        return f"{tag}: invalid CFD receipt"
    if res.get("status") != "ok":
        return f"{tag}: {res.get('error') or res.get('reason') or 'simulation failed'}"
    for run in res.get("runs") or []:
        unres = run.get("unresolved") or {}
        if unres.get("reason") in ("target_above_choke", "pressure_search_exhausted", "no_usable_pressure_below_failure", "pressure_trial_incomplete"):
            return f"{tag}: {unres['reason']} (last_p={unres.get('last_attempted_pa')})"
        if run.get("status") == "failed":
            return f"{tag}: {run.get('branch_reason') or 'case failed'}"
    return None


def merge_su2_results(sim: Any, obs: list, sub_entries: list[dict[str, Any]], *, mode: str, aborted_reason: str | None = None) -> dict[str, Any]:
    """Combine parallel single-level or single-(level,case) SU2 Azure receipts into one standard multi-level result."""
    from opencad.sim import predict, refinement as study_refinement, su2

    levels = sim.levels()
    level_order = {lv.label: idx for idx, lv in enumerate(levels)}
    level_by_label = {lv.label: lv for lv in levels}
    kind = str(sim.settings.get("passage", "cascade"))
    dim = 2 if kind == "cascade" else 3

    meshes_by_label: dict[str, dict[str, Any]] = {}
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    balances: list[float] = []
    interface_balances: list[dict[str, float]] = []
    rows: dict[str, list[dict[str, Any]]] = {}
    series: dict[str, dict[str, Any]] = {}
    template: dict[str, Any] | None = None

    for entry in sub_entries:
        res = entry.get("result")
        if not isinstance(res, dict):
            if err := entry.get("error"):
                errors.append(f"{entry['tag']}: {err}")
            continue
        if template is None and res.get("solver"):
            template = res
        errors.extend(res.get("errors") or [])
        for m in res.get("meshes") or []:
            lbl = str(m.get("label") or m.get("level") or "")
            if lbl and lbl not in meshes_by_label:
                meshes_by_label[lbl] = m
        min_it = int(sim.settings.get("min_iterations", 1500))
        for run in res.get("runs") or []:
            runs.append(run)
            bm = run.get("boundary_mass_conservation") or {}
            if bm.get("relative_balance") is not None:
                balances.append(float(bm["relative_balance"]))
            settled_ok = (
                run.get("status") == "ok"
                and su2.run_settled(
                    run.get("numerical") or {},
                    values=run.get("values") or {},
                    iterations=int(run.get("iterations") or 0),
                    min_iterations=min_it,
                    code=int(run.get("code") or 0),
                )
            )
            for row in run.get("interface_conservation") or []:
                if not row.get("history_converged") and settled_ok:
                    row = {**row, "history_converged": True}
                interface_balances.append(row)
        sub_obs = res.get("observables") or {}
        ok_runs = {(r.get("case"), str(r.get("label"))): r for r in (res.get("runs") or []) if r.get("status") == "ok"}
        for o in obs:
            odata = sub_obs.get(o.id)
            if not isinstance(odata, dict) or odata.get("status") != "ok" or odata.get("value") is None:
                continue
            # Identify the level this sub-job produced for this observable.
            sub_labels = [str(r.get("label")) for r in (res.get("runs") or []) if r.get("case") == o.case and r.get("status") == "ok"]
            if not sub_labels:
                sub_labels = [str(m.get("label") or m.get("level")) for m in (res.get("meshes") or []) if m.get("label") or m.get("level")]
            if not sub_labels:
                continue
            lbl = sub_labels[-1]
            lv = level_by_label.get(lbl)
            run = ok_runs.get((o.case, lbl)) or {}
            if odata.get("series") is not None:
                series.setdefault(o.id, {})[lbl] = odata["series"]
            num = (run.get("numerical") or {}).get(o.quantity) or {}
            rec = {
                "label": lbl,
                "factor": lv.factor if lv else float(run.get("level") or 1.0),
                "regions": lv.regions if lv else {},
                "value": float(odata["value"]),
                "last": float(odata["value"]),
                "u_iteration": float(num.get("u_iteration") or odata.get("u_iteration") or 0.0),
                "drift": num.get("drift"),
                "samples": 1,
                "cells": run.get("cells") or (meshes_by_label.get(lbl) or {}).get("cells"),
                "iterations": run.get("iterations"),
                "dim": dim,
            }
            rows.setdefault(o.id, []).append(rec)

    ordered_meshes = [meshes_by_label[lv.label] for lv in levels if lv.label in meshes_by_label]
    ordered_meshes.extend(m for lbl, m in meshes_by_label.items() if lbl not in level_order)
    runs.sort(key=lambda r: (level_order.get(str(r.get("label")), 999), str(r.get("case") or "")))
    azure_summary = {
        "parallel": mode,
        "aborted": bool(aborted_reason),
        **({"abort_reason": aborted_reason} if aborted_reason else {}),
        "jobs": [entry["azure"] for entry in sub_entries],
    }

    if not any(r.get("status") == "ok" for r in runs) or template is None:
        return failed(aborted_reason or "; ".join(errors) or "no parallel Azure SU2 sub-job succeeded",
                      runs=runs, meshes=ordered_meshes, azure=azure_summary)

    tol = float(sim.settings.get("refinement_tolerance", 0.05))
    studies, out = {}, {}
    for o in obs:
        recs = sorted(rows.get(o.id, []), key=lambda r: level_order.get(r["label"], 999))
        studies[o.id] = su2.observable_mesh_study(o.id, recs, series.get(o.id), sim.settings,
                                                  expected=len(levels), quantity=o.quantity)
        pr_ = predict(recs, studies[o.id], o.unit, o.case)
        if o.id in series and pr_.get("status") == "ok" and recs:
            pr_["series"] = series[o.id].get(recs[-1]["label"])
            pr_["series_levels"] = series[o.id]
            pr_["series_discretisation"] = studies[o.id].get("series_discretisation")
        out[o.id] = pr_

    mb_tol = float(sim.settings.get("mass_balance_tolerance", 0.005))
    conservation: dict[str, Any] = {}
    if balances:
        worst = max(balances)
        conservation["mass_balance"] = {"value": worst, "tolerance": mb_tol, "ok": worst <= mb_tol}
    if interface_balances:
        for quantity, check in su2.stage_interface_checks(interface_balances, sim.settings).items():
            conservation[f"interface_{quantity}"] = check

    merged = {
        "status": "failed" if aborted_reason else "ok",
        **({"error": f"Azure parallel sweep aborted: {aborted_reason}"} if aborted_reason else {}),
        "solver": template.get("solver"),
        "method_identity": template.get("method_identity"),
        "model": template.get("model"),
        "observables": out,
        "meshes": ordered_meshes,
        "runs": runs,
        "errors": errors,
        "conservation": conservation,
        "refinement": study_refinement(studies, tol, []) if len(levels) > 1 else None,
        "assumptions": template.get("assumptions"),
        "azure": azure_summary,
    }
    return merged


def dispatch(sim: Any, obs: list, geometry: Any, cases: dict, *, dry_run: bool = False) -> dict:
    """Normal orchestration enters here before any computational mesh is written locally."""
    from opencad.sim import remote

    settings = sim.settings
    if local_requested():
        from opencad.assembly.simulate import adapter

        if dry_run:
            return {"status": "dry-run", "meshes": [], "runs": [{"case": case, "label": level.label, "reuse": None,
                    "skipped": False} for case in sim.cases for level in sim.levels()], "execution": "local"}
        result = adapter(sim.solver).run(sim, obs, geometry, cases)
        result["execution"] = "local"
        return result
    hosts = settings.get("remote") or os.environ.get("OPENCAD_REMOTE")
    image = settings.get("azure_worker_image") or os.environ.get(f"OPENCAD_AZURE_{sim.solver.upper()}_WORKER_IMAGE")
    if dry_run:
        return {"status": "dry-run", "meshes": [], "runs": [{"case": case, "label": level.label, "reuse": None,
                "skipped": False} for case in sim.cases for level in sim.levels()],
                "execution": "azure", "remote": hosts, "worker_image": image}
    if not hosts or not image:
        return unavailable("Managed CFD requires OPENCAD_REMOTE and a pinned Azure worker image")
    if not isinstance(image, str) or not PINNED_IMAGE.fullmatch(image):
        return failed("Azure CFD worker image must be pinned by its SHA-256 digest")
    try:
        restore = evidence_option(settings, "azure_restore", [])
        retain = evidence_option(settings, "azure_retain", [])
        archive = evidence_option(settings, "azure_archive", None)
    except ValueError as exc:
        return failed(f"Invalid Azure evidence setting: {exc}")
    if sim.solver == "openfoam_sliding" and not settings.get("azure_sliding_machine") and not restore:
        return unavailable("Provide azure_sliding_machine or a retained Azure sliding-mesh bundle")
    if any(settings.get(key) for key in ("restart_case", "restart_from", "warm_start")) and not restore:
        return unavailable("Provide an Azure restore manifest for remote restart inputs")
    try:
        timeout = run_seconds(settings)
    except ValueError as exc:
        return unavailable(str(exc))
    destination = geometry.actx.results_dir / "sim" / sim.id / "azure"
    destination.mkdir(parents=True, exist_ok=True)
    try:
        plan = _parallel_units(sim, obs, cases, restore=restore, retain=retain)
    except ValueError as exc:
        return failed(str(exc))
    if plan is not None:
        mode, units = plan
        abort_fail = _abort_on_failure(settings)
        reuse_spec = os.environ.get("OPENCAD_AZURE_REUSE_RECEIPTS", "").strip()
        reused_entries: dict[str, dict[str, Any]] = {}
        if reuse_spec:
            for tag, sub_sim, sub_obs, _ in units:
                want_cases = set(sub_sim.cases)
                want_levels = {lv.label for lv in sub_sim.levels()}
                want_obs = {o.id for o in sub_obs}
                cands = sorted(
                    (p for p in destination.iterdir() if p.is_dir() and f"-{tag}-" in p.name),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for cand in cands:
                    rfile = cand / "compact-handback" / RECEIPT
                    mfile = cand / "remote.json"
                    if not (rfile.is_file() and mfile.is_file()):
                        continue
                    try:
                        rmeta = json.loads(mfile.read_text(encoding="utf-8"))
                        payload = json.loads(rfile.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    if rmeta.get("code") != 0:
                        continue
                    if reuse_spec not in ("1", "true", "yes") and reuse_spec not in str(rmeta.get("image") or ""):
                        continue
                    sub_res = payload.get("result")
                    if not isinstance(sub_res, dict) or sub_res.get("status") != "ok":
                        continue
                    ok_runs = [r for r in (sub_res.get("runs") or []) if r.get("status") == "ok"]
                    got_cases = {r.get("case") for r in ok_runs if r.get("case") is not None}
                    got_levels = {str(r.get("label")) for r in ok_runs if r.get("label") is not None}
                    got_obs = set((sub_res.get("observables") or {}).keys())
                    if want_cases <= got_cases and want_levels <= got_levels and want_obs <= got_obs:
                        reused_entries[tag] = {
                            "tag": tag,
                            "azure": {
                                **rmeta,
                                "tag": tag,
                                "request_sha256": payload.get("request_sha256"),
                                "receipt_sha256": file_sha(rfile),
                                "evidence_dir": str(cand),
                                "reused_receipt": True,
                            },
                            "result": sub_res,
                            "error": sub_res.get("error"),
                        }
                        break
        roots: list[tuple[str, TemporaryDirectory, Path, str]] = []
        jobs: list[dict[str, Any]] = []
        meta_by_dir: dict[Path, tuple[str, str]] = {}
        try:
            for tag, sub_sim, sub_obs, sub_cases in units:
                if tag in reused_entries:
                    continue
                td = TemporaryDirectory(prefix=f"request-{tag}-", dir=destination)
                root = Path(td.name)
                req_sha = packet(root, sub_sim, sub_obs, geometry, sub_cases, image)
                roots.append((tag, td, root, req_sha))
                meta_by_dir[root] = (tag, req_sha)
                jobs.append({"case_dir": root, "work_mount": str(MOUNT), "image": image,
                             "argv": ["/opt/opencad-python/bin/python", "-IB", "-m", "opencad.sim.azure_cfd", req_sha],
                             "log": root / "log.azure", "timeout": timeout,
                             "compact_handback": {"receipts": [RECEIPT], "native": [], "archive": None, "restore": []}})
            if reused_entries:
                print(f"azure_cfd: reusing {len(reused_entries)}/{len(units)} completed Azure receipt(s) ({mode})", flush=True)
            if jobs:
                print(f"azure_cfd: parallel fan-out ({mode}): {len(jobs)} jobs across {hosts} (abort_on_failure={abort_fail})", flush=True)

            def check_abort(outcome: dict[str, Any]) -> str | None:
                if not abort_fail:
                    return None
                root = Path(outcome["log"]).parent if outcome.get("log") else None
                if root not in meta_by_dir:
                    return None
                tag, req_sha = meta_by_dir[root]
                return _subjob_abort_reason(tag, root, req_sha, outcome)

            try:
                outcomes = remote.run_many(jobs, str(hosts), abort_on_failure=abort_fail, should_abort=check_abort) if jobs else []
            except KeyboardInterrupt:
                for _, _, root, req_sha in roots:
                    keep_receipts(root, destination, req_sha)
                raise
            entries_by_tag: dict[str, dict[str, Any]] = dict(reused_entries)
            aborted_reason: str | None = None
            for (tag, _, root, req_sha), outcome in zip(roots, outcomes):
                stored = keep_receipts(root, destination, req_sha)
                evidence = {**outcome, "tag": tag, "request_sha256": req_sha, "evidence_dir": str(stored)}
                if outcome.get("abort_reason") and aborted_reason is None:
                    aborted_reason = str(outcome["abort_reason"])
                receipt = stored / "compact-handback" / RECEIPT
                if not receipt.is_file():
                    reason = outcome.get("error") or "Azure worker did not return a CFD receipt"
                    if abort_fail and outcome.get("code") not in (0, 130) and aborted_reason is None:
                        aborted_reason = f"{tag}: {reason}"
                    entries_by_tag[tag] = {"tag": tag, "azure": evidence, "result": None, "error": reason}
                    continue
                payload = json.loads(receipt.read_text(encoding="utf-8"))
                if payload.get("request_sha256") != req_sha or not isinstance(payload.get("result"), dict):
                    reason = "CFD receipt refers to a different or invalid request"
                    entries_by_tag[tag] = {"tag": tag, "azure": evidence, "result": None, "error": reason}
                    continue
                sub_res = payload["result"]
                evidence["receipt_sha256"] = file_sha(receipt)
                if abort_fail and aborted_reason is None:
                    why = _subjob_abort_reason(tag, stored, req_sha, outcome)
                    if why:
                        aborted_reason = why
                entries_by_tag[tag] = {"tag": tag, "azure": evidence, "result": sub_res, "error": sub_res.get("error")}
            entries = [entries_by_tag[tag] for tag, _, _, _ in units if tag in entries_by_tag]
            if sim.solver == "openfoam":
                return merge_openfoam_cases(sim, obs, entries, mode=mode, aborted_reason=aborted_reason)
            return merge_su2_results(sim, obs, entries, mode=mode, aborted_reason=aborted_reason)
        except (OSError, ValueError, RuntimeError) as exc:
            return failed(str(exc))
        finally:
            for _, td, _, _ in roots:
                td.cleanup()
    with TemporaryDirectory(prefix="request-", dir=destination) as name:
        root = Path(name)
        try:
            request_sha = packet(root, sim, obs, geometry, cases, image)
            job = {"case_dir": root, "work_mount": str(MOUNT), "image": image,
                   "argv": ["/opt/opencad-python/bin/python", "-IB", "-m", "opencad.sim.azure_cfd", request_sha],
                   "log": root / "log.azure", "timeout": timeout,
                   "compact_handback": {"receipts": [RECEIPT], "native": retain, "archive": archive, "restore": restore}}
            try:
                outcome, = remote.run_many([job], str(hosts))
            except KeyboardInterrupt:
                # run_many joins the workers and tears down the VM before propagating cancellation.
                keep_receipts(root, destination, request_sha)
                raise
            stored = keep_receipts(root, destination, request_sha)
            evidence = {**outcome, "request_sha256": request_sha, "evidence_dir": str(stored)}
            receipt = stored / "compact-handback" / RECEIPT
            if not receipt.is_file():
                return failed(outcome.get("error") or "Azure worker did not return a CFD receipt", azure=evidence)
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            if payload.get("request_sha256") != request_sha or not isinstance(payload.get("result"), dict):
                return failed("CFD receipt refers to a different or invalid request", azure=evidence)
            result = payload["result"]
            if outcome.get("code") != 0 and result.get("status") == "ok":
                result = failed(outcome.get("error") or "Azure worker or handback failed", measured_result=result)
            result["azure"] = {**evidence, "receipt_sha256": file_sha(receipt)}
            return result
        except (OSError, ValueError, RuntimeError) as exc:
            return failed(str(exc))


def execute(root: Path, request_sha: str) -> dict:
    from opencad.assembly import AsmCtx
    from opencad.assembly.simulate import Geometry, adapter
    from opencad.schemas import AssemblyContract, ObservableSpec, OperatingCase, PartContract, Simulation
    from opencad.sim import runtime
    from opencad.sim.remote import AZURE_CORES

    request_path = root / "request.json"
    if file_sha(request_path) != request_sha:
        raise ValueError("Wrong Azure CFD request")
    request = json.loads(request_path.read_text(encoding="utf-8"))
    if request.get("schema") != 1 or request["source_sha256"] != revision(Path(__file__).resolve().parents[1]):
        raise ValueError("Azure worker source differs from the issued OpenCAD revision")
    if len(os.sched_getaffinity(0)) != AZURE_CORES:
        raise ValueError(f"Azure worker must have {AZURE_CORES} usable CPUs")
    for filename, checksum in request["inputs"].items():
        path = root / filename
        if not path.resolve(strict=True).is_relative_to(root) or path.is_symlink() or file_sha(path) != checksum:
            raise ValueError(f"Azure worker input differs from the request: {filename}")
    sim = Simulation.model_validate(request["simulation"])
    if sim.solver not in SOLVERS or sim.solver != request["solver"]:
        raise ValueError("Invalid Azure CFD solver")
    settings = sim.settings
    settings.pop("remote", None)
    os.environ.pop("OPENCAD_REMOTE", None)
    settings["processes"] = AZURE_CORES
    os.environ.setdefault("OPENCAD_CFD_MEMORY_CAP_GB", str(max(1, (os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")) // 2**30 - 8)))
    actx = AsmCtx(request["assembly"], root / "design", AssemblyContract.model_validate(request["contract"]),
                  root / "assembly", root / "parts", request["backend"])

    class IssuedGeometry(Geometry):
        def part_contract(self, body):
            value = request["parts"].get(body)
            return PartContract.model_validate(value) if value else None

    active_adapter = adapter(sim.solver)
    if sim.solver == "openfoam_sliding":
        if machine := request.get("sliding_machine"):
            from opencad.sim.azure_machine import build_sliding

            build_sliding(root / "design" / machine, root / "native-mesh", sim)
        expected = active_adapter.IMAGE
    else:
        expected = request["image"]
        settings["image"] = expected
    obs = [ObservableSpec.model_validate(value) for value in request["observables"]]
    cases = {key: OperatingCase.model_validate(value) for key, value in request["cases"].items()}
    with runtime.azure_guest(root, expected, request["image"], AZURE_CORES):
        if sim.solver == "su2" and settings.pop("mesh_only", False):
            result = active_adapter.run(sim, obs, IssuedGeometry(actx), cases, dry_root=root / "assembly/sim")
            if result.get("status") == "dry-run":
                result.update(status="ok", mesh_only=True)
            return result
        return active_adapter.run(sim, obs, IssuedGeometry(actx), cases)


def main():
    try:
        result = execute(MOUNT, sys.argv[1])
    except Exception as exc:  # noqa: BLE001 - preserve a small receipt for any guest failure
        result = failed(f"{type(exc).__name__}: {exc}")
    result, nonfinite = json_safe(result)
    if nonfinite and isinstance(result, dict):
        result["receipt_nonfinite_values"] = nonfinite
    payload = {"request_sha256": sys.argv[1], "result": result}
    try:
        receipt = json.dumps(payload, allow_nan=False, default=str).encode()
    except (TypeError, ValueError) as exc:
        result = failed(f"Could not encode the reduced CFD result: {exc}")
        receipt = json.dumps({**payload, "result": result}).encode()
    if len(receipt) > 7 * 1024 * 1024:
        result = failed("Reduced CFD receipt exceeds the workstation evidence allowance")
        receipt = json.dumps({**payload, "result": result}).encode()
    (MOUNT / RECEIPT).write_bytes(receipt)
    return int(result.get("status") != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
