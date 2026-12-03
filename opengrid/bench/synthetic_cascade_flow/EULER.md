# Synthetic cascade SU2 Euler preflight

Generate the published analytic cambered section and its SU2-profile mesh at refinement factor 1 with the installed OpenGrid wheel, run SU2 Euler on it, and read signed turning and compressible stagnation-pressure loss. Run from the repository root. Set `WHEEL_PY` to the Python executable of the environment with the OpenGrid wheel installed and `EULER_CASE` to a fresh directory.

```sh
B=opengrid/bench/synthetic_cascade_flow
"$WHEEL_PY" -I "$B/euler.py" controls
"$WHEEL_PY" -I "$B/euler.py" stage "$EULER_CASE" opengrid/cases/synthetic-cascade
.venv/bin/python "$B/euler.py" run "$EULER_CASE"
.venv/bin/python "$B/euler.py" read "$EULER_CASE"
```

`controls` checks the station reader on manufactured states. `run` verifies the local `opencad/su2:8.5.0` image digest, runs a short configuration check, and limits the Euler calculation to one CPU, 2 GiB, 180 s and 4,000 updates; it refuses a case that already holds native outputs. The case supplies axial inflow at 101,325 Pa total pressure and 300 K total temperature, an exit static pressure of 98,538.2284 Pa, and an 80 mm pitch with native translational periodicity; the reference Mach number is 0.20. `read` reports signed outward mass flux, turning (outlet angle minus inlet angle), and loss as inlet minus outlet flux-weighted stagnation pressure divided by the fixed reference dynamic pressure of 2,759.0704 Pa, with the source hashes of the mesh, deck and native outputs.

A result is a single-grid preflight. Before a mesh-convergence claim, confirm that the solution has settled: check the density residual and the loss history over a long trailing window, since a short window can look stable while the loss still changes sign.
