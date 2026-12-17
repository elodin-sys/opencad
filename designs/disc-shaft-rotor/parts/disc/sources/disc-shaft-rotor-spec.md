# Disc and shaft rotor: design and analysis specification

A verification machine for the structural, modal and rotor-dynamic analyses: one solid steel shaft and one flat annular
disc, two separate solids, the disc sitting on the shaft at midspan.

## Material (both parts)

Steel: Young's modulus 200 GPa, Poisson's ratio 0.3, density 7800 kg/m³.

## Frame and geometry (millimetres)

z is the shaft axis; the shaft's left end face is the origin.

| Part | Geometry |
| --- | --- |
| `shaft` | solid cylinder Ø20, z 0 to 800, plain end faces |
| `disc` | flat annulus, bore Ø20, outside Ø280, thickness 10, faces at z 395 and z 405; the bore sits on the shaft with zero gap |

Each part is drafted and modelled on its own in the frame above.

## Joints and motion

The shaft turns about +z on a revolute joint to the fixed frame (the motor-driven joint, speed from the operating case's
`speedRpm`); the disc is rigid on the shaft. Motion: one revolution.

## Operating cases

- `spinTest`: 10,000 rpm.
- `running`: 1,000 rpm.

## Analyses

1. **Disc spin test** (CalculiX, static, the disc alone, case `spinTest`): centrifugal load only. The bore is held
   against axial and circumferential motion only, so it is free to expand radially with the disc; no other face is held.
   Predict the disc's outer-rim radial growth, the radial growth of its bore, and its peak von Mises stress.
2. **Shaft bending modes** (CalculiX, modal, the shaft alone): both end faces fully clamped. Predict the first natural
   frequency and the third (each bending frequency of a round shaft is a degenerate pair, so the third is the second
   bending frequency).
3. **Rotor critical speeds** (reduced rotor dynamics, the shaft with the disc): bearings at the two end faces (z 0 and
   z 800), each 1e12 N/m and undamped (rigid supports); speeds 0 to 6,000 rpm, maximum operating speed 3,000 rpm. Predict
   the first critical speed and the first forward-whirl critical speed.
