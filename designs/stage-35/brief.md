# stage-35 — assembly brief

## 1. Intent and configuration

Analyse NASA Stage 35 from the supplied CAD in mm, with +z downstream and origin on the axis at the rotor hub leading edge. The rotor turns about +z, while stator, hub pieces and casing are fixed. Build the annular fluid domain around both blade rows, resolve the rotor tip gap, and name inlet, outlet, rotor, stator, hub, casing and rotor-stator interface boundaries. Use the packet standard-day inlet conditions and measured corrected speeds for nominal 100 percent speed-line cases choke, peak and nearstall. Choke is set by sufficiently low outlet static pressure; peak and nearstall by corrected whole-annulus orifice mass flow. Predict choke flow, peak and nearstall stage total pressure ratio, total temperature ratio and adiabatic efficiency, and the optional radial blade-element-coordinate pressure profile. Use compressible RANS on a three-level mesh ladder with a conservative pitch-changing interface or a common periodic/full annulus domain.

Use five physical STEP solids unchanged at scale 1 in their shared frame. CAD controls shape, handedness and placement; the packet controls operating conditions and reduction. Tables document geometry; element-table cm values convert to mm by multiplying by 10. No measured performance result is an input or acceptance band. Six body instances comprise five physical solids and one two-cell air compound, giving seven exported solids. No part contracts or CAD are created by this draft.

Selected analysis: SU2 v8 compressible steady RANS, SST, unequal-pitch conservative mixing planes. Rotor 36 blades / 10 deg; stator 46 vanes / 7.826086956521739 deg. A common periodic alternative is 180 deg (18 rotor blades, 23 vanes), or a full annulus. Nominal design speed 17188.7 rpm does not replace measured case speeds. Parameter tolerances are definition/rounding or geometric inspection allowances; they are not experimental input uncertainties.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| `sources/casing.step` | cad | authoritative | `c44af484d58a7a14554ce82842ae30185633805247c594be599929198be6af4a` | Authoritative physical solid, mm, common frame; preserve identity import. |
| `sources/hub_front.step` | cad | authoritative | `7cfb36cccf3f947398ab736789debed2ffa5a1e18c1357dceb4d56fc4b413743` | Authoritative physical solid, mm, common frame; preserve identity import. |
| `sources/hub_rear.step` | cad | authoritative | `e9f98cabcdc1b8f5c853a9dbde6e0cf6f18cab1347592906385540f96d4d8619` | Authoritative physical solid, mm, common frame; preserve identity import. |
| `sources/rotor.step` | cad | authoritative | `c2e90dae6609e3bfde690967698f876111aa7b90f39f812bb0309fb823464f1c` | Authoritative physical solid, mm, common frame; preserve identity import. |
| `sources/rotor35-elements.csv` | table | authoritative | `c0e11b452c1f27133332a69839bc25233ec54f35eb866e7cbd6c2b47e1fab260` | 11 geometry rows; length columns in cm (multiply 10 for mm), angles in deg, percent_span_from_tip labels design streamlines; no performance targets. |
| `sources/rotor35-sections.csv` | table | authoritative | `ec2e9e6102d466f803a9387e71bdd4797f34d1446b1044ee073ea870d6e70dba` | Geometry section ordinates in mm, setting angles in deg; preserve supplied CAD, use table for provenance. |
| `sources/stage35-flowpath.csv` | table | authoritative | `f910db55faa2afd37b6a873b25efd5b3bb04831359aba91a094ab1a5e38078bf` | Hub/casing z/r in mm; table extends upstream of solid envelope. CAD controls structural details. |
| `sources/stage35-packet.md` | text | authoritative | `784019dfdb149eef2e05440fc56d1245f4a240cec6597e6bba063a4f3e27ebbe` | Authoritative frame, modeled gaps, standard-day inlet, measured operating inputs and measurement reduction; no performance targets. |
| `sources/stator.step` | cad | authoritative | `e35159727f28d03c1e7c94f8ceb67dc94a20f6cad2a220eccd846f8568a973fc` | Authoritative physical solid, mm, common frame; preserve identity import. |
| `sources/stator35-elements.csv` | table | authoritative | `ad8e269b11468196907429f55942ceba69125bcb5dc77a540b0d1a1f4ef9004b` | 11 geometry rows; length columns in cm (multiply 10 for mm), angles in deg, percent_span_from_tip labels design streamlines; no performance targets. |
| `sources/stator35-sections.csv` | table | authoritative | `da0a520ebbeb704383b97e1cd5447643f2582d64217c9b323b6a19d901ba8569` | Geometry section ordinates in mm, setting angles in deg; preserve supplied CAD, use table for provenance. |

All 11 source hashes were computed from bytes. The packet supplies the relevant statements from Reid and Moore, NASA TP-1337/1338 (1978), and Celestina and Mulac (2009), NTRS 20120012587. Separate reports and the mentioned derivation report were not supplied. Rotor sections: 278 ordinate rows / 12 sections; stator: 331 rows / 10 sections; each element table: 11 geometry rows. No performance targets were read.

## 3. Bill of materials

| body | kind | design | material | source | notes |
|---|---|---|---|---|---|
| `casing` | purchased / solid | direct STEP import | unspecified | `sources/casing.step` | Fixed casing, 10 mm radial structural thickness; 3 mm recess over z=44..90 seats the stator liner. Preserve exact inner-wall profile and both axial extensions. |
| `rotor` | purchased / solid | direct STEP import | unspecified | `sources/rotor.step` | 36 blades at 10 deg pitch and their rotating hub ring, structural bore R150 mm, ring z=-2..43.5. Its end faces seat against the fixed hub pieces. Preserve blade handedness and phase, nominal inlet hub/tip ratio 0.70 and modeled radial tip clearance 0.400 mm. Blade skin reaches z=42.4185315. |
| `stator` | purchased / solid | direct STEP import | unspecified | `sources/stator.step` | 46 fixed vanes at 360/46 deg pitch, attached to a fixed 3 mm outer shroud liner at z=44..90, seated in the casing recess. Vane skin spans z=45.963807..86.566893. Inner tips have modeled radial clearance 0.762 mm to the stationary rear hub. |
| `hub_front` | purchased / solid | direct STEP import | unspecified | `sources/hub_front.step` | Fixed front hub, structural bore R150 mm, flow-facing profile documented by stage35-flowpath.csv, z=-76.2..-2. Annular butt face z=-2 meets the rotor hub ring with no modeled seal gap. |
| `hub_rear` | purchased / solid | direct STEP import | unspecified | `sources/hub_rear.step` | Fixed rear hub, structural bore R150 mm, flow-facing profile documented by stage35-flowpath.csv, z=43.5..154. Butt face z=43.5 meets the rotor hub ring. The hub remains stationary beneath the stator and preserves its 0.762 mm radial gap. |
| `air` | derived / fluid | assembly source builds | ideal-gas air | five physical solids | Full annulus, two adjacent cells split at z=43.5. |

Purchased denotes source import, not a commercial replacement. Every supplied solid remains physical, not construction-only geometry. All hub structural bores are R150 mm and are excluded from the aerodynamic domain. Solid material properties are unnecessary for this fluid-only study.

Read-only OpenCascade inspection, using adaptive volume quadrature at epsilon 1e-8:

| body | bbox min mm | bbox max mm | volume mm3 | solids / validity |
|---|---|---|---:|---|
| casing | [-266.54, -266.54, -76.2] | [266.54, 266.54, 154.0] | 3,428,894.468 | 1 / valid |
| rotor | [-251.1568301, -251.1568301, -2.0] | [251.1568301, 251.1568301, 43.5] | 1,841,294.214 | 1 / valid |
| stator | [-245.9374463, -245.9374463, 44.0] | [245.9374463, 245.9374463, 90.0] | 366,234.217 | 1 / valid |
| hub_front | [-177.6123053, -177.6123053, -76.2] | [177.6123053, 177.6123053, -2.0] | 1,951,342.842 | 1 / valid |
| hub_rear | [-194.31, -194.31, 43.5] | [194.31, 194.31, 154.0] | 5,047,968.644 | 1 / valid |

Assembled rest envelope: [-266.54,-266.54,-76.2] to [266.54,266.54,154.0] mm. Its 0.05 mm allowance is an inspection tolerance, not a source manufacturing tolerance.

## 4. Frames, joints and motion

Every own frame is the common source frame: origin on axis at rotor hub leading edge, +z downstream, source +x retained and +y completing a right-handed frame. Assembly frame equals casing frame. Every joint has parent casing; both local frames use origin [0,0,0], axis [0,0,1], ref [1,0,0], offset 0 mm and angle 0 deg. A frame origin need not lie in material.

| joint | child | kind | drive / limits |
|---|---|---|---|
| rotorSpin | rotor | revolute | positive speedRpm per case; nominal reference 17188.7 rpm; unrestricted continuous spin |
| statorFixed | stator | rigid | fixed |
| hubFrontFixed | hub_front | rigid | fixed |
| hubRearFixed | hub_rear | rigid | fixed |
| airFixed | air | rigid | rest geometry only, not a velocity constraint |

The five joints form a tree with every non-datum child attached once. Transmissions: none. Rotor blades and ring rotate together; stator, liner, casing and both hubs have zero absolute wall velocity. Preserve rotor/hub zero-gap butt seams at z=-2 and 43.5 and the liner/casing seat over z=44..90. Sweep rotorSpin through 0..10 deg in 24 steps against all four fixed physical bodies, excluding rest-pose air. One rotor pattern period exercises every relative phase. Acceptance includes all ten physical-body pairs. Conservative noncontact lower bounds are 45.99 mm for front hub/stator, 59.87 mm for front hub/casing and 43.17 mm for rear hub/casing, derived from source axial/radial envelopes.

The modeled radial gaps are 0.400 mm rotor/casing and 0.762 mm stator/rear-hub. On tapered walls the measured rotor minimum Euclidean distance is 0.3765545648 mm; the stator geometric estimate is about 0.7561 mm. Acceptance bands distinguish these nearest distances from radial gaps. Seats may touch with no volume intersection. Rotor/stator complete axial envelopes guarantee at least 0.5 mm separation.

## 5. Fluid regions and named boundaries

Build annularFlow / air from exact casing and hub wetted profiles minus rotor and stator, capped at z=-25 (normal -z) and +110 (normal +z). The stator liner closes the casing recess. Exclude the R150 structural bore and outside atmosphere. Split at z=43.5, retaining two adjacent un-fused cells in a single compound, with two opposite interface faces and no baffle, thickness, gap or overlap. Blade skins end at 42.4185315 and begin at 45.963807 mm, so the interface is in the real inter-row gap and at the rotor/rear-hub seam. It differs from approximate station 2 at 45 +/-5 mm.

Primary seed [210,0,-15] mm: nearest solid 21.8371553 mm, nearest cap 10 mm. Downstream cell seed [215,0,100]: nearest solid 15.5424932 mm, cap 10 mm. Both exceed the 1 mm requirement. These distances were measured against all five source solids.

Exact integration of piecewise-linear flowpath frusta over -25..110 gives gross annulus 10,969,396.238 mm3. Rotor STEP minus backing ring (1,558,600.419) gives exposed blades 282,693.795 mm3. Stator STEP minus 3 mm liner (210,528.457) gives exposed vanes 155,705.760 mm3. Estimated air union is 10,530,996.682 mm3 with +/-1 percent derivation band [10,425,686.716,10,636,306.649]. Cell estimates are 6,233,187.999 and 4,297,808.684 mm3; exact Boolean construction remains to be checked. Adaptive volume integration at epsilon 1e-6, 1e-7 and 1e-8 changed rotor volume by at most 0.046365 mm3 and stator volume by 0.000927 mm3; the finest integration is used above.

Inlet hub/casing radii: 175.4538162 / 256.3656542 mm; outlet: 193.8891262 / 238.3317476; interface: 187.4556648 / 243.0346088. Solid endwalls extend from -76.2 to 154 mm, beyond the fixed fluid cuts.

| boundary | role | selector on air | interpretation |
|---|---|---|---|
| inlet | inlet | plane z=-25.0, normal [0.0, 0.0, -1.0] | Station 1 uniform total conditions, axial no-swirl inlet. |
| outlet | outlet | plane z=110.0, normal [0.0, 0.0, 1.0] | Station 3 averaged static pressure; sufficiently low pressure for choke, pressure search for mass-flow-controlled cases. |
| rotorStatorInterface | interface | plane z=43.5, normal [0.0, 0.0, 1.0] | Rotor-cell outward face; paired with statorRotorInterface, conservative pitch-changing mixing plane. SU2 mixout1, never a wall. |
| statorRotorInterface | interface | plane z=43.5, normal [0.0, 0.0, -1.0] | Stator-cell outward face; paired with rotorStatorInterface, same annulus/opposite normal. SU2 mixin2, never a wall. |
| rotor | rotating_wall | touching rotor | All wetted blades AND rotating hub ring; velocity follows rotorSpin. Smooth no-slip adiabatic wall. |
| stator | wall | touching stator | Fixed vanes AND wetted outer shroud liner. Smooth no-slip adiabatic wall. Zero absolute wall velocity. |
| hubFront | wall | touching hub_front | Fixed upstream hub, upstream member of the hub boundary family. Smooth no-slip adiabatic wall. Zero absolute wall velocity. |
| hubRear | wall | touching hub_rear | Fixed downstream hub, including beneath stator; downstream hub boundary family. Smooth no-slip adiabatic wall. Zero absolute wall velocity. |
| casing | wall | touching casing | Fixed wetted casing faces; exclude solid-solid liner seating surfaces. Smooth no-slip adiabatic wall. Zero absolute wall velocity. |

The interface transfers conservative flux with unequal pitches: 36 times rotor passage flow must equal 46 times stator passage flow. SU2 creates each row periodic pair; the full-annulus CAD has no azimuthal cuts. All physical walls are smooth, no-slip and adiabatic; wallTemperatureK is absent. Verify every exposed face is classified, with only the intended interface pair coincident. The hub boundary family comprises hubFront and hubRear; a single touching selector cannot name two source bodies.

## 6. Operating cases, observables and simulation inputs

Uniform axial ideal-gas inlet, zero swirl: total pressure 101300 Pa and total temperature 288.2 K. These are the packet rounded standard-day values. N_corr=N/sqrt(T01/288.2); mdot_corr=mdot*sqrt(T01/288.2)/(P01/101300). Corrections are unity here. Do not substitute 101325 Pa, 288.15 K or one nominal speed for every reading.

| case / reading | corrected rpm | whole-annulus mass-flow input kg/s | outlet static Pa | split |
|---|---:|---|---|---|
| choke / 4004 | 17220.2 | not prescribed | 100000.0 | development |
| peak / 3978 | 17119.1 | 20.82 | searched | development |
| nearstall / 3976 | 17218.5 | 18.2 | searched | held_out |

March choke -> peak -> nearstall on every ladder level, warm-starting in that order. Choke 100000 Pa is the initial trial only: repeat at successively lower pressure until flow no longer increases within numerical uncertainty, documenting final pressure and plateau. The experimental maximum-flow choke proxy is distinct from this numerical demonstration. Peak and nearstall impose measured corrected whole-annulus orifice flow, not survey-integrated flow or PR/efficiency. Nearstall results remain separate for held-out scoring.

InputValue records below preserve provenance. Executable boundary and speed controls are operating-case values selected by p0_key, t0_key, speed_key, outlet_key and mass_flow_key. Case-qualified inputs are bookkeeping, not new adapter controls. Turbulence viscosity-ratio/Prandtl records document actual generated defaults, not supported overrides. No uncertainty is fabricated for measured operating inputs whose uncertainties were absent.

| item | value | unit | provenance | source / formula / rationale |
|---|---|---|---|---|
| `gamma` | 1.4 | - | stated | sources/stage35-packet.md / Measurement reduction |
| `gasConstant` | 287.058 | J/kg/K | defaulted | User-supplied SU2 adapter specification. Ideal-gas dry-air default; composition absent; provisional uncertainty 0.1 percent. Uncertainty is assumed, not measured. Standard uncertainty 0.287058 J/kg/K. |
| `muRef` | 1.716e-05 | Pa s | defaulted | User-supplied SU2 adapter specification. Sutherland air viscosity default; provisional uncertainty 2 percent. Uncertainty is assumed, not measured. Standard uncertainty 3.432e-07 Pa s. |
| `tRef` | 273.15 | K | defaulted | User-supplied SU2 adapter specification. Defined Sutherland reference convention paired with muRef. Zero uncertainty applies to this convention, not physical temperature. Uncertainty is assumed, not measured. Standard uncertainty 0.0 K. |
| `sutherlandConstant` | 110.4 | K | defaulted | User-supplied SU2 adapter specification. Sutherland air constant default; provisional uncertainty 5 percent. Uncertainty is assumed, not measured. Standard uncertainty 5.52 K. |
| `prandtl` | 0.72 | - | defaulted | User-supplied SU2 adapter specification. Molecular Prandtl default; provisional uncertainty 0.02. Uncertainty is assumed, not measured. Standard uncertainty 0.02 -. |
| `inletTotalPressurePa` | 101300.0 | Pa | stated | sources/stage35-packet.md / The machine and frame; actual controls repeated in every case |
| `inletTotalTemperatureK` | 288.2 | K | stated | sources/stage35-packet.md / The machine and frame; actual controls repeated in every case |
| `inletFlowAngleDeg` | 0.0 | deg | stated | sources/stage35-packet.md / The machine and frame; actual controls repeated in every case |
| `inletTurbulencePct` | 3.0 | % | defaulted | Inlet turbulence unreported; documented SU2 default 3 percent. Provisional standard uncertainty 2 percentage points, not measured. Standard uncertainty 2.0 %. |
| `turbulentViscosityRatio` | 10.0 | - | defaulted | Read-only SU2 stage_config output emits FREESTREAM_TURB2LAMVISCRATIO=10; this sets effective k/omega length-scale closure, not a fixed metre length. Metadata of generated default, not a supported override control. Provisional standard uncertainty 5. Standard uncertainty 5.0 -. |
| `turbulentPrandtl` | 0.9 | - | defaulted | Read-only stage_config output emits PRANDTL_TURB=0.9. Metadata of generated default, not a claimed adapter override. Provisional standard uncertainty 0.05. Standard uncertainty 0.05 -. |
| `choke.speedRpm` | 17220.2 | rpm | measured | sources/stage35-packet.md / Operating points, reading 4004; The machine and frame for inlet. Provenance records in stageRans.inputs. |
| `choke.outletStaticPressurePa` | 100000.0 | Pa | stated | sources/stage35-packet.md / Operating points, reading 4004; The machine and frame for inlet. Provenance records in stageRans.inputs. |
| `peak.speedRpm` | 17119.1 | rpm | measured | sources/stage35-packet.md / Operating points, reading 3978; The machine and frame for inlet. Provenance records in stageRans.inputs. |
| `peak.massFlowKgs` | 20.82 | kg/s | measured | sources/stage35-packet.md / Operating points, reading 3978; The machine and frame for inlet. Provenance records in stageRans.inputs. |
| `nearstall.speedRpm` | 17218.5 | rpm | measured | sources/stage35-packet.md / Operating points, reading 3976; The machine and frame for inlet. Provenance records in stageRans.inputs. |
| `nearstall.massFlowKgs` | 18.2 | kg/s | measured | sources/stage35-packet.md / Operating points, reading 3976; The machine and frame for inlet. Provenance records in stageRans.inputs. |

Unreported inlet turbulence uses 3 percent intensity and generated turbulent/laminar viscosity ratio 10 as an effective k/omega length-scale closure. No fixed length in metres is asserted; report its implied inlet scale for each case and sensitivity. Generated turbulent Prandtl is 0.9. The assumed uncertainties are model assumptions, not instrument data.

| observable | quantity | unit | case | location | averaging / simulation |
|---|---|---|---|---|---|
| massFlowChoke | mass_flow | kg/s | choke | station-3 annular plane | steady / stageRans |
| pressureRatioPeak | total_pressure_ratio | - | peak | station-3 annular plane | steady / stageRans |
| temperatureRatioPeak | total_temperature_ratio | - | peak | station-3 annular plane | steady / stageRans |
| efficiencyPeak | isentropic_efficiency | - | peak | station-3 annular plane | steady / stageRans |
| pressureRatioStall | total_pressure_ratio | - | nearstall | station-3 annular plane | steady / stageRans |
| temperatureRatioStall | total_temperature_ratio | - | nearstall | station-3 annular plane | steady / stageRans |
| efficiencyStall | isentropic_efficiency | - | nearstall | station-3 annular plane | steady / stageRans |
| pressureRatioSpanPeak | total_pressure_ratio | - | peak | stator TE design-streamline coordinate | steady / stageRans |

Scalar location [216.1104368932,0,110] mm labels an annular integration plane, not a point sample. Stage ratios are station 3 / station 1. Total temperature is mass averaged. PR=(mass_average((P0/P01)^((gamma-1)/gamma)))^(gamma/(gamma-1)), circumferentially and radially; gamma=1.4. Efficiency=(PR^((gamma-1)/gamma)-1)/(TR-1), as a fraction. Uniform inlet makes mass/energy inlet averages equal. Emulate nine radial by nine circumferential positions and average two probe sets if those records become available; otherwise explicitly document continuous-integral versus discrete-survey reduction.

Also report direct rotor PR, TR and efficiency from separate zone-field extraction, identifying the plane (interface 43.5 mm versus approximate station 2 at 45 mm). A body/location label alone does not change native stage outputs. No inter-row measurements existed: experimental rotor temperature was mass-averaged stator-exit temperature, pressure was reconstructed as the arithmetic mean of the three highest circumferential total pressures, and static pressure/angle used continuity and radial equilibrium. Keep direct rotor predictions separate from that reconstruction.

Optional pressureRatioSpanPeak uses s=100*(r_TE-192.38)/(240.11-192.38), hub to casing. Coordinate endpoints [192.38,0,84.07] and [240.11,0,86.44] mm come from stator element TE entries; the label 50 streamline is [216.56,0,85.23] and maps to 50.6599623 percent TE span. Pair rotor/stator rows by percent_span_from_tip and convert stator outlet_radius_cm/outlet_z_cm by 10. Reference stage element ratios multiply survey-reduced row ratios; no reference values are inserted here. Native line output is an outlet-radius series: require validated streamline transport/remapping before releasing the optional comparison. TE coordinates are not z=110 survey radii.

Simulation stageRans: cfd_compressible / su2, cases in speedline order, bodies [air,rotor,stator,hub_front,hub_rear,casing], passage=stage. Settings rows and shroud_bodies use JSON strings [rotor,stator] and [casing], blade_counts [36,46], interfaces_mm [43.5]. Include the row-attached stator liner in extracted flowpath geometry. SU2 builds a structured mesh from placed solids; air supplies bounds. JSON settings are schema-valid, with driver interpretation left for execution verification.

Three global mesh factors 1.0/0.8/0.64; base wall_um=2, hmax_mm=1, growth=1.18, le_mm=0.05, inlet_mm=2, span_hmax_mm=1.5, gap_cells=16. First-cell targets 2.0/1.6/1.28 um; verify actual layers, both rotor-tip/stator-hub gaps and y+ about 1. Iteration ceiling 8000 scales with refinement, minimum 1500; cauchy_window 1000, cauchy_eps 2e-7, rotation ramp 1000, CFL 10 capped 20. Keep rotor slope limiter active: omit limiter_freeze. Numerical choices are not source measurements.

Pressure search: tolerance 0.002, step_iterations 1500, settle_steps 2, max_steps 14; start 100000 Pa, step 4052 Pa (4 percent inlet total pressure), maximum step 15195 Pa (15 percent), hinted fine-grid step 1013 Pa (1 percent). Three globally refined levels supply GCI; use finest prediction and require refinement_tolerance 0.05, iterative convergence and interface conservation. Neither warm starts nor pressure hints replace flow targeting. No automatic choke sweep or coordinate remapper is claimed.

Read-only stage_config inspection confirmed SST, intensity 0.03, eddy-viscosity ratio 10, turbulent Prandtl 0.9, 10/7.82608695652 deg periodicity, mixout1/mixin2 and positive choke rotation 1803.29513 rad/s. This is configuration evidence only. Current validation-envelope coverage has no Stage-35 mass-flow/PR/TR/efficiency evidence; a converged ladder alone does not establish validated predictive coverage.

## 7. Defaults, open questions and unrepresentable features

1. Inlet turbulence intensity and length scale were not measured: use 3 percent (provisional standard uncertainty 2 percentage points) and generated eddy-viscosity ratio 10 (u=5) as the effective length-scale closure. Report the inlet k/omega-derived scale and sensitivity; no fixed metre-scale value is known.
2. Air composition and transport data are absent: use R=287.058 J/kg/K (u=0.287058), muRef=1.716e-5 Pa s (u=3.432e-7), tRef=273.15 K (u=0 for the reference convention), S=110.4 K (u=5.52), molecular Pr=0.72 (u=0.02), and turbulent Pr=0.9 (u=0.05). These standard uncertainties are assumed, not measured.
3. Wall roughness, transition and heat-transfer data are absent; assume smooth, fully turbulent, no-slip adiabatic walls. Solid materials, fasteners, bearings and seals are unspecified and outside this aerodynamic reconstruction.
4. The 0.400 mm rotor and 0.762 mm stator radial gaps are later reconstruction inputs; independent 1978 measured clearances and uncertainties are unavailable. Preserve supplied CAD and structural rings; the separately mentioned derivation report was not supplied.
5. Exact survey stations and nine-by-nine, two-probe sampling coordinates/raw data are unavailable. Required cuts are -25 and 110 mm; approximate station 2 is 45 +/-5 mm from a schematic, not an instrument uncertainty. Use continuous mass/energy reductions and document differences from discrete probe emulation.
6. The 100000 Pa choke pressure is an initial trial only. Lower-pressure repeat solves must establish a flow plateau within numerical uncertainty; the described adapter does not automate this sweep. Peak and nearstall outlet pressures must be searched from stated orifice-flow inputs.
7. The optional pressureRatioSpanPeak requires validated mapping from the station-3 field to published design streamlines and stator trailing-edge radii. A native outlet-percent-span series or TE-coordinate line alone does not implement this; leave the optional comparison unreported until verified.
8. Direct rotor ratios and efficiency require separate rotor-zone/station-2 field extraction, not established by native stage observables. Keep direct predictions distinct from the experimental station-3 reconstruction and its three-highest-circumferential-pressure convention.
9. Exact air Boolean volume, two-cell topology, boundary coverage, gap preservation and motion clearances require assembly verification. The 10,530,996.682 mm3 volume has a provisional 1 percent derivation band. JSON-string row/shroud settings are schema-valid; stage-driver parsing remains an execution check. Confirm row geometry includes the stator-attached liner when shroud_bodies lists casing; the casing recess must not become fluid through the liner.
10. No CFD has run. Both gaps, y+ about 1, whole-annulus interface conservation, convergence, three-level GCI and Stage-35 solver/quantity validation-envelope coverage remain unverified. Existing SU2 coverage concerns other cascade quantities; steady passage RANS cannot establish an unsteady rotating-stall boundary.
11. Changed (revision 1, reviewer notes): add only `stageRans.settings.edge_elements_csv` as the JSON mapping `{"rotor":"sources/rotor35-elements.csv","stator":"sources/stator35-elements.csv"}` and `edge_blend_mm: 2.54`. OpenGrid interprets half each table's inlet/outlet thickness as the circular analysis-edge radius, preserves the supplied CAD apex, and records the deviation. Evidence is prospectively registered as Stage 35 attempts 298 and 299, methods `results/_spikes/opengrid-consultancy-stage35-edges/METHOD.md` and `FINE.md`. The supplied STEP, truth geometry, source tables, flow path, clearances, stations, leakage, physical and numerical settings, operating cases, observables, thresholds and ladder are unchanged.
12. Changed (revision 2, reviewer notes): add only `stageRans.settings.edge_round_trailing: false`. This preserves the revision 1 source-backed leading-edge reconstruction while leaving the supplied trailing edges unchanged, because the ordinary full-edge O-H probe folded four root passage cells and leading-only passed the mesh discriminator. Evidence is Stage 35 attempt 300, `results/_spikes/opengrid-consultancy-stage35-edges/LEADING-ONLY.md`. Every other contract value is unchanged.
13. Changed (revision 3, reviewer notes): remove only the `stator` entry from `stageRans.settings.edge_elements_csv`, leaving `{"rotor":"sources/rotor35-elements.csv"}`. Retain `edge_blend_mm: 2.54` and `edge_round_trailing: false`. Evidence is Stage 35 attempt 301, `results/_spikes/opengrid-consultancy-stage35-edges/ROTOR-ONLY.md`. Every other contract value is unchanged.

## 8. Run log

| stage | verdict | note |
|---|---|---|
| Source inventory | complete | 11 full hashes; packet and geometry tables read. |
| Source CAD inspection | complete, independently checked | Five valid one-solid STEP inputs; envelope agrees within 4.1e-8 mm. Adaptive volume quadrature corrected initial default-integration estimates; epsilon ladder variation below 0.047 mm3. Seeds and revised fluid estimate recorded. |
| SU2 configuration inspection | complete, read only | Correct pitches, mixing-plane markers and generated turbulence defaults; no mesh or solver run. |
| Assembly draft | written | Only assembly.yaml and brief.md; no CAD or part contracts. |
| Assembly contract check, first pass | corrected | Checker required tolerances on all parameters and formula provenance for two derived coordinates; added definition/rounding or inspection allowances, not experimental uncertainties. |
| Assembly contract check | ok, no warnings | Required command returned 6 bodies, 5 joints, 0 transmissions, 1 simulation; rechecked after final edits. |
| Construction / CFD | not run | Geometry construction, mapping and convergence remain downstream work. |
