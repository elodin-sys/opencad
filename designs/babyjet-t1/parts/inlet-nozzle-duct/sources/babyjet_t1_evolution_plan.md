# BabyJet T1 — simple cold-air axial turbine evolution plan

Review draft, 2026-11-05. Repository paths are relative to `/Users/stdio/dev/opencad`.

## 1. Mission and architecture decision

Create a new assembly, **`babyjet-t1`**, that preserves the original BabyJet as an immutable fan baseline while demonstrating OpenCAD's ability to:

1. size a simple axial turbine from first principles;
2. produce reviewable dimensioned drawings before CAD;
3. build and verify the complete machine;
4. run pressure-driven turbine CFD;
5. correct aerodynamic and numerical failures systematically;
6. establish numerical credibility and benchmark applicability; and
7. deliver inspected 2D/3D flow visualizations and a traceable engineering package.

This must be a **true turbine**, not a fan with curved blades. External cold airflow supplies pressure/kinetic energy; stationary nozzle guide vanes turn and accelerate it; the rotor extracts shaft work against a generator/dynamometer load. Positive turbine power is:

`P_extract = M_fluid,z × omega_z > 0`

The flow should lose total pressure across the machine while exerting positive torque on the rotor. A motor may serve as generator/load or speed controller, but it must not be the aerodynamic power source in turbine mode.

### Recommended concept

Use a **low-pressure, low-reaction axial impulse turbine**:

- cold ambient air supplied by a guarded low-pressure blower/plenum;
- one upstream stationary nozzle row;
- one cambered, spanwise-twisted rotor;
- one downstream support/optional straightener row;
- existing approximately Ø106 bore / Ø100 rotor scale retained initially;
- nominal pressure supply approximately 200 Pa gauge, bounded trade range 100–500 Pa;
- nominal 1,500 rpm, CFD/load-map range 0–2,000 rpm until hardware review changes it;
- expected initial power scale approximately 0.2–1 W, to be replaced by Stage 2 calculations.

Impulse loading is preferred because most pressure conversion occurs in a stationary, easily corrected nozzle row. It is simpler and less tip-clearance-sensitive than a strongly reacting stage while still demonstrating real turbine work extraction.

## 2. What is retained and what changes

### Retain

- BabyJet's cold-air, low-energy, no-combustion scope.
- The basic duct diameter, rotor diameter, hub scale, split-housing idea, shaft axis, guarding philosophy and purchased load-machine concept where feasible.
- Three or four simple custom solids, one rotating train and generous inspectable clearances.
- Build123d as the primary CAD backend.
- Full-annulus final CFD and the existing assembly verification/package pipeline.
- Simple manufacturable geometry: ruled/lofted surfaces, explicit parameters and no proprietary blade files.

### Change

- Fork to `babyjet-t1`; never overwrite `babyjet`.
- Move the stationary turning row **upstream** of the rotor and make it a nozzle row.
- Replace constant-pitch flat rotor plates with cambered blades having three spanwise sections and linear twist.
- Replace straight stator plates with simple cambered nozzle vanes.
- Change CFD from equal-ambient self-pumping boundaries to prescribed inlet total pressure plus outlet static pressure.
- Change torque/power signs and observables from fan drive power to turbine-extracted power.
- Add a load/speed contract and a downstream generator/dynamometer role.
- Require geometry-aware streamline visualization and section-flux accounting.

### Simple blade family

Do not jump directly to a precision compressor/turbine airfoil family. Use a controlled parametric section:

- circular-arc or low-order polynomial mean camber line;
- rounded leading edge;
- linearly tapered thickness to a finite trailing edge;
- three sections at hub, midspan and tip;
- linear loft and twist between sections;
- no freeform optimization in the first design cycle.

The section family must expose metal inlet angle, metal exit angle, chord, maximum thickness, leading-edge radius and trailing-edge thickness. The rotor additionally exposes hub/mid/tip stagger. This will look and behave like turbomachinery while remaining easy to regenerate and inspect.

## 3. Success definition

The campaign does not finish merely because a solver exits successfully. Final success requires all of the following.

### CAD and machine

- All custom parts pass the normal 12-gate part pipeline.
- Assembly STEP is valid; every body and transform is accounted for.
- Rotor has verified blade count, camber, twist, tip diameter and nonzero blade/hub fusion.
- No static interference; full rotation clears all declared pairs.
- Tip gap, row spacing, shaft/support clearances and fluid connectivity pass independently.
- Animated assembly GLB shows the complete rotating train and no stationary-body motion.

### Turbine physics

- Signed net flow is downstream at every declared station.
- `M_fluid,z × omega_z` is positive and its numerical lower band is above zero.
- Inlet-to-outlet total pressure decreases.
- Extracted shaft power agrees with the mechanical-energy-flux drop and modeled losses to within 10% for smoke and 5% for the final case.
- Final-exit reverse-flow area is at most 10%; no internal station exceeds 15%.
- At least 80% of positive inlet **flux weight**, not merely seed count, belongs to streamlines reaching the outlet.
- No retained streamline point lies outside the CFD fluid mesh.
- Exit flow remains predominantly axial; residual swirl and radial migration are explicitly quantified.
- Efficiency is reported only when energy operators and numerical uncertainty are valid. It is never clamped or used to hide a negative result.

### Numerical credibility

- Mesh passes the frozen quality limits or an explicitly reviewed, localized exception with demonstrated insignificance.
- Three globally refined accepted meshes support GCI/uncertainty for flow, torque, pressure drop and extracted power.
- Relative mass defect is at most 0.1%, with an absolute near-zero criterion.
- Final mean drift is at most 0.5% for flow/torque/power and has absolute floors.
- Residuals and observables are stable; persistent pseudo-periodicity is not mislabeled as steady convergence.
- If steady MRF cannot satisfy the criteria after diagnosed corrections, the campaign automatically escalates to transient sliding-mesh CFD.

### Validation and visualization

- Pressure-driven duct, torque-sign, energy-closure and reverse-flow fixtures pass.
- LS89 remains a development-useful nozzle/cascade regression with its official strict status unchanged.
- The Aachen Turbine open testcase is qualified as the rotating-turbine benchmark, subject to its license and exact-geometry/operator review. The SU2 tutorial's modified blade count is not silently treated as experimental geometry.
- The final viewer contains cutaway CAD, inlet-flux-weighted streamlines, direction arrows, velocity/pressure planes, rotor work/torque, station fluxes and reverse-flow fractions.
- A reviewer visibly confirms that paths enter the nozzle, pass the rotor passages and leave the machine. A point cloud alone is a failed visualization.
- Physical validation remains unavailable until a later calibrated bench comparison; cross-solver agreement is not called physical validation.
- A resolved BabyJet T1 prediction remains formally `unvalidated` until its exact turbine quantities/operators are covered by `docs/validation-envelope.json` through the evaluator-owned workflow. Numerical success and design success do not silently promote the validation basis.

## 4. Phased execution

## Phase 0 — preserve, fork and freeze evidence

### Work

- Preserve the current `babyjet` CAD, CFD fields, reports and throughflow diagnostics.
- Create `results/_spikes/babyjet-turbine-plan/` as the design-study record.
- New design identity: `babyjet-t1`.
- Hash the BabyJet source guide, assembly contract, STEP/STL/GLB, CFD field and shared solver implementation.
- Record the current failure baseline:
  - flat untwisted rotor blades;
  - rotor-before-stator fan architecture;
  - 12.4–12.9 L/s modeled net flow;
  - up to 22.8% reverse-flow area;
  - only 74/576 equal-area seed trajectories reaching the outlet;
  - unresolved steady pressure and mesh caveats.

### Gate

GO when the original baseline is reproducible and no `babyjet-t1` work order is pending.

## Phase 1 — turbine system definition and measurement contract

### Work

- Define the external energy source: low-pressure blower/plenum, nominal and maximum total pressure, temperature and turbulence.
- Define rotor load: generator/dynamometer torque-speed envelope and zero/load cases.
- Author a new `babyjet-t1-system-and-test-requirements.md` source. It explicitly replaces the fan-only bench assumptions for T1: the guarded blower/plenum is permitted and required, the electric machine is a load/generator rather than the aerodynamic driver, pressure boundaries remain open through guarded paths, and new plenum/vent/fragment-path rules are stated.
- Define the purchased load machine's kinematics and controls separately from aerodynamic torque: commanded speed is a CFD/load condition, not evidence that the electric machine supplied the predicted turbine work.
- Freeze signs and frames:
  - +z downstream;
  - +theta intended rotation;
  - `M_fluid,z > 0` drives the rotor;
  - `P_extract = M_fluid,z omega_z`;
  - `Delta pt_turbine = pt,in − pt,out > 0`.
- Define measurement planes upstream of nozzle, nozzle exit/rotor inlet, rotor exit and final outlet.
- Specify exact operators for mass flow, total/static pressure, swirl, angular-momentum flux, fluid moment, extracted power and energy closure.
- Draft hardware-independent success thresholds and sensor-resolution needs.

### Output

- `system-definition.md`
- `operators-v1.json`
- pressure/load operating matrix
- sign-convention fixture tests

### Adaptive branch

If 200 Pa cannot produce measurable predicted power at the retained diameter/speed, first trade pressure in 100–500 Pa and load speed in 500–2,000 rpm. Do not increase hardware speed limits without a separate mechanical amendment.

## Phase 2 — dimensioned drawings and common-fidelity trade

This is the mandatory cheap iteration step before CAD.

### Candidate A — recommended impulse stage

- Upstream nozzle row does most static-to-kinetic conversion.
- Low reaction, cambered/twisted rotor extracts swirl work.
- Downstream support row is structural with modest straightening only.

### Candidate B — mild-reaction stage

- Pressure drop shared between nozzle and rotor.
- Potentially better efficiency but more sensitive to tip gap, incidence and rotor passage quality.

### Work

- Produce dimensioned meridional drawings for both candidates.
- Produce hub/mid/tip velocity triangles at five radial stations.
- Perform the same meanline/throughflow calculation for both:
  - continuity and blockage;
  - blade speed ratio;
  - Euler work;
  - degree of reaction;
  - expected torque/power;
  - diffusion/turning screens;
  - estimated Reynolds/Mach numbers;
  - tip-clearance sensitivity;
  - manufacturing complexity.
- Trade bounded geometry ranges:
  - rotor tip diameter 96–110 mm;
  - hub/tip ratio 0.35–0.50;
  - nozzle count 7–12;
  - rotor count 6–10;
  - chord 18–32 mm;
  - nominal tip gap 2–3 mm;
  - row gap 8–20 mm;
  - three-section twist and turning limits derived from velocity triangles.

### Gate

Choose the candidate with positive predicted turbine work across at least three radial stations, no gross diffusion/turning violation and the lowest manufacturing/CFD complexity. The default expectation is Candidate A.

### Correction loop

If neither candidate passes, adjust pressure/load speed, hub ratio and velocity triangles before CAD. Never use CAD as the first sizing calculator.

## Phase 3 — 2D section and cascade qualification

### Work

- Generate nozzle and rotor hub/mid/tip sections from the simple camber family.
- Run `reduced:meanline` only as the five-radius velocity-triangle/feasibility screen, retaining its turbine/Carter extrapolation warnings.
- Run nozzle and rotor-section CFD through the existing SU2 `passage`/`cascade` geometry and boundary path used by LS89, after fixtures demonstrate that the new circular-arc sections extract correctly and the low-speed/low-Mach controls resolve the expected pressure scale.
- A rotor-section comparison is a matched simplified passage problem, not a prediction of installed stage power.
- Check turning, loss, separation and sensitivity to leading-edge radius and trailing-edge thickness.
- Compare the nozzle method against LS89 only within its exact supported quantities.
- Freeze one section family and three spanwise rotor sections.

### Adaptive branch

- Excess separation: reduce turning per row, increase leading-edge radius, change stagger or add blade count.
- Excess blockage: reduce chord/thickness or solidity.
- Wrong exit swirl: adjust nozzle exit angle and rotor exit metal angle from Euler work, not by visual preference.
- Low Reynolds sensitivity: compare laminar/SST and preserve the spread as model uncertainty.

### Gate

No section proceeds to 3D CAD with unresolved sign, gross separation over most of its suction surface or an unsupported extraction path.

## Phase 4 — initialize and review CAD contracts

### Work

Use `/initialize-cad` with `Goal: assembly` and the approved drawings/operators:

1. stage `babyjet-t1`;
2. draft the assembly contract and each part contract;
3. stop after draft for contract review;
4. amend any frame, interface, blade-section or measurement errors;
5. run all part blockouts;
6. inspect blockout dimensions and the meridional assembly before detailed CAD.

The initial assembly contract intentionally carries `simulations: []`. This allows CAD, kinematics and fluid-domain work to complete without invoking fan-era CFD semantics. Turbine simulations are added only by the post-Phase-6 contract amendment.

Proposed custom parts:

- `inlet-nozzle-duct`
- `turbine-rotor`
- `exit-support-duct`
- optional separate `generator-carrier` only if it materially simplifies manufacture

### Rules

- All geometry work is a CAD-worker order.
- Never hand-edit generated part `main.*`.
- Geometry corrections use `python -m opencad correct ...`.
- Preserve the original `babyjet` design.

### Gate

Blockouts must visibly show an upstream nozzle row, twisted/cambered rotor and downstream support, with correct flow direction and no fan-stage row reversal.

## Phase 5 — detailed CAD and assembly pipeline

### Work

- Run `/create-cad designs/babyjet-t1`; for a machine this is the documented assembly-drive path. Do not launch a redundant `/create-assembly` run.
- Build each part in parallel lanes.
- Verify exact section coordinates, twist, blade count, tip gap and interfaces.
- Assemble and run:
  - static verification;
  - complete rotor motion;
  - clearance sweeps;
  - fluid-domain derivation;
  - boundary classification;
  - package/report generation.

This first machine run ends with CAD/kinematics/domains and a report showing CFD not yet enabled. That is an intentional checkpoint, not an aerodynamic pass.

### Geometry acceptance

- One valid solid per custom part.
- No zero-thickness or tangent-only blade roots.
- Explicit leading/trailing-edge and minimum-thickness checks.
- Source/derived fluid agreement reported but never mistaken for mesh accuracy.
- Complete non-overlapping inlet/outlet/rotating/stationary patch labels.

### Adaptive branch

Pipeline failures route to their owning part or assembly correction. Aerodynamic changes require an ECR and re-verification; they are not hidden in a mesh workaround.

## Phase 6 — turbine CFD adapter completion

This phase is a **hard prerequisite** for executable turbine simulations and for the post-CAD amendment. None of its proposed capabilities exists merely because it is named here.

### Required generic tooling

- Add `reservoir_backpressure` boundary mode:
  - inlet total pressure/temperature;
  - outlet static pressure;
  - bidirectional backflow-safe velocity/turbulence.
- Add explicit `machine_mode: turbine`.
- Preserve raw fluid moment and define:
  - turbine extracted torque;
  - extracted shaft power;
  - fan drive torque separately.
- Add pressure-drop, angular-momentum and energy-flux operators.
- Add flux-weighted streamline tracing and reverse-flow area at declared planes.
- Add exact wall-footprint pressure operator.
- Add physical first-layer controls, y+ and layer-coverage reporting.
- Add mesh-only execution and strict cache/hash separation.
- Implement OpenFOAM-native flow visualization in `src/opencad/sim/flowviz.py`; the current production path is SU2-oriented. It must ingest native fields, cut planes and flux-weighted streamlines without using display interpolation for scalar reductions.
- Implement a qualified transient/sliding-mesh adapter and time-step/period reducer **before** any Phase 8 escalation invokes it. If that implementation is not qualified, the campaign may report steady-model limitation but must not pretend the transient branch ran.

### Fixtures

- Zero-pressure open duct: zero flow.
- Positive pressure-driven duct: correct flow sign.
- Reverse pressure fixture: reversed sign without absolute-value corruption.
- Rotating-wall/ancestor-joint fixture.
- Synthetic torque fixture for turbine/fan sign distinction.
- Energy-closure fixture.
- Streamline-in-fluid and section-flux conservation fixture.

### Gate

All legacy OpenFOAM tests and new turbine tests pass. A native OpenFOAM field fixture produces an inspected CAD-grounded viewer. No design CFD is interpreted before the fixtures pass.

## Phase 7 — mesh preflight and turbine smoke cases

### Work

1. Amend the published `babyjet-t1` assembly contract through `assembly drive --amend ... --stop-after draft`, adding only the approved turbine simulations, operators, numerical gates and operating cases.
2. Re-run affected domains/contract checks and preserve the CAD-only checkpoint.
3. Mesh-only S and C levels.
4. Visualize every failed quality face in CAD context.
5. Run:
   - pressure-driven 0 rpm locked-rotor case;
   - low-speed loaded case;
   - nominal 1,500 rpm case.
6. Verify patch motion, signs, torque, pressure drop, flux and energy.

### Smart mesh recovery

- Localize bad cells before changing the whole mesh.
- Try feature/snap smoothing and bounded local refinement.
- Simplify only genuinely unresolved CAD edge details through an ECR.
- A handful of localized warning cells may support an explicitly labeled exploratory solve, but never the final ladder.
- Do not globally add a million cells when a local repair addresses the cause.

### Gate

The smoke case must show finite downstream flow, positive fluid-on-rotor torque, positive extracted power and credible conservation. It need not meet final performance targets.

## Phase 8 — bounded aerodynamic correction loop

Repeat the following loop until the Stage 3 success criteria are met:

1. reduce current fields with frozen operators;
2. identify the dominant failure mechanism;
3. change at most two related aerodynamic parameter families;
4. regenerate through an ECR/CAD-worker correction;
5. re-run geometry/domain checks;
6. run the same common-fidelity CFD case;
7. preserve the failed result and compare deltas.

### Failure-to-adjustment matrix

| Evidence | First adjustments | Escalation |
|---|---|---|
| Negative/near-zero turbine torque | Correct sign/frame; then nozzle exit swirl, rotor inlet angle and speed ratio | Increase permitted pressure within 100–500 Pa or revise hub/tip ratio |
| High rotor incidence/separation | Reduce nozzle turning or change rotor leading-edge metal angle/twist | Add blade count or redistribute loading spanwise |
| High diffusion / passage stall | Reduce camber/chord loading; increase throat area | Move from reaction candidate toward impulse loading |
| Reverse-flow area above limit | Reduce turning, fix incidence, increase row spacing, reduce blockage | Transient study if steady interaction dominates |
| Excess exit swirl | Adjust rotor exit angle; modest downstream straightener | Add/retune exit row without claiming recovered rotor efficiency |
| Tip leakage dominates | Trade 3 mm versus 2 mm gap and tip loading | Shroud/tip feature only if manufacture remains simple |
| Low extracted power but clean flow | Increase pressure or optimize speed ratio/load | Scale diameter only through an approved system ECR |
| Boundary-position sensitivity | Add inlet/outlet plenums and repeat | Adopt extended-domain production geometry |
| Steady MRF oscillates | Relaxation, initialization, clocking and longer stable windows | Sliding-mesh URANS with time-step/period study |
| SST/laminar disagreement | Report model spread; inspect transition/roughness sensitivity | Do not tune either model to force a preferred result |

The loop is not limited to a single correction. It ends only when success criteria pass or evidence proves the current bounded architecture cannot succeed. In that case, automatically return to Phase 2 with the next candidate; do not declare a numerical failure final and do not tune truth data.

## Phase 9 — production CFD and operating map

### Nominal ladder

- Full-annulus C/M/F meshes with global factors chosen after measured preflight.
- Same geometry, boundary, turbulence, load and operators at all levels.
- Review C before M and M before F.
- Compute GCI and iteration uncertainty for:
  - mass flow;
  - total-pressure drop;
  - fluid torque;
  - extracted shaft power;
  - efficiency when valid;
  - exit swirl;
  - reverse-flow area.

### Operating map

At accepted M fidelity:

- pressure supply: 100, 200, 300 and up to 500 Pa as needed;
- speed/load: locked rotor, 500, 1,000, 1,500 and 2,000 rpm;
- include the nominal ladder point;
- stop adding points once the positive-power region and peak-power neighborhood are bracketed.

### Sensitivities

- tip gap;
- inlet turbulence;
- two rotor/nozzle clock positions;
- SST versus laminar/transition proxy;
- extended reservoir boundary.

Single-level sensitivities remain exploratory; they do not inherit nominal GCI automatically.

## Phase 10 — CFD validation campaign

### Verification

- exact operator unit/sign tests;
- conservation and energy closure;
- three-mesh numerical studies;
- time-step/period study if transient;
- deterministic postprocessing hashes.

### Benchmark qualification

1. Keep LS89 as a nozzle/cascade development regression with its strict official verdict unchanged.
2. Add the **Aachen Turbine** as the preferred rotating-turbine benchmark:
   - accept and preserve RWTH Aachen's license/citation requirements;
   - use the exact licensed geometry and experimental operators;
   - distinguish the experimental testcase from SU2's tutorial geometry with modified stator blade count;
   - compare radial distributions, profile pressure and global turbine quantities;
   - do not tune BabyJet using hidden/held-out residuals.
3. Scope benchmark claims before running:
   - SU2 compressible multizone is the primary parity route for the published/tutorial problem;
   - OpenFOAM is compared only for quantities and boundary/model regimes its qualified adapter can faithfully reproduce;
   - mass flow, row pressure distributions, turning and global pressure ratio are separate validation quantities;
   - BabyJet's low-pressure incompressible extracted power is not covered merely because a compressible stage converges.
4. If the RWTH license, exact geometry or operator package cannot be staged, retain that as a validation gap and select another open rotating-turbine benchmark through a reviewed amendment. Do not substitute the modified SU2 tutorial mesh for experimental geometry without disclosure.
5. Run the same solver/method family used for BabyJet T1 where the benchmark physics permits it.
6. Use an independent solver/native mesh when a fair supported route exists.
7. After accepted scorer evidence, update `docs/validation-envelope.json` through the evaluator-owned report workflow. If benchmark residuals influence method settings, register the hypothesis in `truth/calibration-log.yaml` before tuning.

Benchmark sources:

- RWTH Aachen open testcase: `https://www.ist.rwth-aachen.de/cms/ist/forschung/open-testcases/~zuhr/open-testcases/?lidx=1`
- SU2 Aachen turbine tutorial: `https://su2code.github.io/tutorials/Aachen_Turbine/`

### Claim boundary

Cross-solver and benchmark agreement can qualify the CFD method for declared quantities. It cannot validate the BabyJet T1 hardware until matched physical measurements exist.

## Phase 11 — inspected visualization package

### Required outputs

- Dimensioned meridional drawing and velocity triangles.
- Animated assembly GLB with rotor motion and exploded view.
- HTML cutaway viewer with named CAD bodies.
- Flux-weighted inlet-to-outlet streamlines colored by speed/work.
- Clearly distinct terminated/recirculating trajectories.
- Meridional velocity, pressure, swirl and work slices.
- Axial planes at every measurement station.
- Section flow, forward/reverse components and reverse-flow area.
- Rotor surface pressure and torque/work distribution.
- Mesh quality/y+ views.
- Interactive toggles for CAD, mesh, pressure, velocity, streamlines and uncertainty.

### Visual acceptance

- First view visibly establishes inlet → nozzle → rotor → outlet.
- Direction arrows agree with +z and rotation signs.
- CAD occlusion/cutaway does not make fluid paths appear to pass through solids.
- Every retained streamline point is verified inside the fluid mesh.
- Section fluxes agree with boundary flow within conservation tolerance.
- A human reviewer and an independent CAD/spatial reviewer inspect the final stills and viewer.
- If the visualization looks implausible, the campaign returns to field/operator diagnosis; visual completion is not inferred from file existence.

No GIF or MP4 is produced. Deliver an animated GLB and HTML viewer.

## Phase 12 — final package and later bench validation

### CFD package

- accepted contracts and CAD;
- native solver dictionaries, fields and logs;
- mesh ladder and uncertainty;
- operating map and sensitivity cases;
- benchmark evidence;
- machine-readable prediction table;
- inspected 2D/3D visualizations;
- tooling retrospective and exact remaining limitations;
- final assembly report and rebuilt `_site`.

### Physical validation

Separately authorize a guarded low-pressure-air rig with:

- calibrated inlet/outlet pressure and temperature;
- mass/volume flow measurement;
- RPM and calibrated torque/load measurement;
- vibration and temperature protections;
- repeat runs at matched CFD conditions;
- frozen CFD predictions before measurements are opened.

Only matched bench evidence can physically validate BabyJet T1.

## 5. Persistence policy — “no stopping until success”

This instruction means:

- do not stop at the first CAD, mesh, solver or convergence failure;
- diagnose the actual mechanism and take the next bounded corrective branch;
- retain failed attempts and compare measured deltas;
- automatically return to the cheapest upstream stage that owns the problem;
- escalate steady → transient, local → remote or candidate A → B when evidence warrants it;
- continue until the complete success package passes.

It does **not** mean:

- bypassing truth, mesh, conservation or safety gates;
- relabeling unresolved output as success;
- tuning against held-out truth;
- changing geometry until a preferred sign appears without a hypothesis;
- authorizing hardware operation from CFD.

Hard authentication, entitlement or safety denials are reported rather than bypassed. A demonstrated incompatibility within the preauthorized envelope triggers a Phase 2 architecture revision, not a false pass.

## 6. Execution sequence

1. Review and approve this plan.
2. Produce the two dimensioned candidate drawings and common-fidelity trade.
3. Freeze the turbine system/operators and selected candidate.
4. Run `/initialize-cad babyjet-t1` through draft and blockout with `simulations: []`.
5. Review/amend contracts and blockouts.
6. Run `/create-cad designs/babyjet-t1` once; it owns the machine assembly drive through the CAD-only checkpoint.
7. Complete and qualify the turbine CFD adapter, transient branch and OpenFOAM viewer fixtures.
8. Amend the assembly contract to add approved turbine simulations.
9. Run mesh/smoke cases.
10. Execute the bounded aerodynamic correction loop.
11. Run the final mesh ladder, operating map and sensitivities.
12. Qualify the benchmark method and update validation coverage through the evaluator workflow.
13. Generate and visibly inspect the complete visualization package.
14. Publish the CFD engineering package and later execute separately authorized bench validation.

Pipeline commands run in the foreground from the repository root with output redirected to unique `results/_logs/babyjet-t1-*.log` files. Worker handbacks are driven through `python -m opencad next --watch --pid <pid>` and the `cad-worker` on each order's `NEXT.model`; never detach, duplicate the machine run or edit imported source during a segment.

## 7. Immediate next deliverable

Before any new CAD, create:

- `babyjet-t1-impulse-meridional.svg`
- `babyjet-t1-reaction-meridional.svg`
- hub/mid/tip velocity-triangle sheets
- `common-fidelity-trade.md`
- `system-definition.md`
- `operators-v1.json`

The first review decision is the impulse-versus-mild-reaction choice, based on dimensions, velocity triangles, predicted work and complexity—not appearance alone.

