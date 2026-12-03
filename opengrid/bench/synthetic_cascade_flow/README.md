# Synthetic cascade native flow

A native-solver preflight on the cambered synthetic OpenGrid cascade ([fixture](../../cases/synthetic-cascade/camber-case.json): 0.1 m chord, 0.08 m pitch). It measures flow turning and total-pressure loss between the native inlet and outlet of a stationary, translationally periodic, laminar cascade at inlet Reynolds number 250, on up to three refinement levels, and computes OpenCAD's grid convergence index. The synthetic case has no truth score. [Method and controls](METHOD.md) · [SU2 Euler preflight](EULER.md) · [opencad CFD validation](../../../ARCHITECTURE.md#future-cfd-campaign)

Each run records the installed OpenGrid wheel's extension, the input deck and mesh hashes. Choose a fresh output directory per level; `case.py` refuses an existing one.

## OpenFOAM laminar arm

Run from the repository root with a Python environment that has the OpenGrid wheel installed (`$PY` below) and the pinned OpenFOAM 2412 image available locally.

```sh
B=opengrid/bench/synthetic_cascade_flow
"$PY" -IB "$B/stations.py" --controls
"$PY" -IB "$B/case.py" "$D" --factor 1
```

`stations.py --controls` checks the station reader on manufactured fields (uniform oblique flow gives zero turning and loss in either gauge; a signed backflow example distinguishes flux weighting). `case.py` stages the OpenFOAM case in `$D/case` for refinement factor 1, 1.25 or 1.5625. Run the native solver with one CPU, 2 GiB and a 75 s limit (100 s for the finer levels), for example with the Apple container runtime:

```sh
container run --rm -c 1 -m 2g --mount "type=bind,source=$(cd "$D/case" && pwd),target=/case" \
  opencfd/openfoam-default:2412@sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50 \
  bash -lc 'source /usr/lib/openfoam/openfoam2412/etc/bashrc; cd /case && timeout 75 bash -c "checkMesh -allGeometry -allTopology >log.checkMesh 2>&1 && grep -Fxq \"Mesh OK.\" log.checkMesh && simpleFoam >log.simpleFoam 2>&1"'
"$PY" -IB "$B/stations.py" "$D" > "$D/stations.json"
```

The solver writes its native mesh verdict and convergence log into the case. `stations.py` reads the disk fields and the solver's signed flux monitors and exits 0 when both pass. With all three levels staged and read, the grid convergence indices are:

```sh
.venv/bin/python -B "$B/ladder.py" "$D1" "$D1.25" "$D1.5625"
```

`ladder.py` requires the three factors in order, checks each level's staged inputs and native cell counts, and derives effective spacing ratios from the native 2-D cell counts.

## Matched SU2 laminar arm

`case.py --su2-laminar` also stages the matched incompressible SU2 case on the same grid. `euler.py run` executes it in the local `opencad/su2:8.5.0` image at its pinned digest (one CPU, 2 GiB, a short configuration check, then at most 180 s), and `laminar.py` reads the result:

```sh
.venv/bin/python -IB "$B/case.py" "$D" --factor 1 --su2-laminar
.venv/bin/python -B "$B/euler.py" run "$D/su2"
.venv/bin/python -B "$B/laminar.py" "$D/su2"
```

`laminar.py` checks successful native completion, all three residuals, station totals integrated independently from the volume, and that the inlet/outlet mass imbalance stays within 0.20% over the last 50 consecutive updates (`MASS_TOLERANCE`, `WINDOW`); it exits 1 when the balance fails. `--window-at UPDATE` evaluates the 50-update window starting at another update. For the SU2 grid convergence indices, pass the three staging roots in coarse-to-fine order:

```sh
.venv/bin/python -B "$B/ladder.py" --su2-laminar "$D1" "$D1.25" "$D1.5625"
```

The command verifies each staged input and native cell count, checks that the wheel, solver image and settings agree across levels, and recomputes terminal stations from all three saved fields. This engineering check is separate from the published benchmark roster.
