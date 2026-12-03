## Result

Amendment 3 is complete as a validated assembly-contract checkpoint for the orchestrator to republish. The `rotor` and `stator` touching-selector tolerances are now 0.15 mm, increased from 0.05 mm. `hubFront`, `hubRear` and `casing` remain at 0.05 mm; inlet/outlet remain at 0.01 mm.

Four appended `open_questions` entries record each change and its supplied evaluator evidence, the tolerance margin, preserved scope and pending geometry verification. They explicitly supersede Amendment 2 for rotor/stator while retaining historical evidence. Every other contract field, including the entire stage simulation configuration, remains unchanged.

## Files changed

- `assembly.yaml`: two tolerance values and four appended Amendment 3 records.
- `reference/amendment-3-report.md`: this report.

No part design, CAD source, supplied asset or file outside the staging directory was edited.

## Verification

Commands ran from `/Users/stdio/dev/opencad`:

- `date -u +%H:%M:%S` before the assembly check returned `00:18:09` UTC, before the `00:39:40` UTC deadline.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-stage-35 --name stage-35` returned exit 0 and printed `ok: /Users/stdio/dev/opencad/designs/.staging-stage-35 (6 bodies, 5 joints, 0 transmissions, 1 simulations)`.
- `.venv/bin/python -B -` captured read-only file contents, parsed YAML and SHA256 hashes before/after. Comparison in the orchestration tool verified exact preservation of the original assembly text except the two tolerance replacements and four appended notes. All 14 other preexisting files were unchanged, including all 11 supplied sources, `brief.md` and both earlier amendment reports.
- An independent read-only review confirmed the requested boundary scope, fidelity of the final evidence notes and that the bundle check does not execute geometry or simulation stages.

| Check | Observed | Expected |
| --- | --- | --- |
| Rotor/stator touching tolerances | Both 0.15 mm | Both 0.15 mm |
| HubFront/hubRear/casing touching tolerances | All 0.05 mm | Unchanged at 0.05 mm |
| Inlet/outlet plane tolerances | Both 0.01 mm | Unchanged at 0.01 mm |
| Other contract text, including stageRans | Unchanged | Unchanged |
| Supplied source hashes | 11 of 11 unchanged | 11 of 11 unchanged |
| Bundle validation | `ok`, exit 0 | `ok`, exit 0 |

The following are evaluator-supplied measurements, not new geometry measurements from this amendment:

| Quantity | Supplied measurement | Comparison |
| --- | ---: | --- |
| Dense rotor trailing-edge deviation | Up to 0.080 mm | Below 0.15 mm |
| Dense stator trailing-edge deviation | Up to 0.097 mm | Below 0.15 mm; allowance is approximately 1.55 times this value |
| Maxima across all rotor/stator faces | 0.075 / 0.096 mm | Below 0.15 mm |
| HubFront/hubRear/casing deviation | 0.000 mm | Existing 0.05 mm retained |
| Relevant rotor-tip gap to another body | 0.377 mm | Exceeds twice the new tolerance, 0.30 mm |
| Relevant stator-hub gap to another body | 0.756 mm | Exceeds twice the new tolerance, 0.30 mm |
| Unlabelled air faces after Amendment 2 | 424, 452, 454 | Required after rerun: zero |

## Open questions

- After republishing, rerun the domains evaluator to establish all seven labels nonempty, zero unassigned air faces and zero multiply labelled faces. The successful assembly check validates the contract and bundle, not these geometry outcomes.
- No assembly rebuild, new CAD export, dense surface remeasurement, meshing or CFD solve was run. Existing CFD resolution, conservation, convergence and validation questions remain as recorded in the contract; stage simulation inputs and settings are unchanged.
