# BabyJet T1 system definition

T1-PRE-1 · 2026-11-05. **Analytical pre-CAD; not CFD or hardware validation.** Phases 1–2 analytical study complete; Phase 3 section inputs provisional, cascade qualification pending. The unchanged evolution plan governs later gates.

## Architecture and selected concept

Select **Candidate A, low-reaction impulse**, at **200 Pa gauge supply total pressure and 1500 rpm**. External guarded blower/plenum → stationary nozzle → pressure-driven rotor → structural support and downstream generator/load → ambient guarded outlet. The purchased electric machine absorbs shaft work; it is not the turbine-mode aerodynamic driver. No CAD, CFD, physical measurement or hardware release occurred.

Nominal total flow 0.08448 kg/s (0.07017 m³/s), mass-weighted specific extraction 41.805 J/kg, positive fluid torque 0.02248 N·m, power 3.532 W. Core static-enthalpy reaction is 0.0468; including the zero-work outer stream it is 0.0396. Assumption-bounded nominal power 2.157–4.925 W is not statistical confidence. The plan's initial 0.2–1 W expectation is superseded by this uncalibrated calculation, not by a measured result.

B gives 3.593 W with core reaction 0.3025. The 1.7% nominal advantage lies inside overlapping assumption ranges. A reduces rotor static-pressure-loading qualification burden with identical annulus, row counts, chord, family, pressure map, losses, screens and uncertainty treatment. Ordinal post-gate costs A=3/B=5 are explicit engineering judgement, not fitted optimization. Exact decision and risks are in the numerical source.

## Frame, interfaces and dimensions

Origin is on-axis at the front of the rotor **envelope**, z=0. +z downstream; +x/+y complete a right-handed frame. +θ runs from +x toward +y about +z; ωz>0. Absolute C and relative W=C−ω×r have positive axial components in the algebraic model. α=atan2(Cθ,Cz), β=atan2(Wθ,Wz), both signed from +z toward +θ. Fluid moment is fluid **on** rotor; `Mfluid,z>0`, `Pextract=Mfluid,z ωz>0`. Stage pressure drop `pt(S1)−pt(S9)>0`. A fan drive torque has the opposite sign to raw fluid torque; it is a distinct operator.

All calculations and JSON numeric values are SI. The following source drawing dimensions are in **mm**; source JSON stores metres.

| Feature, both candidates | Frozen value | Provenance |
|---|---:|---|
| Bore / duct OD | 106 / 114 | B1 |
| Rotor tip / hub envelope diameters | 100 / 40 | B1 |
| Hub/tip ratio; active radial span | 0.40; 30 | D2 |
| Radial tip gap | 3 nominal; 2 and 2.5 sensitivity only | B1, R2 |
| Nozzle count / rotor count | 9 / 10 | D1 |
| Nozzle axial envelope | −48 to −16 | D1 |
| Nozzle meanline LE / TE | −47 / −17; axial chord 30 | D1 |
| Rotor axial envelope | 0 to 32 | D1 |
| Rotor meanline LE / TE | 1 / 31; axial chord 30 | D1 |
| Nozzle-to-rotor envelope gap | 16 | D1 |
| Structural support | 4 members; z50 to 70; axial chord 20; thickness 2 | D1, U1 |
| Duct overall extent | −64 to 126; length 190 | D1 |
| Paired flange OD / axial extent / split | 130 / 42 to 50 / 46 | B1 scale, D1 relocation |
| Purchased generator envelope | Ø36 ×50, z54 to 104 | B1 envelope, D1 relocation, U1 catalog |
| Shaft / provisional adapter sleeve / flange envelope | Ø6 / Ø20 / Ø34 | B1, U1 |
| Analytical centerbody exclusion | radius 20 through the modeled duct | A1; not a physical seal |

The 32 mm row envelopes include 1 mm around each 30 mm axial camber chord for thickness projection. True chord depends on stagger and is tabulated per section. Geometry bounds remain rotor Ø96–110, hub/tip 0.35–0.50, nozzle 7–12, rotor 6–10, axial chord 18–32, radial gap 2–3, row gap 8–20 mm. A fixed Ø106 bore and 2–3 mm gap actually restrict rotor diameter to Ø100–102; retaining Ø100 avoids silently violating either interface. Gap sensitivity changes only casing ID to 104/105/106 while keeping the Ø100 core rotor and frozen section angles. Those are analytical variants, not revised interfaces.

The centerbody is an analytical blocked-envelope assumption. Actual rotating/stationary hub joints, shaft openings, hub noses, attachment overlaps, adapter engagement, fastener access, bearing location and generator support fit remain unresolved. Purchased envelopes are not selected catalog data. New blade maximum thickness 2.2 mm does not inherit BJ-0's thick-plate hardware acceptance. The same principle applies to containment and inertia.

## Planes and control-volume boundaries

| ID | Exact z (mm) | Meaning |
|---|---:|---|
| IN | -64 | supply boundary downstream of external guarded plenum |
| S1 | -54 | upstream of nozzle |
| S2 | -8 | nozzle exit / rotor inlet measurement plane |
| S3 | 40 | rotor exit measurement plane |
| S9 | 116 | final outlet measurement plane |
| OUT | 126 | ambient static-pressure boundary |

The supply total pressure is prescribed at IN; outlet static gauge pressure is zero at OUT. The stage measurement pair is S1/S9, not the source boundaries. Both meridional drawings and `operators-v1.json` use these exact coordinates. All plane report normals are +z; inlet outward CV normal is −z. The nominal five independent streamtubes predict equivalent total-pressure averages, not full measurement-plane profiles:

| Plane | Candidate A pt gauge (Pa) | Candidate B pt gauge (Pa) |
|---|---:|---:|
| IN | 200.000 | 200.000 |
| S1 | 173.188 | 172.008 |
| S2 | 157.772 | 158.100 |
| S3 | 90.227 | 90.934 |
| S9 | 80.560 | 81.191 |
| OUT | 80.560 | 81.191 |

For A, S1−S9 drop is 92.628 Pa; IN−OUT is 119.440 Pa. Their difference is upstream feed loss. These are analytical mechanical-pressure accounts, not wall-tap readings. Passage-equivalent Cz persists in an active-area jet/wake proxy at blade-free planes; gross-area mean Cz differs. Constant outlet static pressure for the independent streams closes their energy model. Real radial equilibrium, mixing and endwall profiles remain unsolved.

## Operating matrix and state variables

Both candidates evaluate every combination of 100, 200, 300, 400, 500 Pa and 500, 1000, 1500, 2000 rpm (52.3599, 104.7198, 157.0796, 209.4395 rad/s). Each also has five separate zero-speed, positive-pressure locked cases. No arbitrary loaded zero-speed power or free-running fixed-speed equilibrium is claimed. The absolute hardware bound remains 2000 rpm; initial future bench command/trip remains 1500/1800 rpm. Further hardware controls are in the system/test requirements.

State per stream: radius, annular weight, open area, mass flow, Cz/Cθ/Cr, U, Wz/Wθ, signed angles, incidence, Euler work, torque, power, static-enthalpy reaction, pressure/energy terms, Mach, chord Reynolds, pitch/solidity, blockage and screening flags. Total mass fractions include the unworked gap stream; core-only fractions separately sum to one. Observables in `operators-v1.json` specify signed mass/energy/angular-momentum integrals, forward/reverse means, reverse area, raw fluid traction, turbine power, zero-flow policy and synthetic fixtures. No forward-only algebraic model result certifies zero reverse area.

## Frozen assumptions and provenance

R1/R2 are work-order physics/bounds. B1/B2 retain BJ-0 inferred scale/interfaces and safety philosophy. D1 comprises new section/count/z choices; D2 is arithmetic. A1 identifies every uncalibrated air/loss/deviation/blockage/screen/clearance assumption. U1 is unverified geometry, aerodynamics and hardware. These categories must not be promoted to measured or validated status in later contracts.

Dry air uses ρ=1.204 kg/m³, μ=1.81×10⁻⁵ Pa·s, T=293.15 K, γ=1.4, R=287.05 J/(kg·K). Coefficients: Cd=0.85, Kn=0.12, Kr=0.18, Ks=0.12, incidence coefficient=1, nominal deviation=+2° magnitude for both rows, Kgap=0.5, tip-deflection coefficient=1. Nozzle flow angle=metal−deviation; guided rotor exit relative angle=metal+deviation; tip mixing changes the final bulk relative angle further. All are A1, not empirical fits. Nine independent bounded sensitivities and the full reproduction code are in JSON.

Nozzle meanline inlet angle is zero; the three rotor inlet metal angles match the nominal anchor relative inlet flow. Intermediate sections interpolate polynomial slopes, not independently optimized angle targets. The five wall/core strip values are not a radial-equilibrium or boundary-layer solution. Rotor reaction is the ratio of rotor to nozzle-plus-rotor **static enthalpy** drop, not a pressure-loss percentage. Aggregate reaction uses enthalpy-flux drops; the optional mass-average of local R is labeled separately.

## Acceptance and correction branches

1. Phase 1 paper contract: system, pressure/load source, signs, exact planes and synthetic operators complete. Future solver adapter/fixture qualification is still required.
2. Phase 2 analytical gate: A has positive local work at all five radii, positive nominal torque/power, no gross nominal turning/diffusion fail, bounded simple sections and exact algebraic energy balance. Low-Re and the tip diffusion caution remain explicit margins. Off-design fails are not accepted operating points.
3. Phase 3 current freeze: nozzle/rotor hub/mid/tip quadratic sections are reproducible inputs **only**. No cascade calculation ran. Before CAD progression under the plan, qualify geometry extraction, low-Mach/low-Re cascade controls, deviation/separation and surface-thickness behavior. An unresolved section is not promoted through this gate.
4. If either sign or energy identity fails, correct operators/triangles before geometry. If nominal turning/loading fails, reduce loading, alter count/chord within bounds and repeat the common comparison. If low-Re separation or tip leakage overwhelms work, revise sections or revisit B with the same evidence standard. Do not tune against old fan data.
5. Future installed-stage failure routes by diagnosis: incidence → inlet metal/loading; swirl → nozzle/rotor exit angles; blockage → thickness/solidity; reversal → incidence/row spacing/endwalls; persistent unsteady evidence → qualified transient method. Hardware remains separately gated by material, clearances, inertia, guarding, load and protections.

The baseline fan's 1500 rpm exploratory 12.4–12.9 L/s net flow, 22.8% maximum reverse area, 74/576 equal-area outlet-reaching seeds and pressure pseudo-periodicity explain the architecture rejection. They do not calibrate any T1 coefficient or demonstrate T1 flow. Fan convergence/mesh caveats remain unresolved.
