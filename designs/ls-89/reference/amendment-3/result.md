## Result

Completed amendment 3: removed `cascadeRans.settings.transition_model`, restoring the local SU2 adapter's default fully turbulent k-omega SST. Retained `outlet_extension_mm: 50`, refinement `[1.0, 0.8, 0.64]`, and all other computational and physical contract values. Updated the active simulation/turbulence descriptions, marked amendment 2's LM choice as superseded history, and recorded the supplied convergence, conservation and endwall evidence under `open_questions`.

The revised assembly passes its required bundle critic. `checkpoint.yaml` is a byte-identical snapshot of the validated `assembly.yaml`, ready to restore to that path if needed. The caller can resume the assembly pipeline from this checked contract.

## Files changed

- `assembly.yaml`: only preexisting file changed; one setting removed plus consistent description and evidence updates.
- `reference/amendment-3/assembly-before.yaml`: original contract snapshot.
- `reference/amendment-3/checkpoint.yaml`: checked amended contract snapshot.
- `reference/amendment-3/preservation-before.json`: pre-change file hashes.
- `reference/amendment-3/preservation-checks.json`: semantic preservation, source hash and checkpoint results.
- `reference/amendment-3/assembly-check.log`: required critic output.
- `reference/amendment-3/construction-log.md`: correction rationale and completion record.
- `reference/amendment-3/result.md`: this report.

All changes are within `/Users/stdio/dev/opencad/designs/.staging-ls-89`. Part designs/intents, geometry, joints, source values, clearances, tolerances, envelope, observables, operating cases, solver controls and output definitions are preserved. All 15 other preexisting files are byte-identical.

## Verification

Commands ran from `/Users/stdio/dev/opencad` unless stated otherwise:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-ls-89 --name ls-89 > /Users/stdio/dev/opencad/designs/.staging-ls-89/reference/amendment-3/assembly-check.log 2>&1
```

Exit 0; expected `ok`, observed:

```text
ok: /Users/stdio/dev/opencad/designs/.staging-ls-89 (2 bodies, 1 joints, 0 transmissions, 1 simulations)
```

A one-off `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -` YAML/JSON/SHA-256 audit exited 0. It compared the original and revised contracts, allowing only the requested setting removal and accompanying description/open-question edits, and compared every preexisting staging file against its saved hash. `diff -u reference/amendment-3/assembly-before.yaml assembly.yaml` (from the staging directory) returned 1 as expected for the documented edits. Independent read-only review confirmed the exact text delta and SU2 default behavior in `src/opencad/sim/su2.py:724-732`.

| Check | Expected | Observed |
| --- | --- | --- |
| `cascadeRans.settings.transition_model` | Absent | Absent |
| Adapter defaults with setting absent | SST, transition none | SST, transition none (source inspection) |
| `outlet_extension_mm` | 50 mm | 50 mm |
| `refinement` | `[1.0, 0.8, 0.64]` | `[1.0, 0.8, 0.64]` |
| Other contract values | Unchanged | Equal to original |
| Existing open questions edited / added | 2 / 3 | 2 / 3 |
| Authoritative source hashes | All 3 match contract | All 3 match |
| Other preexisting files | All 15 unchanged | All 15 unchanged |
| Checkpoint | Identical to checked assembly | Byte-identical |

The reported Mach means, GCI values, mass imbalances and 3-D comparisons in `open_questions` are supplied evaluator evidence, not results measured during this amendment.

## Open questions

No unresolved contract-edit or bundle-check issues. No new CFD, CAD-placement, or full scored evaluation was run. Fully turbulent MUR235 heat-transfer resolution, achieved y+, current conservation, iterative/discretization uncertainty, and solver/quantity validation-envelope coverage remain for the evaluator. The supplied MUR43/MUR47 Mach-ladder evidence does not establish full scored acceptance.

Completed: 2026-10-27 14:19:55 UTC
