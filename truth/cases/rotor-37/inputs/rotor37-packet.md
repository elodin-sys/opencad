# NASA Rotor 37 transonic axial compressor rotor: reference packet

From the NASA Turbulence Modeling Resource Rotor 37 package (geometry, README, 100 % speed data) and NASA TM 107310 (Suder
1996) and TM 106711 (Suder and Celestina 1994). Test conditions and geometry only; no results are included.

## The machine

- Isolated rotor of 36 multiple-circular-arc blades, hub-to-tip radius ratio 0.70 at the leading edge, aspect ratio 1.19,
  tip solidity 1.29, design speed 17188.7 rpm (tip speed 454.14 m/s), design tip clearance 0.356 mm (touch and rub probes,
  +-0.05 mm).
- `rotor.step`: the bladed rotor (the 36 blades and the rotating hub ring between z = -2.46 and 45.21 mm) from the published
  MERIDL geometry (21 span rows), the blade tips trimmed to the casing radius minus 0.356 mm. `hub_front.step` (z -60 to
  -2.46) and `hub_rear.step` (z 45.21 to 130): the stationary hub upstream and downstream of the rotor. `casing.step`: the
  stationary casing, its inner surface the outer flow path. `rotor37-flowpath.csv` (hub and casing radius against z) and
  `rotor37-sections.csv` (the blade rows) are the tables the solids were built from.
- Frame: mm; z is the machine axis, the flow runs toward +z; the origin is on the axis at the axial position of the blade's
  hub leading edge. The rotor turns positively (right-handed) about +z, counterclockwise when viewed from upstream.
- Air at the inlet: standard day, total pressure 101325 Pa and total temperature 288.15 K, no swirl. The inlet turbulence
  intensity was not reported.

## Measurement stations and reduction

- Station 1, z = -41.9 mm (upstream of the rotor) and station 4, z = 106.7 mm (downstream): radial surveys of total pressure,
  total temperature and flow angle. Overall values are ratios of station 4 to station 1 (the standard-day reference above):
  total temperatures mass averaged, total pressures energy averaged (converted to their enthalpy equivalents and mass
  averaged); efficiency is the adiabatic total-to-total efficiency (PR^((gamma - 1)/gamma) - 1) / (TR - 1), gamma 1.4.
- Mass flow: measured with a calibrated orifice upstream of the compressor, the whole annulus.

## Operating points (100 % speed, 17188.7 rpm)

| Case | Set by | Value |
| --- | --- | --- |
| choke | outlet static pressure low enough that the rotor passage chokes (the mass flow no longer rises as it falls) | e.g. 100 kPa at station 4 |
| peak | mass flow, whole annulus | 20.52 kg/s (45.238 lbm/s), the measured peak-efficiency point |
| nearstall | mass flow, whole annulus | 19.41 kg/s (42.79 lbm/s), the measured near-stall point |

March the cases in this order (from choke toward stall); the measured exit static pressure was not reported.

## What to predict

The mass flow at choke; the total pressure ratio, total temperature ratio and adiabatic efficiency at the peak and near-stall
points (station 4 over station 1, averaged as above); and the spanwise total pressure ratio profile at station 4 at the peak
point, against percent span from hub to casing, from a compressible RANS analysis of one rotating, rotationally periodic blade
passage with the tip gap resolved.
