# Rotor 37 hub inlet mass flow

The public Rotor 37 setup asks a small slot in the compressor hub to inject **0.0505 kg/s** across the full annulus. OpenCAD's original inlet profiles supplied too little mass flow on both tested grids. The candidate profile generator accounts for the area that the injection velocity actually crosses.

| Public mesh | Slot nodes | Slot faces | Original, kg/s | Corrected, kg/s |
| --- | ---: | ---: | ---: | ---: |
| Coarse, level 1 | 219 | 137 | 0.049888804667 | 0.050500000000 |
| Middle, level 0.8 | 304 | 203 | 0.049836039269 | 0.050500000000 |

Run from the repository root with standard Python 3.10 or later. The original profiles return exit 1. The corrected profiles return exit 0. Invalid inputs return exit 2.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_hub_inlet/reproduce.py --profile original
python3 -IB opengrid/bench/reproductions/rotor37_hub_inlet/reproduce.py --profile corrected
python3 -IB opengrid/bench/reproductions/rotor37_hub_inlet/test_reproduce.py
```

To check a newly generated profile, append `--coarse PATH` or `--middle PATH`. The other mesh uses the selected bundled profile. The program prints each measured flow, input digest and mesh digest.

## What the check measures

The fixture contains the two public meshes' slot coordinates, global node IDs, quadrilateral connectivity, signed inward node-area vectors and all four original or corrected inlet files exactly as emitted. It identifies the original meshes, inlet metadata, SU2 sources and both versions of the OpenCAD generator by SHA-256. The program reconstructs each signed vector from the quadrilaterals, matches every profile row to a unique node by coordinate, sums density times velocity dotted with signed area, and multiplies by 36 blade passages. It also checks the injection mask, density, axial velocity, disk swirl and turbulence input. The absolute roundoff allowance is 1e−11 kg/s. [Fixture](profiles.json.gz) · [Candidate generator patch](su2-profile.patch)

This test covers the prescribed input. In a separate eight-rank coarse-mesh comparison, the corrected input reduced the measured slot-flow error by 95.78% after two updates and 84.20% after ten. Both two-update arms missed the 0.2% whole-passage mass-balance requirement, and both ten-update arms met it. The paired runs did not establish a change in the compressor's validated efficiency.
