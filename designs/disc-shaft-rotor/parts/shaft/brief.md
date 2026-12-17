# disc-shaft-rotor-shaft — design brief

## 1. Intent and configuration

The solid steel shaft of the `disc-shaft-rotor` verification machine, drafted on its own in its own frame, which is the
assembly frame. It is a plain solid cylinder of diameter `shaftDiameter` = 20 mm on the +z axis through the origin, from
the left end face at z = 0 to the right end face at z = `shaftLength` = 800 mm, with plain flat end faces and no chamfers,
fillets, steps, keyways or journals. Its outer D20 cylinder carries the disc bore with zero gap at z = 395..405 (midspan,
joint `discMount` at [0, 0, 400], axis +z); both end faces are the fully clamped faces of the modal analysis and the
bearing stations (z = 0 and z = 800) of the rotor-dynamic analysis; it turns about +z through the origin on the
motor-driven revolute joint `shaftSpin` (point [0, 0, 0], axis +z). Material steel, E = 200 GPa, Poisson's ratio 0.3,
density 7800 kg/m³. The authoritative source is `sources/disc-shaft-rotor-spec.md`. One solid; the disc is a separate
design.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| `sources/disc-shaft-rotor-spec.md` | text | authoritative | `014063adcde9072176adacc7de008bd7a0429543ae0e833fc99a9669e2ffade9` | Frame and geometry table (shaft: solid cylinder Ø20, z 0 to 800, plain end faces), material, joints, analyses (clamped ends, bearings at z 0 and z 800) |

## 3. Requirement record

| requirement | value | unit | source | tolerance | status |
|---|---|---|---|---|---|
| shaft outer diameter | 20 | mm | spec, Frame and geometry table | 0.01 | stated |
| shaft extent along z | 0 to 800 | mm | spec, Frame and geometry table | 0.01 | stated |
| frame: z is the shaft axis, origin at the left end face | — | — | spec, Frame and geometry | — | stated |
| solid (no bore), plain flat end faces, no chamfers/fillets/steps/keyways/journals | — | — | spec table ("plain end faces") and intent | — | stated |
| disc seat: zero-gap D20 at z = 395..405 | 395..405 | mm | spec table, disc row; intent | 0.05 | stated |
| clamped faces (modal) and bearing stations (rotor dynamics) at z = 0 and z = 800 | 0, 800 | mm | spec, Analyses 2 and 3 | 0.05 | stated |
| spin axis: +z through the origin (joint shaftSpin) | — | — | spec, Joints and motion; orchestrator joint frames | 0.05 | stated |
| material steel, density | 7800 | kg/m³ | spec, Material | — | stated |
| single solid | 1 | — | spec ("two separate solids", one per part) | — | stated |

## 4. Coordinate frame, scale, and measurement method

Origin at the centre of the left end face (x = y = z = 0), which is also the assembly origin. +z is the shaft and spin
axis, from the left end face (z = 0) to the right end face (z = 800); +x and +y are radial and complete a right-handed
frame (the part is axisymmetric, so their in-plane orientation is arbitrary). Datums: A = shaft axis (x = y = 0), B = left
end face z = 0, C = right end face z = 800, D = disc seat on the D20 cylinder, mid-plane z = 400. All dimensions are read
directly from the text table in millimetres; there are no images, drawings or reference meshes, so no scaling or
rectification was needed.

## 5. Measurement and inference record

| parameter | value | tolerance | provenance | source / formula / rationale |
|---|---|---|---|---|
| `shaftDiameter` | 20 mm | 0.01 | stated | spec table, shaft row "solid cylinder Ø20" |
| `shaftLength` | 800 mm | 0.01 | stated | spec table, shaft row "z 0 to 800" |
| envelope | [-10, -10, 0] .. [10, 10, 800] | 0.05 | derived | ±shaftDiameter/2 in x and y, 0..shaftLength in z |
| volume | 251327.41 mm³ | rel 0.002 | derived | π/4 · 20² · 800 |
| surface area | 50893.80 mm² | rel 0.005 | derived | π · 20 · 800 + 2 · π/4 · 20² = 50265.48 + 628.32 |
| centre of mass | [0, 0, 400] | 0.05 | derived | uniform axisymmetric cylinder, shaftLength / 2 |
| mass (information) | 1.960 kg | — | derived | 251327.41e-9 m³ · 7800 kg/m³ |
| section `midZ` (z = 400) | 314.159 mm², 1 loop, 0 holes | rel 0.005 | derived | π/4 · 20² (solid, no bore) |
| section `axialX` (x = 0) | 16000 mm², 1 loop, 0 holes | rel 0.005 | derived | 20 · 800 rectangle |
| faces `leftEnd` / `rightEnd` | 314.159 mm² at z = 0 (−) / z = 800 (+) | rel 0.005 | derived | π/4 · 20² |
| cylinder `shaftOuter` | D20 pin, axis z, length 800, t 0..800 | r 0.01, axis 0.05 | derived | shaftDiameter, shaftLength |
| cylinder `discSeat` | D20 pin, axis z, through [0, 0, 400] | r 0.01, axis 0.05 | stated | disc seat at z 395..405 with zero gap |
| dimension `shaftSpan` | 800 mm leftEnd–rightEnd | 0.05 | stated | spec table |
| dimensions `spanX`, `spanY` | 20 mm | 0.05 | derived | shaftDiameter |
| symmetry `mirrorX`, `mirrorY` | planes x = 0, y = 0, default bands | — | derived | solid cylinder on the z axis is axisymmetric; pinned with the spin-axis interface |
| blockout band | 245000 .. 258000 mm³ | — | derived | the envelope-only primary solid is the cylinder itself (251327 mm³) ±2.5 % |
| edit test `shaftLength` +10 | ΔV = +3141.59 mm³, Δbbox [0, 0, 10] | rel 0.01 | derived | π/4 · 20² · 10 |

Feasible interval of `shaftLength`: greater than 405 mm (the shaft must still cover the disc seat at z = 395..405); the
sweep [780, 800, 820] stays inside it. The infeasible delta −400 (length 400 mm, short of the disc seat's far face at
z = 405) must fail an `assert`. `shaftDiameter` has no edit test: it equals the disc bore diameter and resizing it would
break the pinned zero-gap seat interface.

## 6. Defaults retained

- Envelope and edit-test tolerance 0.05 mm and parameter tolerance 0.01 mm: digital comparison thresholds for an
  analytic cylinder; the spec gives no manufacturing tolerances.
- Volume tolerance 0.2 % and area/section tolerances 0.5 %: STEP-versus-tessellation agreement for a single cylinder.
- `release_status: reconstruction`, process "solid round bar, plain cut ends (nominal)": the spec states no process.

## 7. Unrepresentable or low-confidence features

- No journals, bearing seats or retaining features: the spec idealises the bearings as rigid supports at the end faces,
  so the end faces themselves are the bearing stations.
- The disc is "rigid on the shaft"; the axial retention method is not stated and nothing beyond the plain D20 seat is
  encoded.
- The right end face moves with the `shaftLength` edit, so the right bearing station is checked at nominal length
  (`rightEnd`, `shaftSpan`) rather than pinned in an interface.

## 8. Blockout checkpoint log

| iteration | bbox measured | volume measured | verdict | adjustment |
|---|---|---|---|---|
