# rotor-37 — assembly brief

## 1. Intent and configuration

Analyse NASA Rotor 37 at 100 % speed from its supplied CAD. Place the bladed rotor, the stationary front and rear hub and the casing as supplied (mm, z the machine axis with the flow toward +z, the origin on the axis at the blade's hub leading edge); the rotor turns on a revolute joint about +z at 17188.7 rpm, the hub pieces and the casing are fixed. Build the fluid body of the annular flow path between hub and casing over the supplied-solid extents from the physical inlet at z = -60.0 mm to the physical outlet at z = 130.0 mm around the blades, and name the inlet, the outlet, the rotor, hub and casing surfaces as boundaries. Retain NASA station 1 (z = -41.9 mm) and station 4 (z = 106.7 mm) as interior measurement datums for the official scalar reductions, not as boundary conditions. Declare the three operating points of the packet in the order choke, peak, nearstall (choke set by a low outlet static pressure, the others by the measured whole-annulus mass flow), standard-day inlet total pressure and temperature and air as an ideal gas. Predict the choke mass flow, the total pressure ratio, total temperature ratio and adiabatic efficiency at the peak and near-stall points and retain the declared spanwise total pressure ratio profile at station 4 at peak for a future exact interior-profile implementation, with a steady compressible RANS analysis (SU2) of one rotating periodic passage with the tip gap resolved, on a three-level mesh ladder.

The four physical STEP bodies are imported unchanged; a fifth body, `air`, is derived in the assembly source. The full annulus verifies the flow domain. SU2 independently constructs one rotating periodic passage spanning 360/36 = 10 degrees. No experimental performance results are supplied as observable targets.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| sources/casing.step | cad | authoritative | `96082bba417da01ea63a91f33f7196f5f2236555a73a1bd2ce7ad9b1e2b15c4b` | Physical solid, unchanged supplied placement and frame. |
| sources/hub_front.step | cad | authoritative | `1b4c83922414d3ed27bbd1a244b5306a189b47ab780d2860a6231ab99e6f48be` | Physical solid, unchanged supplied placement and frame. |
| sources/hub_rear.step | cad | authoritative | `c3cb7d7edb6154642a817a3dd89804f8a1f002ee0e1cd7bfc1387731fdecb7b8` | Physical solid, unchanged supplied placement and frame. |
| sources/rotor.step | cad | authoritative | `446bc63d23630b256b16815cc600862cafbba6888c08bebe318d5ac445ff6b29` | Physical solid, unchanged supplied placement and frame. |
| sources/rotor37-flowpath.csv | table | authoritative | `2ae8c245c0ef8ade96429a2931dd89c97a4c8dc92b493d6dfd4b144183cf83a3` | Hub/casing radii versus z; STEP confirms constant endpoint continuations. |
| sources/rotor37-packet.md | text | authoritative | `3760987e6e907100d52ec5c9d158a04595a7f39f88a12816685df10368d99ddd` | Supplied NASA geometry, conditions and reduction packet; no performance results. |
| sources/rotor37-sections.csv | table | authoritative | `cdca7b9478152a8b6d681d39485965d524b3ca9df152b1bf07ff2ccbef6ef45f` | 21 MERIDL span rows: z/r in mm, theta1_rad/theta2_rad in radians. Assembly angles use degrees. |

Full SHA256 values were computed from every supplied source file. The packet cites the NASA Turbulence Modeling Resource Rotor 37 package and NASA TM 107310 / TM 106711; those external publications were not separately retrieved. STEP geometry governs physical bodies. The supplied CSVs explain construction and support dimensional checks; they are not instructions to refit the CAD.

## 3. Bill of materials

| body | kind | design | material | source | notes |
|---|---|---|---|---|---|
| casing | purchased, solid | Direct catalog STEP; no part design | Unspecified; no solid-property solve | sources/casing.step | Stationary datum body, complete source z=-60..130 mm. Its inner surface is the outer flow path; preserve portions beyond both fluid caps. Purchased denotes catalog STEP import. Solid material and density are unspecified and unnecessary for this fluid-only analysis. |
| rotor | purchased, solid | Direct catalog STEP; no part design | Unspecified; no solid-property solve | sources/rotor.step | One supplied solid: 36 multiple-circular-arc blades and rotating hub ring z=-2.46..45.21 mm. MERIDL geometry has 21 span rows, leading-edge hub-to-tip radius ratio 0.70, aspect ratio 1.19, tip solidity 1.29, design tip speed 454.14 m/s, radial tip clearance 0.356 +/-0.05 mm. These descriptors do not authorize rebuilding or rescaling the STEP. Purchased denotes catalog STEP import. Solid material and density are unspecified and unnecessary for this fluid-only analysis. |
| hub_front | purchased, solid | Direct catalog STEP; no part design | Unspecified; no solid-property solve | sources/hub_front.step | Stationary front hub z=-60..-2.46 mm; downstream annular face adjoins rotor ring at z=-2.46 with zero source gap. Its outer surface is the upstream inner flow path. Purchased denotes catalog STEP import. Solid material and density are unspecified and unnecessary for this fluid-only analysis. |
| hub_rear | purchased, solid | Direct catalog STEP; no part design | Unspecified; no solid-property solve | sources/hub_rear.step | Stationary rear hub z=45.21..130 mm; upstream annular face adjoins rotor ring at z=45.21 with zero source gap. Its outer surface is the downstream inner flow path. Purchased denotes catalog STEP import. Solid material and density are unspecified and unnecessary for this fluid-only analysis. |
| air | derived, fluid | Built in assembly source | Air, ideal gas | Placed casing, hubs and rotor | One connected full-annulus fluid solid built from placed STEP surfaces between the casing inner wall and outer hub surfaces, minus all rotor material, capped at the physical boundaries z=-60.0 and 130.0 mm. Select the seeded annular component; exclude the shaft-side hub cavity and casing exterior. Preserve the tip gap and source frame. SU2 independently builds one periodic passage; this CAD body remains the full annulus. |

`purchased` denotes direct STEP import in this analysis task. Each source contains one valid solid; the completed assembly must contain these four plus one derived fluid solid. No modelled part contracts, construction-only bodies, supports or additional seals are required.

## 4. Frames, joints and motion

Units are mm and degrees. The stationary casing is the datum. Each body's own frame is the unchanged common source frame: origin on the axis at the axial position of the blade hub leading edge, +z downstream, +x and +y preserved. The assembled rest envelope is `[-266.676398,-266.676398,-60]` to `[266.676398,266.676398,130]` mm, with tolerance 0.05 mm. Preserve complete metal extents; the fluid is capped at the same physical z=-60.0 and 130.0 mm extents, while station 1 and station 4 remain interior measurement datums.

Every parent and child joint frame has origin `(0,0,0)`, axis `(0,0,1)` and reference `(1,0,0)` in its own body frame. All rest offsets and angles are zero, preserving identity placement and the source rotor phase. Joint position and angle tolerances are 0.01 mm and 0.01 degree.

| joint | parent → child | kind | limits and drive |
|---|---|---|---|
| rotorSpin | casing → rotor | revolute | Unlimited rotation; +17188.7 rpm, `case_value: speedRpm` |
| frontHubFixed | casing → hub_front | rigid | Fixed; zero absolute velocity |
| rearHubFixed | casing → hub_rear | rigid | Fixed; zero absolute velocity |
| airFixed | casing → air | rigid | Rest-pose domain placement; does not prescribe fluid velocity |

These four joints form a tree rooted at casing. There are no transmissions. Positive rotor rotation uses the right-hand rule about +z; no mirroring or extra phase rotation is applied.

Acceptance `rotorPitch` drives `rotorSpin` through 0..10 degrees in 12 steps. One complete blade pitch exercises all distinct relative geometry against the axisymmetric stationary bodies. Check only rotor/casing, rotor/front hub and rotor/rear hub; the rest-pose fluid solid is excluded from physical collision checks. Maximum allowed intersection volume is 1e-6 mm3 per pair.

| physical pair | source minimum distance, mm | acceptance, mm |
|---|---:|---|
| rotor / casing | 0.341987588 | 0.306 ≤ gap ≤ 0.406 |
| rotor / hub_front | 0 | 0 ≤ gap ≤ 0.01; no volume interference |
| rotor / hub_rear | 0 | 0 ≤ gap ≤ 0.01; no volume interference |
| hub_front / casing | 74.455280591 | gap ≥ 74.405 |
| hub_rear / casing | 49.493424 | gap ≥ 49.443 |
| hub_front / hub_rear | 47.67 | gap ≥ 47.62 |

The packet's 0.356 ±0.05 mm tip gap is radial; the 0.341988 mm Euclidean minimum reflects the sloping casing and is inside that band. The zero-gap butt interfaces at z=-2.46 and 45.21 mm are the supplied idealization. Retain face contact without adding physical seals or axial clearances. Placed/source body agreement is 1e-5 relative volume and 0.05 mm surface distance.

## 5. Fluid regions and named boundaries

`annularFlow` builds `air` with `walls: [casing, hub_front, hub_rear]` and `minus: [rotor]`. The rotating ring completes the inner hub boundary between stationary pieces. Select the one connected annular component containing seed `(216,0,-20)` mm; exclude the shaft-side cavity inside the hub bores and the casing exterior. Remove the rotating hub and blades exactly once; retain the tip gap.

Physical inlet cap: point `(216,0,-60.0)`, outward normal `(0,0,-1)`. Physical outlet cap: point `(216,0,130.0)`, outward normal `(0,0,1)`. The seed is 26.819549 mm from its nearest solid and 40.0 mm from its nearest cap, exceeding the required 1 mm.

| interior datum | z, mm | hub radius, mm | casing inner radius, mm | section area, mm2 |
|---|---:|---:|---:|---:|
| 1 | -41.9 | 175.273970 | 256.676398 | 110464.079995 |
| 4 | 106.7 | 191.425576 | 240.919000 | 67224.470062 |

Read-only STEP sections verify that the profile endpoint radii remain constant beyond CSV z=-40.2919946..72.7380054 mm through both interior stations and onward to the physical caps. Therefore the physical inlet and outlet retain the respective station-1 and station-4 areas above. Do not extrapolate the last tabulated slopes. Boundary-area tolerance remains ±0.1 percent.

The full-annulus fluid-volume estimate is **16,068,459.958353 mm3 ±0.5 percent**, a band of 15,988,117.658561..16,148,802.258145 mm3. The previous station-bounded annulus after unchanged rotor displacement was 12,502,729.957999 mm3. The constant upstream continuation adds 18.1 × 110,464.079995 = 1,999,399.847910 mm3, and the constant downstream continuation adds 23.3 × 67,224.470062 = 1,566,330.152445 mm3, giving 16,068,459.958353 mm3. Rotor STEP volume remains 1,871,423.178370 mm3; the bare hub ring integral remains 1,646,365.197814 mm3, so blade displacement remains 225,057.980556 mm3. This is an estimate, not an executed fluid boolean. The existing ±0.5 percent relative band is unchanged and covers the measured small CSV/STEP differences (62.697 mm3 front hub, 11.196 mm3 rear hub). Derived/evaluator fluid surfaces must agree within 0.1 mm.

| boundary | role | selector on air | condition |
|---|---|---|---|
| inlet | inlet | Physical plane z=-60.0, outward -z | Uniform total conditions, axial no-swirl inflow |
| outlet | outlet | Physical plane z=130.0, outward +z | Averaged outlet static pressure, set directly or searched |
| rotorWall | rotating_wall | touching rotor | All blades and rotating hub ring; +z case speed |
| hubFrontWall | wall | touching hub_front | Stationary upstream hub |
| hubRearWall | wall | touching hub_rear | Stationary downstream hub |
| casingWall | wall | touching casing | Stationary casing inner wall |

All selectors use 0.01 mm tolerance. NASA station 1 at z=-41.9 mm and station 4 at z=106.7 mm are interior measurement datums and are not boundary conditions. All solid walls are no slip and adiabatic. Separate hub patches are required because a touching selector names one body. The full annulus has no physical azimuthal faces; SU2 creates its own 10 degree periodic pair from `blade_count: 36`. Do not add fictitious periodic cuts or use a catch-all wall to hide missing boundary coverage.

## 6. Operating cases, observables and simulation inputs

March **choke → peak → nearstall**, warm-starting each point from its predecessor. Native operating-case values hold speed, inlet conditions and the relevant outlet control. The simulation input dictionary holds only documented SU2 gas-property keys. This table records provenance for every physical operating input, including values consumed through operating_cases.

| item | value | unit | provenance | source / formula / rationale |
|---|---|---|---|---|
| all.speedRpm | 17188.7 | rpm | stated | Packet The machine / Operating points; joint drive and speed_key |
| all.inletTotalPressurePa | 101325 | Pa | stated | Packet The machine; absolute standard-day total pressure |
| all.inletTotalTemperatureK | 288.15 | K | stated | Packet The machine; standard-day total temperature |
| all.inletFlowAngleDeg | 0 | deg | stated | Packet no-swirl inflow; angle from axial toward pitch direction |
| all.inletTurbulencePct | 3; provisional u=2 percentage points | % | defaulted | Not reported; SU2 adapter default; uncertainty assumed, not measured |
| choke.outletStaticPressurePa | 100000 | Pa | stated example | Packet e.g. 100 kPa; not a measured outlet pressure or proof of choking |
| peak.massFlowKgs | 20.52 | kg/s | measured | Packet operating input; whole annulus; rounded 45.238 lbm/s |
| nearstall.massFlowKgs | 19.41 | kg/s | measured | Packet operating input; whole annulus; rounded 42.79 lbm/s |
| gamma | 1.4 | - | stated | sources/rotor37-packet.md, Measurement stations and reduction |
| gasConstant | 287.058; provisional u=0.287058 | J/kg/K | defaulted | SU2 ideal-gas air default; composition absent. Provisional standard uncertainty 0.1 percent, assumed not measured. |
| muRef | 1.716e-05; provisional u=3.432e-07 | Pa s | defaulted | SU2 Sutherland reference viscosity default, absent from packet. Provisional standard uncertainty 2 percent, assumed not measured. |
| tRef | 273.15; provisional u=0.0 | K | defaulted | Defined Sutherland reference-temperature convention paired with muRef. Zero uncertainty applies to the normalization convention, not actual gas temperature. |
| sutherlandConstant | 110.4; provisional u=5.52 | K | defaulted | SU2 air Sutherland constant default, absent from packet. Provisional standard uncertainty 5 percent, assumed not measured. |
| prandtl | 0.72; provisional u=0.02 | - | defaulted | SU2 molecular Prandtl number default, absent from packet. Provisional standard uncertainty 0.02, assumed not measured. |

Air is ideal gas as requested; density follows solved pressure and temperature, not an imposed incompressible value. All pressures are absolute. Absence of wallTemperatureK selects adiabatic walls. No measured performance results are encoded as targets. The measured mass flows are operating inputs; their passage equivalents are 0.570000 and 0.539166667 kg/s, but operating_cases must retain the whole-annulus values 20.52 and 19.41.

Choke has only explicit outletStaticPressurePa and no massFlowKgs. Peak and nearstall have only massFlowKgs, with outletStaticPressurePa absent. Native pressure continuation brackets the target then uses regula falsi to relative mass-flow tolerance 0.002: 14 steps maximum, 1500 iterations per step and up to two additional settling blocks. Stalled steps roll back and halve the pressure increment. Native defaults start increments at 4 percent, grow them to at most 15 percent, and use 1 percent increments when hinted by converged coarse-grid pressures. These are numerical search settings, not inferred experimental pressures.

To substantiate choke, repeat its converged solution with lower back pressure, for example 95000 Pa, and verify that flow no longer rises beyond numerical uncertainty. A provisional comparison criterion is 0.2 percent, assessed together with iteration/mesh uncertainty. This is a verification perturbation of the choke point, not a fourth declared packet case. The draft does not automate or claim that test.

| observable id | quantity | unit | case | reduction |
|---|---|---|---|---|
| massFlowChoke | mass_flow | kg/s | choke | NASA station 4 interior mass-flux integral through the entire annulus (36 times passage flow), with a verified choked plateau. Location identifies the station survey plane, not a scalar point sample. Physical-boundary mass conservation is reported separately; uniform station-1 conditions make its mass and energy pressure averages equal. |
| pressureRatioPeak | total_pressure_ratio | - | peak | Station 4 energy-averaged absolute total pressure / station 1 total pressure, using enthalpy-equivalent mass averaging. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| temperatureRatioPeak | total_temperature_ratio | - | peak | Station 4 / station 1 mass-averaged absolute total temperature. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| efficiencyPeak | isentropic_efficiency | - | peak | Adiabatic total-to-total compressor efficiency (PR^((gamma-1)/gamma)-1)/(TR-1), gamma=1.4; dimensionless fraction using stated station reductions. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| pressureRatioStall | total_pressure_ratio | - | nearstall | Station 4 energy-averaged absolute total pressure / station 1 total pressure, using enthalpy-equivalent mass averaging. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| temperatureRatioStall | total_temperature_ratio | - | nearstall | Station 4 / station 1 mass-averaged absolute total temperature. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| efficiencyStall | isentropic_efficiency | - | nearstall | Adiabatic total-to-total compressor efficiency (PR^((gamma-1)/gamma)-1)/(TR-1), gamma=1.4; dimensionless fraction using stated station reductions. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |
| pressureRatioSpanPeak | total_pressure_ratio | - | peak | Full circumferentially averaged station 4 total-pressure-ratio series using the adapter radial-strip reduction, divided by station 1 total pressure 101325 Pa. x=100*(r-191.425576)/(240.919-191.425576) percent span from hub to casing. The line triggers the series; endpoints are measured from STEP continuations, not extrapolated CSV slopes. Location identifies the interior station-4 survey plane, not a scalar point sample. Uniform station-1 conditions make its mass and energy pressure averages equal. |

Every observable uses `simulation: rotorRans`, `body: air`, `averaging: steady` and station-4 location `(216.172288,0,106.7)` mm. Scalar quantities are section reductions. The profile additionally uses line `[(191.425576,0,106.7),(240.919,0,106.7)]` to trigger the series, with abscissa percent span from hub to casing. Absolute total pressure is energy averaged through enthalpy equivalents; absolute total temperature is mass averaged. Efficiency is `(PR^((1.4-1)/1.4)-1)/(TR-1)`, a fraction. Uniform station-1 total pressure makes its adapter mass average consistent with the reference reduction.

The SU2 settings add exactly:

```yaml
interior_station_planes_mm: [-41.9, 106.7]
interior_station_ids: [station1, station4]
observable_station_source: interior
```

These select exact structured OpenGrid station layers and conservative native-field reductions for the official scalar values. The registered `nasa-rotor37-18-radius-rake@2` remains a side-by-side diagnostic and does not replace those conservative values without custodian approval. Physical-boundary mass conservation at z=-60.0 and 130.0 mm is reported separately. The `pressureRatioSpanPeak` observable declaration and station-4 source intent remain, and it remains listed as an optional `rotorRans` output. Under `observable_station_source: interior`, it is explicitly unavailable/censored until an exact conservative interior radial profile exists; it is never populated from the z=130 boundary profile or the `nasa-rotor37-18-radius-rake@2` diagnostic rake.

`rotorRans`: physics `cfd_compressible`, solver `su2` v8, steady k-omega SST RANS, bodies `[air, rotor, hub_front, hub_rear, casing]`. Use `passage: rotor`, `blade_body: rotor`, `shroud_body: casing`, `blade_count: 36`, `machine: compressor`; the rotor joint supplies the +z axis and speed. The stationary hubs and casing retain zero absolute velocity in the rotating frame. The adapter builds its structured mesh from placed solids, not by meshing air; the physical inlet/outlet planes at z=-60.0 and 130.0 mm bound the mesh, while the exact interior station layers supply official scalar reductions.

Exact mappings are `p0_key: inletTotalPressurePa`, `t0_key: inletTotalTemperatureK`, `outlet_key: outletStaticPressurePa`, `mass_flow_key: massFlowKgs`, `speed_key: speedRpm`. `inletFlowAngleDeg` and `inletTurbulencePct` are native case keys.

| numerical setting | value / policy |
|---|---|
| refinement | `[1.0, 0.8, 0.64]`, three globally refining levels; finest is prediction |
| wall_um / hmax_mm / growth | 2.0 micrometres / 1.0 mm / 1.18 |
| le_mm / inlet_mm / span_hmax_mm | 0.05 / 2.0 / 1.5 mm |
| gap_cells | 16 at level 1.0; finer levels refine every spacing including the gap |
| iterations / min_iterations | 8000 ceiling at level 1.0, ceiling scales as 1/f; minimum 1500 |
| cauchy_window / cauchy_eps | 1000 iterations / 2e-7 relative outlet-flow change per iteration |
| ramp_iterations | 1000; convergence window ends after speed ramp |
| cfl / cfl_max | 10 / 20 |
| limiter_freeze | Omitted; keep rotor limiter active |
| refinement_tolerance | 0.05; demonstrate GCI with all three globally refined levels |

These are numerical choices from the supplied adapter specification. The baseline wall spacing targets y+ about 1; nominal gap spacing is 0.356/16 = 0.02225 mm. First-wall sizes are 2.0/1.6/1.28 micrometres; maximum passage sizes are 1.0/0.8/0.64 mm. Measure actual tip clearance from the geometry. Check mesh quality, y+, mass balance, iteration convergence and GCI after execution. Use adapter-managed rank allocation; no runtime estimate is asserted.

## 7. Defaults, open questions and unrepresentable features

- Inlet turbulence was not reported. Use the SU2 default 3 percent with provisional standard uncertainty 2 percentage points; its effect on these predictions is unverified.
- Air composition was not reported. Use gasConstant = 287.058 J/kg/K with provisional standard uncertainty 0.287058 J/kg/K.
- Transport properties were not reported. Use muRef = 1.716e-5 Pa s (u = 3.432e-7), tRef = 273.15 K (u = 0 for the defined reference convention), sutherlandConstant = 110.4 K (u = 5.52) and prandtl = 0.72 (u = 0.02); these uncertainty estimates are assumed, not measured.
- The packet's example 100000 Pa outlet pressure must be verified to lie on a choked mass-flow plateau by lowering it further. Peak and nearstall exit pressures were not reported and must be found by the mass-flow searches.
- Wall roughness and transition data were not reported; use the adapter's smooth-wall, fully turbulent SST model and adiabatic walls. Solid materials are unspecified and are not needed for this fluid-only analysis.
- The exact derived-fluid volume, boundary coverage and motion acceptance remain to be checked after assembly construction. The 16068459.958353 mm3 volume is a table/STEP estimate with the existing 0.5 percent band; preserve the supplied zero-gap rotor/hub butt interfaces.
- The packet's verbal upstream-view rotation description is ambiguous relative to the right-hand rule. The explicit positive +z joint axis and positive 17188.7 rpm govern this contract; the source CAD is not mirrored or rephased.
- The managed-Azure mesh audit recorded 1,959,040 cells, zero nonpositive volumes/Jacobians, zero SU2-distorted cells, station1 structured column 10 with maximum plane error 7.11e-15 mm, and station4 structured column 132 with maximum plane error 4.27e-14 mm. CFD convergence and scoring remain unverified, as do choking, y+ about 1, tip-gap resolution, mass balance, GCI and solver/quantity validation coverage. Steady one-passage RANS cannot establish an unsteady rotating-stall boundary.
- Changed (revision 1, reviewer notes): extended only the annular fluid caps and physical inlet/outlet boundaries to the existing supplied-solid extents z=-60.0 and 130.0 mm; retained the endpoint areas because the STEP flow-path sections are constant continuations; updated the derived expected volume to 16,068,459.958353 mm3 with the existing 0.5 percent tolerance; kept NASA station 1/station 4 at z=-41.9/106.7 mm as interior measurement datums and all observable locations there; added the three requested interior-station settings for exact structured-layer, conservative native-field scalar reductions; documented separate physical-boundary mass conservation and the side-by-side `nasa-rotor37-18-radius-rake@2` diagnostic; and removed only `pressureRatioSpanPeak` from `rotorRans.outputs` while retaining its observable declaration for a future exact interior-profile implementation.
- The optional `pressureRatioSpanPeak` interior station-4 radial profile is unavailable/censored under `observable_station_source: interior` until an exact conservative interior radial profile exists; it is never populated from the z=130 boundary profile or the `nasa-rotor37-18-radius-rake@2` diagnostic rake.
- Changed (revision 2, reviewer notes): corrected stale revision-1 explanatory text after restoring `pressureRatioSpanPeak` to `rotorRans.outputs`; kept the optional interior station-4 radial profile unavailable/censored until an exact conservative interior radial profile exists and prohibited substitution from the z=130 boundary or diagnostic rake; removed the obsolete checker-rejection question; and recorded the managed-Azure mesh audit. No published geometry, boundary, station, simulation, observable, acceptance, source, score, tolerance or required scalar value changed.

Steady one-passage analysis cannot represent full-annulus nonperiodic rotating stall or transient fluctuations. Provisional input uncertainties above are assumptions, not measured NASA error bars. A prediction requires a resolving mesh ladder and solver/quantity validation coverage; schema approval alone establishes neither.

## 8. Run log

| stage | verdict | note |
|---|---|---|
| Source integrity | verified | Full SHA256 for all seven source files; six supplied prefixes matched. |
| Read-only STEP inspection | verified | All four sources valid, one solid each; bbox, station sections, distances, areas and seed measured. No CAD authored. |
| Fluid-volume estimate | derived | Extending the previous annulus by 18.1 mm of station-1 area and 23.3 mm of station-4 area, with unchanged rotor displacement, gives 16,068,459.958353 mm3; exact fluid construction remains downstream. |
| Draft | written | Only assembly.yaml and brief.md; five bodies, four joints, zero transmissions, three cases, eight observables, one simulation. |
| Assembly contract check, first pass | corrected | Schema requires positive parameter tolerance; bladeCount tolerance changed from 0 to 1e-6. No geometry or operating input changed. |
| Assembly contract check, prior draft | ok; no warnings | Before revision 1, `.venv/bin/python -m opencad assembly check /Users/stdio/dev/opencad/designs/.staging-rotor-37 --name rotor-37` returned `ok:` with 5 bodies, 4 joints, 0 transmissions, 1 simulations. |
| Assembly contract check, revision 1 | blocked | The checker rejects the requested declaration-only future profile: observable `pressureRatioSpanPeak` names simulation `rotorRans` but is intentionally absent from its outputs. All other amended fields parsed before this semantic check. |
