# NASA Stage 35 transonic axial compressor: reference packet

Reid and Moore, NASA TP-1337 (1978), and NASA TP-1338 (1978), Stage 35: Rotor 35 followed by Stator 35. This packet supplies machine geometry, measurement reduction, and boundary conditions. Performance targets are sequestered in the case truth files.

## The machine and frame

Use the supplied `rotor.step`, `stator.step`, `hub_front.step`, `hub_rear.step`, and `casing.step` in their common frame. Units are mm; z is the shaft axis, flow is toward +z, and the origin is on the axis at the rotor hub leading edge. The rotor blades and their hub ring rotate together; the stator, front and rear hub pieces, and casing are fixed. Use the blade-row handedness and placement in the CAD. Positive rotor rotation is right-handed about +z.

The rotor has 36 blades (10° pitch), and the stator has 46 vanes (360/46° pitch). The nominal design rotor inlet hub-to-tip radius ratio is 0.70. The modeled rotor radial tip clearance is 0.400 mm and the stator hub clearance is 0.762 mm. These two gap dimensions come from Celestina and Mulac, *Assessment of Stage 35 With APNASA* (2009, NTRS 20120012587), a later NASA computational reconstruction; the 1978 reports do not provide an independent measured clearance or its uncertainty. The stator vanes attach to a fixed outer shroud liner, with their inner tips clear of the stationary hub.

The design speed is 17188.7 rpm. The selected readings belong to the report's nominal 100 percent speed line; their measured corrected speeds are specified below. The supplied section and flow-path tables document the derivation and published dimensions. Structural backing-ring dimensions and flow-path extensions are identified separately from aerodynamic blade-element measurements in the derivation report.

The inlet is uniform, axial, ideal-gas air with no imposed swirl. Use the report's standard-day reference total pressure 101300 Pa (10.13 N/cm²) and total temperature 288.2 K. These are the rounded reference values in TP-1338 Appendix A. Inlet turbulence intensity and length scale were not reported; declare the model assumptions used for them.

## Measurement stations and reduction

Station 1 is upstream of the rotor, station 2 is between the rotor and stator, and station 3 is downstream of the stator. TP-1338 Figure 1 (printed p. 66) draws the station planes but does not tabulate their exact axial coordinates. Reading that schematic in the published rotor-hub-leading-edge frame gives approximately z = -25, +45, and +110 mm, respectively. Treat ±5 mm as this derivation's conservative schematic-reading estimate, not a NASA instrument uncertainty. Nearby flow-path table knots are not identified as exact station coordinates. For this supplied case use fluid inlet z = -25 mm and outlet z = +110 mm; the solid endwall envelopes extend from z = -76.2 to +154 mm to allow these cuts. Place the numerical rotor-stator interface in the actual inter-row gap in the supplied CAD. Stage ratios are station 3 divided by station 1. Rotor ratios are reconstructed station 2 divided by station 1.

TP-1338 reports nine radial survey positions and nine circumferential positions per stator pitch, measured by two probe sets. Total temperature is mass averaged. Total pressure is energy averaged: divide local total pressures by the inlet total pressure, convert each ratio to its isentropic temperature ratio, mass average, then convert back to a pressure ratio. Apply this reduction circumferentially and radially; average the two probe sets as in TP-1338 pp. 3–4. Adiabatic total-to-total efficiency is `(PR^((gamma-1)/gamma)-1)/(TR-1)`, using gamma = 1.4 for this benchmark's consistency check.

No measurements were made between the closely spaced blade rows. The published rotor-exit reference is reconstructed from station 3 along design streamlines. Its total temperature is the mass-averaged stator-exit value; its total pressure is the arithmetic mean of the three highest circumferential total pressures. Rotor-exit static pressure and flow angle were calculated using continuity and radial equilibrium. Rotor reference values therefore are not direct inter-row probe measurements.

Use corrected whole-annulus orifice mass flow, not independently integrated survey flows. The report corrects mass flow, speed, pressures, and temperatures to standard-day conditions from the rotor-inlet conditions.

## Operating points on the nominal 100 percent speed line

| Case | Reading | Corrected speed, rpm | Outlet condition |
| --- | --- | ---: | --- |
| choke | 4004 | 17220.2 | Lower outlet static pressure until further reduction does not increase mass flow; 100 kPa at station 3 is an initial trial, not a measured outlet pressure. |
| peak | 3978 | 17119.1 | Set whole-annulus mass flow to 20.82 kg/s. |
| nearstall | 3976 | 17218.5 | Set whole-annulus mass flow to 18.20 kg/s. |

March from choke through peak to nearstall. Mass-flow conditions select the measured operating points; they are not pressure-ratio or efficiency boundary conditions. Keep nearstall output separate for held-out scoring. A run fixed at the nominal design speed must identify that approximation instead of claiming to reproduce the exact measured-speed conditions.

## What to predict

Predict choke mass flow (the reference maximum measured flow is a choke proxy; the report does not prove an asymptotic choking plateau) and, at peak and nearstall, stage total pressure ratio, total temperature ratio, and adiabatic efficiency with the reduction above. Also report rotor ratios and efficiency, distinguishing a direct rotor-exit prediction from the reconstructed experimental rotor reference.

At peak, report an optional radial total-pressure-ratio profile on the published blade-element coordinate. The reference multiplies rotor and stator element ratios at the same design streamline; it is mapped to stator trailing-edge radius and percent span from hub to casing. It is derived from published survey-reduced blade-element values, not independently tabulated raw station-3 radial ratios. Use the same mapping for comparison; do not equate trailing-edge radii with the survey-plane radii.

Use a compressible RANS analysis with rotor motion, fixed stator and casing, and the rotor tip gap resolved. Couple blade rows conservatively: their periodic passages have different pitches, so a one-passage-per-row calculation requires a pitch-changing mixing-plane interface. A full-annulus calculation or a geometrically common periodic sector is also permissible. Report whole-annulus flow, conserve that flow across the interface, and demonstrate numerical resolution on a three-level mesh ladder.
