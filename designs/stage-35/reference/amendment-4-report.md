## Result

Amendment 4 is complete as a validated assembly-contract checkpoint for the orchestrator to republish. `stageRans.settings.hub_leakage` is the requested JSON string `{"mass_flow_kgs": 0.0505, "gap_mm": 0.75, "density_kgm3": 1.02}`, and `ramp_iterations` is 3000.

The simulation description identifies leakage into rotor row 1 only, radial injection with disk swirl, first-row inlet accounting for stage mass flows and target searches, and leak-inclusive rotor balance. It explicitly supersedes the historical outlet-flux wording on `massFlowChoke`, retaining its output declaration. Interface conservation now explicitly relates rotor outlet to stator inlet.

Four appended `open_questions` entries record each setting change, the supplied construction/literature and convergence evidence, the description/accounting clarification, and outstanding verification. SST, all other settings, the refinement ladder `[1.0, 0.8, 0.64]`, cases, outputs and geometry remain unchanged.

## Files changed

- `assembly.yaml`: two analysis settings, simulation description and four appended Amendment 4 records.
- `reference/amendment-4-report.md`: this report.

No part design, supplied source, backend code or file outside the staging directory was edited.

## Verification

Commands ran from `/Users/stdio/dev/opencad`:

- `date -u +%H:%M:%S` immediately before the assembly check returned `17:38:23` UTC, before the `18:00:35` UTC deadline.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-stage-35 --name stage-35` returned exit 0 and printed `ok: /Users/stdio/dev/opencad/designs/.staging-stage-35 (6 bodies, 5 joints, 0 transmissions, 1 simulations)`.
- `.venv/bin/python -B -` parsed the original and amended YAML and captured SHA256 hashes. Comparison in the orchestration tool found exactly two changed settings, the changed simulation description and four appended questions. All 22 existing questions and all 15 other preexisting files were preserved, including all 11 supplied sources, `brief.md` and the three earlier amendment reports.
- `.venv/bin/python -B -` loaded the amended contract through `opencad.contract.load_assembly` and parsed `stageRans` leakage through the actual `opencad.sim.su2.hub_leakage` function. Results are below; no geometry or CFD solve was run.

| Check | Observed | Expected |
| --- | --- | --- |
| `hub_leakage` setting type | String containing a JSON object | JSON object in a string |
| Leak mass flow | 0.0505 kg/s | 0.0505 kg/s |
| Gap width | 0.75 mm | 0.75 mm |
| Density | 1.02 kg/m³ | 1.02 kg/m³ |
| Default row / swirl | 1 / 1.0 | 1 / 1.0 |
| Parsed strip end before geometry resolution | `z_mm: None` | No explicit override; infer from rotating hub |
| Rotation ramp | 3000 iterations | 3000 iterations |
| Refinement | `[1.0, 0.8, 0.64]` | Unchanged |
| Turbulence description and other settings | SST; unchanged | Unchanged |
| Supplied source hashes | 11 of 11 unchanged | 11 of 11 unchanged |
| Bundle validation | `ok`, exit 0 | `ok`, exit 0 |

Evaluator-supplied evidence, not measurements from this amendment:

| Quantity | Supplied result | Interpretation |
| --- | --- | --- |
| Leakage basis | 0.25% of 20.19 kg/s = 0.050475 kg/s | Rounds to requested 0.0505 kg/s |
| Level-1 choke rotor health | Maximum density 2.66 kg/m³; minimum static temperature 146 K | Reported converged and clean |
| Level-1 choke stator health | Maximum density 1.72 kg/m³; minimum static temperature 252 K | Reported converged and clean |
| Level-1.5 second-order choke | Diverged within 80 iterations at every tested CFL | Coarser than the retained ladder; excluded |
| Rotation ramp evidence | Rotor-37 coarse choke failed with 1000 and converged with 3000; supplied stage runs used 3000 | Supports the requested numerical treatment |

## Open questions

- The successful assembly check establishes contract/bundle validity, not a new assembly rebuild, boundary-coverage result or CFD result. The orchestrator must republish and continue evaluation.
- Actual strip geometry and injection, rotor-only leakage, first-row inlet reporting/target searches and leak-inclusive balance still require verification in the stage run. The parser check confirms settings and defaults only.
- Full-ladder convergence, all-case conservation, gap resolution, y+, GCI and solver/quantity validation-envelope coverage remain unverified. Supplied single-level evidence supersedes the older statement that no CFD has run, but does not establish a completed study or resolved performance predictions.
