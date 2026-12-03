# BabyJet T1 Phase 3 qualification decision

Status: **conditional GO to contract drafting and CAD blockouts; aerodynamic
qualification remains HOLD**.

Phase 3N proved the complete runtime path with the pinned SU2 8.5.0 binary and
image, byte-identical mesh/deck, expected pressure boundaries, and cold start.
The solver produced finite native states with zero nonphysical points. The
supervisor then correctly stopped after three consecutive failed dual-time
inner-convergence checks.

For physical steps 0–2, each used the maximum 200 inner iterations. Steps 1 and
2 reduced the four flow-equation residuals by only about 1.21–1.68 orders; the
frozen gate required both at least three orders and final log10 RMS at or below
-8. The three completed steps took about 25.75 seconds of attached runtime.
Linear extrapolation gives roughly 47.7 hours for 20,000 steps before final
audits, over eleven times the four-hour bound. The proposed full unsteady screen
is therefore neither converged nor feasible under its own resource contract.
No cascade loss, turning, or separation metric is accepted from this run.

This does not invalidate Candidate A's pre-CAD geometry/sign screen. The common
trade still has positive work at all five radii, no gross nominal turning or
diffusion violation, and the lowest initial rotor-loading complexity. The failed
screen diagnoses the numerical method and budget, not a demonstrated geometry
failure.

Proceed only through assembly/part contract drafting and dimensional blockouts,
with `simulations: []`. Blockouts are needed to freeze the actual hub, nozzle,
rotor, tip, row-gap, and fluid-domain interfaces from which exact cascade
sections can be extracted. Do not claim aerodynamic PASS or proceed to final
performance CFD from the Phase 3N fields.

Before detailed CAD is accepted, replace the infeasible screen with a reviewed
qualification using CAD-derived sections: a practical steady low-Mach screen
for turning/separation plus a bounded transient pilot only where steady
observables show persistent unsteadiness. Convergence acceptance must use
scale-appropriate relative residual reduction and integral conservation rather
than an unsupported absolute energy-residual threshold.
