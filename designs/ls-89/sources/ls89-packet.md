# VKI LS89 transonic turbine nozzle guide vane cascade: reference packet

From VKI Technical Note 174 (Arts, Lambert de Rouvroit and Rutherford 1990, "Aero-thermal investigation of a highly loaded
transonic linear turbine guide vane cascade") and ASME 90-GT-358. Test conditions and geometry only; no results are included.

## The vane and the cascade

- `ls89-vane.step`: one vane, the manufacturing profile of TN 174 Table 1 (interpolated, not refitted) extruded straight
  along +z over the 100 mm span (z 0 to 100). Frame: x axial (the inlet flow direction), y pitchwise, z spanwise; the leading
  edge at the origin (x, y) = (0, 0), the trailing edge near (36.46, -52.31) mm. `ls89-profile.csv` is the same profile as
  (x, y) points with their surface distance S from the leading edge on each side.
- Chord c 67.647 mm, axial chord 36.99 mm, stagger 55.0 deg from the axial direction, pitch-to-chord ratio 0.850 (pitch
  57.5 mm), throat-to-chord ratio 0.2207, trailing-edge radius 0.0105 c.
- The cascade has five vanes (four passages) in the VKI CT-2 light-piston compression tube; the flow is periodic in y with the
  57.5 mm pitch and is two-dimensional at mid-span (the measurements are spanwise averages taken in the clean mid-span region).
- Inlet flow angle 0 deg (axial, zero incidence).

## Measurement stations

- Upstream: free-stream total pressure, total temperature, static pressure and turbulence intensity 55 mm upstream of the
  leading-edge plane (x = -55 mm).
- Downstream: wall static pressure in a plane parallel to the trailing-edge plane, 16.0 mm downstream of it along the axial
  direction (x = 53.0 mm). The isentropic exit Mach number is defined from this static pressure and the inlet total pressure.
- Blade: static pressure tappings (velocity distributions; TN 174 Table 2) and platinum thin-film gauges (heat transfer;
  Table 3) along both surfaces. Positions are given as the surface distance S from the leading edge (0, 0), along the suction
  side (to the trailing edge, S = 86.46 mm) and along the pressure side (S up to 65.35 mm).
- Isentropic Mach number on the blade: from the local wall static pressure p and the inlet total pressure p01,
  M_is = sqrt(2/(gamma - 1) ((p01/p)^((gamma - 1)/gamma) - 1)), gamma 1.4.
- Heat-transfer coefficient: h = q_w / (T01 - T_w), the measured wall heat flux over the difference between the free-stream
  total temperature and the local wall temperature.

## Operating conditions (air)

| Case | p01 (bar) | T01 (K) | Exit static pressure (bar) | M2,is | Re2 | Tu (%) | Wall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| MUR43 | 1.435 | 420.0 | 0.9040 (0.63000 p01) | 0.840 | 1.0e6 | 1.0 | adiabatic (velocity-distribution blade) |
| MUR47 | 1.596 | 420.0 | 0.8236 (0.51602 p01) | 1.020 | 1.0e6 | 1.0 | adiabatic (velocity-distribution blade) |
| MUR235 | 1.828 | 413.3 | 1.049 | 0.927 | 1.15e6 | 6.0 | isothermal at 301.15 K (the heat-transfer blade) |
| MUR129 | 1.849 | 409.2 | 1.165 | 0.840 | 1.135e6 | 0.8 | isothermal at 297.75 K (the heat-transfer blade) |

Re2 is based on the chord and the isentropic exit conditions. The exit static pressures of MUR43 and MUR47 follow from their
isentropic exit Mach numbers; MUR235's and MUR129's were measured. The facility's natural free-stream turbulence is about 1 %; TN 174 did
not vary it for the velocity distributions (MUR43, MUR47), while MUR235 used the turbulence grid (6 %); MUR129 ran without it
(0.8 %). During a test the blade wall stays near its initial temperature (301.15 K for MUR235, 297.75 K for MUR129) while the
gas is near 410 K.

## What to predict

The blade isentropic Mach number distribution at MUR43 and at MUR47, and the heat-transfer coefficient distributions at MUR235
and MUR129, each as a series against the signed surface distance from the leading edge in mm (positive along the suction side, negative
along the pressure side), from a compressible RANS analysis of one periodic passage.
