# SPLEEN C1 high-speed low-pressure turbine cascade: reference packet

From the SPLEEN High Speed Turbine Cascade Test Case Database v5 (von Karman Institute; Lavagnoli, Lopes, Simonassi, Torre;
Zenodo 13712768, doi:10.5281/zenodo.13712768, CC-BY-4.0): the airfoil table, the measurement-plane layout, the flow
conditions and the CFD boundary-condition guidance of SPLEEN-HSTC-DB-MeasurementTechniques_v9 (sections 2.2, 4.4.1 and 5.1).
Test conditions and geometry only; no results are included.

## The blade and the cascade

- `spleen-c1-blade.step`: one blade, the database's coordinate table (`SPLEENC1_Geometry_Airfoil_2D_v1.xlsx`, 1001 points per
  side, which the database names as authoritative over its CAD files) interpolated, not refitted, and extruded straight along
  +z over the 165 mm span (z 0 to 165). Frame: x axial (downstream), y pitchwise, z spanwise; the leading edge at the origin
  (x, y) = (0, 0), the trailing edge at (47.614, -21.600) mm. The profile's most upstream point is on the suction side at
  (-0.197, 0.617) mm. `spleen-c1-profile.csv` is the same table as (x, y) points per side with the cumulative polyline
  distance S from the leading edge (pressure side 57.694 mm, suction side 66.091 mm to the trailing edge).
- True chord 52.285 mm, axial chord C_ax 47.614 mm, pitch 32.951 mm (pitch-to-chord 0.630), stagger 24.4 deg, inlet metal
  angle 37.3 deg, outlet metal angle 53.8 deg, trailing-edge radius 0.435 mm, throat 19.40 mm, span 165 mm.
- Angles are measured from the axial direction. The inlet flow points toward +y (it meets the leading edge from below the
  suction side) and the exit flow toward -y: a flow angle toward +y is positive.
- The linear cascade (VKI S-1/C, a continuous closed-loop wind tunnel) has a flat endwall here, no upstream wake generator
  and a turbulence grid upstream; the flow is periodic in y with the pitch and two-dimensional at mid-span.

## Measurement planes

Axial positions from the leading-edge plane, as fractions of C_ax (Table 2-1):

| Plane | x / C_ax | x (mm) | What is measured |
| --- | ---: | ---: | --- |
| 01 | -1.12 | -53.328 | free-stream inlet total pressure P01 (downstream of the turbulence grid) |
| 02 | -0.50 | -23.807 | inlet flow angle (five-hole probe), free-stream turbulence (hot wire) |
| 06 | 1.50 | 71.422 | exit traverse (five-hole probe): total pressure, static pressure, flow angle |

- Blade: pneumatic static-pressure taps along both surfaces at mid-span. Isentropic Mach number from the local wall static
  pressure p and P01: M_is = sqrt(2/(gamma - 1) ((P01/p)^((gamma - 1)/gamma) - 1)), gamma 1.4.
- Plane 06: pitchwise traverses over the passage at mid-span; total pressure and flow angle are mass-averaged over the pitch.
- The exit isentropic Mach number M6,is and Reynolds number Re6,is (true chord, isentropic exit conditions, Sutherland air)
  define each operating point.

## Operating conditions (air, ideal gas)

The database recommends running CFD at T01 = 300 K with the inlet total and exit static pressures of its Table 5-1, which
reproduce M6,is and Re6,is at that temperature. The inlet flow angle is the Plane 02 mid-span measurement: the metal angle
37.3 deg plus the measured pitch-averaged incidence. The turbulence grid's free-stream turbulence at Plane 02 mid-span (Re6,is
70k, M6,is 0.90): intensity 2.4 % (isotropic, streamwise component) and 2.2 % (two measured components); integral length
scale 13.5 mm (spectrum 20-100 Hz) and 11 mm (100-400 Hz).

| Case | M6,is | Re6,is | P01 (Pa) | P6 (Pa) | T01 (K) | Inlet flow angle (deg) | Tu (%) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Re70M090 | 0.90 | 70,000 | 9500 | 5617 | 300 | 36.31 | 2.4 |
| Re70M070 | 0.70 | 70,000 | 10779 | 7771 | 300 | 36.19 | 2.4 |
| Re120M090 | 0.90 | 120,000 | 16285 | 9629 | 300 | 36.15 | 2.4 |
| Re70M095 | 0.95 | 70,000 | 9318 | 5213 | 300 | 36.42 | 2.4 |

The blade is adiabatic. Re70M090 is the cascade's design point.

## What to predict

At each operating point, from a compressible RANS analysis of one periodic passage at mid-span:

- the blade isentropic Mach number distribution as a series against the signed surface distance from the leading edge (0, 0)
  in mm, positive along the suction side, negative along the pressure side;
- the ratio of the mass-averaged total pressure at Plane 06 to P01;
- the mass-averaged exit flow angle at Plane 06, in deg from the axial direction (positive toward +y).
