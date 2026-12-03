## Result

Amendment 1 is complete as a contract change. `assembly.yaml` is the validated checkpoint for the orchestrator to republish and rebuild.

- `stageRans.settings.shroud_bodies` includes both `casing` and `stator`.
- `air` must be one sealed solid identical to the seeded `annularFlow`, using the fused physical-body union as the subtraction tool and only the inlet/outlet caps. Expected assembly solid count is six: five physical solids plus air.
- Removed the two internal-interface selectors from the exterior air boundaries. SU2 retains the numerical interface through `interfaces_mm: [43.5]` and generates `mixout1`/`mixin2`.
- Retained the inlet/outlet selectors and all five physical-wall touching selectors with their original tolerances. Exterior ownership seams must prevent a face from spanning different physical owners. No catch-all boundary or relaxed acceptance threshold was added.
- Recorded each change and the evaluator evidence under `open_questions`, including that the amended contract supersedes the historical two-cell instructions in `brief.md`.

## Files changed

- `assembly.yaml`
- `reference/amendment-1-report.md` — this report.

No part source, part design, source asset, or file outside the staging directory was edited.

## Verification

Commands ran from `/Users/stdio/dev/opencad` unless noted:

- `date -u +%H:%M:%S` before validation steps; final adapter check started at 14:48:25 UTC, before the 15:09:36 UTC deadline.
- `.venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-stage-35 --name stage-35` — baseline passed.
- `.venv/bin/python -B -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-stage-35 --name stage-35` — amended contract passed, exit 0: `ok: /Users/stdio/dev/opencad/designs/.staging-stage-35 (6 bodies, 5 joints, 0 transmissions, 1 simulations)`.
- `.venv/bin/python -B -` with a read-only YAML comparison and SHA256 audit — passed. All five physical-part specifications, all source parameter values/formulas/tolerances, joints, envelope, clearances, operating cases, observables, simulation inputs, and 11 source hashes match the published contract. Only the intended contract fields and explanatory text changed.
- `.venv/bin/python -B -` calling the installed `opencad.sim.su2._names`, `stage_interfaces`, and `zone_markers` — passed: rows parse as `['rotor', 'stator']`, shrouds as `['casing', 'stator']`, configured interface as `[43.5]` mm, and generated interface markers as `['mixout1', 'mixin2']`.
- `diff -u /Users/stdio/dev/opencad/designs/stage-35/assembly.yaml assembly.yaml` from the staging directory — reviewed intended changes; exit 1 means the amended file differs.

Evaluator-supplied attempt 1 measurements, not newly measured geometry:

| Quantity | Reported | Contract / expected |
| --- | ---: | ---: |
| Rotor blades | 36 | 36 |
| Rotor radial tip gap | 0.400 mm | 0.400 mm |
| Stator vanes with casing and stator shrouds | 46 | 46 |
| Stator radial hub gap | 0.762 mm | 0.762 mm |
| Derived annularFlow volume | 10,530,996.669 mm3 | 10,530,996.682339 mm3, unchanged 1% allowance |

The reported volume differs by -0.013339 mm3, or 1.267e-9 relative. Sealing and this volume agreement did not establish source-air surface agreement or boundary coverage.

## Open questions

- The orchestrator must rebuild the assembly-derived air body and rerun the geometry/domain gates. This contract-only task did not modify or export CAD, run a domain stage, mesh, or solve CFD.
- Verify one exported air solid, source/derived surface agreement, preserved clearances, nonempty boundary labels, zero unassigned faces, zero conflicts, and no fixed-wall labels on the rotating ring or blades. The supplied face IDs describe the old topology and cannot be reused after rebuilding.
- The supplied geometry inspection reports a 43.54 mm mixing plane. The configured adapter path was verified to return 43.5 mm; both lie within the source blade gap. Confirm the actual plane in the next stage run without moving the physical parts.
- Existing CFD resolution, conservation, convergence, validation-envelope, and measurement-reduction questions remain as recorded in the contract.
