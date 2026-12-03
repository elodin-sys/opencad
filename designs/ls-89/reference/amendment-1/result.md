## Result

Completed amendment 1 in `assembly.yaml`. The required assembly critic prints `ok` with two bodies, one joint and one simulation, without warnings.

- `cascadeRans.refinement` is `[1.0, 0.8, 0.64]`, three global levels within the adapter's tested range. Wall, passage, edge and inlet spacings all refine by 0.8 at each step; the growth ratio scales by the level factor's power.
- The `passage` construction is the box x = -55..53, y = -60..20, z = 0..100 mm minus the unchanged vane once. Caps, selectors, envelope, seed and inferred enclosure parameters agree with that construction. The resulting validation enclosure contains the full vane and derives as one sealed fluid solid. SU2 independently generates its physical periodic passage at the unchanged 57.5 mm pitch; the enclosure's 80 mm width does not set solver periodicity.
- Expected fluid volume is 803030.390840501 mm3. Besides changing the enclosure, this corrects the old draft's underintegrated vane volume: OpenCascade's default non-adaptive overload gives 44259.000902318 mm3, whereas the evaluator's adaptive integration consistently gives 60969.609159499 mm3.
- Each amendment and its evidence is recorded under `open_questions`. All source hashes, stated parameters, operating conditions, part designs/intents, purchased vane, joint frames, observable definitions, simulation settings/inputs and acceptance tolerances are preserved.

## Files changed

- `assembly.yaml`: revised contract.
- `reference/amendment-1/checkpoint.yaml`: identical, schema-valid checkpoint of the revised contract.
- `reference/amendment-1/result.md`, `construction-log.md`, `metrics.json`, `done`: worker report and completion records.
- `reference/amendment-1/assembly-before.yaml`: original contract retained for comparison.
- `reference/amendment-1/preservation-checks.json`, `volume-investigation.json`, `domain-check.json`, `assembly-check.log`: verification evidence.
- `reference/amendment-1/domain-check/boundaries/passage.stl`: boundary patch output from the native evaluator check; no production geometry source was changed.

The source packet, CSV, STEP, original brief and all files outside the staged bundle were left unchanged.

## Verification

Commands were run from `/Users/stdio/dev/opencad` using its `.venv/bin/python`; UTC time was checked before geometry/check steps.

```sh
.venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-ls-89 --name ls-89
```

Result: exit 0, `ok: /Users/stdio/dev/opencad/designs/.staging-ls-89 (2 bodies, 1 joints, 0 transmissions, 1 simulations)`, no warnings. Repeated after correcting the volume and after writing the report/checkpoint.

Additional inline Python commands used the repository's existing APIs: `load_assembly`, `brep.read_step`, `brep.volume_props`, `domains.derive_fluid`, `domains.boundaries`, `BRepCheck_Analyzer` and `BRepGProp.VolumeProperties_s`. The domain derivation was repeated with `fluid_body` supplied to exercise the evaluator's cap/plug branch. These checks operate on the contract and original STEP; they do not rebuild the production assembly.

| Check | Measured | Expected |
|---|---:|---:|
| Source vane volume, adaptive eps 1e-7 | 60969.60915949932 mm3 | Stable across adaptive eps 1e-5..1e-11 |
| Adaptive volume spread | Less than 2e-10 mm3 | Numerical agreement |
| Fluid volume | 803030.3908405026 mm3 | 803030.390840501 mm3 |
| Absolute fluid-volume error | 1.6298e-9 mm3 | At most 80.3030390841 mm3, unchanged relative tolerance 1e-4 |
| Fluid connected pieces | 1 | 1 |
| Fluid validity / sealed | true / true | true / true |
| Leakage destinations | none | none |
| Boundary labels | 7, all populated | 7 |
| Unassigned / conflicting faces | 0 / 0 | 0 / 0 |
| Vane lateral clearance | 7.65591884696 / 10.0619969083 mm | Positive on both sides |
| Seed minimum cap distance | 25 mm | At least 1 mm |
| Preservation checks | All 19 pass | All pass |
| Checkpoint | Identical to assembly.yaml; loads successfully | Valid revised contract |

An initial verification assertion used a tighter tolerance than the contract and rejected the kernel's 1e-7 mm span-bound padding; the check was corrected to use the unchanged 0.05 mm envelope tolerance. No source geometry or acceptance tolerance changed.

## Open questions

- The parent orchestrator must rebuild the assembly from the revised contract and rerun its normal domains gate. Agreement against the newly exported production `passage` STEP, including the 0.1 mm Hausdorff limit, has not been measured in this contract-only task. The native derivation check establishes constructibility, sealing, connectivity, volume and boundary coverage, not a published assembly pass.
- No CFD was launched. The supplied evaluator evidence establishes successful MUR43/MUR47 runs on the selected ladder and resolved MUR43 grid convergence. Resolved MUR47 uncertainty, MUR235 convergence/heat transfer, achieved y+, conservation and validation-envelope coverage remain for normal simulation evaluation.
- The original `brief.md` remains the pre-amendment draft. Its oblique enclosure, old volume and old mesh ladder are superseded by `assembly.yaml`, as recorded in the revised contract.
