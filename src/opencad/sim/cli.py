"""`python -m opencad sim study <asm> <sim> --case <id>`: one simulation's mesh ladder on one operating case, run into the same work
directories as the simulate stage, so the pipeline adopts every finished run whose inputs still hash the same. Prints each level's
value (the mean of its last iterations), iteration spread and drift, then the grid-convergence index and whether the prediction is
resolved. `--levels`, `--regions` and `--set` try a ladder or setting before a contract states it (an amendment that states the same
values reuses these runs); `--dry-run` writes each level's case aside and says whether a finished run would be reused, running nothing."""

from __future__ import annotations

import argparse
import inspect
import json
import shutil
import sys
from typing import Any


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def simulation(contract: Any, sim_id: str, case: str, *, levels: str | None = None, regions: str | None = None,
               sets: list[str] = (), hosts: str | None = None) -> Any:
    """The contract's simulation restricted to one case, with the overrides applied."""
    from opencad.schemas import Simulation

    s = next((s for s in contract.simulations if s.id == sim_id), None)
    if s is None:
        raise KeyError(f"no simulation {sim_id!r} (have {[x.id for x in contract.simulations]})")
    if case not in s.cases:
        raise KeyError(f"simulation {sim_id} does not run case {case!r} (cases {s.cases})")
    d = s.model_dump()
    d["cases"] = [case]
    if levels:
        d["refinement"] = json.loads(levels)
    if regions:
        d["regions"] = json.loads(regions)
    for kv in sets:
        k, _, v = kv.partition("=")
        d["settings"][k] = _value(v)
    if hosts is not None:
        d["settings"]["remote"] = hosts
    return Simulation.model_validate(d)


def meshes(r: dict[str, Any]) -> list[str]:
    """Per mesh level: its cells and the wall time its mesh took to build and write (this run's, or a reused mesh's own)."""
    lines = []
    for m in r.get("meshes") or []:
        took = f"{m['seconds']:.2f} s" if m.get("seconds") is not None else "- s"
        mesher = f" (OpenGrid {m['mesher_seconds']:.2f} s)" if m.get("mesher_seconds") is not None else ""
        lines.append(f"level {m['label']}: {m.get('cells') or '-'} cells, mesh {took}{mesher}, {'built' if m.get('built') else 'reused'}")
    return lines


def table(r: dict[str, Any]) -> list[str]:
    """Per observable: each mesh level's value, iteration spread, drift and last sample, then the ladder's GCI and verdict."""
    lines = []
    for oid, st in (r.get("observables") or {}).items():
        lines.append(f"{oid}:")
        lines.append(f"  {'level':<14}{'cells':>10}{'value':>14}{'u_iter':>11}{'drift':>9}{'last':>14}")
        for i, lab in enumerate(st.get("mesh_levels") or []):
            cells, drift, u_it, last = st["cells"][i], st["drift"][i], st["u_iterations"][i], st["last"][i]
            lines.append(f"  {lab:<14}{cells or '-':>10}{st['levels'][i]:>14.6g}{(f'{u_it:.3g}' if u_it is not None else '-'):>11}"
                         f"{(f'{drift:.4f}' if drift is not None else '-'):>9}{(f'{last:.6g}' if last is not None else '-'):>14}")
        if st.get("gci") is not None:
            order = f"p {st['order']:.2f}" if st.get("order") is not None else "p assumed"
            ext = f"{st['extrapolated']:.6g}" if st.get("extrapolated") is not None else "-"
            lines.append(f"  GCI {st['gci']:.4f} ({st.get('convergence')}, {order}, Fs {st.get('fs')}); extrapolated {ext}; "
                         f"u_discretisation {st['u_discretisation']:.4g}, u_numerical {st['u_numerical']:.4g}")
        lines.append(f"  resolved: {st.get('resolved')}" + (f" ({'; '.join(st.get('unresolved_because') or [])})" if not st.get("resolved") else ""))
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="opencad sim", description=__doc__)
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("study", help="one simulation's mesh ladder on one operating case (runs adopted by the simulate stage)")
    p.add_argument("asm")
    p.add_argument("sim")
    p.add_argument("--case", required=True)
    p.add_argument("--levels", help='JSON ladder replacing the contract\'s, e.g. \'[1.0, {"factor": 1.0, "regions": {"tip": 1}, "iterations": 3000}]\'')
    p.add_argument("--regions", help="JSON list replacing the simulation's refinement regions")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override one numerical setting (JSON value)")
    p.add_argument("--hosts", metavar="SPEC", help="remote solver hosts, e.g. azure:eastus:Standard_HB368rs_v5[:spot] (comma-separated)")
    p.add_argument("--dry-run", action="store_true", help="preview the refinement levels without launching a solver")
    p.add_argument("--mesh-only", action="store_true", help="build and check each requested OpenFOAM mesh without running the solver")
    p.add_argument("--backend", default=None)
    args = ap.parse_args(argv)
    from opencad.assembly import AsmCtx
    from opencad.assembly.simulate import Geometry, adapter
    from opencad.backends.registry import set_backend
    from opencad.io import dump_json
    from opencad.sim import azure_cfd

    if args.backend:
        set_backend(args.backend)
    actx = AsmCtx.load(args.asm, backend=args.backend)
    if args.mesh_only and args.dry_run:
        print("error: --mesh-only and --dry-run are mutually exclusive", file=sys.stderr)
        return 2
    sets = [*args.set, *(["mesh_only=true"] if args.mesh_only else [])]
    try:
        s = simulation(actx.contract, args.sim, args.case, levels=args.levels, regions=args.regions, sets=sets, hosts=args.hosts)
    except (KeyError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    obs = [o for o in actx.contract.observables if o.id in s.outputs and o.case in (args.case, None)]
    cases = {c.id: c for c in actx.contract.operating_cases}
    geom = Geometry(actx)
    if args.dry_run:
        if s.solver in azure_cfd.SOLVERS:
            r = azure_cfd.dispatch(s, obs, geom, cases, dry_run=True)
        else:
            run_fn = adapter(s.solver).run
            if "dry_root" not in inspect.signature(run_fn).parameters:
                print(f"error: --dry-run is not supported by the {s.solver} adapter", file=sys.stderr)
                return 2
            scratch = actx.results_dir / "sim.dry-run"
            try:
                r = run_fn(s, obs, geom, cases, dry_root=scratch)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        if r.get("status") not in ("dry-run", "prepared"):
            for error in r.get("errors") or [r.get("reason") or "case preparation failed"]:
                print(f"error: {error}", file=sys.stderr)
            return 1
        for line in meshes(r):
            print(line)
        for run in r["runs"]:
            est = f"; estimate {run['cells_estimate'] / 1e6:.2f} M cells" if run.get("cells_estimate") is not None else ""
            est += f", {run['memory_estimate_gb']} GB" if run.get("memory_estimate_gb") is not None else ""
            if run.get("controls"):
                c = run["controls"]
                est += f"; delta_t={c['delta_t']}; average_periods={c['average_periods']}; end_time={c['end_time']}"
            print(f"{run['case']} level {run['label']}: {'reuse ' + run['reuse'] if run.get('reuse') else 'compute'}{est}"
                  + (" (over memory_cap_gb: skipped)" if run.get("skipped") else "")
                  + "".join(f"; region {k}: {v}" for k, v in (run.get("refinement_regions") or {}).items()))
        return 0
    print(f"== sim study {args.asm}/{s.id} case {args.case}: {[lv.label for lv in s.levels()]} ==", flush=True)
    if s.solver in azure_cfd.SOLVERS:
        r = azure_cfd.dispatch(s, obs, geom, cases)
    else:
        r = adapter(s.solver).run(s, obs, geom, cases)
    out = actx.results_dir / "sim" / s.id / f"study-{args.case}.json"
    if s.solver == "su2" and not r.get("azure") and s.settings.get("passage") in ("rotor", "stage") and args.case in cases and r.get("runs"):
        from opencad.sim import pressure_search

        values = cases[args.case].values
        flow = values.get(s.settings.get("mass_flow_key", "massFlowKgs"))
        outlet = values.get(s.settings.get("outlet_key", "outletStaticPressurePa"))
        if flow is not None and outlet is None and s.settings.get("back_pressure_fixed") is None:
            labels = {lv.label for lv in s.levels()}
            for run in r["runs"]:
                if not isinstance(run, dict) or run.get("case") != args.case:
                    continue
                label = run.get("label")
                if isinstance(label, str) and label in labels:
                    observed = pressure_search.observation(out.parent / f"level-{label}", args.case, run, flow,
                                                           s.settings.get("mass_flow_tolerance", .002))
                else:
                    observed = {"status": "unknown", "reason": "original mesh level is unavailable"}
                run["pressure_search"] = observed
                source = " Cached controls come from the co-located cases.json." if run.get("reused") and observed["status"] == "observed" else ""
                print(f"{args.case} level {label or '?'}: {pressure_search.describe(observed)}{source}")
    dump_json(out, {"simulation": s.model_dump(), "result": r})
    for e in r.get("errors") or []:
        print(f"error: {e[:400]}")
    for line in meshes(r):
        print(line, flush=True)
    if args.mesh_only:
        for run in r.get("runs") or []:
            print(f"{run.get('case')} level {run.get('label')}: cells {run.get('cells')}, mesh_ok {run.get('mesh_ok')}, "
                  f"patches {run.get('patch_faces') or {}}")
    print("\n".join(table(r)))
    print(f"study: {out}")
    return 0 if r.get("status") == "ok" else 1
