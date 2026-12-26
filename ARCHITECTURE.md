# opencad architecture

The canonical map of the CAD pipeline: what each layer does, where its code lives, what
it writes, and how a claim becomes evidence. Read it once top to bottom; each section then
stands alone.

The system turns one immutable source bundle — `designs/<part>/contract.yaml` plus its
brief and sources — into a worker-authored part on a chosen modelling backend (Zoo/KCL,
CadQuery, build123d, FreeCAD PartDesign, or Prism's managed build123d + `navier_cad` environment), independently measured exports, a
12-gate verdict, a self-contained report, and a handoff package. A separate, SHA-pinned
`truth/` corpus establishes reconstruction accuracy against external references. Select
the backend with `--backend` / `OPENCAD_BACKEND`. Layout is `parts/<backend>/<part>` and
`results/<backend>/<part>`; a part design an assembly names nests under it (`<asm>/parts/<leaf>`, below).

```
/initialize-cad <part> "<intent>" @docs @drawings @tables @mesh
   sources -> ingest (mesh/table, deterministic) -> worker contract draft -> brief
   -> publish designs/<part>/ -> blockout checkpoint (envelope-only KCL, four-view)
                                              |
                                              v  /create-cad designs/<part>  (python -m opencad run)
   plan (worker, read-only) -> model (worker writes parts/<backend>/<part>/main.*)
   -> verify (format/lint/hygiene, engine.analyze, local STL snapshots)
   -> export (STEP x2 deterministic, STL, GLB)
   -> inspect (OpenCascade on STEP, trimesh on STL, sections, probes, faces, deviation)
   -> edit (parameter edits -> STEP -> OpenCascade; baseline re-export hash)
   -> gates (12, tiered)  --one bounded worker correction on tier-A or model-attributable export failure-->  model
   -> report.html / report.md / contact-sheet.png / handoff/
                                              |
   truth/cases/<case>  (scorer-only)  ------> python -m opencad.truth score -> scorecard
```

## Design principles

- **Contract first.** `PartContract` (pydantic 2, `src/opencad/schemas.py`) is the single
  source of intent. Every number carries provenance (`stated`, `measured`,
  `measured (reference model)`, `derived` + formula, `inferred`/`defaulted` + rationale) and
  a digital tolerance. No stage may relax it.
- **Cursor orchestrates, workers model.** All KCL authoring, drawing interpretation and
  spatial reasoning are worker turns. The control plane never calls a model itself: a stage
  that needs a turn issues a **work order** (`results/<backend>/<part>/worker/NNN-<role>/brief.md`), the
  command exits 75 with one `NEXT {...}` line, the orchestrating Cursor agent runs the order
  with a `cad-worker` Task that inherits its model and effort by default, and
  re-runs the printed `continue` command (`.cursor/skills/cad-drive`). Codex is opt-in
  (`--worker codex`) and falls back to the handback when its budget is exhausted. Pipeline
  segments run in the foreground; nothing is detached (`nohup` / `setsid`).
- **Engine numbers are evidence, OpenCascade numbers are verdicts.** Backend `engine.analyze`
  is disclosed only; the exported STEP read by
  OpenCascade (OCP) is authoritative for envelope, mass properties, sections, probes and
  faces. STL (trimesh) is a third witness for agreement. A **Backend** is a `Language` +
  `Engine` (`src/opencad/backends/`); Zoo is hosted CLI, CadQuery/build123d run in the
  repo `.venv`, FreeCAD is `freecadcmd` (never imported), Prism is the Prism app's managed python-env interpreter
  (build123d 0.11 + `navier_cad`, never imported; its runner is self-contained because that env lacks `opencad`'s dependencies).
- **`ok: true` is a claim.** Every stage writes `results/<backend>/<part>/<stage>.json` with a
  provenance stamp (selected CAD engine version, git head, engine-call ledger, worker agent/thread ids). The 12
  gates re-read those files; the report quotes evidence paths.
- **Bounded autonomy.** The worker self-corrects at most three times inside the model stage; the
  orchestrator grants exactly one retry for a tier-A gate failure or a model-attributable
  export failure (`export_integrity` when the STEP is valid but the mesh is open;
  `export_agreement` when the engine responded), with measured deltas. The retry rewrites
  the KCL; tier C artifacts are never repaired in place. Retries are recorded in
  `gate_feedback.json`.
- **Truth is sequestered.** While any run holds a case, its `truth/`, manifest, mutants,
  scorecards and `attempts.yaml` live in the vault (`~/.cache/opencad-vault/<case>`), out of the
  worker's reach; only the scorer reads them. Scorecards are hash-bound to manifest, inputs,
  truth, source and STEP.

## Repository layout

```
designs/            immutable source bundles: contract.yaml, brief.md, sources/, reference/
  _template/        seed copied by `opencad stage-bundle`
  <asm>/            assembly.yaml, brief.md, sources/; parts/<leaf>/ its part bundles; .amended/<leaf|assembly>-N/ replaced versions
parts/<backend>/<part>/  worker deliverable (`main.kcl` or `main.py`)
results/<backend>/<part>/  stage JSONs, snapshots/, export/, handoff/, report.html; worker/NNN-<role>/ work orders, telemetry.jsonl,
                    pipeline-state.json / attempt-state.json while a worker turn is pending (only handoff/ and gate_feedback.json
                    are committed, for each design and part design; meshes through Git LFS. designs/ .amended/ and ECR sources/
                    copies, and parts/ worker scratch, stay local)
parts|results/<backend>/<asm>/parts/<leaf>/  the same per part design of an assembly, beside the assembly's own files
results/_regress/   regression bench reports; baseline.json, baseline-assembly.json and baselines/<tag>.{jsonl,md} (the promoted baselines, committed)
truth/              registry.yaml, cases/<case>/{manifest.yaml,mutants.yaml,inputs/,truth/,scorecards/,attempts.yaml}, calibration-log.yaml
                    change-request cases (<base>-ecr<n>: an arm with `ecr:`, inputs/contract-delta.yaml) and held-out assembly tasks (task.yaml)
src/opencad/       the control plane (below)
.cursor/skills/     cad-drive, initialize-cad, create-cad, cad-qa, regress, create-assembly (Cursor skills)
.agents/skills/     backends/{zoo,cadquery,build123d,freecad,prism}/ (worker packs; Zoo: kcl-docs, kcl-examples, kcl-research, zoo-tooling), codex-worker (opt-in Codex dispatch)
smoke/              toolchain smoke campaign (CLI, MCP, Codex worker when opted in)
scripts/            setup_env.sh; derive_*_truth.py case builders (scorer-side OpenCascade, no Zoo); render_reference.py,
                    dimension_sheet.py, pdf_pages.py (agent-facing views and sheets from evaluator CAD); derive_ecr_case.py,
                    rpi5_ecr_deltas.py (change-request cases and reference-derived contract deltas); select_fusion_joints.py
docs/               validation-envelope.md (generated by `truth report`), turbomachinery-validation-summary.md,
                    design-ladder.md, exemplar-contract.yaml (inlined into draft briefs), notes/
```

The design workspace defaults to the OpenCAD checkout. `--private` selects the initialized Git submodule at `ocad/`
before resolving data paths. Both workspaces use OpenCAD's templates, skills and executable code. Each has its own
designs, backend sources, results and resumable worker orders. Private design-bearing caches and logs live with the
private results, while machine-wide resource slots remain shared. [Private design commands](README.md#private-designs)

A part design of an assembly is named `<asm>-<leaf>`; the design name stays its identity everywhere (contracts,
handoff STEPs, telemetry, truth manifests), and `designs/<asm>/assembly.yaml` naming it is what nests its three
folders. Build a design's paths with `design_dir`, `part_dir` and `results_dir` (`src/opencad/paths.py`), never
`ROOT / name`.

`src/opencad/`: `schemas` (contract), `contract` (load/check/stage/publish), `paths`,
`io` (stage JSON, hashes, provenance), `zoo` (CLI wrappers + engine ledger + classify/lock), `worker/`
(work orders, role profiles, dispatch policy, resumable state, opt-in Codex backend with budget fallback),
`codex` (brief building blocks, report parsing, Codex event timeline), `telemetry` (per-turn/stage/attempt rows, bench,
promote), `backends/` (registry, `pyrunner` for CadQuery and build123d, `prism/runner.py` for Prism's interpreter, per-backend language and engine; Zoo's `kclsrc`
tokenizer and parameter rewriter), `initialize` (headless contract draft), `interfaces` (preserved-item
measurement for edits and change requests), `reference/` (mesh and profile ingest), `stages/` (blockout, plan,
model, verify, export, inspect_stage, edit, ecr, decompose, pipeline), `geomcheck/` (brep via OCP, mesh via trimesh,
features, multibody, assembly, gears), `gates`, `report`, `truth/` (manifest, runner, scorer, regress, parity,
extra_kinds, mutants, assembly_task, assemble, machine, performance, effort, report), `assembly/` (the machine pipeline),
`sim/` (runtime, mesh, calculix, openfoam, su2, remote, reduced), `cli`/`orchestrator`.

Modelling rules reach every brief through `language.rules()`: `KCL_RULES` in `backends/zoo/rules.py` for Zoo; for CadQuery,
build123d, FreeCAD and Prism, `SHARED_RULES` in `backends/local.py` (millimetres, contract parameters as literal top-level constants,
asserts but never an equality lock between parameters, no reference geometry) plus `backends/<id>/rules.py`.

## Configuration

- Every new CAD worker role requests `inherit`. Omit model and effort overrides at dispatch and record the coordinator's actual
  model slug. Resumed workers keep their original model. `OPENCAD_MODEL` selects an explicit model for new Tasks, and
  `OPENCAD_MODEL_<ROLE>` takes precedence for one role. Role budgets live in `src/opencad/worker/profiles.py` and can
  be set in seconds with `OPENCAD_BUDGET_<ROLE>`.
  Briefs inline the schema, skills and critic method; `OPENCAD_LEAN_TURNS=0` restores full-read briefs.
- The opt-in `--worker codex` / `OPENCAD_WORKER=codex` route uses `.agents/skills/codex-worker/scripts/codex_exec.py`.
  A new worker inherits the originating Codex thread's model and reasoning effort when available. For example, a thread
  using `gpt-6.2-astra` at `ultra` passes both settings to its worker. Outside a Codex thread the CLI uses its configured
  defaults. Direct overrides are `CODEX_MODEL` and `CODEX_REASONING_EFFORT`. Pipeline effort can be set with
  `OPENCAD_CODEX_EFFORT`, with `OPENCAD_CODEX_EFFORT_<ROLE>` taking precedence for that role.
  The idle watchdog allows 900 s for inherited, `max` or `ultra` effort and 300 s for other explicit pipeline efforts. `worker/codex_backend.py` gives `codex exec` its own
  process group only so the watchdog can kill a hung turn; it is not a detached runner. An exhausted Codex budget (rate limit,
  spend cap, no credits) hands the turn to the `cad-worker` and records it in `results/<backend>/_campaign/worker-state.json`,
  unless `OPENCAD_CODEX_NO_FALLBACK=1`, which stops the run. A resume id recorded as a Cursor agent is not passed to `codex exec resume`.
  `/bake-off` and `python -m opencad.bakeoff run` keep their explicit `gpt-6-astra`, `max`, fast-tier experiment profile with that fallback disabled and `--worker codex --tag bakeoff-astra`. Token USD uses the fast-tier card in `worker/pricing.py` (`usage.json` sums every `turn.completed`). A Zoo cell's monetary cost is the balance delta in `results/<backend>/<part>/cost.json`.
- Prism-hosted turns (the `prism` cell, or any backend driven from Prism): the worker is a Prism sub-agent and Prism keeps only its tool
  transcript and the measured usage of its last request, so `python -m opencad dispatch <order> --finished --prism-usage`
  (`worker/prism_host.py`) rebuilds the per-request bill from that record (one request per tool call, context pinned to the
  measured final input, prefix cache assumed, hidden reasoning excluded) into `dispatch.json` and the turn row, `usage_mode`
  `prism-estimate`, priced with the same card. `bakeoff` treats `prism` as an EXTRA cell: in every table (marked ≈), in a
  `published.yaml` entry when clean (flagged `estimated`), never required for one.
- Backends: `--backend` / `OPENCAD_BACKEND` (default `build123d`). CadQuery, build123d and gmsh run in the repo `.venv` (`uv add`;
  pins in `uv.lock`). FreeCAD is the installed `freecadcmd` (`OPENCAD_FREECADCMD`, default
  `/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd`), never imported into the venv. Prism is the Prism app's
  managed interpreter (`OPENCAD_PRISM_PYTHON`, default `~/Library/Application Support/prism/python-env/.venv/bin/python`:
  build123d 0.11, `navier_cad`, `bd_warehouse`), never imported into the venv; the part is still authored in millimetres,
  and its worker turns are Prism sub-agents when Prism orchestrates (`.cursor/skills/cad-drive`, "Prism host"). Hosted Zoo calls are billed and
  serialised by `OPENCAD_ZOO_LOCK` (default `~/.cache/opencad/zoo.lock`; one path per concurrent part).
- Solvers: CalculiX `OPENCAD_CCX` (default FreeCAD's bundled `ccx`); OpenFOAM image `opencad/openfoam-cfmesh:2412-cfmesh3ff8555` (the stock `opencfd/openfoam-default:2412` plus cfMesh, built locally from `docker/cfd-worker/cfmesh.Dockerfile`; command at `openfoam.IMAGE`) and SU2
  image `opencad/su2:8.5.0` (built from `docker/su2` for arm64; the amd64 build, compiled for x86-64-v3, is in ACR, pinned by
  digest in `sim/su2.py`; CalculiX with MKL PARDISO is `docker/calculix-pardiso`, amd64 only) in
  Apple `container`, Docker as fallback (`OPENCAD_CONTAINER=container|docker` pins one). `OPENCAD_REMOTE` (or a simulation's
  `settings.remote`, or `sim study --hosts`) sends each mesh level to its own Azure HPC node instead (`sim/remote.py`:
  `azure:<region>:Standard_HB368rs_v5[:spot]`, comma-separated and cyclic; nodes boot from the gallery image `python -m opencad.sim.remote image
  build` bakes, upload the case, run, pull the results back and are deleted; `status` lists what is live; a job node masks its
  unattended upgrades before the run, since needrestart's service restarts relaunched the runner, and a relaunched runner
  waits on the container it started). SU2 and OpenFOAM flow solves use all 368 cores. A fixed OpenFOAM
  `mesh_processes` setting can reproduce an earlier mesh before repartitioning it for the solve. The independent
  SU2 and OpenFOAM mesh checks use their original serial commands. They run locally while the mesh fits the local
  memory cap and require an explicit remote host for larger meshes. Sliding OpenFOAM also uses a separate VM
  for its serial mesh check and decomposition before launching the parallel flow solve. The foreground command
  polls structured VM/container and solver state every
  `OPENCAD_REMOTE_POLL_S` (15 s): nested logs/history, case/config/retry, iteration, ranks, CPU/RSS, pressure-search state and
  checkpoints are written to `monitor.jsonl` and shown on `/dev/tty` even when the audit stream is redirected
  (`OPENCAD_MONITOR=plain|off` disables the dashboard). Phase-aware watchdogs warn on soft staleness; a hard no-progress
  state first pulls diagnostics and the latest checkpoints, then kills the container through the ordinary VM-cleanup path.
  CPU use alone never proves progress or triggers a kill. The approved non-Spot pool and per-region node ceilings are pinned in
  `cfd/azure-capacity.yaml`; schedule within that matrix (quota is not a promise of live allocation capacity). Uploads and result
  pulls retry transient SSH/rsync loss before the disposable VM is deleted; quota/authentication denials fail immediately.
  Before a long run, follow the [full-core and short diagnostic checks](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics) for each planned runner layout.
  `OPENCAD_CFD_MEMORY_CAP_GB` (default 40) is
  the largest container memory a level may take on this host: a larger level is skipped unless a finished run of the same
  inputs is in place (one run elsewhere and copied into `sim/`); 0 runs no new level here.
- Memory (`opencad.resources`): every local engine call (analyze, export, `quick`) takes one of `OPENCAD_ENGINE_SLOTS`
  machine-wide slots (default cores - 1, capped at (RAM - `OPENCAD_MEM_HEADROOM_GB`, 16) / `OPENCAD_ENGINE_MEM_GB`, 8: six on a
  64 GB Mac), starts only while its budget plus half the headroom is free (after `OPENCAD_MEM_WAIT_S`, 1800 s, it fails as
  `resource`), and is killed by an RSS watchdog past `OPENCAD_ENGINE_MEM_GB` (class `memory`: the model's failure, so a correction
  turn, never a tooling retry). The edit stage exports at most `OPENCAD_EDIT_WORKERS` (4) variants at once; the kinematics and
  gear-mesh pools (`OPENCAD_KIN_WORKERS`, `OPENCAD_MESH_WORKERS`) and assembly part lanes (`--jobs`) are capped by the same count;
  a lane starts only while `OPENCAD_LANE_MEM_GB` (4) is free and is killed, with its state kept, when its own RSS passes twice the
  engine budget. Sources over `OPENCAD_MAX_SOURCE_LINES` (4000) lines or `OPENCAD_MAX_SOURCE_LITERALS` (6000) numeric literals
  fail `source_hygiene` and `independence` as traced geometry. Turn and stage telemetry rows carry `peak_rss_gb` and `oom_killed`,
  with an alert past 75 % of the budget.
- **Large structural solves**: a CalculiX deck asks for memory by its node count, at most `OPENCAD_FEA_MEMORY_CAP_GB` (40). With `OPENCAD_FEA_HOSTS` set to an Azure host spec, a deck
  that needs more goes to one whole machine there (`OPENCAD_FEA_AZURE_IMAGE`, the PARDISO image without its four-thread limit) and its results come back into the level's folder.

## Lifecycle

### 1. Initialize — `/initialize-cad`

`python -m opencad stage-bundle <part>` seeds `designs/.staging-<part>/`. Text sources
are read by the orchestrator; drawings are attached to the worker as images; meshes go through
`python -m opencad.reference ingest` (declared unit, axes map, datum, unit anchor,
sections, silhouettes, `reference.json`); coordinate tables through `... profile`.
`python -m opencad draft` sends the worker the intent, sources and schema; the worker writes
`contract.yaml` and `brief.md` in place and must make `check-bundle` print `ok` (up to
three rounds). `publish` is one same-filesystem rename into `designs/<part>/`. `check-bundle` runs
`contract.lint_contract` (seal radius vs port, void-point clearance, blind-floor normals, edit estimates on lofts and
sweeps, sweep values vs declared infeasible values); a published design is evaluated as written.
`python -m opencad preflight --backend <id>` probes the selected engine; a failure (Zoo billing hold, missing
`freecadcmd`, import error) stops a run before any worker turn.

`python -m opencad blockout designs/<part>` asks the worker for an envelope-only KCL (no
fillets, holes or patterns), exports STEP, and measures it with OpenCascade. `zoo kcl
analyze` is recorded as evidence (and may be missing on a transient). The bounding box is
checked against `envelope` and the volume against `acceptance.blockout`. Four views plus an
isometric are rendered. At most two iterations. It is a scale/frame checkpoint, not
validation.

For a machine, `/initialize-cad` first states the goal (`Goal: assembly` when the request describes bodies moving relative to
each other, a fluid region, operating conditions or performance predictions), then runs `assembly stage` and
`assembly drive <asm> --stop-after blockout`: the drafts, the frame cross-check, publication and every part's blockout (see the
assembly pipeline section). `/create-cad designs/<asm>` then runs `assembly drive <asm>` from the parts stage.

### 2. Create — `/create-cad` = `python -m opencad run`

| stage | writes | what it establishes |
|---|---|---|
| plan | `plan.md`, `plan.json` | the worker's construction sequence, parameter map, invariants, risks (read-only) |
| model | `parts/<backend>/<part>/main.*`, `model.json` | the source, worker agent/thread id, self-reported verification |
| verify | `verify.json`, `snapshots/` | format/lint/hygiene (`ok` does not require analyze); engine measurements and snapshots are evidence (missing engine recorded as `status: missing`); nine crease-aware views (`view-all.png` 3×3) plus `view-symmetry.png` when the contract declares a mirror |
| export | `export/`, `export.json` | STEP exported twice with identical sha256, STL (mm, Z-up), GLB (glTF metres, Y-up; local backends map `(x, y, z)` mm → `(x, z, -y)` m) |
| inspect | `inspect.json` | OCP: validity, solid count, volume, area, COM, bbox; sections (area/loops/holes/regions, Common or Section-wire fallback); named faces (`mode`/`center`); cylinders (axis, radius, extent, hole/pin), inclined planes, dimensions; solids by contained point, hardware envelopes and clearances, passages (voxel flood fill), wall thickness (inward ray casts), probes, cylinder counts (optional `region`), gear teeth and meshing sweeps; void shells; KCL-STEP-STL agreement (engine volume optional); deviation vs `reference/` (ten signed bands along the reference's longest axis, the worst 2 % clustered, `deviation-map.png`; a band over the p95 limit is a failing item); `acceptance.symmetry` mirror-plane deviation on the STL |
| edit | `edit.json` | each `edit_test`: rewrite the defining module's constant, export STEP, OCP deltas vs expectation, interface preservation; optional `sweep` (regeneration over N values) and `infeasible_deltas` (an assert must refuse them); baseline re-export hash unchanged |
| ecr | `ecr/<label>/` | `python -m opencad ecr`: revised contract from a delta, the worker edits the part on its model thread, verify->gates re-run, preserved interfaces compared with the baseline STEP; an infeasible request must be refused with the KCL unchanged |
| gates | `gate_feedback.json` | 12 gates with tier, evidence, failure meaning, permitted knob; retry record |
| report | `report.html`, `report.md`, `contact-sheet.png`, `handoff/` | downstream package with a GLB viewer and measured gate results |

After the final public part or assembly handoff, `/create-cad` runs the [gallery build and review checks](.cursor/skills/create-cad/SKILL.md#refresh-the-design-gallery).
The site reads the published design spec, gate feedback and handoff assets for each backend.

Gates: A `contract_provenance`, `envelope`, `mass_properties`, `features`,
`reference_fidelity`; B `export_agreement`, `edit_robustness`, `source_hygiene`;
C `export_integrity`, `traceability`, `evidence_separation`, `independence`. Tier A means
"fix the contract or the model", B "reconcile before trusting", C "artifact truth, never
repaired in place". One bounded retry covers tier-A failures and model-attributable
export failures; it changes the KCL, then verify/export/inspect/edit run again.

### 3. Validate — `python -m opencad.truth`

`regress` (the `/regress` skill) is the regression suite: one draft per case, then every case x backend in
parallel (`--resume-from blockout --force` per backend), numbered `EVENT#k` lines for the orchestrator, a
summary, and the bench report against the baseline that `python -m opencad telemetry promote` set.

`run <case>` sequesters that case's `truth/`, `manifest.yaml`, `mutants.yaml`, `scorecards/` and `attempts.yaml`
(concurrent runs share one vault and the last to leave restores; they stay vaulted across worker handbacks: the
command exits 75, the orchestrator runs the order, `run <case> --arm <arm> --continue` re-enters at the recorded
point), stages
inputs, ingests references declared by the arm (mesh or profile, including nondimensional
`scale_to_mm`), drafts the contract through a worker turn, publishes, runs the blockout and the
pipeline, restores truth, scores, and appends to `attempts.yaml`. `--resume-from` continues
an interrupted attempt: `publish` takes `designs/.staging-<design>`, `blockout` keeps a
published design, `pipeline` keeps a passed blockout (fresh plan/model), `retry` keeps the
modelled part and its thread (verify, gates, the bounded retry). `score` compares the
handoff STEP/STL with the manifest observables (bbox, volume, COM, sections with region
matching, named faces with `mode`/`center`, cylinders and cylinder counts with an optional
`region`, planes, dimensions, solids/clearances/passages/thickness/probes, teeth and
`gear_mesh`, deviation p95/Hausdorff/silhouette IoU, closed or open `profile2d`,
`not_matching`) and logs an attempt; an arm with `ecr: <label>` scores
`results/<design>/ecr/<label>/handoff/` (after `python -m opencad ecr`). `mutate <case>`
scores the deliberately wrong parts in `mutants.yaml` (each must FAIL while the baseline
passes). `assemble <case>` runs a task-driven held-out assembly case (`task.yaml`). Default
`--mode modelled` on local backends: the worker writes `parts/<backend>/<case>/main.py` that
imports the two dataset STEPs, places them, and assigns `result` plus `placements`; the
pipeline exports a 2-solid STEP, agrees each solid with input×placement, writes
`work/assembly.yaml` from the dict, and scores with `truth/assembly_task.py` against the
dataset joint. `--mode placement` (Zoo default) is yaml-only. The task text (v2) states each
side's joint key point and axis in the body's local frame plus the evaluator's definitions
(`inputs/joint-task.json`); `assembly-check <work> [--entry main.py --backend <id>]` is the
worker's local critic. Every scored attempt writes
`results/<backend>/<case>/handoff/assembly.{glb,html}` (`truth/assembly_viz.py`): the bodies
with the joint animated along its degree of freedom, a model-viewer page with a joint slider
and body/ghost toggles, the dataset pose as a translucent ghost. `status` lists live cases,
latest verdicts, vault orphans, and `task.yaml` assembly cases; `restore <case>` merges an abandoned
run's vault back into the tree and re-pins.
`report` writes `docs/validation-envelope.md` with reliability and effort columns.

Truth classes: A physical measurement; B reference geometry published by the benchmark
authors; C derived from published dimensions; D self-consistency; E illustrative.

What representative cases prove (the full, current list with verdicts is [docs/validation-envelope.md](docs/validation-envelope.md)):

| case | class | what it proves |
|---|---|---|
| coupon / bracket | D / training | plumbing, holes, fillets, edit tests, engine-bbox trap |
| NASA backstep | C, text | derived flow domain, named faces, no equality-lock |
| NIST bridge drawing | B, figures | drawing reading, 12-leg pattern, sealed cavity, coplanar tabs |
| NIST bridge mesh | B, STL | reference ingest, same solid from a mesh |
| SPLEEN C1 | B, xlsx | dense profile, LE/TE landmarks vs farthest-pair, table-over-CAD, v1 `not_matching` |
| chiral-keyplate | D, text | C4 pinwheel; volume/silhouette survive a mirror, centred floors and `not_matching` do not |
| NASA ATB bump | C, inch text + surfpts | first revolve; unit trap (in → mm); open-polyline meridian |

## What a PASS means

A pipeline PASS: the KCL, its exports and the contract agree within the declared
tolerances, the model is parametric in the contract's terms, and the artefacts are
deterministic and traceable. A scorecard PASS: the exported geometry matches the pinned
external reference within the manifest's bands. Neither is engineering validation,
manufacturability, or physical inspection; downstream targets (flow reattachment, part
distortion, blade loading) are recorded in the manifests and never scored by CAD.

## Known engine behaviours (recorded, not worked around silently)

- `zoo kcl analyze` bounding boxes can include internal cut-tool extents (about 10 % of a
  negative-extrude depth on each side); volumes are tessellated (+0.007 % on the bracket).
  Engine numbers are evidence; OpenCascade on the exported STEP is the verdict.
- `zoo.classify` maps recorded strings: `transient` ("modeling connection interrupted" /
  "please reconnect and retry") is retried; `credits` raises `ZooCreditsError` and stops
  without briefing the worker; `kcl` ("KCL execution failed") is a geometry class and may brief
  the worker; `timeout` is CLI 124. The ledger stores one row per attempt. `run(engine=True)`
  takes `fcntl.flock` on `~/.cache/opencad/zoo.lock` (`OPENCAD_ZOO_LOCK` relocates it);
  the workers' own `zoo` calls are unlocked (recorded per order by `opencad zoo --ledger`); give concurrent parts their own lock.
- A missing engine volume yields `kcl_vs_step_rel: None` and `engine_missing: true`;
  `export_agreement` then depends on STL vs STEP and discloses the class. A `kcl`-class
  verify failure fails the gate. Snapshot flakes after a good analyze are recorded, not
  fatal. `tooling_failed` covers verify/export `transient`/`timeout` so the worker is not
  retried on a dead connection.
- Credit UX prints plan, prepaid remaining, PAYG price, and a forecast call count
  (analyze, snapshots, STEP×2, STL, GLB, edit exports). A cell's Zoo cost is the
  prepaid-credit and monetary-value delta in `results/<backend>/<part>/cost.json`
  (`credits-before.json` at blockout start, `credits-after.json` when the run finishes).
- `hole::` `cutAt` is read in the target face's local frame (see `smoke/README.md`).
- Touching bodies exported to one STL share edges, so the combined mesh is non-manifold while
  every shell is closed: `export_integrity` judges watertightness per shell when
  `solid_count > 1` (`mesh.components_watertight`). The gear meshing sweep (`gears.mesh_motion`)
  is coarse-to-fine (12 parallel coarse poses, then the requested fine resolution around the
  worst pose), which keeps a full-pitch sweep to about a minute. Inspect and edit
  results are cached by the hashes of what they measure (`opencad.cache`, `OPENCAD_NO_CACHE=1`
  disables).
- Snapshots, the GLB and the determinism re-export run after the gates (`pipeline.finish`), so
  the retry decision waits for two hosted calls (analyze, STEP + STL) instead of ten; the edit
  stage exports up to `OPENCAD_EDIT_WORKERS` variants concurrently, each in an engine slot, and
  measures them sequentially (the STEP reader is not thread-safe).
- macOS does not enforce `RLIMIT_AS`, so a runner building traced geometry (tens of thousands of
  numeric literals) can grow far past its address-space limit, and parallel part lanes can exhaust
  the machine. `resources.Watchdog` therefore polls each runner's RSS (0.25 s) and kills it past
  the budget. Every CAD process descends from the editor's agent shell,
  so an unbounded run shows as the editor holding the machine's memory.
- OpenCascade planar sections through B-spline solids carry about 0.2 % area bias; the
  planar end faces are exact. When `BRepAlgoAPI_Common` is not done, `brep.section` falls
  back to `BRepAlgoAPI_Section` wires (`method`).
- `codex exec` refuses a `--cd` outside a trusted project directory, so Codex scratch goes under
  `results/_spikes/<name>`. A control-plane edit while `truth run` is in flight is invisible to
  that process (hot-reload); do not change `src/opencad` expecting the live interpreter
  to pick it up.

## Decomposition and corrections

Large contracts (above 50 parameters or 25 features, after a kernel-stuck attempt, or `--decompose`) are modelled
in parts. A `partition` turn writes `partition.yaml` (feature groups, each with a spatial `region`), `params` and a
`datum`; one `module` turn per group runs in parallel against a sub-contract; a composition probe composes datum +
modules step by step, measures every step and names the module whose step first broke an item; the `integrate`
turn starts from those findings. After the gates, corrections are short targeted turns: three are granted, turns
4–6 (`OPENCAD_MAX_CORRECTIONS`) are earned by a falling failing-item count, and the loop stops on an identical
failing set or two turns without progress. A correction that leaves a non-executing source is reverted to the
worker's checkpoint. Correction briefs lead with a ranked `Fix first` block and attach the part beside the input
renders; budgets scale with the work (see `worker/profiles.py`, times the engine's `turn_factor`).
`python -m opencad kcl-bisect <main.kcl>` names the first failing `|>` step of a Zoo part.
`python -m opencad.truth parity <case>` (evaluator-side) maps every truth observable to its nearest contract item
and reports missing or looser counterparts; contracts are tightened from worker-visible sources, never relaxed.

## Assemblies, motion and simulation

`designs/<asm>/assembly.yaml` (`AssemblyContract`, `src/opencad/schemas.py`) names the bodies (modelled parts are ordinary part
bundles, design `<asm>-<leaf>` at `designs/<asm>/parts/<leaf>/`; purchased parts carry catalog geometry; a fluid region or a housing wall is a `derived` body the
assembly source builds by booleans; a supplied model that is not a physical body, such as a flow-region CAD, is a `construction`
input: staged, never placed), joints as frames in each body's own frame forming a tree from `datum_part` (plus one `closure: true`
joint per closed loop: a four-bar's last pin, a crank-slider's guide), transmissions (ratio, gear mesh check; `carrier` for an
epicyclic mesh, where a rigid driver is a fixed ring; a gear from a revolute to a slider is a rack in mm/deg), fluid volumes (walls,
bodies inside, port caps, seed), named boundaries (plane, cylinder, region, touching, rest), operating cases, observables (what to
predict, never a measured value) and simulations (`reduced:<model>`, `calculix`, `openfoam`) whose inputs carry provenance.
`contract.lint_assembly` cross-checks each joint's child frame (and a rigid joint's parent frame) against the drafted part
envelopes (a moving joint's axis may pass beside a stationary parent) and counts each motion's follower joints against the loop and
transmission equations.

Joint values (`assembly/joints.py`): a pure tree with plain transmissions propagates driven = ratio x driver exactly. Closure joints
and carrier meshes make the values the solution of the constraint system (transmission equations relative to the carrier; a closure
joint's frames coincide per kind), solved by damped least squares from the previous pose in steps of at most 2 deg or 2 mm so a loop
keeps the branch it was assembled in; a rank-deficient system reports the joints the drive leaves free. Kinematic observables
(`joint_value`, `joint_range`, `point_x|y|z`, `transmission_ratio` of one body) are evaluator measurements computed on that path with
the measured tooth or rack ratios substituted for the declared ones.

`python -m opencad assembly drive <asm>` (`src/opencad/assembly/pipeline.py`) runs, in one foreground process:

| stage | module | writes | establishes |
|---|---|---|---|
| draft | `assembly/draft.py` | `designs/<asm>/`, `designs/<asm>/parts/<leaf>/` | one `asm-draft` turn, then one part draft per design in parallel, frame cross-check, publish |
| parts | `assembly/parts.py` | each part's `parts/<be>/<asm>/parts/<leaf>/`, `results/<be>/<asm>/parts/<leaf>/` | every design through blockout + the part pipeline, one lane subprocess each (`assembly part <design>`) |
| assemble | `assembly/assemble.py` | `parts/<be>/<asm>/{inputs/,main.py}` (zoo: `main.kcl` + `placements.json`) | handoff STEPs and catalog solids staged; the worker places them (critic `assembly check-source`); on zoo the KCL imports the STEPs and `ZooEngine.build_assembly` exports them |
| verify | `assembly/verify.py` | `verify.json`, `export/` | one engine build; each solid matched to its body and agreed with input x placement; joint fidelity; clearances; envelope; mass |
| kinematics | `assembly/kinematics.py` | `kinematics.json` | every motion sweep with transmissions propagated and loops solved (closure residual per pose), pairwise interference per pose (parallel, bbox-prefiltered), gear meshing, ratio from tooth counts (external, internal ring, rack pitch), limits |
| domains | `assembly/domains.py` | `domains.json`, `boundaries/*.stl` (copied into `package/boundaries/` by report) | fluid region by boolean (padded box minus walls and inner bodies, fused into one tool whose volume must lie within the bodies' sum less their pairwise overlaps (Bonferroni bounds), else the stage fails naming the pairs whose own fuse is wrong; a port whose plane the fluid crosses elsewhere closed by a local plug, others by a half-space; sealed, volume band, p99 agreement with the source's fluid body); every face of a bounded body on exactly one boundary |
| simulate | `assembly/simulate.py`, `sim/` | `simulate.json`, `sim/<id>/`, optional `compressor-map.{json,csv}` / `map.html` | each analysis over its mesh ladder; observables with u_iteration, u_discretisation (the ladder's GCI), u_numerical and `resolved`; conservation; `unavailable` when a solver is missing; participating SU2 speedlines are reduced by `sim/compressor_map.py` against the calibration file and measurement operator (`measurement.OPERATORS`) their `compressor_map` settings name |
| gates | `assembly/gates.py` | `gate_feedback.json` | A parts_pass, bom_complete, joint_fidelity (a joint a checked gear mesh couples sits within 0.2 x its backlash_max of its axis), clearances, motion_clear, fluid_domain; B export_agreement, performance, conservation, refinement (every prediction of every mesh ladder resolved; a lost level fails it; one-level analyses are listed as having no discretisation estimate), and conditional compressor_map; C source_hygiene, boundaries_complete, provenance, evidence_separation, and conditional calibration_identity; up to two correction turns on the assemble thread (placements only; a contract error goes back as `--amend <evidence.md>`: one asm-draft turn on the drafter's thread, re-publish, re-place from assemble) |
| report | `assembly/report.py`, `assembly/viz.py` | `report.md/html`, `handoff/`, `package/` | `assembly.glb` (the `operate` clip only) and `assembly-clips.glb` (a clip per motion, `operate`, `explode`), each body under one pivot node per moving joint; model-viewer page on the clips file; per simulation its model, assumptions and mesh ladder level by level (cells, values, u_iteration, drift, GCI, observed order, Richardson value); per prediction its uncertainty, whether it is resolved, and its validation basis from `docs/validation-envelope.json` (also `package/evaluation/validation.json`); `handoff/flow.html` (`sim/flowviz.py`), the finest SU2 level's computed flow animated per case; optional hash-bound `handoff/compressor-map.json`, CSV and `map.html`, with `package/evaluation/calibration.json`; the engineering package |

`--stop-after draft|blockout` is the `/initialize-cad` checkpoint for a machine: it stops once the drafts are published, or once
every part's blockout has run (`assembly part <design> --blockout-only`, in parallel lanes), and clears the state so a plain
`drive` later starts at `parts`, where a part whose blockout passed goes straight to its pipeline. With `--amend <notes.md>` it is a
pre-build revision (`draft.revise`): one asm-draft turn on the drafter's thread over staged copies of the assembly and every part
contract, the frame cross-check with its fix rounds, and each changed bundle republished (the previous version kept as
`designs/<asm>/.amended/<leaf>-N`, the assembly's own as `designs/<asm>/.amended/assembly-N`) with that part's blockout and build
results removed. Without `--stop-after`, `--amend <evidence.md>`
is the post-build engineering change above.

Solvers (`src/opencad/sim/`): `calculix.py` (gmsh C3D10 meshes from `sim/mesh.py`, boundaries mapped to element faces;
transient heat with the `friction_brake` source, static with centrifugal and pressure loads, modal; `cyclic_sectors` N solves one
sector of a blisk with `*CYCLIC SYMMETRY MODEL` (`sim/sector.py` cuts it between the blades, carries the boundary labels through the
boolean and meshes the cut faces periodically; modal runs every nodal diameter); `settings.supports` holds each `fixed`
boundary its own way about the body's rotating joint: a hinge bore that turns on its loaded side, a roller on a line, or with `spread: true` on a strip, held by its mean on each side of
its middle, because a line's displacement grows with every finer mesh; `settings.stress_at: surface` reads peak von Mises at the
nodes, extrapolated and averaged, in place of the integration points under the surface, also from a finished solve, and
`settings.surface_mesh` refines one named boundary), `openfoam.py` (cfMesh `cartesianMesh`
on the domains stage's closed, labelled fluid STL (`openfoam_cfmesh.py`: wall sizes per patch, refinement regions as object
refinements, checkMesh-gated retries, no solve on a mesh no attempt passes) or OpenGrid for `blade_rows`; MRF zone about the rotor axis (rotating walls outside it carry the rotor speed), simpleFoam k-omega SST, patch pressures, mass balance, torque, probes;
`openfoam_compressible.py` is the bounded independent-cascade pilot: a worker-authored native Gmsh mesh, `gmshToFoam`,
pressure- or mass-driven `rhoSimpleFoam`, cyclic/empty/wall patch construction and external convergence/conservation evidence;
its LS89 result is not scorable, because the transonic steady residuals do not converge;
`runtime.py` runs the image in Apple `container`, Docker as fallback; the container gets twice the mesh's memory estimate for
the mesher's peak and one retry at twice that after a kill; a finished case is reused while its inputs hash the
same, also across a restart, which sets `sim/` aside as `sim.prev/` for the adapter to adopt from; a case whose inputs changed
starts from a clean directory; a run's start marker `started.json` (the inputs' hash) lets a later run recover a case whose driver
died while the container finished: same hash, solver at its end time and the parallel run reconstructed; such a case, also one run on
another host and copied back, is adopted before the memory cap skips a level), `su2.py` (steady compressible RANS of one blade
passage, physics `cfd_compressible`: the adapter builds a structured mesh itself from the placed geometry (a 2-D cascade
by OpenGrid's OH template, `opengrid.mesh_cascade`, from the blade's mid-span section, translation-periodic; a 3-D rotor by
OpenGrid's stacked blade row, `opengrid.mesh_row`, from the row intake's sealed blade-row case, rotation-periodic with a gap block
at the casing (tip clearance) or the hub (a cantilevered row); a stage: one passage per row,
each its own SU2 zone, joined by mixing planes, the flow path taken from every solid's surfaces of revolution with narrow cavity
mouths bridged and each hub station turning with the body that bounds it; a compressor map can declare row-specific clearances
and N+1 named station planes, and records both sides of every interface plus per-row PR/TR/efficiency), never from the fluid body, whose inlet and outlet
planes only bound it; every quad is convex or the level fails; each level is one job that marches the operating cases in order
; a stage writes both sides of every mixing plane and independently reconstructs whole-annulus mass, total-enthalpy, axial-
and tangential-momentum flux defects from the mixed-out history (default release ceiling 0.1%; 36/46 blade counts scale Stage 35)
with warm starts, a halved-CFL retry after a divergence, and an outer back-pressure search for a target mass flow (a step counts
once its inlet and outlet flows agree and, near the target, hold from one run to the next; only steps whose side of the target
is certain bound the Illinois regula falsi; every step starts from the solution at the highest back pressure not above its own,
as a rig is throttled, so a separation from an overshoot is never carried down); on a ladder the coarsest level runs first and
hands its back pressures to the finer levels; local levels share the performance cores in proportion to their cells), `reduced/`
(small models with assumption lists: `brake_energy`, `peristaltic`, `pump_euler`, `reynolds_film` (finite partial-arc Reynolds with
cavitation, load balance and a thermal wedge), `stirling_schmidt` (rhombic-drive Schmidt analysis), `cycle` (a pyCycle turbojet
deck: design point and off-design on scaled stock maps, station totals, thrust and SFC), `meanline` (compressor and turbine rows at
mean radius with the metal angles, chord and solidity measured from the placed blades: Lieblein diffusion factor, Carter deviation,
stage work and efficiency), `rotordynamics` (a ROSS beam model of the rotating chain with discs and bearings: Campbell diagram,
critical speeds and separation margin)). CalculiX also runs a steady heat-transfer step ahead of the static one
(`settings.thermal_static`, with a Larson-Miller creep screen) and reports Campbell crossings and margins for a modal run's
`settings.engine_orders`; `solver: pardiso` runs ccx with Intel MKL PARDISO from `docker/calculix-pardiso` (linux/amd64; Rosetta
on the Studio; the container gets the solver's threads and a memory request from the deck's node count, since Apple
`container` defaults to 4 CPUs and 1 GB; the 89 k-node cantilever that crashes the host's SPOOLES solves in 18 s). Each machine case records a Run A
in `truth/calibration-log.yaml`: the reference geometry through these analyses, so model-form error is known before agent geometry is
scored.

Blade sections for OpenGrid rows (`su2.rotor_geometry`, read by both the SU2 rotor/stage adapter and OpenFOAM `blade_rows`) are
cut by default from a BRepMesh tessellation of the reference blade at `blade_deflection_mm`. A rounding-level change of the CAD
(a re-export, or a body moved by a transformed copy rather than a location) triangulates differently, and the row intake's
leading-edge vertex moves with it: BabyJet-T1's copy-transformed twin moved its sealed rotor sections by up to 58 µm at the
leading edge. `settings.section_cuts: brep` (opt-in, default `tessellation`) re-cuts each chosen span fraction on the B-rep
instead. The cut crosses the blade's edges at points found exactly, and between them it runs in equal chords of at most
`settings.section_spacing_mm` (default 10 intake deflections), every point on the exact face and stream surface. Both
settings are recorded in the intake record's extraction. Use it for a row whose CAD will be re-exported, re-placed or
compared with a twin; the same twin then seals identical sections. It costs about 20 s per row (BabyJet-T1's two cambered rows: 42 s instead of 6 s),
and it changes a row's sections (by up to the tessellation deflection, more at the leading-edge vertex) and so its mesh
key, which is why qualified rows keep the default.

Experimental reductions (`sim/measurement.py`) are versioned measurement operators, not solver settings. They bind public
station/sample coordinates, averaging order, citations and missing source details to a hash, then bind that hash to the raw
surface/mesh files with a separate reduction key; changing an operator reprocesses existing fields and never invalidates the CFD
solve key. A continuous face integration remains beside every sparse reduction for mass/energy accounting. Implemented operators:
LS89's 22 outlet taps over two pitches (diagnostic and explicitly incomplete because the first tap's absolute pitch origin is
unpublished), Rotor 37's 18-radius/10-pitch virtual rake (pitchwise mass averages, fixed midpoint-bounded annuli, radial pressure
energy average), and Stage 35's 9 x 9 two-probe reduction (diagnostic/incomplete while the two probes' angular offsets and raw
station-3 samples are unpublished). `python -m opencad.sim.measurement --repo-root .` writes prediction-only comparison artifacts
under `results/build123d/<case>/measurement/`; it never reads `truth/` or overwrites a scorecard.

Solver interchange (`sim/interchange.py`) binds a solver-neutral frame, CGNS boundary roles/pairs, operating condition,
measurement-operator hash, native-mesh provenance and raw-result files into separate case/result manifests. Meshio+h5py provide
a tested tetrahedral CGNS round trip; other cell types are rejected rather than mislabeled. `python -m opencad.sim.interchange`
writes the executable/license capability probe: no commercial entitlement is inferred from a binary. SU2 8.5 is the production default.
SU2 8.6's digest is kept beside it, qualified for cascades and single rotors by field/scalar parity and not for multizone
stages, where its Stage 35 interface defect is worse.

Formal uncertainty (`sim/uq.py`, priors in `cfd/cfd-priors.yaml`) keeps input, numerical and model-form uncertainty distinct.
SALib generates/analyzes Morris trajectories; stable branches alone feed OpenTURNS Gaussian-process regressions (with leave-one-out
error) and PCE/Sobol models (blocked for too few samples, failed/censored/stalled runs or poor fit); dependent Gaussian inputs use
linear-response variance Shapley effects. A history is classified `stable`, `periodic`, `unstable`, `stalled`,
`numerical_failure`, `censored` or `missing` before a continuous surrogate sees it. EQUiPS is baseline plus the five documented
1c/2c/3c/p1c1/p1c2 perturbations, an unweighted epistemic interval—not a probability or a way to enlarge scoring uncertainty.

Numerical uncertainty (`sim/__init__.py`, the same for every adapter). A steady OpenFOAM observable is the mean of its last 20 % of
iterations; `u_iteration` is the spread there and `drift` that mean against the 20 % before it. `Simulation.refinement` is the mesh
ladder coarse to fine, its last level the prediction: a size factor, or `{factor, regions: {<region>: n}, iterations}`, where
`Simulation.regions` names zones refined n levels past the finest surface cells (`rotor_tip`, the annulus spanning a rotor's tip
radius over its tips' axial reach; `cylinder`; `box`). The finest three levels give the grid-convergence index (Celik et al. 2008:
observed order capped at 2, Fs 1.25; a pair, or oscillating or diverging levels, Fs 3 at order 2; the refinement ratio from the cell
counts, 2 per level inside a region): `u_discretisation` = GCI x value and `u_numerical` = sqrt(u_discretisation^2 + u_iteration^2).
A prediction is `resolved` when every level finished, the finest three converge monotonically (or a pair differs little), GCI and
`u_numerical` <= `settings.refinement_tolerance` (0.05) of the value, no level's mean still trends (moves more than its own spread and
1 % between the last two fifths), and its finest steps refine everywhere (a step only inside a region is a sensitivity study of that
region). One level gives no discretisation estimate (`resolved: null`). `python -m
opencad sim study <asm> <sim> --case <id> [--levels JSON] [--regions JSON] [--set k=v] [--dry-run]` runs one case's ladder into the
same case directories (an amendment stating the same levels reuses them); `--dry-run` reports which runs a ladder would reuse.

The supplied-CAD validation arms of LS-89, Rotor 37 and Stage 35 are ordinary machine truth cases: a `truth run` submits
new OpenGrid SU2 work, reuses cached work whose inputs hash the same, and `truth score` reads the existing results. What
those runs have and have not shown is in [Future CFD campaign](#future-cfd-campaign).

Machine truth cases (`manifest.yaml kind: machine`, `src/opencad/truth/machine.py`): `truth run` sequesters truth for the whole run,
stages the arm's inputs as the draft request (the scored observable ids, not their values, go into the draft brief), drives
the assembly, then scores the assembled handoff STEP with the ordinary observables and the simulations with `performance:`
references (`truth/performance.py`: z = |pred - ref| / sqrt(u_meas^2 + u_num^2 + u_input^2) <= z_max, or an absolute tolerance
for exact references; series by RMS z). u_meas and u_input are each a stated scalar (`uncertainty`, `u_input`) and an
optional per-point model (`u_meas_model`, `u_input_model`: `absolute`, `relative` to each reference value, or `isentropic_mach`
from a relative pressure-ratio uncertainty through the full isentropic relation, finite at stagnation; each with a required
`source`), combined in quadrature; operating-point uncertainty enters as u_input in the observable's units, never as a fitted
input. A prediction its ladder does not resolve is `unresolved`: its z is reported, it neither passes
nor fails, so a wide u_numerical never buys a pass. Evidence classes: A experimental, N numerical reference, C analytic, X extension
(never scored). Verdicts PASS / FAIL / INCOMPLETE (a required prediction's solver was unavailable or its ladder left it unresolved);
scorecards count required predictions by split and name each row's solver and model. `truth report` aggregates every machine
scorecard per solver and quantity into the validation envelope (`docs/validation-envelope.md` and `.json`: points by split, machines,
bias and spread of the relative error, worst z, pass / fail / unresolved, mesh-resolved count), which a machine without truth data
quotes as each prediction's validation basis. `scripts/fetch_reference.py` downloads references into the sequestered `truth/raw/`
with sha256, date and licence in `provenance.yaml`.

## Telemetry and baselines

Every worker turn, evaluator stage, gate evaluation and attempt is a row in `results/<backend>/<part>/telemetry.jsonl`
and `results/<backend>/_campaign/telemetry.jsonl` (`--tag` labels a run). `telemetry summary|timeline|compare|bench`
read them; `bench --tag <tag>` is the case × backend table with exclusive critical-path buckets
(worker > evaluator > interruption > latency > other), drafts shared by a regression listed apart.
`telemetry promote --tag <tag>` points `results/_regress/baseline.json` at a run and snapshots its rows and report to
`results/_regress/baselines/` (committed); `bench` compares against it by default. `python -m opencad dispatch <order>
--agent-id <id>` records who ran a turn; `python -m opencad next --stale S` shows orders nobody has touched, and
`next --watch --pid <pid>` blocks on the order files until one needs a worker (NEXT), a dispatched one stalls (STALE) or the
pipeline exits (EXITED), so the drive loop survives a dead terminal (pipeline output goes to `results/_logs/<name>.log`).

## CFD conventions and accepted limitations

These conventions apply to every new machine; none of them is a pipeline gate to reopen with another solver trial.
Official scorecards stay as measured; this section does not relabel a row PASS.

- **LS-89 blade pressure, load, and outlet station.** The periodic momentum
  balance fixes the load at the prescribed exit pressure, and the six outlet
  taps miss on every grid without a shot-linked channel map: an accepted
  source and model-form gap. New vane designs use the periodic calculation.
- **LS-89 laboratory heat.** The numerical heat ladder with
  `VAN_ALBADA_EDGE` is the pipeline result (GCI 1.49% against 5%).
  Disagreement with a laminar leading-edge measurement is an accepted
  fully turbulent SST limitation.
- **Series stations (official rule since 2026-12-04).** A curve station whose
  three-level study fails still counts as resolved when its two finest levels
  agree within `max(refinement_tolerance x |fine|, floor)`, floor 0.005 for
  `isentropic_mach` and none otherwise (`sim/series_resolution.py`). Its
  ill-conditioned or failed local GCI stays reported (`engineering_accepted`)
  and is not a miss. The interval between adjacent stations passes on the same
  test at both ends (no sign change of the fine curve, or both ends within the
  floor); its strict certificate stays reported (`intervals_certified`).
- **Stage design flow.** A new stage is placed on its own choke curve, so a
  rig mass-flow target on a choked characteristic is not a design point.
  Report flow as a fraction of computed choke, and keep the pressure-bracket
  requirement.
- **Near stall.** A stall point is optional for a new compressor design and
  does not block a design-point run.
- **Rotor casing.** Adiabatic walls are the design default. Without a measured
  metal temperature no casing term is added to `u_input`; the isothermal
  casing sensitivity is available ([Rotor 37 casing](cfd/rotor37-casing-envelope.md)).
- **Rotor 37 efficiency reference.** Compare efficiency with
  `nasa-rotor37-18-radius-rake@2`, which reads about +0.45 to +0.50 points
  against the whole-plane reduction. The remaining gap to the published
  86.72% is an accepted RANS bias. The rake does not rewrite the stored
  official scorecard by itself.
- **Fine-grid residual.** Scored monitors that are stationary over three
  repeating cycles are sufficient; a 1,000-fold density-residual drop is not
  required when that cycle test passes.
- **Sliding mesh.** Dissipation uses the discrete viscous operator, and the 1%
  drift limit applies after a developed window. Numerical kinetic-energy loss
  is its own reported term. Interface conservation is judged on a converged
  history.

## Future CFD campaign

The turbomachinery CFD stack is accepted as it stands: OpenGrid meshes, the patched SU2 8.5 build
(`docker/su2/patches/8.5.0-oc1`, pinned in `src/opencad/sim/su2.py`) and the adapters in `src/opencad/sim`. It is proven
up to the point below (see [turbomachinery-validation-summary.md](docs/turbomachinery-validation-summary.md) for the
full design and verification summary of the validation campaign). Nothing admits or refuses a run beforehand; the rules
for expensive runs are the
[cloud core and short diagnostic checks](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics). The
next campaign designs its own qualification and tooling. This section says where it starts and how to judge it.

### What is proven

- **Meshes.** Every OpenGrid mesh is audited against its target solver's own acceptance checks (literal OpenFOAM
  `checkMesh`, SU2's element checks and dry run), and a specification the profile cannot meet is refused before generation.
- **Solver build.** Patch set `oc1` (10 patches) on SU2 v8.5.0: periodic momentum rotation and Giles boundary states on
  multigrid coarse levels, sliding-mesh duals for quadrilateral faces and periodic images, the mixing-plane counter,
  compressor loss output and send-buffer fixes, static station temperature output, resuming a steady Giles pressure ramp,
  opt-in mixing-plane and SST-k restart checkpointing, on-demand FGMRES storage, and moving-wall rothalpy energy
  consistency (`MOVING_WALL_ROTHALPY_ENERGY= YES`, eliminating discarded `u_grid · R_mom` wall work and coupling the
  implicit no-slip row). In the SU2 binary itself, features that need a configuration key or environment variable remain
  inert by default; the OpenCAD `su2` adapter enables `moving_wall_rothalpy_energy` by default on rotating passages
  (`rotor`, `stage`) and leaves stationary cascades untouched (`moving_wall_rothalpy_energy: false` opts out).
- **Scored predictions.** Each machine's latest official scorecard is the record; this document quotes no score from it.
  [LS-89](truth/cases/ls-89/scorecards/supplied-cad@build123d-latest.json),
  [SPLEEN C1](truth/cases/spleen-c1/scorecards/supplied-cad@build123d-latest.json),
  [Rotor 37](truth/cases/rotor-37/scorecards/supplied-cad@build123d-latest.json),
  [Stage 35](truth/cases/stage-35/scorecards/supplied-cad@build123d-latest.json),
  [FAN-01](truth/cases/fan-01/scorecards/supplied-cad@build123d-latest.json). Geometry checks pass on every
  turbomachine; Rotor 37 choke flow, peak temperature ratio and stall efficiency pass; Stage 35 choke flow, peak
  temperature ratio and peak adiabatic efficiency pass across all three mesh levels (`3.58M–13.55M` cells); SPLEEN C1
  resolves low-Reynolds-number cascade pressure ratio and subsonic exit angle.
- **Numerics & orchestration.** The LS-89 heat ladder with `VAN_ALBADA_EDGE` resolves (GCI 1.49 % against 5 %). Patch
  `0010` keeps all three Stage 35 levels above 194 K and below 441 K at `CFL = 100` second order with exact zero blade
  slip. Azure managed dispatch (`src/opencad/sim/azure_cfd.py`, `src/opencad/sim/remote.py`) fans multi-level and
  multi-case SU2 studies across all approved `Standard_HB368rs_v5` pools (`azure:auto`), enforces choked-target early
  abort, and supports sweep-wide fail-fast abort and `OPENCAD_ABORT_FILE` teardown. On OpenFOAM, BabyJet-T1's torque,
  power and mass flow resolve across three OpenGrid meshes.

### What is open

Verdicts and numbers for the scored rows are in the scorecards linked above; this table says only why each is open.

| Machine | Open item | State on record |
|---|---|---|
| Rotor 37 | Peak efficiency | Fails, mesh-resolved: a model-form bias, see the conventions above |
| Rotor 37 | Pressure ratio at peak, near stall and across the span | Low, and not resolved by the mesh ladder |
| Rotor 37 | Near-casing total temperature | Above the rig band at matched flow with adiabatic walls ([casing model](cfd/rotor37-casing-envelope.md)) |
| Stage 35 | Peak pressure ratio | Unresolved (slightly oscillatory across the three levels; see scorecard) |
| Stage 35 | Near stall (held out) | Steady mixing-plane RANS stalls consistently at `18.88–19.00 kg/s` across all three mesh levels (`+3.7 %` above the `18.20 kg/s` rig point; unsteady full-annulus stall physics outside steady mixing-plane scope) |
| Stage 35 | Mixing-plane enthalpy balance | Global mass and interface mass/axial momentum pass; enthalpy and tangential momentum sit slightly above the `0.20 %` / `0.12 %` ceiling on the finest level |
| LS-89 | Isentropic Mach, MUR43 and MUR47 | Fails, mesh-resolved: the source and model-form gap in the conventions above |
| LS-89 | Heat transfer, MUR235 and MUR129 | Unresolved on isolated stagnation/shock knots; accepted fully turbulent SST limitation |
| SPLEEN C1 | Blade Mach & transonic exit angle | Blade Mach carries a `+0.66 mm` leading-edge datum offset vs VKI taps; transonic exit angle reflects endwall vs midspan `Ps6` and 2D `AVDR = 1` |

Other known gaps: the LS-89 outlet-tap and Stage 35 two-probe measurement operators are incomplete while their source
details are unpublished; SU2 8.6 is not qualified for multizone stages; a compressible multi-row OpenFOAM adapter is
deferred (scoping plan archived); BabyJet's nominal point is unsteady, so steady MRF does not resolve its volume flow
or pressure rise.

### Improvement opportunities

1. **Pressure-ratio resolution.** Rotor 37 and Stage 35 peak pressure ratios still oscillate slightly across the three-level
   ladder; refine tip-clearance/shock zones where GCI says the error lives.
2. **Model form & transition.** Rotor 37 efficiency bias, Stage 35 steady mixing-plane stall margin, and SPLEEN C1
   suction-side separation bubble are RANS/transition model questions; aligning SPLEEN C1's leading-edge tap origin
   isolates transition model bias cleanly.
3. **LS-89 sources.** A shot-linked channel map for the outlet taps and a transition model for the laminar leading-edge
   heat measurement address the two accepted gaps.
4. **Independent compressible solver.** Ventus GPU already cross-checks LS-89, Rotor 37 and Stage 35; a cell-centred
   compressible OpenFOAM multi-row adapter remains an optional future path if dual-solver qualification is needed.
5. **SU2 8.6.** Moving the stage cases needs its multizone interface defect resolved first.

### How to approach and validate it

1. **Name the claim before the run.** Which prediction, at which operating case, against which limit.
2. **Reproduce before repairing.** Use the smallest input that shows the failure: a saved history for a scheduling
   decision, the checkpoint just before the first bad reading for a solver failure, the scorer for an accuracy question.
   Keep the native error, the update index, the decks and that checkpoint.
3. **Change one cause.** Rerun the identical input and a healthy control. Hold the control to parity and the repaired
   quantity to its physical limit, at the same solver update and again at the next saved interval, since an improvement
   that holds for five updates can reverse by twelve.
4. **Climb three tiers of evidence.** Mesh: the solver's own checks accept it. Solver and ladder: three levels finish and
   the observable converges within the refinement tolerance with conservation inside its ceilings. Truth: the scorer's
   verdict with every required prediction resolved. A prediction is evidence only when its ladder resolves it and
   `docs/validation-envelope.json` covers its solver and quantity.
5. **Keep truth sealed.** Tune against development operating cases only and log every change made in response to a case
   in `truth/calibration-log.yaml`; held-out operating cases are scored, never tuned against.
6. **Build tooling on committed inputs.** A diagnostic tool reads committed fixtures (Git LFS for bulk) and the outputs
   of the run it judges, or a private Azure archive named by an `azure_restore` receipt. It never reads scratch
   (`results/_spikes/<name>`), which is pruned.

Acceptance limits already set for these comparisons, to carry forward: Stage 35 between-row mass and energy mismatch up to
0.20 %, tangential momentum 0.12 % and axial momentum 0.10 %; Rotor 37 peak thermal mass balance within 0.21 % of inlet
flow at a corrected inlet flow of 20.299 to 20.321 kg/s; LS-89 MUR235 mean heat transfer within 5.6 % grid uncertainty;
Stage 35 outlet pressure within ±250 Pa of its target; every field point above 100 K.

## Open residuals

Do not add a case to make a gate look better; add one when a failure class has been seen and is not yet a
required observable.

- Conical, toroidal and freeform walls have no sampled-point observable; deviation covers them only globally and per band.
- A structural change request (moved fasteners) leaves volume, COM and face areas undetermined; its delta must drop
  them explicitly (`scripts/rpi5_ecr_deltas.py` builds the determined ones from the reference).
- Deviation is sampled (20,000 points, seed 0), silhouette IoU is a 2400 px raster, and section island matching is
  greedy by centre distance.
- A computed KCL constant (`span = 100mm + 65mm`) still defeats the Zoo parameter rewriter.
- A blockout cannot be promoted to the deliverable without a model session.
- CI runs only the site-publishing tests; the full `pytest` suite and `truth validate` run locally.
- Corpus gaps: class A (CMM or scan), sweep/loft/helix, mates, an adversarial same-volume wrong part, fillet-heavy
  and organic B-rep, sheet metal, PMI and GD&T.
