# Synthetic cascade authorities

`qualification-case.json` is the M3 qualification geometry authority. It uses
the standard symmetric NACA four-digit open-trailing-edge thickness law
(`-0.1015`) at chord `0.100 m`, thickness ratio `0.12`, stagger `30 deg`, and
pitch `0.080 m`. Its analytic half thickness at `x/c=1` is `0.00126c`; its
full physical trailing-edge thickness and straight closure length are
`0.00252c = 0.000252 m`. Its semantic SHA-256 is
`3786ef28b20eca5d3dff5341f82abebfd876a9bc649f912f96626f7044561357`.

The canonical parameter starts at the lower/pressure trailing-edge endpoint
at `u=0`, reaches the single leading-edge point at `u=0.5`, and ends at the
upper/suction trailing-edge endpoint at `u=1`. The closed profile includes
the explicit straight edge from `u=1` to `u=0`; the two endpoints must not be
silently merged.

`case.json` is the original smooth sharp-TE stress/HOLD fixture. It is
retained byte-for-byte with semantic SHA-256
`3ca514d35fc47cd31a6580e9705964e82321905b1f7952de3894dac92282dfc1`.
It is not a passing substitute for the finite-TE M3 qualification authority.
All existing negative OH/CH evidence remains attached to this sharp case.

`camber-case.json` is the cambered vane of the development set, frozen by order
028 before any mesh (`sections/syn-camber.json`, definition SHA-256
`f49acda7d71fa0ee66b80142992ee9a4184b162bf6f6f5879a1b043674b57546`) and sealed
by order 030 as formula `opengrid_028_cambered_cosine_class` v1: the sharp
case's cosine-class thickness (`t = 0.12`) laid normal to the parabolic camber
line `y_c = 4 m c s (1 - s)` with `m = 0.08` (maximum camber at mid-chord),
stagger `25 deg`, chord `0.100 m`, pitch `0.080 m`, smooth rounded LE and TE.
Its semantic SHA-256 is
`f52bb2d15ac932232fb53e5ec3fb79c6082d0d395286f1a2c3f2bd315aac1a2e`.
