# Reproduce the LS-89 surface-curve resolution failure

Two meshes can have the same mean value even when their curves disagree at individual points. This experiment exercises the SU2 adapter's historical surface average, its mesh-resolution check, and the ordinary OpenCAD series scorer on a curve with a known exact answer. The candidate repeats the same mesh check at each physical station and retains the original mean and iteration checks. [SU2 adapter](../../../../src/opencad/sim/su2.py) · [Mesh study and prediction](../../../../src/opencad/sim/__init__.py) · [Series scorer](../../../../src/opencad/truth/performance.py)

Run from the OpenCAD checkout using Python 3.12 and NumPy 2 or newer. The experiment generates its two small reference CSVs in a temporary directory beside the script and removes them on exit. It runs entirely on the CPU using the checked-out Python sources.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/curve_resolution/reproduce.py
```

The command prints JSON and exits zero when the historical failure, candidate behavior and controls reproduce. Read `experiment.cancelling` for the failing example, `experiment.small`, `constant` and `uniform` for the three controls, and `invalid_mesh_controls` for malformed ladders. Each case includes the mean on every mesh, the maximum finest-grid error, the estimated uncertainty and both scoring verdicts.

The exact curve is 1. The manufactured curves add an error of A·h²·cos(2πx) on three meshes with relative spacings 1, ½ and ¼. With amplitude A = 0.8, all three arc-length means are 1. The historical method reports zero numerical uncertainty, even though the finest curve misses the declared 0.02 error limit at 47 of 65 stations. The maximum error is 0.05. Sampling all 65 stations gives an RMS z-score of 17.813 and a **FAIL**. Sampling just the two zero crossings gives 0 and a **PASS** on the same curve. [Fixed criteria](criteria.json)

The isolated candidate estimates a maximum pointwise uncertainty of 0.0625, flags 51 stations and yields **INCOMPLETE** on both reference samplings. Its 51 flags use estimated uncertainty relative to the finest value at each station. The 47 known misses use actual error against the analytic value of 1. Both methods pass the small-error and constant controls and withhold a verdict for a uniform, noncancelling bias. The candidate rejects reversed mesh order, incomplete spatial coverage and duplicate coordinates. The experiment measures a defect in judging mesh resolution. The physical LS-89 comparison remains a separate question. [Candidate](series_resolution.py) · [In-memory adapter change](su2-overlay.patch)

The runner checks source hashes for the actual SU2 row and output code, the study, the scorer, the criteria and the candidate. It starts at an already sampled surface profile and ends at the scorer. An isolated replay used this fixture and five OpenCAD source files from Git revision `6263549d5830`. It reproduced the same observations in a clean directory containing neither Git metadata nor the historical results. Three fresh Python processes on the development Mac took 0.101–0.120 seconds each with NumPy 2.5.4. A changed copy of the original mean calculation was rejected. [Runner](reproduce.py)

When the live adapter has changed, the runner loads the original output block from the hash-checked portable fixture. This keeps the historical comparison reproducible in a fresh checkout. [Original output block](historical-output.txt)
