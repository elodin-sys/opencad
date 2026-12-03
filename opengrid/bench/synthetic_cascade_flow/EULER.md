# Synthetic cascade SU2 Euler preflight

From the repository root, use the installed OpenGrid candidate to generate the published analytic cambered section and its SU2-profile mesh at refinement factor 1. The OpenCAD environment supplies the existing local solver runtime. Set `WHEEL_PY` to the Python executable from the installed-wheel environment and `EULER_CASE` to a fresh scratch directory for the case.

```sh
B=opengrid/bench/synthetic_cascade_flow
"$WHEEL_PY" -I "$B/euler.py" controls
"$WHEEL_PY" -I "$B/euler.py" stage "$EULER_CASE" opengrid/cases/synthetic-cascade
.venv/bin/python "$B/euler.py" run "$EULER_CASE"
.venv/bin/python "$B/euler.py" read "$EULER_CASE"
```

The local launcher checks the original image digest, runs a short configuration check, and limits the Euler calculation to one CPU, 2 GiB, 180 s and 4,000 updates. The case supplies axial inflow at 101325 Pa total pressure and 300 K total temperature, an exit static pressure of 98538.2284 Pa, and an 80 mm pitch with native translational periodicity. The reference Mach number is 0.20. The output uses signed outward mass flux, outlet angle minus inlet angle, and inlet minus outlet flux-weighted stagnation pressure divided by the fixed reference dynamic pressure of 2759.0704 Pa.

The original factor-one run reached its iteration limit. Its endpoint turning was −14.96194° and its normalized loss was −0.001596. The final 250 native history rows span both signs of loss. The inviscid result still needs a settled solution before a mesh-convergence claim. [Original observation, native files and method](../../../results/_spikes/opengrid/_recovery-review/synthetic-cascade-flow-euler/RESULT.md)

Two subsequent short restarts from the same field tested the final time-step setting. Reducing the Courant number from 100 to 10 narrowed the loss variation and shifted the final turning by 1.57°. Neither arm met the original density-residual target. [Matched native histories and readbacks](../../../results/_spikes/opengrid/_recovery-review/synthetic-cascade-flow-euler/restart-cfl/RESULT.md)

A one-level multigrid restart reached a density residual of −6.052 after the same 640 updates, short of −7. Its loss range over the last 250 updates was 51% wider than the fixed-CFL control. Both operators passed the stationary-flow control. The shorter last-64 window alone gave a misleading impression of stability. [Matched native control, timing and longer-window loss](../../../results/_spikes/opengrid/_recovery-review/synthetic-cascade-flow-euler/restart-multigrid/RESULT.md)
