# AGENTS.md

opencad: an agentic CAD pipeline for parts and machines with a scorer-only truth suite. [ARCHITECTURE.md](ARCHITECTURE.md) is the map (layout, stages, configuration).

## Rules

- Orchestrate, never model. CAD and spatial work (backend source, geometry, placement, reading drawings or renders) is a `cad-worker` Task. You write briefs, verify independently (backend `engine.analyze`, OpenCascade on the exported STEP) and integrate. New Tasks inherit the coordinator's model and effort. Pass a model only for an explicit `NEXT.model` override, and record the actual model on dispatch. Resume the original worker on its recorded model.
- Never hand-edit `parts/<backend>/<part>/main.*` (an assembly's part: `parts/<backend>/<asm>/parts/<leaf>/main.*`); a geometry change is `python -m opencad correct <part> --backend <id> --note <md>`.
- A part design an assembly names (`<asm>-<leaf>`) lives under its assembly in all three trees: `designs/<asm>/parts/<leaf>`, `parts/<backend>/<asm>/parts/<leaf>`, `results/<backend>/<asm>/parts/<leaf>`. Commands take the design name.
- `designs/<name>/contract.yaml` or `assembly.yaml` is the intent; stages never relax it. `ok: true` in a stage JSON is a claim, `gate_feedback.json` is the verdict, the exported STEP is authoritative.
- `truth/` is scorer-only: never edit a case to pass; never tune against a case without a `truth/calibration-log.yaml` entry.
- No validation ceremony: no method freezes, shadow verdicts, holdout quarantines, enrollment or qualification gates, cost ledgers or spend guards. Evidence is the scorer's verdict and the mesh ladder's resolution; a run is bounded only by its own time limit.
- Use OpenGrid (`blade_rows` on OpenFOAM; native OpenGrid on SU2) for all bladed / turbomachinery CFD meshes it can represent. Every other OpenFOAM domain (non-bladed, or a bladed domain outside OpenGrid's recorded limits, e.g. uncovered rows with κ = solidity/sin(stagger) < 1, `opengrid/ARCHITECTURE.md` §9) is meshed by the general mesher, cfMesh `cartesianMesh` (`src/opencad/sim/openfoam_cfmesh.py`). `snappyHexMesh` is retired: the adapter refuses `mesher: snappy` and its settings. Require `Mesh OK.` from native `checkMesh` on every mesh; never override `require_mesh_ok: false` to accept a failing mesh.
- Pipeline commands run in the foreground from the repo root with output redirected to `results/_logs/<name>.log` (never through `tee`); never detach (`nohup`, `setsid`, `disown`, `&`, `start_new_session`). Wait on worker orders with `python -m opencad next --watch --pid <pid>`. Never start a run for a part with a pending order (`python -m opencad next`).
- Never edit `src/opencad` while a pipeline segment is running (the interpreter keeps its imported modules); between segments is safe.
- `--private` selects the Elodin submodule at `ocad/` for design workflows. Resolve the workspace before opening logs and keep the flag on worker, QA and resume commands. Private handoffs include the scored report and portable viewer. Gallery refreshes apply only to public handoffs. See [private designs](README.md#private-designs).
- Default backend `build123d` (`--backend`, `OPENCAD_BACKEND`); the others are `cadquery`, `freecad`, `prism` (Prism's managed build123d 0.11 + `navier_cad` env, millimetres) and `zoo`.
- From Prism, a work order's `cad-worker` Task is a `spawn_sub_agent` (`.cursor/skills/cad-drive`, "Prism host"); the loop is otherwise the same.
- Codex only when asked (`--worker codex`); its scratch is `results/_spikes/<name>`, never `/tmp`.
- Visuals are animated GLBs and the HTML viewer; no GIFs or MP4s unless directed.
- Never commit, amend, push or open pull requests.
- Don't create future dead links or references
- Never refer in documentation to a reference that is .gitignored or in a scratch directory, as they will be deleted

## Routing

- A command exits 75 and prints `NEXT {...}`: `.cursor/skills/cad-drive` (handback loop, `--wait`, `--amend`, model override).
- New part or machine from sources: `/initialize-cad` (it states whether the goal is a part or an assembly, drafts, and runs the blockouts). Build or fix either with `/create-cad`, including the HTML handoff and, for public designs, the [design gallery refresh](.cursor/skills/create-cad/SKILL.md#refresh-the-design-gallery). Review a part result: `.cursor/skills/cad-qa`.
- Bake-off across backends: `/bake-off` (Astra via `--worker codex` authors every CAD turn, the Zoo CLI is the zoo engine, Cursor only orchestrates; the report adds tokens, USD, and time, then rebuilds `_site`, including the bake-off page).
- Machine detail (assemblies, motion, fluid domains, simulations, package; the checkpoint, revisions and amendments) and machine truth cases: `/create-assembly`.
- Order-ready fabrication pack (shopping list, vendor DXFs/STEPs, manufacturing PDFs, tapping maps, tolerance stack-up DFM audit, and proofed IKEA-style assembly guide PDF): `/prepare-fabrication`.
- New CFD diagnostics generate meshes, solver fields, and bulk scratch on the managed Azure worker, or, from Prism, on a Prism machine (see [Prism compute](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics)). This workstation exports CAD and keeps compact evidence. If neither is available, leave the CFD job on hold. See [Azure CFD](cfd/azure-cfd.md).
- For any cloud compute run or expensive local job, including a standalone `sim study`, follow the [cloud core and short diagnostic rules](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics).
- Regression, baselines, `truth status|restore`: `/regress`.
- Worker rules and critics: `.cursor/agents/cad-worker.md` (when the host offers no `cad-worker` type, a `generalPurpose` Task reads it first: the `/regress` prompt template); backend rules: `.agents/skills/backends/<id>/`; Codex: `.agents/skills/codex-worker`.
- A prediction is evidence only when its mesh ladder resolves it and `docs/validation-envelope.json` covers its solver and quantity; `python -m opencad sim study` tries a ladder.
- Models per role, `OPENCAD_*` variables, solver paths and locks: ARCHITECTURE.md, Configuration.
