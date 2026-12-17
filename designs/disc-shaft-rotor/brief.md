# disc-shaft-rotor — assembly brief

## 1. Intent and configuration

A verification rotor for the structural, modal and rotor-dynamic analyses, built from `sources/disc-shaft-rotor-spec.md`
(authoritative, text only). Two separately designed steel solids: a plain solid shaft D20 x 800 on the z axis and a flat
annular disc D280 / bore D20 x 10 thick sitting on it with zero gap at midspan (faces z = 395 and 405). The shaft turns about
+z on a motor-driven revolute joint to the fixed frame; the disc is rigid on the shaft. Motion: one revolution.

Operating cases: `spinTest` at 10,000 rpm (the disc spin test) and `running` at 1,000 rpm (the reference drive speed and the
rotor-dynamic case speed). Predictions: the disc's rim growth, bore growth and peak von Mises stress in the spin test; the
clamped shaft's first and third natural frequencies; the rotor's first critical speed and first forward-whirl critical speed.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| sources/disc-shaft-rotor-spec.md | text | authoritative | 014063adcde9072176adacc7de008bd7a0429543ae0e833fc99a9669e2ffade9 | material, frame and geometry, joints, operating cases, three analyses |

## 3. Bill of materials

| body | kind | design | material | source | notes |
|---|---|---|---|---|---|
| shaft | modelled | disc-shaft-rotor-shaft | steel, 7800 kg/m³ | spec, frame and geometry table | solid cylinder D20, z 0..800, plain end faces; own frame = assembly frame |
| disc | modelled | disc-shaft-rotor-disc | steel, 7800 kg/m³ | spec, frame and geometry table | flat annulus D280, bore D20, 10 thick; own frame: axis +z, mid-plane z = 0 (faces z = ±5) |
| frame | purchased (catalog box, display envelope) | — | — | inferred (the spec's fixed frame) | fixed-frame proxy box x 110..140, y -10..10, z 0..10; datum of the joint tree; used by no analysis |

Analytic masses from the stated geometry (for the reader, not an acceptance value): shaft 1.9604 kg, disc 4.7784 kg.

## 4. Frames, joints and motion

Assembly frame: origin at the centre of the shaft's left end face; z along the shaft axis toward the right end face
(z = 800); x and y radial, right-handed. Datums: A the left end face z = 0, B the axis x = y = 0, C the disc mid-plane z = 400.
Envelope at rest: [-140, -140, 0] to [140, 140, 800] (the disc's D280 and the shaft's length; the frame proxy lies inside it).

| joint | kind | parent | child | parent frame (own) | child frame (own) | drive |
|---|---|---|---|---|---|---|
| shaftSpin | revolute | frame | shaft | origin (0, 0, 0), axis +z | origin (0, 0, 0), axis +z | motor, `case_value: speedRpm`, reference 1,000 rpm (`running`) |
| discMount | rigid | shaft | disc | origin (0, 0, 400), axis +z, ref +x | origin (0, 0, 0), axis +z, ref +x | — |

No limits (continuous rotation), no transmissions. Acceptance motion `oneRevolution`: shaftSpin 0 to 360° in 24 steps.
Clearances: `discSeat` (disc on shaft, 0 to 0.01 mm gap, 1 mm³ interference tolerance for the coincident zero-gap bore) and
the frame proxy at least 50 mm from the shaft and the disc.

## 5. Fluid regions and named boundaries

No fluid region. Named boundaries (assembly frame at rest):

| boundary | role | body | selector | used by |
|---|---|---|---|---|
| discBore | fixed | disc | cylinder, point (0, 0, 400), axis +z, r 10 (area 628.32 mm²) | discSpin: cylindrical `fixed_dofs [2, 3]` (tangential and axial held, radial free) |
| shaftLeftEnd | fixed | shaft | plane z = 0, outward normal -z (area 314.16 mm²) | shaftModes: fully clamped |
| shaftRightEnd | fixed | shaft | plane z = 800, outward normal +z (area 314.16 mm²) | shaftModes: fully clamped |

The rotor-dynamic bearings are not CAD boundaries: `bearingLeft` at axial 0 mm and `bearingRight` at axial 800 mm from the
shaftSpin origin, in the simulation settings.

## 6. Operating cases, observables and simulation inputs

| item | value | unit | provenance | source / formula / rationale |
|---|---|---|---|---|
| case spinTest: speedRpm | 10000 | rpm | stated | spec, operating cases |
| case running: speedRpm | 1000 | rpm | stated | spec, operating cases |
| youngsModulus (shaft, disc) | 2.0e11 | Pa | stated | spec, material |
| poissonRatio (shaft, disc) | 0.3 | — | stated | spec, material |
| density (shaft, disc) | 7800 | kg/m³ | stated | spec, material |
| bearingLeft / bearingRight stiffness | 1.0e12 | N/m | stated | spec, analysis 3 (rigid supports) |
| bearingLeft / bearingRight damping | 0 | N s/m | stated | spec, analysis 3 (undamped) |
| rotorCritical speed_range_rpm | 0 to 6000 | rpm | stated | spec, analysis 3 |
| rotorCritical max_speed_rpm | 3000 | rpm | stated | spec, analysis 3 |
| discSpin mesh_size_mm (level 1.0) | 5.0 | mm | defaulted | numerical setting: two quadratic tets through the 10 mm disc at the coarsest level |
| shaftModes mesh_size_mm (level 1.0) | 4.0 | mm | defaulted | numerical setting: about 16 elements round the D20 shaft at the coarsest level |
| shaftModes modes | 10 | — | defaulted | numerical setting: enough modes past the third |
| CalculiX ladders | 1.0, 0.7, 0.5 | factor | defaulted | three levels for the grid-convergence index, as the intent asks |

Simulations:

- `discSpin` — calculix structural_static, disc alone, case spinTest, centrifugal load only about the shaftSpin axis; bore
  held with `fixed_frame: cylindrical`, `fixed_dofs: [2, 3]`. Outputs: `rimGrowth` (tip_radial_displacement, mm, maximum),
  `boreGrowth` (displacement magnitude at (10, 0, 400), mm), `boreHoopStress` (max_von_mises over the whole disc, MPa).
- `shaftModes` — calculix modal, shaft alone, both end faces clamped, no load. Outputs: `shaftMode1` (natural_frequency_1,
  Hz), `shaftMode2` (natural_frequency_3, Hz: the second bending pair, since each bending frequency is a degenerate pair).
- `rotorCritical` — reduced:rotordynamics, shaft with the disc as a rigid disk, case running, bearings at z 0 and 800.
  Outputs: `firstCritical` (first_critical_speed, rpm), `forwardCritical` (forward_critical_speed_1, rpm).

## 7. Defaults, open questions and unrepresentable features

- The spec names a fixed frame but no fixed body, and a joint needs a parent body: the purchased box proxy `frame`
  (display envelope, inside the rotor's bounding box, clear of both parts, used by no analysis) is the datum the shaftSpin
  joint turns against. It adds a third body to the solid count; no motor or bearing housing is modelled.
- The zero-gap bore fit is a seat of coincident cylinders, not a bonded or press-fit contact; each analysis treats the bodies
  as the spec states (disc alone, shaft alone, rotor with a rigid disc).
- Mesh sizes and the mode count are numerical settings chosen here; the spec states none.
- The reduced rotor model treats the disc as a rigid disk from its mass properties (Timoshenko shaft elements with Cowper
  shear, gyroscopics as ROSS models them); the spec states no shear or rotary-inertia convention.

## 8. Run log

| stage | verdict | note |
|---|---|---|
| asm-draft | ok | `python -m opencad assembly check` on the staging bundle |
