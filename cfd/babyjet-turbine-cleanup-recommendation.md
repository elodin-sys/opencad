# BabyJet turbine campaign cleanup recommendation

Status: proposal only. No file has been moved or deleted.

Date: 2026-11-08

Basis:

- `cfd/babyjet-turbine-retrospective.md`
- current uncommitted worktree relative to `bbf7164`
- source/import/reference inspection
- targeted tests: 402 passed, 1 failed
- artifact and disk-usage inspection

## Recommendation in one page

Do not revert the entire campaign. It produced three different classes of
output:

1. **Durable product capability** that should remain in active source and
   tests: steady pressure-driven turbine CFD, measurement operators,
   OpenFOAM visualization, sliding-mesh mechanics, monitoring/watchdogs, and
   holdout-custody enforcement.
2. **Useful but non-core evidence** that should be moved under a clear
   campaign/archive hierarchy: the retrospective, selected near-miss meshes,
   LSRR source transcription, OpenGrid seeds, old AXJET freezes, and raw
   BabyJet CFD needed to support the reported power band.
3. **Generated or failed bulk** that is safe to delete after extracting the
   small whitelist: approximately 80–85 GB from the BabyJet turbine campaign,
   plus rebuildable site output and local environments.

Three isolated source/test pairs are campaign-only and have no live
production consumer. Remove them atomically:

- `src/opencad/sim/openfoam_compressible.py`
  with `tests/test_openfoam_compressible.py`
- `src/opencad/sim/reduced/throughflow.py`
  with `tests/test_reduced_throughflow.py`
- `src/opencad/sim/uq.py`
  with `tests/test_sim_uq.py`

Do **not** delete the duplicated source packets below individual design
parts. They are intentionally self-contained, hash-pinned worker bundles.

Do **not** delete BabyJet-T1. Despite the later research-program failure, the
design, CAD, steady CFD demonstration, viewer, and 3.52–3.63 W engineering
band are useful results.

## 1. Immediate, low-risk deletion candidates

These are generated caches, rejected solver attempts, or worker scratch with
no live test/runtime consumer.

### 1.1 General rebuildable caches

Safe to delete:

- `_site/` — about 843 MB; rebuilt by the site builder
- all `__pycache__/`
- all `.pytest_cache/`
- all `.ruff_cache/`
- all `.DS_Store`
- stale lock-slot files after confirming no process owns them
- scratch-local virtual environments and package caches under:
  - `results/_spikes/lane-e-meanline/`
  - `results/_spikes/lane-e-rotordynamics/`
  - `results/_spikes/lane-e-calculix/`

The Lane-E environments and image account for roughly 8 GB; retain their
small source and README files.

Do not remove the repository `.venv/` while tests or agents are using it.

### 1.2 BabyJet-T1 worker scratch

Keep the actual model source:

- `parts/build123d/babyjet-t1/main.py`
- `parts/build123d/babyjet-t1/parts/exit-support-duct/main.py`
- `parts/build123d/babyjet-t1/parts/inlet-nozzle-duct/main.py`
- `parts/build123d/babyjet-t1/parts/inlet-nozzle-duct/datum.py`
- `parts/build123d/babyjet-t1/parts/inlet-nozzle-duct/nozzleDuct.py`
- `parts/build123d/babyjet-t1/parts/inlet-nozzle-duct/params.py`
- `parts/build123d/babyjet-t1/parts/turbine-rotor/main.py`

Delete generated worker protocol material around those files:

- `parts/build123d/babyjet-t1/checkpoint.py`
- `parts/build123d/babyjet-t1/construction-log.md`
- `parts/build123d/babyjet-t1/done`
- `parts/build123d/babyjet-t1/inputs/`
- `parts/build123d/babyjet-t1/metrics.json`
- `parts/build123d/babyjet-t1/result.md`
- `parts/build123d/babyjet-t1/verification/`
- any `parts/build123d/babyjet-t1/**/__pycache__/`

### 1.3 Original BabyJet worker scratch

After retaining its model source and selected historical handoffs, delete:

- `parts/build123d/babyjet/_check-export/`
- `parts/build123d/babyjet/_fluid-audit/`
- `parts/build123d/babyjet/assembly-verification/`
- `parts/build123d/babyjet/correction-1/`
- `parts/build123d/babyjet/correction-2/`
- `parts/build123d/babyjet/inputs/`
- `parts/build123d/babyjet/checkpoint.py`
- `parts/build123d/babyjet/construction-log.md`
- `parts/build123d/babyjet/done`
- worker logs, metrics, rendered diagnostic PNGs, and verification summaries
  at that root
- `parts/build123d/babyjet/correction-1/audit_exports.py`

`audit_exports.py` is diagnostic scratch, not model source.

### 1.4 Reproducible BabyJet-T1 result intermediates

After retaining the authority and report whitelist in section 2, delete:

- `results/build123d/babyjet-t1/assemble-work/`
- `results/build123d/babyjet-t1/boundaries/`
- `results/build123d/babyjet-t1/export/`
- `results/build123d/babyjet-t1/package/`
- `results/build123d/babyjet-t1/.drive.lock`
- `results/build123d/babyjet-t1/assemble.json`
- `results/build123d/babyjet-t1/cell-start.json`
- `results/build123d/babyjet-t1/cost.json`
- `results/build123d/babyjet-t1/draft.json`
- `results/build123d/babyjet-t1/monitor.jsonl`
- `results/build123d/babyjet-t1/report.json`
- `results/build123d/babyjet-t1/revise.json`
- `results/build123d/babyjet-t1/telemetry.jsonl`
- per-part `blockout/`, `build/`, `decompose/`, `export/`, `model-work/`,
  and `snapshots/`
- per-part intermediate stage JSON, contact sheets, telemetry, and reports
  once their final handoff and gate verdict are retained

### 1.5 Rejected campaign bulk

After extracting the archive whitelist in section 3, delete:

- `results/_spikes/babyjet-turbine-plan/phase3*-cascade/`
- `results/_spikes/babyjet-turbine-plan/phase3-validation/`
- `results/_spikes/babyjet-turbine-plan/aachen-benchmark/`
- rejected attempts and dry cases under
  `results/_spikes/babyjet-turbine-plan/babyjet-sliding-mesh*/`
- rejected attempts, dry cases, and generated assets under
  `results/_spikes/babyjet-turbine-plan/babyjet-sliding-remesh/`
- `babyjet-transient-gmsh/attempts/001-*` through `030-*`
- `babyjet-transient-gmsh/attempts/033-*` and `034-*`
- `babyjet-transient-gmsh/final/`
- `babyjet-transient-gmsh/_codex-*/`
- generated `*.svg.png` previews in the campaign root
- rejected LSRR case directories and `quality-attempts/`, except the
  explicitly retained HXT near-miss
- LSRR scratch caches, negative tests, final-audit scratch, and
  `__pycache__/`

This is the main 80–85 GB reclamation opportunity.

### 1.6 Original BabyJet raw exploratory CFD

After retaining its report, viewer, plots, manifest, operators, and summary
JSON, delete:

- `results/_spikes/babyjet-cfd-campaign/cases/`
- `results/_spikes/babyjet-cfd-campaign/attempts/`
- `results/_spikes/babyjet-cfd-campaign/all_inlet_streamlines.vtp`
- `results/_spikes/babyjet-cfd-campaign/streamtest.vtp`
- `results/_spikes/babyjet-cfd-campaign/generic-flowviz-check/`

Estimated recovery: about 1.6 GB.

## 2. Keep in the active project

### 2.1 BabyJet-T1 design and demonstration

Keep:

- `designs/babyjet-t1/`, excluding `.amended/` from the active view
- all BabyJet-T1 model source listed in section 1.2
- `results/build123d/babyjet-t1/gate_feedback.json`
- `results/build123d/babyjet-t1/handoff/`
- each part's `gate_feedback.json` and `handoff/`
- `results/build123d/babyjet-t1/report.html`
- `results/build123d/babyjet-t1/report.md`
- `results/build123d/babyjet-t1/simulate.json`
- `results/build123d/babyjet-t1/verify.json`
- `results/build123d/babyjet-t1/domains.json`
- `results/build123d/babyjet-t1/kinematics.json`
- `results/build123d/babyjet-t1/parts.json`

These establish the valid turbine CAD and steady demonstration. Preserve the
claim boundary: positive-power demonstration, not a validated prediction.

### 2.2 Durable CFD source and tests

Keep these new production modules and their tests:

- `src/opencad/sim/measurement.py`
  with `tests/test_sim_measurement.py`
- `src/opencad/sim/openfoam_viz.py`
  with `tests/test_sim_openfoam_viz.py`
- `src/opencad/sim/openfoam_sliding.py`
  with `tests/test_sim_openfoam_sliding.py`
- `src/opencad/sim/monitor.py`
  with `tests/test_sim_monitor.py` and its two small fixtures
- `src/opencad/sim/su2_boundary.py`
  with the related coverage in `tests/test_sim_su2.py`
- `tests/test_sim_openfoam_turbine.py`
- `tests/test_sim_openfoam_ambient.py`

Also keep the associated generic changes in:

- `src/opencad/sim/openfoam.py`
- `src/opencad/sim/flowviz.py`
- `src/opencad/sim/remote.py`
- `src/opencad/sim/cli.py`
- schemas, contracts, assembly simulation, reporting, and site publication
  code required by those capabilities

Why:

- turbine pressure/backpressure and signed power are reusable machine
  semantics;
- MRF-correct path tracing fixed a real frame bug;
- the sliding adapter passed a real native fixture, even though its mesh
  acceptance policy needs revision;
- watchdog and remote diagnostics address a demonstrated operational failure;
- the tests cover real reusable behavior rather than one mesh.

### 2.3 Holdout custody

Keep:

- `src/opencad/truth/policy.py::assert_holdout_access`
- its call from `src/opencad/truth/runner.py`
- the quarantine test in `tests/test_truth_policy.py`
- `cfd/holdout-registry.yaml`

This is live scorer-integrity protection, not campaign debris.

### 2.4 Retrospective and compact evidence

Keep:

- `cfd/babyjet-turbine-retrospective.md`
- `results/_spikes/babyjet-retrospective/evidence/`
- `results/_spikes/babyjet-turbine-plan/babyjet-t1-campaign-result.md`
- `results/_spikes/babyjet-turbine-plan/babyjet-t1-executive-educational-summary.md`
- the two final steady-ladder logs under `results/_logs/`

## 3. Archive outside the active path

Recommended destination:

`docs/archive/campaigns/2026-11-babyjet-turbine/`

The archive should contain compact manifests, reports, hashes, and selected
seed artifacts—not whole solver trees unless exact replay is explicitly
required.

### 3.1 Documentation archive

Move later:

- `docs/axjet-c2-development-freeze.json`
- `docs/axjet-c2-development-freeze-v2.json`

They have no live consumer and should be preserved together as historical
hash manifests.

Manual-review candidates for the same archive:

- `cfd/azure-capacity.yaml`
- `cfd/method-freeze.json`
- `cfd/cfd-priors.yaml` if UQ is removed

`method-freeze.json` currently says `"frozen": false` and hashes files that
this recommendation proposes removing. It should be regenerated as current
authority or archived as failed-freeze evidence; it should not remain
ambiguously current.

### 3.2 BabyJet raw CFD needed for the engineering band

Archive, rather than keep in the normal result path:

- `results/build123d/babyjet-t1/sim/turbine-smoke-laminar/nominal-level-*`
- `results/build123d/babyjet-t1/sim/turbine-smoke-laminar/study-nominal.json`

This 3.9+ GB set supports the 3.52–3.63 W band and unresolved 22% power GCI.

### 3.3 Native sliding fixture

Preserve a compact package from:

`results/_spikes/babyjet-turbine-plan/native-sliding-fixture/`

Keep its manifest, dictionaries, command log, final native metrics, and
result. Do not place the full 46 MB runtime case in `tests/fixtures/`.
Instead, add an opt-in native integration test that reconstructs or downloads
the fixture.

### 3.4 Near-miss mesh seeds

Archive:

- BabyJet sliding v13:
  - `babyjet-transient-gmsh/attempts/031-local-curvature-v13/`
  - `babyjet-transient-gmsh/attempts/032-local-curvature-v13-wrapper/`
  - the candidate under `runs/008-parent-native-snappy-v13/`
- LSRR HXT:
  - `lsrr-benchmark/cfd-order/sector-gmsh-06.msh`
  - `sector-gmsh-06.json`
  - `case-sector-gmsh-06/`
  - the small generator/check/report/source-lock files
- structured-mesher seeds:
  - `structured-mesher/000-architecture/`
  - `structured-mesher/097-ch-native-repeat/`
  - `structured-mesher/107-native-quality-sensitivity/`

Important: order 097 imports earlier order code recursively. Three isolated
folders preserve fixtures and lessons, but not exact generator replay. If
exact replay is a real OpenGrid requirement, archive the whole 4.3 GB
`structured-mesher/` tree outside the active repository. Otherwise extract a
self-contained fixture from 097/107 and delete the rest.

### 3.5 Accepted LSRR staging

Archive:

- `lsrr-benchmark/canonical/`
- accepted `entry-a` transcription/provenance
- accepted `entry-b` case, geometry, measurements, operators, provenance,
  reductions, source manifests, and verification
- `lsrr-benchmark/arbiter/`
- `lsrr-benchmark/cad-order/`
- `lsrr-benchmark/fluid-order/`
- `lsrr-benchmark/cfd-order/qualification-hold.md`

These are source/geometry staging, not validated CFD.

### 3.6 Original BabyJet

Archive the original `designs/babyjet/`, corresponding model source,
selected handoffs/reports, and compact CFD report/viewer. It is useful
history, but it is explicitly a fan-like predecessor, not the requested
turbine.

### 3.7 Revision history folders

Move out of the active browse path rather than delete:

- `designs/babyjet-t1/.amended/`
- `designs/babyjet/.amended/`
- `designs/axjet-c2/.amended/`

These are intentional pipeline revision records.

## 4. Documentation decluttering plan

The new top-level `docs/` files are not all trash. Several are live config
inputs, but they do not need to remain visually mixed together.

Recommended future structure:

```text
docs/
  validation-envelope.json
  validation-envelope.md
  cfd/
    axjet/
      cfd-calibration.yaml
      cfd-calibration-v2.yaml
      axjet-c2-rig-measurement.yaml
      axjet-c2-rig-measurement-v2.yaml
    priors/
      cfd-priors.yaml
  validation/
    validation-policy.yaml
    holdout-registry.yaml
    method-freeze.json
    shadow/
      ls-89.json
      rotor-37.json
      stage-35.json
  operations/
    azure-capacity.yaml
  archive/
    campaigns/
      2026-11-babyjet-turbine/
        axjet-freezes/
  notes/
    babyjet-turbine-retrospective.md
    babyjet-turbine-cleanup-recommendation.md
```

Do not perform this as blind filesystem moves. The following exact-path
consumers must change atomically:

- compressor-map/calibration code
- measurement identity code
- UQ, if retained
- truth policy
- site builder
- assembly report
- tests
- calibration log and method-freeze references

For the least disruptive cleanup now:

1. archive only the two unreferenced AXJET freeze manifests;
2. leave live configs at current paths until their owning source stacks are
   accepted or removed;
3. then perform one coordinated docs relocation with updated references.

## 5. Source and test pruning

### 5.1 Delete atomically

#### LS89 standalone compressible pilot

Delete:

- `src/opencad/sim/openfoam_compressible.py`
- `tests/test_openfoam_compressible.py`

Reason: hardcoded LS89 script, no production call site, mocked/fabricated
tests only.

#### AXJET preliminary throughflow screen

Delete:

- `src/opencad/sim/reduced/throughflow.py`
- `tests/test_reduced_throughflow.py`

Reason: no production import; tests embed AXJET-specific geometry/work and
do not adequately cover the module.

#### Unintegrated UQ framework

Delete:

- `src/opencad/sim/uq.py`
- `tests/test_sim_uq.py`

Also remove direct dependencies if no other consumer remains:

- `salib`
- `openturns`
- their now-unneeded transitive lock entries

Archive `cfd/cfd-priors.yaml`.

Reason: no production consumer, campaign-only fixtures, incomplete claims,
and heavy direct dependencies for an unused framework.

### 5.2 Keep, but change policy

Keep `openfoam_sliding.py` and its tests, but revise the zero-warning policy.
The adapter currently rejects `require_mesh_ok=False` and requires literal
`Mesh OK` before and after solving. The retrospective shows that this policy
repeated the campaign's central failure.

Replace the test that enforces unconditional `Mesh OK` with tiered behavior:

- Tier 0 exploratory: documented localized warnings allowed
- Tier 1 engineering: declared acceptance policy and sensitivity evidence
- Tier 2 validation: strict native qualification

### 5.3 Manual review as atomic feature stacks

#### Compressor map and calibration

Review together:

- `src/opencad/sim/calibration.py`
- `src/opencad/sim/compressor_map.py`
- their two direct test files
- their AXJET calibration/measurement YAML
- assembly, cycle, site, and sidecar integrations

This is integrated code, not safe piecemeal deletion. No current design
declares a compressor map, and defaults are AXJET-specific. Keep it only if
AXJET map delivery remains approved product scope.

#### Solver interchange

Review together:

- `src/opencad/sim/interchange.py`
- `tests/test_sim_interchange.py`
- `meshio` and `h5py`

The tests are reasonable, but there is no live production consumer.
OpenGrid may need it. If retained experimentally, move dependencies to an
optional group rather than every installation.

#### Shadow validation policy

Keep holdout custody. Review the offline shadow scorecard/freeze functions,
their tests, and static shadow snapshots as a single feature. Regenerate or
archive the current failed method freeze.

### 5.4 Tests that must remain

Do not delete these simply because BabyJet ended:

- `tests/test_sim_openfoam_turbine.py`
- `tests/test_sim_openfoam_ambient.py`
- `tests/test_sim_measurement.py`
- `tests/test_sim_openfoam_viz.py`
- `tests/test_sim_openfoam_sliding.py`
- `tests/test_sim_monitor.py`
- the two small monitor fixtures
- the generic additions to `test_sim_openfoam.py`, `test_sim_su2.py`,
  `test_sim_remote.py`, assembly tests, site tests, and validation sidecar
  tests when their production feature is retained

These tests cover reusable behavior and caught real defects.

### 5.5 Existing regression to fix

The targeted audit ran 403 test instances:

- 402 passed
- 1 failed

Failure:

`tests/test_sim_remote.py::test_study_parser_forwards_hosts_and_preserves_generic_dry_run`

`src/opencad/sim/cli.py` now requires dry-run adapters to return a status of
`dry-run` or `prepared`, while the prior generic contract accepted
`{"runs": []}`.

Do not delete this test to make the suite green. Restore compatibility or
formally change every adapter/protocol together.

## 6. Designs and duplicate source packets

Do not manually deduplicate:

- BabyJet-T1 sources repeated under the assembly and its three parts
- BabyJet sources repeated under the assembly and its three parts
- AXJET guide copies under the assembly and leaf parts

The copies are hash-identical because each leaf is a self-contained worker
bundle. Briefs reference relative `sources/...` paths and pin hashes. Manual
deletion would break provenance and replay.

Future deduplication should be a pipeline feature, not cleanup.

## 7. Manual-review areas outside BabyJet

Do not mix these into the BabyJet cleanup:

- current `axjet-c2` design/model/result changes
- deletion of tracked `parts/build123d/axjet-c2/main.py`
- tracked generated `results/build123d/ls-89/handoff/flow.html`
- large pre-existing SU2/Stage35/Rot37/U1 campaigns
- top-level `LICENSE` and `opengrid/`

AXJET is unfinished and has failing/missing parts. Decide whether to resume
or archive it as a separate review.

The OpenGrid files may be valuable product direction, but adding a top-level
license is a repository-level decision and should be reviewed explicitly.

## 8. Recommended execution order after approval

1. **Freeze a whitelist manifest.**
   Hash every KEEP and ARCHIVE item before deletion.
2. **Extract compact campaign seeds.**
   Make order 097/107 self-contained if OpenGrid needs them.
3. **Delete caches and rejected bulk.**
   This yields the largest disk recovery with least code risk.
4. **Prune the three isolated source/test pairs.**
   Update `pyproject.toml`, `uv.lock`, `ARCHITECTURE.md`, and imports
   atomically.
5. **Fix the existing remote dry-run regression.**
6. **Decide the three manual-review feature stacks.**
   Compressor map/calibration, interchange, and shadow policy.
7. **Reorganize `docs/` once.**
   Move live configs only with all path consumers updated.
8. **Run targeted tests, then the full non-engine/non-codex suite.**
9. **Rebuild the site and validation envelope.**
10. **Review AXJET and OpenGrid separately.**

## 9. Proposed approval choices

### Conservative cleanup

- Delete caches, worker scratch, and rejected result bulk.
- Archive selected evidence.
- Keep all source/tests for now.

Expected recovery: roughly 80–95 GB.

### Recommended cleanup

- Conservative cleanup.
- Remove the three isolated source/test pairs.
- Remove unused UQ dependencies.
- Archive stale freeze/capacity/prior documents.
- Keep all durable turbine/sliding/viewer/monitoring capability.

Expected recovery: similar disk savings plus a materially cleaner production
surface.

### Aggressive cleanup

- Recommended cleanup.
- Remove compressor-map/calibration and interchange stacks.
- Remove shadow scorecard/freeze support.

Do this only after explicit product-scope decisions; those stacks have live
integration or plausible OpenGrid value.

## Final recommendation

Approve the **recommended cleanup**, with two caveats:

1. extract self-contained order-097/order-107 fixtures before pruning the
   structured-mesher tree;
2. keep BabyJet-T1 and the generic CFD/sliding/visualization/monitoring
   source and tests.

The campaign failure does not make all of its code trash. It does make most
of its generated attempts, sealed micro-orders, caches, and failed mesh
trees safe to remove once the compact evidence whitelist is secured.
