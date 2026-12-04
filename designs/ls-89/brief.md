# ls-89 — assembly brief

## 1. Intent and configuration

Analyse the VKI LS89 nozzle guide vane cascade from its supplied CAD. Place the vane as supplied (mm, x axial, y pitchwise, z spanwise, the leading edge at the origin) on a fixed joint. Build the fluid body of one periodic passage of the 57.5 mm pitch cascade around it, between an inlet plane upstream at the free-stream measurement station and an outlet plane downstream of the trailing edge, and name the inlet, the outlet, the two periodic sides and the vane surface as boundaries. Declare the three operating conditions of the packet (MUR43, MUR47, MUR235) with their inlet total pressure and temperature, exit static pressure, turbulence intensity and, for MUR235, the wall temperature; air as an ideal gas. Predict the blade isentropic Mach number distributions at MUR43 and MUR47 and the heat-transfer coefficient distribution at MUR235 as series against the signed surface distance from the leading edge, with a steady compressible RANS analysis (SU2) of one periodic passage on a three-level mesh ladder.

This analysis assembly contains one imported physical vane and one derived air volume. No part reconstruction or new part contracts are required. The STEP governs the geometry; the packet governs pitch, measurement stations and conditions; the CSV identifies the sides and surface-distance convention. No experimental blade-pressure or heat-transfer results are supplied or included as acceptance targets.

The physical cascade had five vanes and four passages. The requested approximation is its periodic, two-dimensional mid-span flow. The 55 deg stagger is already in the supplied CAD: apply no additional rotation. The source spans z = 0..100 mm; SU2 solves its z = 50 mm section.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| sources/ls89-packet.md | text | authoritative | 6a4a3940b017b381f483d7be291f2f4c7ab7512f96450824b21bd297adbf5a07 | Supplied TN 174 / ASME 90-GT-358 geometry and conditions; no measured distributions. |
| sources/ls89-profile.csv | table | authoritative | e01492c2ad4b46a39468afbdb02cd35800e30925d4f8952aa265ea0e1416214d | 405 profile points, x/y/S in mm; header defines S as cumulative polygon distance. |
| sources/ls89-vane.step | cad | authoritative | 20aa8af197a211780ee68682f5089af41d5f1250b3cecf260f4991c20919c05e | Physical 100 mm span vane; import unchanged, scale 1, zero translation. |

All full SHA-256 hashes were computed from the supplied files. No outside reference data were retrieved.

The packet gives chord 67.647 mm, axial chord 36.99 mm, stagger 55 deg, pitch/chord 0.850, throat/chord 0.2207 and trailing-edge radius/chord 0.0105. The nominal throat is 14.9296929 mm and trailing-edge radius 0.7102935 mm. These are descriptors, not instructions to alter the STEP. Explicit pitch 57.5 mm governs over multiplication by the rounded ratio.

Read-only OpenCascade inspection found one valid solid with three faces, volume 44259.000902318 mm3, area 16398.637459682 mm2 and bounds (-0.004811297, -52.344081153, 0) to (36.985153182, 9.938003092, 100) mm. Retain the tiny negative x extent. The approximate trailing-edge point (36.46, -52.31) mm is not the axial bounding plane; use the packet's explicit exit station x = 53 mm.

## 3. Bill of materials

| body | kind | design | material | source | notes |
|---|---|---|---|---|---|
| passage | derived, fluid | Built in the later assembly source | Air, ideal gas | Packet pitch/stations; source vane subtraction | Datum body; closed oblique prism minus vane. |
| vane | purchased, solid | Imported catalog STEP; no modelled part design | Unspecified solid; no material thermal solve | sources/ls89-vane.step | Fixed identity placement through vaneFixed; catalog classification is used for direct import. |

The expected solid count is two, including the fluid solid. There are no construction-only inputs, invented fixtures, motors or transmissions. No constant fluid density is imposed: SU2 uses p = rho R T. Solid material and density are unnecessary for these prescribed wall-condition fluid analyses.

## 4. Frames, joints and motion

Both bodies use the source frame: origin at the leading-edge datum (0,0,0), +x axial downstream, +y pitchwise and +z spanwise, right-handed. The leading-edge line runs from z = 0 to 100 mm; observations are at z = 50 mm. Passage is the datum so the physical vane has an explicit fixed joint without an invented support.

| joint | kind | parent / child | parent frame, own coordinates | child frame, own coordinates | rest and motion |
|---|---|---|---|---|---|
| vaneFixed | rigid | passage / vane | origin (0,0,0), axis (0,0,1), ref (1,0,0) | origin (0,0,0), axis (0,0,1), ref (1,0,0) | offset 0 mm, angle 0 deg; no drive, limits or motion |

Two bodies and one joint form the tree. The vane transform is the identity. No transmissions or motion sweeps apply. Vane and fluid intentionally share a boundary, so no noncontact clearance is imposed between them. The rest envelope is (-55,-78,0) to (53,87.5,100) mm. Bbox tolerance 0.05 mm, import relative-volume agreement 1e-5 and Hausdorff agreement 0.05 mm are numerical preservation tolerances, not source manufacturing tolerances. Required parameter tolerances record numerical precision (or rounding of the published ratios); they do not license changes to the authoritative STEP or the stated nominal operating geometry.

## 5. Fluid regions and named boundaries

Build the following closed oblique prism, then subtract the unchanged vane once:

```text
-55 <= x <= 53 mm
-25 <= x + y <= 32.5 mm
  0 <= z <= 100 mm
```

At the inlet, y spans 30..87.5 mm; at the outlet, -78..-20.5 mm. The two periodic sides map exactly under (0,57.5,0) mm translation. Their y separation at every x is 57.5 mm. This 45 deg computational cut does not change vane pose, incidence or stagger.

The vane's measured y extent, 62.282084245 mm, exceeds the pitch; constant-y side planes would clip it. Its x+y extent is -16.3738004132..23.7532198361 mm, leaving normal clearances 6.099644224 and 6.184907567 mm to the selected oblique planes. Adjacent translated cells therefore tile without clipping the vane.

`passageAir` names body passage. Its physical walls list is [vane], subtracting that solid once, and its additional `minus` list is empty. Six mathematical caps close the outer region. No casing is invented.

| boundary / cap | role | selector on passage | point (mm) | outward normal |
|---|---|---|---|---|
| inlet / inletCap | inlet | plane x = -55 | (-55,58.75,50) | (-1,0,0) |
| outlet / outletCap | outlet | plane x = 53 | (53,-49.25,50) | (1,0,0) |
| periodicLow / periodicLowCap | periodic | plane x+y = -25 | (0,-25,50) | (-1/sqrt(2),-1/sqrt(2),0) |
| periodicHigh / periodicHighCap | periodic | plane x+y = 32.5 | (0,32.5,50) | (1/sqrt(2),1/sqrt(2),0) |
| spanLow / spanLowCap | symmetry | plane z = 0 | (0,3.75,0) | (0,0,-1) |
| spanHigh / spanHighCap | symmetry | plane z = 100 | (0,3.75,100) | (0,0,1) |
| vaneSurface | wall | touching vane | Entire wetted vane | From fluid into vane |

Selectors use 0.01 mm tolerance. Every fluid face must be claimed exactly once. Span caps represent span-uniform mid-span flow, not physical no-slip endwalls. The inlet, outlet and periodic sides keep distinct roles; vaneSurface is selected by touching the source solid.

The seed (-30,30,50) mm is outside the vane and inside all caps. Its six cap distances are 25, 83, 17.677669530, 22.980970389, 50 and 50 mm. Its source-vane distance is 40.410356844 mm. All exceed the required 1 mm.

Gross volume is 108 * 57.5 * 100 = 621000 mm3. Subtracting the measured source solid gives **576740.999097682 mm3** of air. Relative tolerance 1e-4 gives a band of approximately 576683.324998..576798.673198 mm3; fluid-body agreement distance is at most 0.1 mm. This is a derived geometric expectation, not a CFD result. No fluid CAD was generated in this drafting task.

## 6. Operating cases, observables and simulation inputs

Pressures use exactly 1 bar = 100000 Pa. Each operating case carries the exact adapter keys, source and conversion provenance; typed physical gas inputs carry their own provenance. Case values are not duplicated under unsupported simulation-input names.

| item | value | unit | provenance | source / formula / rationale |
|---|---|---|---|---|
| MUR43 inletTotalPressurePa | 143500 | Pa | stated; conversion derived | Packet table: 1.435 bar * 100000. |
| MUR43 inletTotalTemperatureK | 420.0 | K | stated | Packet table. |
| MUR43 outletStaticPressurePa | 90400 | Pa | stated; conversion derived | Packet table: 0.9040 bar * 100000. |
| MUR43 inletTurbulencePct | 1.0 | % | stated | Packet table; natural facility turbulence. |
| MUR43 inletFlowAngleDeg | 0.0 | deg | stated | Packet geometry: axial, zero incidence. |
| MUR43 vane wall | adiabatic | — | stated | Packet velocity-distribution blade; wallTemperatureK absent. |
| MUR43 exitIsentropicMach / exitReynolds | 0.840 / 1.0e6 | — / — | stated condition metadata | Packet table; not additional solver constraints. |
| MUR47 inletTotalPressurePa | 159600 | Pa | stated; conversion derived | Packet table: 1.596 bar * 100000. |
| MUR47 inletTotalTemperatureK | 420.0 | K | stated | Packet table. |
| MUR47 outletStaticPressurePa | 82360 | Pa | stated; conversion derived | Packet table: 0.8236 bar * 100000. |
| MUR47 inletTurbulencePct | 1.0 | % | stated | Packet table. |
| MUR47 inletFlowAngleDeg | 0.0 | deg | stated | Packet geometry: axial, zero incidence. |
| MUR47 vane wall | adiabatic | — | stated | Packet velocity-distribution blade; wallTemperatureK absent. |
| MUR47 exitIsentropicMach / exitReynolds | 1.020 / 1.0e6 | — / — | stated condition metadata | Packet table; not additional solver constraints. |
| MUR235 inletTotalPressurePa | 182800 | Pa | stated; conversion derived | Packet table: 1.828 bar * 100000. |
| MUR235 inletTotalTemperatureK | 413.3 | K | stated | Packet table. |
| MUR235 outletStaticPressurePa | 104900 | Pa | stated packet measurement; conversion derived | Packet table: 1.049 bar * 100000. |
| MUR235 inletTurbulencePct | 6.0 | % | stated | Packet table; turbulence grid. |
| MUR235 inletFlowAngleDeg | 0.0 | deg | stated | Packet geometry: axial, zero incidence. |
| MUR235 wallTemperatureK | 301.15 | K | stated | Packet isothermal heat-transfer blade. |
| MUR235 exitIsentropicMach / exitReynolds | 0.927 / 1.15e6 | — / — | stated condition metadata | Packet table; not additional solver constraints. |
| MUR235 heat-transfer denominator | 112.15 | K | derived | 413.3 - 301.15, total inlet minus wall temperature. |
| gamma | 1.4 | — | stated | Packet isentropic Mach formula. |
| gasConstant | 287.058; u = 0.287058 | J/kg/K | defaulted | Adapter ideal-gas air default; provisional standard uncertainty 0.1%, not measured. |
| muRef | 1.716e-5; u = 3.432e-7 | Pa s | defaulted | Adapter reference viscosity; provisional standard uncertainty 2%, not measured. |
| tRef | 273.15; u = 0 | K | defaulted | Defined Sutherland normalization temperature, paired with muRef; no uncertainty assigned to the convention. |
| sutherlandConstant | 110.4; u = 5.52 | K | defaulted | Adapter air default; provisional standard uncertainty 5%, not measured. |
| prandtl | 0.72; u = 0.02 | — | defaulted | Adapter molecular Prandtl default; provisional standard uncertainty, not measured. |

Use the tabulated absolute pressures. With gamma 1.4 they imply exit isentropic Mach numbers 0.8400533, 1.0199642 and 0.9272664, consistent with the rounded descriptors. Do not also impose nominal Mach/Reynolds as exit conditions or tune viscosity to match Reynolds number.

| observable id | quantity / unit | case | location and averaging | output definition |
|---|---|---|---|---|
| isentropicMachMUR43 | isentropic_mach / - | MUR43 | Vane surface, z = 50 mm, anchor (0,0,50), steady | Full surface series against signed S in mm. |
| isentropicMachMUR47 | isentropic_mach / - | MUR47 | Vane surface, z = 50 mm, anchor (0,0,50), steady | Full surface series against signed S in mm. |
| heatTransferMUR235 | heat_transfer_coefficient / W/m2/K | MUR235 | Vane surface, z = 50 mm, anchor (0,0,50), steady | Full surface series h = q_w / 112.15 K against signed S in mm. |

All three are predicted by `cascadeRans`. The location is the leading-edge anchor, not a request for a single sample. S starts at the supplied leading edge and is positive on suction and negative on pressure. The CSV has suction S = 0..86.462 mm and pressure S = 0..65.349 mm (packet rounded endpoints 86.46/65.35 mm). Preserve both branches without chord normalization. Check the correspondence of CSV polygon distance to the solver's discretized surface distance; do not refit or rescale the CAD to force endpoint agreement.

Mach is derived from local wall static pressure p and case inlet total pressure p01:

```text
M_is = sqrt(2/(gamma - 1) * ((p01/p)^((gamma - 1)/gamma) - 1)), gamma = 1.4
```

For heat transfer, q_w is positive from gas into the colder wall and h = q_w / (T01 - Tw). The denominator uses free-stream total temperature, not local static or recovery temperature. No observable has measured predictions, expected values or performance thresholds.

`cascadeRans` uses physics `cfd_compressible`, solver `su2` v8, cases MUR43/MUR47/MUR235 and bodies [passage,vane]: steady k-omega SST RANS, ideal-gas air, Sutherland viscosity and no-slip walls. Exact mappings are p0_key = inletTotalPressurePa, t0_key = inletTotalTemperatureK, outlet_key = outletStaticPressurePa, wall_temperature_key = wallTemperatureK. Native keys inletTurbulencePct and inletFlowAngleDeg provide turbulence and incidence. Only MUR235 supplies wallTemperatureK; the other cases remain adiabatic.

Set passage = cascade, blade_body = vane, pitch_mm = 57.5, pitch_axis = y, span_axis = z, machine = turbine. SU2's adapter builds a structured 2-D passage mesh from the placed vane mid-span and inlet/outlet planes; it does not mesh the fluid solid. The solid declares the bounded periodic analysis region; the adapter may choose an equivalent periodic computational cut.

Explicit numerical defaults are wall_um = 2, hmax_mm = 1, growth = 1.18, le_mm = 0.05, inlet_mm = 2, iterations = 8000, min_iterations = 1500, cauchy_window = 1000, cauchy_eps = 1e-7, limiter = VAN_ALBADA_EDGE, cfl = 10 and cfl_max = 20. These are computational choices, not measured inputs. Target wall y+ is about 1 and must be verified after solving. Rank allocation and runtime are execution-environment choices.

The globally refining mesh ladder is **[1.0, 0.7, 0.5]**. First-cell sizes are nominally 2.0/1.4/1.0 micrometres, with largest passage cells 1.0/0.7/0.5 mm; every spacing scales by the level factor. The adapter increases each iteration ceiling by 1/f. The finest solution is the prediction, and three successful levels permit GCI estimation. Require iterative convergence, conservation, resolved discretization uncertainty and solver/quantity validation-envelope coverage before treating predictions as evidence; merely specifying a ladder proves none of these.

## 7. Defaults, open questions and unrepresentable features

The contract records these open questions verbatim:

- The packet does not specify air composition or gasConstant. Use the adapter default 287.058 J/kg/K with provisional standard uncertainty 0.287058 J/kg/K; this uncertainty is assumed, not measured.
- The packet does not specify muRef. Use the adapter default 1.716e-5 Pa s with provisional standard uncertainty 3.432e-7 Pa s; transport-property uncertainty remains unvalidated.
- The packet does not specify the viscosity reference-temperature convention. Use tRef = 273.15 K paired with muRef, with zero uncertainty for this defined normalization temperature.
- The packet does not specify sutherlandConstant. Use the adapter default 110.4 K with provisional standard uncertainty 5.52 K; confirm the transport law if additional source data become available.
- The packet does not specify prandtl. Use the adapter default 0.72 with provisional standard uncertainty 0.02; the heat-transfer sensitivity is unverified.
- The packet does not specify periodic-cut shape. Use the documented oblique planes x+y = -25 and 32.5 mm; this computational choice preserves the unchanged vane and exact 57.5 mm pitch.
- Turbulence length scale or viscosity ratio, wall roughness and transition data are not supplied. Use the adapter's standard k-omega SST treatment; its model-form effect on MUR235 heat transfer is not established by this draft.
- The CSV S coordinate is cumulative polygon distance, whereas a solver may integrate its discretized CAD section. Verify the leading-edge zero, pressure/suction signs and distance mapping without refitting, shifting or rescaling the supplied vane.
- The full-span passage uses symmetry caps to represent the source's two-dimensional mid-span flow; physical endwall and finite five-vane effects are outside this requested one-periodic-passage model.
- The proposed numerical defaults and three-level ladder have not run. Achieved wall y+, iterative convergence, conservation, grid-convergence uncertainty and solver/quantity validation-envelope coverage remain to be verified before predictions are evidence.
- Changed (revision 1, reviewer notes): in cascadeRans.settings, add limiter = VAN_ALBADA_EDGE and remove limiter_freeze. Evidence is prospectively registered as LS-89 attempt 157 in truth/calibration-log.yaml, method results/_spikes/opengrid-consultancy-ls89-limiter/METHOD.md. Controlled same-mesh diagnostics found that the frozen node-based Venkatakrishnan limiter makes curved wall nodes first order and creates the MUR235 mesh-dependent wall-temperature/heat sawtooth; the edge limiter removed that response on two independent mesh families and converged without a frozen limiter. Formal Azure evidence is still required. Every other contract value is retained.

The schema represents periodic pairing by the boundary roles and SU2 pitch/axis settings; descriptions supply the exact translation. Surface-series abscissa definitions likewise live in descriptions and the adapter's quantity implementation. No unsupported schema fields are invented. The prescribed wall temperature represents the short-duration heat-transfer test; no transient solid heating is requested.

## 8. Run log

| stage | verdict | note |
|---|---|---|
| Source inventory and SHA-256 | Complete | Exactly three source files; full hashes recorded in both deliverables. |
| Read-only CAD inspection | Complete | OpenCascade import: valid, one solid, three faces; volume, bounds, periodic clearances and seed distances recorded above. No CAD generated or edited. |
| Input and analytic checks | Complete | SI pressure conversions, rounded exit Mach consistency, 112.15 K denominator, 57.5 mm translation and geometric fluid-volume expectation checked. |
| Assembly contract check | Passed, no warnings | Required parameter tolerances were added after the initial schema check. The checker then printed ok: with 2 bodies, 1 joint, 0 transmissions and 1 simulation; exit status 0. |
| Assembly construction and CFD | Not run in this drafting task | Derived body, boundary coverage, solver execution, y+, conservation, GCI and validation-envelope coverage remain for later stages. |

Validation command, run from `/Users/stdio/dev/opencad`:

```sh
.venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-ls-89 --name ls-89
```
