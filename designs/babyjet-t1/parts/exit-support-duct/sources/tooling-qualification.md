# BabyJet T1 turbine CFD tooling qualification

Status: development implementation in progress, 2026-11-05. This is software evidence, not turbine-design or physical validation.

## Implemented and fixture-tested

- OpenFOAM `reservoir_backpressure` mode:
  - signed inlet-total minus outlet-static pressure in Pa;
  - no imposed volume flow;
  - bidirectional `pressureInletOutletVelocity`;
  - fixed outlet static pressure;
  - inlet total-pressure boundary converted to kinematic pressure.
- `machine_mode: fan | turbine` with backward-compatible fan defaults.
- Explicit rotating-ancestor joint validation.
- Raw axial fluid moment, fan drive torque, turbine extracted torque and signed power operators.
- Static/total pressure drop, volume/mass flow and patch-integrated mechanical-energy transport.
- `phi`-consistent total-pressure weighting and mechanical-power transport; unequal patches are area/flux weighted and histories align by timestamp.
- Raw total, pressure and viscous moment vectors/components are retained before turbine/fan sign reductions.
- Turbine efficiency only when available fluid power is positive and resolved above its floor.
- Positive and negative pressure-driven open-duct container fixtures.
- Locked-rotor stationary-wall and torque semantics.
- Locked-rotor operation bypasses moving-zone containment while retaining holding-torque convergence and exact zero shaft power.
- Turbine smoke semantics: extracted work and total-pressure drop rather than fan pressure rise.
- Absolute-tolerance-aware pressure/flow/torque convergence monitoring near zero.
- Explicit physical first-layer sizing, layer coverage and y+ reporting.
- Strict `checkMesh` rejection by default; explicit exploratory override only.
- `--mesh-only` support in the OpenFOAM adapter/CLI path.
- Laminar versus k-omega SST model selector.
- Opposed aperture-footprint reduction with no silent point/patch fallback.
- OpenFOAM-native CAD-cutaway GLB/HTML generation:
  - flux-weighted streamline selection;
  - direction arrows;
  - station flux and reverse-area reductions;
  - retained streamline points clipped to the CFD fluid mesh;
  - machine-readable `flow.json`.
- Separate mesh/solve, acceptance, reduction-operator, native-field and visualization provenance keys.
- Exact operator-declared station planes in the assembly frame.
- Contract rejection of steady OpenFOAM for `cfd_transient`, and rejection of `mesh_only` as a production contract setting.

## Current test evidence

- Legacy and turbine-focused pure/unit tests.
- OpenFOAM v2412 container fixtures for both pressure-drop signs.
- Synthetic uniform-duct flux/streamline viewer fixtures.
- Existing fan/MRF regression retained.

Exact current counts belong to `results/_logs/babyjet-t1-tooling-tests.log` and subsequent focused test logs; counts are not frozen in this document.

## Not yet qualified

- Exact geometric sampling of a declared wall aperture from a real T1 mesh; only the solver-independent footprint reducer is implemented.
- Volume dissipation/turbulence transport needed for a complete mechanical-energy closure, beyond patch total-pressure transport and unrecovered-power reporting.
- Transient sliding-mesh/URANS requires a distinct `openfoam_sliding_mesh` adapter with AMI, `pimpleFoam`, physical-time/period reduction and restart-phase qualification. The steady adapter refuses transient physics rather than impersonating it.
- Solved total temperature/thermal closure requires a separate energy-capable adapter; cold incompressible T1 does not fabricate a `T` solution.
- T1-specific CAD field visualization, because T1 geometry does not yet exist.
- Rotating-turbine benchmark coverage in `docs/validation-envelope.json`.

No production T1 simulation is enabled until the remaining operator specification is frozen and the post-CAD contract amendment passes.

