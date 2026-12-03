# BabyJet T1 common-fidelity turbine trade

T1-PRE-1 · 2026-11-05. **No CFD or physical validation was performed. This is an analytical pre-CAD study; no CAD completion, qualified efficiency or hardware authorization is claimed.** Phases 1–2 are delivered as requirements, calculations and drawings. Phase 3 is limited to provisional section-family inputs; cascade qualification remains open.

Choose **A: low-reaction impulse**, nominal **200 Pa gauge supply total pressure / 1500 rpm**. Predicted total flow **0.08448 kg/s**, total-mass-weighted work **41.80 J/kg**, torque **0.02248 N·m**, power **3.532 W**. Core static-enthalpy reaction **0.0468**, whole-stream reaction including gap **0.0396**. These are algebraic estimates with explicit assumptions; the extra digits in JSON support reproducibility, not accuracy.

## Evidence boundary and sources

The immutable BJ-0 guide supplies retained scale/interfaces/safety philosophy only. The unchanged evolution plan and task supply the new turbine architecture and bounds. Source hashes are in JSON. The old fan report and `throughflow_diagnostics.json` retain the exploratory motor-driven 1500 rpm result: modeled net section flow 12.388–12.896 L/s, maximum reverse area 22.781%, 74 of 576 equal-area seed trajectories reaching the outlet, pressure pseudo-periodicity, unresolved convergence/mesh quality and no accepted mesh ladder. The 74/576 count is **not** positive inlet flux weight. The separate fan report's approximately 12.98 L/s tail statistic is not the section diagnostic; do not merge their definitions.

Those fan results motivate rejection of rotor-before-stator/self-pumping architecture. They are neither turbine calibration data nor evidence of turbine performance. T1 has an upstream nozzle and external pressure source; it does not inherit the fan's flow or torque coefficients. The plan's preliminary 0.2–1 W expectation is replaced here by new uncalibrated sizing, not a test result.

Euler extraction follows angular momentum conservation with our fluid-on-rotor sign; the steady-flow first law relates shaft extraction to total enthalpy drop. See [MIT's Euler turbine equation](https://web.mit.edu/course/16/16.unified/www/SPRING/thermodynamics/notes/node91.html) and [NASA's conservation-of-energy derivation](https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/conservation-of-energy/). These primary references support conservation laws only. Every loss/deviation/clearance coefficient and screening threshold below is a project assumption, not a validated correlation or a value attributed to those references.

## Common fidelity and geometry

Both candidates use the same dry air, five finite annular strips, wall treatment, blockage/continuity rule, row counts/chord, tip model, energy-root algorithm, pressure/speed map, uncertainty bounds and screens. Their only intentional difference is anchor reaction target A=0.05 versus B=0.30, which derives different metal angles through the same construction. Both use anchor loading `w/U²=1.3`; actual intermediate loading follows the three-section linear parameter interpolation. No candidate receives tuned loss coefficients or an efficiency credit.

Common geometry: bore Ø106, rotor Ø100, hub Ø40, nominal radial clearance 3 mm, nozzle 9 vanes, rotor 10 blades, meanline axial chord 30 mm in 32 mm axial envelopes, row gap 16 mm. Nozzle z−48…−16, rotor z0…32, structural supports z50…70; nominal section LE/TE z−47/−17 and 1/31 mm. All exact stations, outer/purchased envelopes and SI geometry are in `system-definition.md` and JSON. Support straightening earns no work or recovery credit.

Initial trial (ψ=1.6, 8 rotor blades, 24 mm axial chord) failed the unchanged diffusion proxy limit: A 1.013 and B 0.773 against ≤0.70. Common revisions examined 10 blades / 32 mm / ψ=1.6 (A margin), 10 / 28 / ψ=1.3 (A margin), then 10 / 30 / ψ=1.3. The final tip-deflection closure gives A a small preferred-limit diffusion margin while clearing the gross limit. This record explains the increased solidity; no limit was relaxed to pass.

Within the allowed diameter range, retaining the Ø106 casing and 2–3 mm gap restricts the compatible rotor to Ø100–102. Ø100 retains the baseline scale and larger inspectable gap. Hub ratio 0.40 retains its interface scale rather than maximizing flow area. Nozzle count 9 and rotor count 10 use a modest count with adequate hub/tip pitch, avoid identical row periodicity, and remain within the requested 7–12/6–10 bounds. Chord 30 and gap 16 stay inside the 18–32/8–20 mm bounds; no acoustic or optimal-count claim follows.

## Model and formulas

Air: ρ=1.204 kg/m³, μ=1.81×10⁻⁵ Pa·s, T=293.15 K, γ=1.4, Rgas=287.05 J/(kg·K), cp=1004.675 J/(kg·K), sound speed=343.232 m/s. Density is held constant for each case. Its corresponding reference pressure is 101315.0 Pa. Temperature/humidity and Reynolds effects are not calibrated.

The streamtube radial nodes below are **finite-strip representatives**, including geometric hub and tip anchors. First/last nodes represent slip-core averages of edge strips, not no-slip velocities on physical walls. Strip boundaries sit halfway between adjacent radial nodes and clip to hub/tip. This is an annulus-weighted quasi-one-dimensional model, not a radial-equilibrium throughflow solver.

| Node | r (mm) | Span fraction | Strip bounds (mm) | Gross area weight |
|---|---:|---:|---|---:|
| hub | 20.00 | 0.00 | 20.00–23.75 | 0.078125000 |
| inner_quarter | 27.50 | 0.25 | 23.75–31.25 | 0.196428571 |
| midspan | 35.00 | 0.50 | 31.25–38.75 | 0.250000000 |
| outer_quarter | 42.50 | 0.75 | 38.75–46.25 | 0.303571429 |
| tip | 50.00 | 1.00 | 46.25–50.00 | 0.171875000 |

At each node, `pitch=2πr/N`; true chord is the LE-to-TE chord, distinct from axial chord and camber arc length. Body blockage `Brow=tmax max(sec metal_in, sec metal_out)/pitch`; finite-TE blockage `BTE=tTE sec metal_out/pitch` is listed separately and already included in the body envelope. Use `B=max(Bnozzle,Brotor)`, not their sum. `Ai_open=Ai_gross(1−B)` and `mdot_i=ρ Ai_open Cz_i`. This conservative projected-thickness estimate is not a resolved throat calculation. Discharge coefficient Cd is **not** geometric open area; it supplies loss `Kfeed=Cd⁻²−1`.

For each fixed geometry/load/pressure case, solve a positive axial speed at every radial strip:

```
U = ωr
Cθ1 = Cz tan(nozzle_metal_out − δn)
Cθ2_guided = U + Cz tan(rotor_metal_out + δr)
f = k_tip (g/span) (span_fraction)^2
Cθ2 = (1−f) Cθ2_guided + f Cθ1
Wz = Cz; Wθ1 = Cθ1−U; Wθ2 = Cθ2−U
w = U(Cθ1−Cθ2)
M_i = mdot_i r (Cθ1−Cθ2); P_i = mdot_i w = M_i ω
```

The added active-tip deflection represents a bounded shortfall in turning and a mixing loss, not resolved clearance-vortex physics. Its separate zero-work outer-gap stream receives nozzle swirl, passes outside the blade tips and contributes mass/exit energy but no shaft torque. There is no double shaft credit. Without active-tip deflection, changing the parallel bypass area alone would alter mass flow but leave core power unchanged at imposed pressure; that structural limitation is why both mechanisms are explicit.

Nominal coefficients: Cd=0.85; Kn/Kr/Ks=0.12/0.18/0.12; incidence coefficient Ki=1; nozzle/rotor deviation magnitudes δn=δr=2°; Kgap=0.5; k_tip=1. All are unverified A1 assumptions. Nozzle inlet metal angle is zero. Rotor inlet metal angle matches nominal anchor β1. Three anchor slopes are linearly interpolated, so intermediate incidence/reaction need not equal the anchor target exactly.

For each strip, energy in J/kg closes the pressure-driven root:

```
Δpt_supply/ρ = w + |C2|²/2 + Lfeed + Ln + Lr + Ls
Lfeed = (Cd⁻²−1) Cz²/2
Ln = Kn |C1|²/2
Lr = [Kr + Ki sin²(β1−βmetal_in)] |W1|²/2
     + f(1−f)(Cθ2_guided−Cθ1)²/2
Ls = Ks |C2|²/2
```

Bisection uses 90 steps in Cz=[10⁻¹²,100] m/s; all roots must be bracketed and finite. The gap has its own positive energy root with no Euler work, same nozzle/support losses and `(Kfeed+Kgap) Czg²/2`. Its nozzle angle/body blockage uses the tip section extended to the casing. All cases keep **metal geometry fixed**; rpm or pressure does not redesign a blade. No negative local or aggregate work is clipped.

The passage-equivalent active area is retained as an unmixed jet/wake occupancy proxy at blade-free planes. Gross-area velocity would be `mdot/(ρAgross)`, not the triangle Cz. This is a limitation of the common model: it does not solve mixing/recovery, actual plane profiles, radial equilibrium, wall static pressures, leakage cavities, hub transitions or radial migration. The independent-strip outlet static condition is ambient; an installed swirling annulus may not satisfy this local approximation. Reverse-flow area cannot be predicted by a positive-root model and is stored as null.

Frozen reaction definition uses actual triangles and their static enthalpy changes:

```
C0 = (Cz, 0) at nozzle inlet in the equivalent streamtube
Δh_rotor = w + (|C2|²−|C1|²)/2 = (|W2|²−|W1|²)/2
Δh_nozzle+rotor = w + (|C2|²−|C0|²)/2
R_i = Δh_rotor / Δh_nozzle+rotor
R_weighted = sum(mdot_i Δh_rotor_i) / sum(mdot_i Δh_stage_i)
```

This is a rotor-to-stage **static enthalpy** reaction, not a fraction of total-pressure loss. Core mass-average of the individual R values and whole-stream ratio including the gap's nozzle conversion are also explicitly stored. It differs slightly from the repeating-stage shorthand `1−(Cθ1+Cθ2)/(2U)` because stage inlet/outlet kinetic energies differ. R is null at a zero denominator, never divided by an arbitrary epsilon.

## Nominal five-radius results

Signed velocities are in m/s; angles are signed degrees from +z toward +θ. Wz=Cz, Cr=Wr=0. Per-station torque/power and separate Mach values for both absolute/relative inlet/exit are in JSON. Each area and core mass-fraction sum is checked separately; core fractions differ by candidate because the pressure-root velocities differ.

### Candidate A: low-reaction impulse

| r mm | Cz | Cθ1 | Cθ2 | U | Wθ1 | Wθ2 | α1 ° | β1 ° | β2 ° | w J/kg | R | Core mass fraction |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20.00 | 12.937 | 5.021 | 0.937 | 3.142 | 1.880 | -2.204 | 21.21 | 8.27 | -9.67 | 12.830 | 0.0500 | 0.087082 |
| 27.50 | 12.273 | 7.091 | 1.149 | 4.320 | 2.771 | -3.171 | 30.02 | 12.72 | -14.48 | 25.668 | 0.0450 | 0.219327 |
| 35.00 | 11.488 | 8.787 | 1.640 | 5.498 | 3.289 | -3.858 | 37.41 | 15.98 | -18.56 | 39.293 | 0.0500 | 0.268960 |
| 42.50 | 9.931 | 11.151 | 1.613 | 6.676 | 4.475 | -5.063 | 48.31 | 24.26 | -27.02 | 63.679 | 0.0432 | 0.285718 |
| 50.00 | 8.529 | 12.553 | 2.343 | 7.854 | 4.699 | -5.511 | 55.81 | 28.85 | -32.87 | 80.191 | 0.0500 | 0.138914 |

Core mass-weighted work 46.649 J/kg; gross-area-weighted core work 48.981 J/kg; total-mass-weighted work including gap 41.805 J/kg. Core reaction ratio 0.0468; mean of local R 0.0470; whole-stream R 0.0396. Gap mass fraction 10.38%. All five nominal local works are positive.

### Candidate B: mild-reaction

| r mm | Cz | Cθ1 | Cθ2 | U | Wθ1 | Wθ2 | α1 ° | β1 ° | β2 ° | w J/kg | R | Core mass fraction |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20.00 | 12.984 | 4.240 | 0.156 | 3.142 | 1.099 | -2.985 | 18.09 | 4.84 | -12.95 | 12.830 | 0.3000 | 0.085714 |
| 27.50 | 12.372 | 5.970 | 0.058 | 4.320 | 1.650 | -4.262 | 25.76 | 7.60 | -19.01 | 25.538 | 0.3023 | 0.216548 |
| 35.00 | 11.653 | 7.420 | 0.273 | 5.498 | 1.923 | -5.224 | 32.49 | 9.37 | -24.15 | 39.293 | 0.3000 | 0.266907 |
| 42.50 | 10.247 | 9.343 | -0.072 | 6.676 | 2.667 | -6.748 | 42.36 | 14.59 | -33.37 | 62.853 | 0.3057 | 0.287663 |
| 50.00 | 8.973 | 10.601 | 0.390 | 7.854 | 2.747 | -7.464 | 49.75 | 17.02 | -39.75 | 80.191 | 0.3000 | 0.143168 |

Core mass-weighted work 46.679 J/kg; gross-area-weighted core work 48.705 J/kg; total-mass-weighted work including gap 41.337 J/kg. Core reaction ratio 0.3025; mean of local R 0.3021; whole-stream R 0.2593. Gap mass fraction 11.44%. All five nominal local works are positive.

## Energy and pressure accounting

`Δpt_supply Q = P_extract + loss_power + exit_kinetic_power`. Losses are independently prescribed by the displayed assumptions, not defined after the fact as an unexplained residual. Mechanical dissipation becomes internal heat: the total-enthalpy equation is `mdot Δht=P_extract` for this adiabatic stage, without subtracting losses a second time. Neither actual temperature fields nor an isothermal solver closure were computed.

| Candidate | Supply power W | Extracted W | Mechanical losses W | Residual exit kinetic W | P/supply | IN−OUT pt drop Pa | S1−S9 stage pt drop Pa |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 14.033 | 3.532 | 4.849 | 5.653 | 0.2517 | 119.440 | 92.628 |
| B | 14.438 | 3.593 | 4.984 | 5.861 | 0.2488 | 118.809 | 90.817 |

The remaining exit kinetic energy is explicit; it is not available shaft output. Pressure utilization is bookkeeping, **not qualified turbine efficiency**. Positive total-pressure loss alone is not work extraction. Stage and boundary pressure drops are distinct because feed loss occurs upstream of S1. No electrical generator output is inferred.

## Screens, pitch, solidity and blockage

Frozen project screens: Mach <0.30; Reynolds <5000 gross fail, 5000–50000 qualification margin; nozzle turn ≤75° gross / 60° caution; rotor relative turn ≤100° gross / 75° caution; |incidence| ≤20° gross / 10° caution. Rotor de-Haller `|W2|/|W1|` must be ≥0.65 gross / 0.80 preferred. Diffusion proxy `D=1−|W2|/|W1|+|ΔWθ|/(2σ|W1|)` must be ≤0.70 gross / 0.50 preferred. This compressor-inspired proxy is only a gross loading alarm, not a qualified turbine loss law. Solidity 0.5–3.0 is a geometric review range; body blockage >0.30 gross / >0.20 caution; TE blockage >0.10 gross. No threshold proves attachment or manufacturability.

| Candidate/r mm | Re nozzle / rotor | Max Mach | Turn nozzle / rotor ° | Pitch nozzle / rotor mm | Solidity nozzle / rotor | DH | D | B body | BTE nozzle / rotor | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| A/20.00 | 28322 / 26099 | 0.0404 | 21.2 / 17.9 | 13.96 / 12.57 | 2.197 / 2.388 | 1.004 | 0.062 | 0.179 | 0.055 / 0.065 | Re margin |
| A/27.50 | 29637 / 25131 | 0.0413 | 30.0 / 27.2 | 19.20 / 17.28 | 1.637 / 1.738 | 1.007 | 0.128 | 0.133 | 0.043 / 0.048 | Re margin |
| A/35.00 | 31204 / 23880 | 0.0421 | 37.4 / 34.5 | 24.43 / 21.99 | 1.327 / 1.366 | 1.014 | 0.205 | 0.107 | 0.037 / 0.039 | Re margin |
| A/42.50 | 34789 / 21841 | 0.0435 | 48.3 / 51.3 | 29.67 / 26.70 | 1.180 / 1.129 | 1.023 | 0.365 | 0.097 | 0.037 / 0.035 | Re margin |
| A/50.00 | 38674 / 19630 | 0.0442 | 55.8 / 61.7 | 34.91 / 31.42 | 1.098 / 0.965 | 1.043 | 0.501 | 0.097 | 0.038 / 0.033 | Re margin; D margin |
| B/20.00 | 27710 / 26112 | 0.0398 | 18.1 / 17.8 | 13.96 / 12.57 | 2.184 / 2.397 | 1.022 | 0.043 | 0.181 | 0.053 / 0.066 | Re margin |
| B/27.50 | 28347 / 25121 | 0.0400 | 25.8 / 26.6 | 19.20 / 17.28 | 1.616 / 1.751 | 1.048 | 0.087 | 0.137 | 0.041 / 0.050 | Re margin |
| B/35.00 | 29150 / 23911 | 0.0402 | 32.5 / 33.5 | 24.43 / 21.99 | 1.298 / 1.384 | 1.081 | 0.137 | 0.112 | 0.035 / 0.041 | Re margin |
| B/42.50 | 30802 / 21863 | 0.0404 | 42.4 / 48.0 | 29.67 / 26.70 | 1.125 / 1.162 | 1.159 | 0.224 | 0.104 | 0.033 / 0.038 | Re margin |
| B/50.00 | 32821 / 19907 | 0.0405 | 49.8 / 56.8 | 34.91 / 31.42 | 1.018 / 1.015 | 1.244 | 0.292 | 0.100 | 0.032 / 0.037 | Re margin |

A's peak D is approximately 0.501: 0.199 below the gross limit but 0.001 above the preferred limit. This caution is retained, not rounded into a pass. Its minimum DH is about 1.004, so the bulk relative flow accelerates slightly rather than grossly diffusing. Maximum Mach is about 0.044. Rotor Reynolds numbers near 2×10⁴ make separation, laminar transition and roughness the main unqualified aerodynamic risks. Nozzle acceleration/DH and rotor incidence are also stored per station. No result assumes that a low Mach number makes a low-Re section reliable.

## Complete pressure/speed comparison

Every requested point is present below. Work is total-mass weighted, including zero-work bypass. `E` denotes pressure-energy closure pass; `F` means at least one gross local incidence/turning/diffusion screen fails; `M` means margins only. All positive-speed totals happen to remain positive in this bounded model; there is no hidden negative point. F points are algebraic extrapolations, not acceptable operating conditions. Every row carries low-Re qualification uncertainty; a positive sign does not override F.

| Candidate | Supply Pa | rpm | Mass kg/s | Work J/kg | Torque N·m | Power W | P/supply | Sign | Screen / energy |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| A | 100 | 500 | 0.06113 | 14.125 | 0.01649 | 0.863 | 0.170 | + | F / E |
| A | 100 | 1000 | 0.05990 | 20.637 | 0.01180 | 1.236 | 0.248 | + | M / E |
| A | 100 | 1500 | 0.05842 | 19.406 | 0.00722 | 1.134 | 0.234 | + | F / E |
| A | 100 | 2000 | 0.05668 | 10.361 | 0.00280 | 0.587 | 0.125 | + | F / E |
| A | 200 | 500 | 0.08689 | 21.539 | 0.03574 | 1.871 | 0.130 | + | F / E |
| A | 200 | 1000 | 0.08577 | 35.509 | 0.02908 | 3.046 | 0.214 | + | M / E |
| A | 200 | 1500 | 0.08448 | 41.805 | 0.02248 | 3.532 | 0.252 | + | M / E |
| A | 200 | 2000 | 0.08301 | 40.344 | 0.01599 | 3.349 | 0.243 | + | M / E |
| A | 300 | 500 | 0.10664 | 27.225 | 0.05545 | 2.903 | 0.109 | + | F / E |
| A | 300 | 1000 | 0.10558 | 46.902 | 0.04729 | 4.952 | 0.188 | + | F / E |
| A | 300 | 1500 | 0.10437 | 58.941 | 0.03916 | 6.151 | 0.237 | + | M / E |
| A | 300 | 2000 | 0.10301 | 63.264 | 0.03112 | 6.517 | 0.254 | + | M / E |
| A | 400 | 500 | 0.12329 | 32.017 | 0.07539 | 3.948 | 0.096 | + | F / E |
| A | 400 | 1000 | 0.12226 | 56.500 | 0.06596 | 6.908 | 0.170 | + | F / E |
| A | 400 | 1500 | 0.12109 | 73.367 | 0.05656 | 8.884 | 0.221 | + | M / E |
| A | 400 | 2000 | 0.11981 | 82.547 | 0.04722 | 9.890 | 0.248 | + | M / E |
| A | 500 | 500 | 0.13796 | 36.239 | 0.09549 | 5.000 | 0.087 | + | F / E |
| A | 500 | 1000 | 0.13694 | 64.953 | 0.08494 | 8.895 | 0.156 | + | F / E |
| A | 500 | 1500 | 0.13581 | 86.067 | 0.07442 | 11.689 | 0.207 | + | F / E |
| A | 500 | 2000 | 0.13457 | 99.516 | 0.06394 | 13.392 | 0.240 | + | M / E |
| B | 100 | 500 | 0.06206 | 13.618 | 0.01614 | 0.845 | 0.164 | + | F / E |
| B | 100 | 1000 | 0.06155 | 20.343 | 0.01196 | 1.252 | 0.245 | + | M / E |
| B | 100 | 1500 | 0.06065 | 19.748 | 0.00762 | 1.198 | 0.238 | + | F / E |
| B | 100 | 2000 | 0.05932 | 11.478 | 0.00325 | 0.681 | 0.138 | + | F / E |
| B | 200 | 500 | 0.08788 | 20.645 | 0.03465 | 1.814 | 0.124 | + | F / E |
| B | 200 | 1000 | 0.08753 | 34.532 | 0.02886 | 3.023 | 0.208 | + | M / E |
| B | 200 | 1500 | 0.08692 | 41.337 | 0.02287 | 3.593 | 0.249 | + | M / E |
| B | 200 | 2000 | 0.08603 | 40.774 | 0.01675 | 3.508 | 0.245 | + | M / E |
| B | 300 | 500 | 0.10767 | 26.030 | 0.05353 | 2.803 | 0.104 | + | F / E |
| B | 300 | 1000 | 0.10740 | 45.362 | 0.04652 | 4.872 | 0.182 | + | M / E |
| B | 300 | 1500 | 0.10691 | 57.727 | 0.03929 | 6.172 | 0.232 | + | M / E |
| B | 300 | 2000 | 0.10620 | 62.877 | 0.03188 | 6.677 | 0.252 | + | M / E |
| B | 400 | 500 | 0.12435 | 30.567 | 0.07259 | 3.801 | 0.092 | + | F / E |
| B | 400 | 1000 | 0.12412 | 54.473 | 0.06456 | 6.761 | 0.164 | + | F / E |
| B | 400 | 1500 | 0.12371 | 71.481 | 0.05629 | 8.843 | 0.215 | + | M / E |
| B | 400 | 2000 | 0.12310 | 81.371 | 0.04783 | 10.017 | 0.245 | + | M / E |
| B | 500 | 500 | 0.13904 | 34.562 | 0.09178 | 4.806 | 0.083 | + | F / E |
| B | 500 | 1000 | 0.13884 | 62.490 | 0.08285 | 8.676 | 0.150 | + | F / E |
| B | 500 | 1500 | 0.13848 | 83.568 | 0.07367 | 11.572 | 0.201 | + | M / E |
| B | 500 | 2000 | 0.13794 | 97.596 | 0.06428 | 13.463 | 0.235 | + | M / E |

The JSON contains exact local/aggregate signs and flags for every point, including `incidence_fail`, `diffusion_fail` and all caution flags. No prescribed speed is evidence of aerodynamic driving. For an actual load, speed must satisfy the measured torque balance. The model does not locate a zero-load runaway equilibrium.

Locked rotor is a separate pressure-force case; no division by ω is used. These rows generally fail incidence/loading screens, as expected for fixed-speed design sections held stationary:

| Candidate | Supply Pa | Mass kg/s | Holding torque N·m | Power W | Energy |
|---|---:|---:|---:|---:|---|
| A | 100 | 0.06210 | 0.02120 | 0.0 | E |
| A | 200 | 0.08783 | 0.04241 | 0.0 | E |
| A | 300 | 0.10757 | 0.06361 | 0.0 | E |
| A | 400 | 0.12421 | 0.08482 | 0.0 | E |
| A | 500 | 0.13887 | 0.10602 | 0.0 | E |
| B | 100 | 0.06219 | 0.02008 | 0.0 | E |
| B | 200 | 0.08795 | 0.04016 | 0.0 | E |
| B | 300 | 0.10772 | 0.06025 | 0.0 | E |
| B | 400 | 0.12439 | 0.08033 | 0.0 | E |
| B | 500 | 0.13907 | 0.10041 | 0.0 | E |

## Uncertainty and clearance sensitivity

These are assumption-bounded ranges, **not** confidence intervals, measured uncertainty or convergence bands. Enumerate all 512 corners of nine intervals for each candidate, plus nominal and 18 one-factor cases. Density 1.16–1.25 kg/m³; Cd 0.75–0.95; independent nozzle/rotor deviation magnitudes 0–5°; common row-loss multiplier 0.7–1.5; body/TE blockage multiplier 0.85–1.15; gap 2–3 mm; Kgap 0.25–1; active-tip deflection coefficient 0.5–1.5. All use fixed metal angles. A gap variant changes casing diameter only, leaving the active annulus and core radial stations unchanged. No statistical independence or probability is asserted by enumerating these combinations.

| Candidate | Torque lower / nominal / upper N·m | Power lower / nominal / upper W |
|---|---:|---:|
| A | 0.01373 / 0.02248 / 0.03135 | 2.157 / 3.532 / 4.925 |
| B | 0.01411 / 0.02287 / 0.03150 | 2.216 / 3.593 / 4.947 |

| Assumption varied alone | A power span W | B power span W |
|---|---:|---:|
| rho_kg_m3 | 0.115 | 0.107 |
| discharge_coefficient | 1.070 | 1.112 |
| nozzle_deviation_rad | 0.237 | 0.262 |
| rotor_deviation_rad | 0.312 | 0.297 |
| loss_multiplier | 0.729 | 0.678 |
| blockage_multiplier | 0.125 | 0.134 |
| gap_m | 0.063 | 0.054 |
| gap_extra_loss_coefficient | 0.000 | 0.000 |
| tip_deflection_coefficient | 0.190 | 0.162 |

Discharge and row-loss assumptions dominate this chosen box; deviation and active-tip behavior also matter. Gap-extra resistance alone affects only the unworked parallel stream, so its direct power sensitivity is zero by construction. Active-tip deflection gives a nonzero clearance-to-torque sensitivity. It does not establish that real pressure-driven leakage is this small; the omitted radial/endwall/separation physics can exceed the whole band. The lower band staying positive is therefore only analytical feasibility, not a validated lower bound on hardware output.

| Candidate | Gap mm | Variant bore mm | Gap mass fraction | Total mass kg/s | Total weighted work J/kg | Power W |
|---|---:|---:|---:|---:|---:|---:|
| A | 2.0 | 104 | 0.0711 | 0.08148 | 44.118 | 3.595 |
| A | 2.5 | 105 | 0.0877 | 0.08298 | 42.945 | 3.563 |
| A | 3.0 | 106 | 0.1038 | 0.08448 | 41.805 | 3.532 |
| B | 2.0 | 104 | 0.0787 | 0.08346 | 43.692 | 3.647 |
| B | 2.5 | 105 | 0.0968 | 0.08518 | 42.496 | 3.620 |
| B | 3.0 | 106 | 0.1144 | 0.08692 | 41.337 | 3.593 |

## Decision and provisional Phase 3 section freeze

Hard nominal gates: positive torque and power; five of five local works positive (minimum required three); no gross turn/diffusion fail; nonnegative losses/exit energy with exact pressure-energy balance; same simple section family, bounded chord/counts and finite edges. Both candidates meet these algebraic gates. A retains a preferred-limit diffusion caution; all nodes in both candidates retain low-Re qualification margins.

Decision scores are transparent ordinal judgement after hard gates: section-family complexity weight 1, rotor pressure/clearance qualification burden weight 2, power-shortfall penalty weight 1. Both have complexity 1 and zero power penalty because each is within 5% of best nominal power. Burden is 1 for A and 2 for B, yielding A=3/B=5. The additional B burden is the larger rotor share of static enthalpy drop, not a fabricated CFD or machining result. A is selected for a simpler initial pressure-loading qualification while sacrificing only about 1.7% nominal power. B may prove better after actual cascade/tip evidence; no proven efficiency ranking is claimed.

The selected section family is an unwrapped quadratic mean camber line, rounded leading edge, linear thickness taper and finite flat trailing-edge closure. Local coordinates `(z,sθ)` have +sθ toward +θ. With x=z/cx, `y/cx=m0 x + (m1−m0)x²/2`; metal inlet/exit angles are atan(m0/m1). At camber arclength s≤rLE, full thickness is `2 sqrt(rLE²−(s−rLE)²)`; from rLE to camber length L it tapers linearly from tmax=2rLE to tTE. Offset normal to camber; connect the two finite TE endpoints. A small slope break at the nose/taper junction is explicit and may require a reviewed blend during qualification.

| Row / section | Metal inlet ° | Metal exit ° | Stagger ° | Axial / true chord mm | tmax mm | rLE mm | tTE mm |
|---|---:|---:|---:|---:|---:|---:|---:|
| nozzle/hub | 0.000 | 23.213 | 12.103 | 30.00 / 30.682 | 1.80 | 0.90 | 0.70 |
| nozzle/midspan | 0.000 | 39.411 | 22.336 | 30.00 / 32.434 | 1.80 | 0.90 | 0.70 |
| nozzle/tip | 0.000 | 57.807 | 38.456 | 30.00 / 38.310 | 1.80 | 0.90 | 0.70 |
| rotor/hub | 8.267 | -11.671 | -1.755 | 30.00 / 30.014 | 2.20 | 1.10 | 0.80 |
| rotor/midspan | 15.977 | -21.380 | -3.010 | 30.00 / 30.041 | 2.20 | 1.10 | 0.80 |
| rotor/tip | 28.852 | -39.926 | -8.137 | 30.00 / 30.305 | 2.20 | 1.10 | 0.80 |

JSON gives exact polynomial coefficients, angles, lengths and 20 paired surface/camber samples per section; the formula governs interpolation. It includes a reproducible arclength quadrature and generation function. Place nozzle LE at z−47 mm and rotor LE at z1 mm. Between hub/mid/tip, linearly interpolate camber slopes and thickness/chord parameters in radius, then regenerate the same family. This is a simple linear parameter loft/twist prescription, not a precision surface or proprietary airfoil. Root blending/fusion, physical tip trimming and loft validity remain CAD work for a later worker.

The three sections are an acceptable bounded *analytical family*: low polynomial order, positive thickness, finite TE and no freeform optimization. That does not establish that a particular shop can machine the twist or that a polymer root is strong enough. The 2.2 mm rotor / 0.8 mm TE specifically needs a new mechanical/manufacturing review; the old thick-plate release assumptions do not transfer. Before 3D CAD, complete Phase 3 cascade/extraction/low-Re qualification and resolve separation/turning/loss behavior. No cascade, reduced solver invocation, installed-stage CFD or physical validation was run here.

## Reproduction and verification

`trade-calculations.json` is the numerical source. Execute its `reproduction_python` string in an isolated Python namespace, call `design(0.05)` / `design(0.30)`, then `add_plane_reductions(solve(design, pressure_Pa, omega_rad_s, changes))`. `section_regeneration_python` regenerates selected anchors. These code strings are embedded in the requested JSON; no script file is required. They import only Python's standard math module. No `opencad`, CAD backend or flow solver was invoked.

Strict JSON parse, finite-number/unit/schema checks, radial and mass-fraction sums, local continuity, Euler/torque/power identities, sign fixtures, root and energy checks, section envelope/edge checks, SVG XML/vector/dimension checks and source-hash preservation are recorded with measured residuals and tolerances in JSON `verification`. All 40 pressure/speed points and ten locked cases are retained. Synthetic operator checks do not qualify a real solver adapter. Drawings are standalone SVG with no raster or external resources; XML and numeric layout consistency are checked, while rendered typography has no independent visual reviewer in this run.

Completed arithmetic audit: **60 checks passed**, including 14 synthetic operator fixtures, 40 positive-speed map points, ten separate locked cases and 1024 uncertainty corners. Maximum internal continuity residual was 0; mass-fraction sum error 2.22×10⁻¹⁶ (limit 10⁻⁹); power/torque relative error 3.59×10⁻¹⁶ and pressure-energy relative residual 5.99×10⁻¹⁶ (checked at 10⁻⁹, tighter than the required 10⁻⁶). Maximum uncertainty energy residual was 7.11×10⁻¹⁵ W (limit 10⁻⁸ W). All four SVGs parse; 36 linked dimension/station/reaction values and 36 vector endpoints were checked. Maximum vector display error 5.77×10⁻⁵ m/s is below the 10⁻⁴ m/s drawing-rounding tolerance. Selected section coordinate regeneration and sampled axial-envelope exceedance both returned zero. All five read-only source hashes remained unchanged.

Remaining risks: uncalibrated low-Re deviation/loss and transition; clearance-vortex/mixing and radial-equilibrium omissions; unresolved supports/centerbody joints; actual shop/root/edge feasibility; mechanical parasitic torque and load-machine control; exact plenum/source curve; containment, inertia and all hardware release evidence. The study ends at the requested analytical boundary.
