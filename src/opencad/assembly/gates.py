"""Assembly gates, tiered like the part gates. A (design): parts_pass, bom_complete, joint_fidelity, clearances, motion_clear,
fluid_domain. B (consistency): export_agreement, performance, conservation, refinement. C (artifact truth): source_hygiene,
boundaries_complete, provenance, evidence_separation. `None` is not applicable, never a pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from opencad.assembly import AsmCtx
from opencad.assembly import joints as jm
from opencad.assembly.verify import lines as verify_lines
from opencad.io import sha256_file
from opencad.sim import MESHED

RETRYABLE = ("bom_complete", "joint_fidelity", "clearances", "motion_clear", "fluid_domain", "export_agreement", "source_hygiene")


def _g(
    id_: str,
    tier: str,
    title: str,
    ok: bool | None,
    evidence: list[str],
    failure_means: str,
    knob: str,
    details: Any = None,
    *,
    status: str | None = None,
) -> dict[str, Any]:
    resolved_status = status if status is not None else ("PASS" if ok is True else ("FAIL" if ok is False else "N/A"))
    return {
        "id": id_,
        "tier": tier,
        "title": title,
        "ok": ok,
        "status": resolved_status,
        "evidence": evidence,
        "failure_means": failure_means,
        "knob": knob,
        "details": details,
    }


def _resolution(name: str, st: dict[str, Any]) -> str:
    gci = f"GCI {st['gci']:.3g}" if st.get("gci") is not None else "no GCI"
    return f"{name} {gci} " + ("resolved" if st.get("resolved") else f"unresolved ({'; '.join(st.get('unresolved_because') or [])})")


def _supplied_inputs(actx: AsmCtx, parts: dict, ver: dict, supplied: list) -> tuple[bool | None, list[str]]:
    """Check supplied inputs against this contract, the staging receipt and the independent export comparison."""
    receipt = actx.load_stage("assemble")
    assembly = receipt if isinstance(receipt, dict) else {}
    # Mixed archived builds can independently verify placed, contract-generated solid envelopes.
    # External STEP files, construction inputs and entirely supplied assemblies always need a staging receipt.
    catalog_only = (bool(actx.contract.designs()) and receipt is None and not actx.stage_file("assemble").exists()
                    and all(p.placed and p.catalog.kind in ("box", "cylinder") for p in supplied))
    errors = []
    for name, receipt in (("parts", parts), ("assemble", assembly), ("verify", ver)):
        if name == "assemble" and catalog_only:
            continue
        stamp = receipt.get("provenance") or {}
        contract = Path(stamp.get("contract") or "")
        if (receipt.get("ok") is not True or receipt.get("stage") != name or stamp.get("backend") != actx.backend_id
                or contract.parts[-2:] != (actx.name, actx.contract_path.name)):
            errors.append(f"{name}: missing, failed or belongs to another assembly/backend")
    if parts.get("missing") != [] or not isinstance(parts.get("designs"), dict):
        errors.append("parts: incomplete design roster")
    staged = assembly.get("inputs") or {}
    if not catalog_only and set(staged) != {p.name for p in actx.contract.parts if p.kind != "derived"}:
        errors.append("assemble: staged input roster differs from the contract")
    placed = [p.name for p in actx.contract.parts if p.placed]
    pl = ver.get("placements") or {}
    if pl.get("ok") is not True or sorted(pl.get("bodies") or []) != sorted(placed):
        errors.append("verify: incomplete or invalid placements")
    count = ver.get("solid_count") or {}
    if (ver.get("program_executes") is not True or count.get("ok") is not True
            or count.get("measured") != actx.contract.expected_solids() or count.get("expected") != actx.contract.expected_solids()):
        errors.append("verify: exported solid count differs from the contract")
    bodies = (ver.get("agreement") or {}).get("bodies") or {}
    for p in supplied:
        entry = staged.get(p.name) or {}
        staged_path = actx.input_step(p.name)
        try:
            if not catalog_only and (Path(entry.get("path") or "").name != staged_path.name or not staged_path.is_file()
                    or entry.get("sha256") != sha256_file(staged_path)):
                errors.append(f"{p.name}: staged STEP missing or changed")
            if p.catalog.kind == "step":
                if "qualified" in assembly and ((assembly["qualified"] or {}).get(p.name) or {}).get("ok") is not True:
                    errors.append(f"{p.name}: input qualification missing or failed")
                refs = [ref for ref in actx.contract.references if ref.path == p.catalog.path]
                source = (actx.design_dir / p.catalog.path).resolve()
                if (len(refs) != 1 or refs[0].role != "authoritative" or refs[0].kind != "cad"
                        or not source.is_relative_to(actx.design_dir.resolve()) or not source.is_file()
                        or refs[0].sha256 != sha256_file(source)):
                    errors.append(f"{p.name}: supplied STEP lacks matching authoritative CAD bytes")
            elif not actx.contract.designs():
                errors.append(f"{p.name}: catalog solid has no supplied STEP authority")
        except OSError as exc:
            errors.append(f"{p.name}: cannot read input ({exc})")
        if p.placed:
            body = bodies.get(p.name) or {}
            acc = actx.contract.acceptance
            comparisons = ((body.get("volume_rel"), acc.agreement_volume_rel), (body.get("hausdorff_mm"), acc.agreement_hausdorff))
            if body.get("ok") is not True or not all(type(value) in (int, float) and 0 <= value <= limit for value, limit in comparisons):
                errors.append(f"{p.name}: missing or failed export agreement")
    if errors:
        return False, errors
    return (None if catalog_only else True), []


def evaluate(actx: AsmCtx) -> dict[str, Any]:
    R = f"results/{actx.backend_id}/{actx.name}"
    a = actx.contract
    parts = actx.load_stage("parts") or {}
    ver = actx.load_stage("verify") or {}
    kin = actx.load_stage("kinematics") or {}
    dom = actx.load_stage("domains") or {}
    sim = actx.load_stage("simulate") or {}
    designs = parts.get("designs") or {}
    gates = []
    expected_designs = set(a.designs())
    bad_parts = sorted(expected_designs.symmetric_difference(designs)
                       | {d for d, v in designs.items() if not (v.get("gates_ok") and v.get("handoff"))})
    part_gates = ", ".join(f"{d}={v.get('gates_ok')}" for d, v in designs.items())
    gates.append(_g("parts_pass", "A", "Every part design passed its own 12 gates and has a handoff STEP", (parts.get("ok") is True and parts.get("missing") == [] and not bad_parts) if designs else None,
                    [f"{R}/parts.json designs.<design>.gates_ok: {part_gates}"],
                    "a part is wrong on its own, before any placement", "the part's own pipeline (correct that design)", {"failing": bad_parts}))
    supplied = [p for p in a.parts if p.kind == "purchased"]
    if supplied:
        status, errors = _supplied_inputs(actx, parts, ver, supplied)
        gates.append(_g("supplied_inputs", "A", "Purchased inputs match their sources, staging and exported placements", status,
                        [f"{R}/parts.json, assemble.json, verify.json; assembly.yaml references"], "a supplied input cannot be traced",
                        "restore the declared sources and repeat staging and verification", {"errors": errors, "staging": "unavailable" if status is None else "required"}))
    sc, pl, ag = ver.get("solid_count") or {}, ver.get("placements") or {}, ver.get("agreement") or {}
    missing = [n for n, b in (ag.get("bodies") or {}).items() if "error" in b]
    bom_ok = bool(sc.get("ok") and pl.get("ok") and not missing) if ver else None
    gates.append(_g("bom_complete", "A", "Every body of the bill of materials is in the export, once, with a placement", bom_ok,
                    [f"{R}/verify.json solid_count = {sc.get('measured')} (expected {sc.get('expected')}); placements.missing = {pl.get('missing')}; unmatched = {missing}"],
                    "a body is missing, duplicated or fused", "the assembly source's `result` / `placements`", {"solid_count": sc, "missing": missing}))
    jn = ver.get("joints") or {}
    bad_j = [n for n, j in (jn.get("joints") or {}).items() if not j.get("ok")]
    gates.append(_g("joint_fidelity", "A", "Every joint's child frame lies on its parent frame (axis, offset, rest angle)", jn.get("ok") if a.joints and ver else None,
                    [f"{R}/verify.json joints.joints.<joint>.checks; failing: {bad_j or 'none'}"], "a body sits off its joint axis or at the wrong offset or phase",
                    "the placement transforms in the assembly source", {"failing": bad_j}))
    cl = ver.get("clearances") or {}
    bad_c = [n for n, c in cl.items() if not c.get("ok")]
    sweep = ver.get("undeclared_interferences")
    overlaps = (sweep.get("overlaps") or []) if isinstance(sweep, dict) else []
    sweep_ran = isinstance(sweep, dict) and (bool(overlaps) or sweep.get("pairs_total", 0) > 0 or sweep.get("ok") is False)
    sweep_ok = (sweep.get("ok") is True and not overlaps) if isinstance(sweep, dict) else True
    clearances_ok: bool | None = ((not bad_c) and sweep_ok) if (cl or sweep_ran) else None
    overlap_summary = ", ".join(f"{o['a']}/{o['b']}={o['volume_mm3']:.4g}mm3" for o in overlaps) or "none"
    clearance_evidence = [f"{R}/verify.json clearances.<name>; failing: {bad_c or 'none'}"]
    if isinstance(sweep, dict):
        clearance_evidence.append(f"{R}/verify.json undeclared_interferences.overlaps: {overlap_summary}")
    gates.append(_g("clearances", "A", "Static clearances and seats at rest", clearances_ok,
                    clearance_evidence, "bodies interpenetrate or do not seat at rest",
                    "the placement (or the part if its interface is wrong)",
                    {"failing": bad_c, "undeclared_overlaps": overlaps}))
    motions, trans = kin.get("motions") or {}, kin.get("transmissions") or {}
    bad_m = [n for n, m in motions.items() if not m.get("ok")] + [n for n, t in trans.items() if not t.get("ok")]
    gates.append(_g("motion_clear", "A", "Every drive moves through its range without interference; gears mesh; ratios match tooth counts",
                    (not bad_m and not kin.get("missing_bodies")) if (motions or trans) else None,
                    [f"{R}/kinematics.json motions.<name>.max_interference: " + ", ".join(f"{n}={m.get('max_interference', 0):.4g}" for n, m in motions.items()),
                     *([f"{R}/kinematics.json motions.<name>.loop.closure_mm_max: " + ", ".join(f"{n}={m['loop']['closure_mm_max']:.3g}" for n, m in motions.items() if m.get("loop"))]
                       if any(m.get("loop") for m in motions.values()) else []),
                     f"{R}/kinematics.json transmissions.<name>: " + ", ".join(
                         f"{n} ratio {t.get('ratio_measured')} vs {t.get('ratio')}, mesh ok {(t.get('mesh') or {}).get('ok')}"
                         + (f", engagement ok {t['engagement']['ok']}" if isinstance(t.get("engagement"), dict) else "")
                         + (f" ({t['error']})" if t.get("error") else "")
                         for n, t in trans.items()
                     )],
                    "the machine jams, collides or is geared wrong", "phasing and placement in the assembly source, or the part geometry", {"failing": bad_m}))
    fl = dom.get("fluids") or {}
    bad_f = [n for n, f in fl.items() if not f.get("ok")]
    gates.append(_g("fluid_domain", "A", "Each fluid region is one sealed piece within its volume band and agrees with the source's fluid body",
                    (not bad_f) if fl else None, [f"{R}/domains.json fluids.<name>: " + ", ".join(f"{n} sealed={f.get('sealed')} volume={f.get('volume')}" for n, f in fl.items())],
                    "the analyses would run on a leaking or wrong fluid region", "walls and caps in the parts, the fluid booleans in the source", {"failing": bad_f}))
    env = ver.get("envelope") or {}
    agree_ok = bool(ag.get("ok") and env.get("ok")) if ver else None
    gates.append(_g("export_agreement", "B", "Each exported body equals its part handoff x placement; the assembled envelope matches",
                    agree_ok, [f"{R}/verify.json agreement.bodies.<body>.volume_rel/hausdorff_mm; envelope.max_error = {env.get('max_error')} (tol {env.get('tolerance')})"],
                    "a body was rebuilt, scaled or clipped instead of placed", "the assembly source (import, never rebuild)", None))
    obs = sim.get("observables") or {}
    bounded_specs = [
        o.id for o in (getattr(a, "observables", None) or [])
        if o.min is not None or o.max is not None or o.expected is not None
    ]
    reqs = {k: v["requirement"] for k, v in obs.items() if v.get("requirement")}
    bounded_ids = list(dict.fromkeys([*bounded_specs, *reqs]))
    missing_bounded = [
        k for k in bounded_ids
        if k not in obs or obs[k].get("status") != "ok" or obs[k].get("value") is None
    ]
    judged = {
        k: reqs[k] for k in bounded_ids
        if k not in missing_bounded and k in reqs and reqs[k].get("ok") is not None
    }
    undetermined = [
        k for k in bounded_ids
        if k not in missing_bounded and (reqs.get(k) or {}).get("ok") is None
    ]
    unmet = [k for k, r in judged.items() if not r["ok"]]
    unavailable_obs = [k for k, v in obs.items() if v.get("status") != "ok"]
    for k in missing_bounded:
        if k not in unavailable_obs:
            unavailable_obs.append(k)

    def _band(k: str) -> str:
        row = obs.get(k) or {}
        req = reqs.get(k) or {}
        lo, hi = req.get("value_band") or (None, None)
        if row.get("status") == "ok" and row.get("value") is not None:
            return f"{k}={row['value']:.4g}" + (f" (band {lo:.4g}..{hi:.4g})" if lo is not None and lo != hi else "")
        return f"{k}=-"

    if not sim or not bounded_ids:
        perf_ok: bool | None = None
        perf_status = "N/A"
    elif unmet:
        perf_ok = False
        perf_status = "FAIL"
    elif missing_bounded or undetermined:
        perf_ok = False
        perf_status = "INCOMPLETE"
    else:
        perf_ok = True
        perf_status = "PASS"

    perf_headline = f"{R}/simulate.json observables.<id>.requirement: " + (", ".join(_band(k) for k in bounded_ids) or "none declared")
    if perf_status == "INCOMPLETE":
        reasons = []
        if missing_bounded:
            reasons.append("missing predictions: " + ", ".join(missing_bounded))
        if undetermined:
            reasons.append("undetermined: " + ", ".join(undetermined))
        perf_headline = f"INCOMPLETE ({'; '.join(reasons)}); " + perf_headline

    gates.append(_g("performance", "B", "Every predicted observable meets the requirement the sources state over its numerical band (value +- 2 u_numerical)",
                    perf_ok,
                    [perf_headline,
                     "undetermined (the band straddles the requirement): " + (", ".join(undetermined) or "none"),
                     "missing bounded predictions: " + (", ".join(missing_bounded) or "none"),
                     "unavailable predictions: " + (", ".join(unavailable_obs) or "none")],
                    "the machine does not do what the sources require at an operating case", "the design (a new change request), never the inputs",
                    {"verdict": perf_status, "unmet": unmet, "undetermined": undetermined,
                     "missing": missing_bounded, "unavailable": unavailable_obs},
                    status=perf_status))
    sims = sim.get("simulations") or {}
    cons = {f"{s}.{c}": v for s, r in sims.items() for c, v in (r.get("conservation") or {}).items()}
    gates.append(_g("conservation", "B", "Energy, mass and force balances of every analysis close within their tolerance", (all(v.get("ok") for v in cons.values())) if cons else None,
                    [f"{R}/simulate.json simulations.<id>.conservation: " + ", ".join(f"{k}={v.get('value')}" for k, v in cons.items()) or "none"],
                    "an analysis created or lost energy/mass: its predictions are not evidence", "the analysis setup (boundaries, time step), never a fitted input", None))
    refs = {s: r["refinement"] for s, r in sims.items() if r.get("refinement")}
    single = [s.id for s in a.simulations if s.solver in MESHED and len(s.refinement) < 2 and (sims.get(s.id) or {}).get("status") == "ok"]
    gates.append(_g("refinement", "B", "Every prediction of a mesh ladder is resolved: all its levels finished and the grid-convergence index is within tolerance",
                    (all(v.get("ok") for v in refs.values())) if refs else None,
                    [f"{R}/simulate.json simulations.<id>.refinement.observables: " + "; ".join(f"{k}: " + ", ".join(_resolution(o, st) for o, st in (v.get("observables") or {}).items())
                                                                                              + (f" ({len(v['skipped'])} levels lost: {v['skipped'][0][:120]})" if v.get("skipped") else "")
                                                                                              for k, v in refs.items()) or "no mesh ladder",
                     "no discretisation estimate (one mesh level): " + (", ".join(single) or "none")],
                    "the prediction depends on the mesh: its discretisation error is unknown or above tolerance, so it supports no value",
                    "the refinement ladder (levels, regions, iterations) and mesh settings", {"unresolved": {k: v.get("unresolved") for k, v in refs.items() if v.get("unresolved")},
                                                                                              "no_estimate": single}))
    cmap = sim.get("compressor_map")
    if cmap is not None:
        quality = cmap.get("quality") or {}
        gates.append(_g(
            "compressor_map",
            "B",
            "Required speedlines have ordered throttle points, choke plateaus, bounded steady-branch proxies and decision-useful uncertainty",
            cmap.get("decision") == "PASS",
            [f"{R}/compressor-map.json decision={cmap.get('decision')} hash={cmap.get('map_hash')}; checks={(quality.get('checks') or {})}",
             f"uncertainty complete={quality.get('uncertainty_complete')} refinement resolved={quality.get('refinement_resolved')} utility={quality.get('decision_utility')}"],
            "the compressor map is missing, non-monotone, unresolved, or too uncertain for the declared engineering decision",
            "the speedline campaign, station reduction, uncertainty inputs, or mesh ladders",
            cmap,
        ))
        identity = cmap.get("identity") or {}
        gates.append(_g(
            "calibration_identity",
            "C",
            "The map is bound to the frozen solver, mesh, turbulence and measurement-operator identity",
            bool(identity.get("ok")),
            [f"{R}/compressor-map.json identity.checks={identity.get('checks')} map_hash={cmap.get('map_hash')}"],
            "map values were combined across incompatible methods or a stale calibration/operator",
            "regenerate the map with the frozen method identity; never relabel stale results",
            identity,
        ))
    hy, rf, rc = ver.get("hygiene") or {}, ver.get("format") or {}, ver.get("lint") or {}
    gates.append(_g("source_hygiene", "C", "The assembly source imports only its declared inputs, formats and lints clean", bool(hy.get("ok") and rf.get("ok") and rc.get("ok")) if ver else None,
                    [f"{R}/verify.json hygiene: cad_refs={hy.get('cad_refs')} truth_refs={hy.get('truth_refs')}; {rf.get('tool', 'format')} {rf.get('ok')}, {rc.get('tool', 'lint')} {rc.get('ok')}"],
                    "the source reads files it must not, or is unformatted", "the assembly source", None))
    bd = dom.get("boundaries") or {}
    bad_b = {n: {"unassigned": b.get("unassigned"), "conflicts": b.get("conflicts")} for n, b in bd.items() if not b.get("ok")}
    gates.append(_g("boundaries_complete", "C", "Every face of a bounded body carries exactly one named boundary", (not bad_b) if bd else None,
                    [f"{R}/domains.json boundaries.<body>.unassigned/conflicts: {bad_b or 'none'}"], "an analysis would load a surface nobody named",
                    "boundary selectors in the contract (a drafting fix) or a missing face in the part", None))
    stamps = [s for s in ("verify", "kinematics", "domains", "simulate") if (actx.load_stage(s) or {}).get("provenance")]
    hashes = all(v.get("step_sha256") for v in designs.values()) if designs else not any(p.kind == "modelled" for p in actx.contract.parts)
    gates.append(_g("provenance", "C", "Stage JSONs carry provenance stamps; part handoffs are hash-bound; inputs carry provenance",
                    bool(hashes and len(stamps) == 4) if ver else None, [f"{R}/<stage>.json provenance present for {stamps}; parts.json designs.<d>.step_sha256 present: {hashes}"],
                    "an artefact cannot be traced to its inputs", "re-run the stage", None))
    truth_refs = hy.get("truth_refs") or []
    gates.append(_g("evidence_separation", "C", "No worker-visible artefact reads truth; the assembly source only places declared inputs",
                    (not truth_refs and bool(hy.get("ok"))) if ver else None, [f"{R}/verify.json hygiene.truth_refs = {truth_refs}"],
                    "evaluator truth leaked into the design", "remove the reference", None))
    failed = [g["id"] for g in gates if g["ok"] is False]
    incomplete = [g["id"] for g in gates if g.get("status") == "INCOMPLETE"]
    hard_failed = [g for g in failed if g not in incomplete]
    passed = [g["id"] for g in gates if g["ok"] is True]
    na = [g["id"] for g in gates if g["ok"] is None]
    parts_ready = "parts_pass" in passed if expected_designs else ("supplied_inputs" in passed and not designs)
    overall_ok = not failed and not incomplete and parts_ready and "bom_complete" in passed
    verdict = "PASS" if overall_ok else ("INCOMPLETE" if incomplete and not hard_failed and parts_ready and "bom_complete" in passed else "FAIL")
    summary = (
        f"{len(passed)} pass, {len(hard_failed)} fail, {len(incomplete)} incomplete, {len(na)} n/a"
        if incomplete
        else f"{len(passed)} pass, {len(failed)} fail, {len(na)} n/a"
    )
    return {"ok": overall_ok, "verdict": verdict, "summary": summary,
            "passed": passed, "failed": failed, "incomplete": incomplete, "not_applicable": na,
            "retryable_failed": [g for g in failed if g in RETRYABLE],
            "tier_a_failed": [g["id"] for g in gates if g["ok"] is False and g["tier"] == "A"], "gates": gates}


def correction_message(actx: AsmCtx, fb: dict[str, Any]) -> str:
    ver = actx.load_stage("verify") or {}
    kin = actx.load_stage("kinematics") or {}
    dom = actx.load_stage("domains") or {}
    fails = [ln for ln in verify_lines(ver) if ln.startswith("FAIL")]
    for n, m in (kin.get("motions") or {}).items():
        if not m.get("ok"):
            worst = max(m.get("poses") or [{}], key=lambda r: r.get("max_interference", 0))
            pair = max((worst.get("interference") or {"-": 0}).items(), key=lambda kv: kv[1])
            fails.append(f"FAIL motion {n}: max interference {m.get('max_interference'):.4g} mm3 at q = {worst.get('q')} ({pair[0]}); limit violations {m.get('limit_violations')}")
            loop = m.get("loop") or {}
            if loop.get("open_at") or loop.get("free"):
                fails.append(f"FAIL motion {n}: the loop does not close at q = {loop.get('open_at', [])[:6]} (worst {loop.get('closure_mm_max', 0):.4g} mm, "
                             f"{loop.get('closure_deg_max', 0):.3g} deg); joints the drive leaves free: {loop.get('free') or 'none'}")
    for n, t in (kin.get("transmissions") or {}).items():
        if not t.get("ok"):
            mesh = t.get("mesh") or {}
            fails.append(f"FAIL transmission {n}: ratio measured {t.get('ratio_measured')} vs {t.get('ratio')}; mesh max interference {mesh.get('max_interference')}, "
                         f"gap {mesh.get('gap_min')}..{mesh.get('gap_max')} (backlash max {mesh.get('backlash_max')}) {t.get('error') or ''}")
    for n, f in (dom.get("fluids") or {}).items():
        if not f.get("ok"):
            fails.append(f"FAIL fluid {n}: sealed={f.get('sealed')} leaks_to={f.get('leaks_to')} volume={f.get('volume')} check={f.get('volume_check')} "
                         f"agreement={f.get('agreement')} {f.get('error') or ''}")
    body = "\n".join(f"- {x}" for x in fails) or "- (see gate_feedback.json)"
    return f"""Correction for the assembly source `{actx.entry}`. The assembly gates failed: {', '.join(fb.get('failed') or [])}. Measured by the evaluator:

{body}

Fix the placements (and, for a fluid body, its booleans) in `{actx.entry}`; never rebuild a part.{f' Keep `{actx.part_dir / "placements.json"}` equal to the transforms in `{actx.entry.name}`.' if actx.kcl else ''} A gear on a meshed joint stays on its axis
(its radial bound is {jm.MESH_RADIAL_FRACTION:g} x the mesh's backlash_max): moving it off-axis to clear a tooth only makes it spin eccentrically, so a
mesh that interferes with the gears on their axes is a contract or part error (report it with the numbers), not a placement to change.
Re-run the critic until every line reads ok, open `assembly-views.png`, and report the new numbers."""
