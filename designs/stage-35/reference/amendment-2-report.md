## Result

Amendment 2 is complete as a validated contract checkpoint for the orchestrator to republish. All five physical-wall touching selectors (`rotor`, `stator`, `hubFront`, `hubRear`, `casing`) now use `tolerance: 0.05` mm instead of `0.005` mm.

Three appended `open_questions` entries record the change, the supplied evaluator evidence, and the remaining geometry verification. They explicitly supersede Amendment 1's instruction to preserve the former touching tolerance and update its pending fluid-agreement status. Historical notes remain intact.

All other contract fields are unchanged, including stageRans inputs and settings, source values, part specifications and intents, joint frames and offsets, clearances, envelope, observables, acceptance thresholds, and inlet/outlet plane tolerances.

## Files changed

- `assembly.yaml`
- `reference/amendment-2-report.md` — this report.

No part design, CAD source, supplied asset, or file outside the staging directory was edited.

## Verification

Commands ran from `/Users/stdio/dev/opencad`:

- `date -u +%H:%M:%S` before the validation step: `20:22:09` UTC, before the `20:44:24` UTC deadline.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-stage-35 --name stage-35` — exit 0; output: `ok: /Users/stdio/dev/opencad/designs/.staging-stage-35 (6 bodies, 5 joints, 0 transmissions, 1 simulations)`.
- `.venv/bin/python -B -` — read-only PyYAML and SHA256 snapshots before and after the amendment, compared in the orchestration tool. Exactly five boundary-tolerance values changed from `0.005` to `0.05`; three evidence notes were appended; every other parsed contract field and all 11 source-file hashes were identical. The existing brief and Amendment 1 report were also unchanged.

| Check | Observed | Expected |
| --- | --- | --- |
| Touching selectors | 5 of 5 at 0.05 mm | 5 of 5 at 0.05 mm |
| Inlet/outlet plane tolerances | Both 0.01 mm | Unchanged at 0.01 mm |
| Entire simulations subtree | Identical to pre-edit contract | Unchanged |
| Supplied source hashes | 11 of 11 unchanged | 11 of 11 unchanged |
| Bundle validation | `ok`, exit 0 | `ok`, exit 0 |

Evaluator-supplied measurements below were not independently remeasured in this contract-only task:

| Quantity | Supplied measurement | Comparison |
| --- | ---: | --- |
| Rotor face 385 sample deviation | 0.0084 mm | Below 0.05 mm |
| Stator face 65 sample deviation | 0.0174 mm | Below 0.05 mm; tolerance is approximately 2.87 times this deviation |
| Air/derived-region Hausdorff distance | 0.023 mm | Below 0.05 mm |
| Rotor faces to nearest other body (casing) | 0.377 mm | Greater than twice the new tolerance, 0.10 mm |
| Stator faces to nearest other body (rear hub) | 0.756 mm | Greater than twice the new tolerance, 0.10 mm |
| Sealed annularFlow volume | 10,530,996.67 mm3 | Expected 10,530,996.682339 mm3; existing 1% allowance unchanged |
| Boundary coverage before amendment | 21 unlabelled faces, 0 conflicts | Required after rerun: 0 unlabelled faces, 0 conflicts, all seven labels nonempty |

The evaluator also reports air/derived-region volume difference `1.2e-10`. The supplied evidence confirms Amendment 1's fluid-region correction and identifies the former 0.005 mm touching tolerance as smaller than the observed B-spline projection deviations.

## Open questions

- Rerun the domains evaluator after publishing this amendment to establish `boundaries_complete` with all seven labels nonempty, zero unassigned faces and zero conflicts. The successful assembly check validates the bundle and contract; it does not execute geometry/domain gates.
- No assembly rebuild, new CAD export, meshing or CFD solve was run. Existing CFD resolution, conservation, convergence and validation questions remain as recorded in the contract. Stage simulation inputs and settings remain unchanged.
