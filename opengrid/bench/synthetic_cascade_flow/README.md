# Synthetic cascade native flow

The cambered synthetic OpenGrid fixture has a 0.1 m chord and a pitch of 0.08 m. This preflight measures turning and total-pressure loss between the native inlet and outlet of a stationary, periodic, laminar cascade at inlet Reynolds number 250. It uses OpenFOAM 2412, one CPU and the OpenGrid wheel installed in the selected Python environment. Each run records the wheel extension, input deck and mesh hashes. [Method and controls](METHOD.md)

Run from the repository root. Choose a fresh output directory. The following commands use the same bounded container harness used for the original M4 native checks. The image must already be installed.

```sh
B=opengrid/bench/synthetic_cascade_flow
D=results/_spikes/opengrid/_recovery-review/synthetic-flow-example/f1
P=results/_spikes/opengrid/_recovery-review/m10-release-candidate/hub-wheel-native-20261130/env/bin/python
R=results/_spikes/opengrid/035-m4-solver-round-trips/scripts/crun.py

"$P" -IB "$B/stations.py" --controls
"$P" -IB "$B/case.py" "$D" --factor 1
"$P" -IB "$R" openfoam --case "$D/case" --log "$D/returned" --timeout-s 75 --cpus 1 --memory 2g -- \
  'source /usr/lib/openfoam/openfoam2412/etc/bashrc; cd /case && checkMesh -allGeometry -allTopology >log.checkMesh 2>&1 && grep -Fxq "Mesh OK." log.checkMesh && simpleFoam >log.simpleFoam 2>&1'
"$P" -IB "$B/stations.py" "$D" > "$D/stations.json"
```

On a fresh checkout, use `case.py` with the installed OpenGrid package, mount the resulting `case` at `/case`, and run the same guest command with a 75 s timeout in the pinned [OpenFOAM image](../../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/hub-wheel-native-20261130/input.json). For example, on a host with the local Apple container runtime, the native command for an already staged coarse case is:

```sh
container run --rm -c 1 -m 2g --mount "type=bind,source=$(cd "$D/case" && pwd),target=/case" \
  opencfd/openfoam-default:2412@sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50 \
  bash -lc 'source /usr/lib/openfoam/openfoam2412/etc/bashrc; cd /case && timeout 75 bash -c "checkMesh -allGeometry -allTopology >log.checkMesh 2>&1 && grep -Fxq \"Mesh OK.\" log.checkMesh && simpleFoam >log.simpleFoam 2>&1"'
```

The solver writes its native mesh verdict and convergence log into that directory. `stations.py` reads the disk fields and the solver's matching signed flux monitors. Its exit code is zero when both pass.

For the qualified 1.25 and 1.5625 refinements, change the output directory and factor, allow 100 s per run, and follow the staged decisions in the method. With the retained three input manifests, native harness receipts and station readbacks, the following command recalculates the ordinary OpenCAD grid convergence indices. OpenCAD uses the native 2-D cell counts to obtain the effective mesh spacing ratios.

```sh
BASE=results/_spikes/opengrid/_recovery-review/synthetic-cascade-flow
.venv/bin/python -B "$B/ladder.py" "$BASE/f1" "$BASE/f1.25" "$BASE/f1.5625"
```

The complementary SU2 Euler preflight records signed turning and compressible stagnation-pressure loss on one grid. [Euler replay and observed endpoint](EULER.md)

The synthetic case has no truth score. Its published T‑1 target also calls for SU2, inviscid flow and comparing translated and large-radius rotational solutions. [OpenGrid targets](../../GUIDE.md#72-targets)

## Matched SU2 laminar comparison

For the same 13,984-cell coarse mesh and Re = 250 boundary conditions, the original SU2 run reached its −6 residual cutoff at update 164 with a 0.6201% inlet/outlet mass mismatch. With only the cutoff tightened to −9, SU2 reproduced every original row and finished at update 546. The absolute mass mismatch was 0.000247% against the original 0.20% tolerance. Turning was 25.42685° and the loss coefficient was 0.829090. The independent OpenFOAM values were 25.32268° and 0.820723. These are single-grid results. [Original endpoint](../../../results/_spikes/opengrid/_recovery-review/synthetic-cascade-cross-solver/RESULT.md) · [Settling test and discrete-flux calculation](../../../results/_spikes/opengrid/_recovery-review/synthetic-cascade-cross-solver/settling-control/RESULT.md)

To reproduce the settled SU2 history on a fresh mesh, use the ordinary OpenCAD environment with OpenGrid installed and the same cached SU2 image as above. The first command also stages the matched OpenFOAM case for its native solver.

```sh
B=opengrid/bench/synthetic_cascade_flow
D=results/_spikes/opengrid/synthetic-laminar-example
.venv/bin/python -IB "$B/case.py" "$D" --factor 1 --su2-laminar
.venv/bin/python -B "$B/euler.py" run "$D/su2"
.venv/bin/python -B "$B/laminar.py" "$D/su2"
```

The laminar reader checks successful native completion, all three residuals, station totals integrated independently from the volume, and the last 50 consecutive updates against the 0.20% tolerance. Update 160 briefly crossed the mass threshold with two consecutive passing rows. The window beginning at update 289 held through the end. Use `laminar.py "$D/su2" --window-at 160` to replay the hold and `--window-at 338` to replay the first full 50-row window in the final passing stretch. This engineering check runs separately from the published benchmark release roster.

Once all three runs have finished, pass their ordinary staging directories in coarse-to-fine order. To replay the archived comparison, set `BASE` to the evidence directory in the checkout that holds the raw returns.

```sh
BASE=results/_spikes/opengrid/_recovery-review/synthetic-cascade-cross-solver
.venv/bin/python -B "$B/ladder.py" --su2-laminar \
  "$BASE/settling-control/ordinary" \
  "$BASE/settled-grid-check/f1.25" "$BASE/settled-grid-check/f1.5625"
```

The command verifies each staged input and native mesh cell count, checks that the wheel, solver image and settings agree across grids, and recomputes terminal stations from all three saved fields. Turning fell from 25.42685° to 25.40241° to 25.38187°. The loss coefficient fell from 0.829090 to 0.825758 to 0.823667. The finest-grid convergence indices were 0.577% for turning and 0.589% for loss on this translational, laminar cascade.

To reproduce a genuine refusal, run `laminar.py "$BASE/case"`. The original native solver reported convergence at update 164, but the signed mass mismatch was +0.6201% and the reader exits with status 1.
