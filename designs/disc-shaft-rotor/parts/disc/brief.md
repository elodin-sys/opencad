# disc-shaft-rotor-disc — design brief

## 1. Intent and configuration

The disc body of the `disc-shaft-rotor` verification machine: a flat steel annulus, outside diameter 280 mm, plain through bore 20 mm, thickness 10 mm, with no hub, chamfers, fillets, holes or keyway. It is drafted in its own frame (axis +z through the origin, mid-plane z = 0, faces at z = -5 and +5). In the assembly it sits rigidly on the shaft's D20 cylinder with zero gap (joint `discMount`, own-frame point [0, 0, 0], axis +z), mid-plane at assembly z = 400, faces at z = 395 and 405. The bore is the spin-test boundary (held axially and circumferentially, free radially); the outer rim D280 is where rim growth is measured. Steel, E = 200 GPa, nu = 0.3, density 7800 kg/m³. Authoritative source: `sources/disc-shaft-rotor-spec.md`.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| `sources/disc-shaft-rotor-spec.md` | text | authoritative | 014063adcde9072176adacc7de008bd7a0429543ae0e833fc99a9669e2ffade9 | material, frame, disc geometry row, joints, operating cases, analyses |

## 3. Requirement record

| requirement | value | unit | source | tolerance | status |
|---|---|---|---|---|---|
| outside diameter | 280 | mm | spec, geometry table, disc row | 0.01 | stated |
| bore diameter (zero gap on shaft D20) | 20 | mm | spec, geometry table, disc row | 0.01 | stated |
| thickness | 10 | mm | spec, geometry table, disc row | 0.01 | stated |
| faces at assembly z 395 and 405 (own frame z = -5 and +5) | ±5 | mm | spec + intent | 0.05 | stated |
| no hub, chamfers, fillets, holes, keyway | — | — | intent | — | stated |
| material steel, density | 7800 | kg/m³ | spec, Material | — | stated |
| one solid | 1 | — | spec ("two separate solids", one per part) | — | stated |
| joint discMount at own-frame [0, 0, 0], axis +z | — | — | orchestrator notes | — | stated |
| rim D280 is the rim-growth gauge | — | — | intent | — | stated |
| bore fit class | — | — | not given | — | open |

## 4. Coordinate frame, scale, and measurement method

Origin at the disc centre: on the bore axis, at the mid-plane halfway between the faces. +z is the bore and spin axis; faces at z = -5 (assembly 395) and z = +5 (assembly 405). x and y are radial in the mid-plane; the part is fully axisymmetric, so their clocking about z is arbitrary. Datums: A = bore axis, B = mid-plane z = 0, C = upper face z = +5. The assembly places the disc by translating this frame +400 mm along the shaft axis. No images or meshes are supplied; every dimension is quoted from the text source, so no scale or rectification was needed.

## 5. Measurement and inference record

| parameter | value | tolerance | provenance | source / formula / rationale |
|---|---|---|---|---|
| discThickness | 10 mm | 0.01 | stated | spec disc row; faces at ±discThickness/2 |
| discOuterDiameter | 280 mm | 0.01 | stated | spec disc row |
| discBoreDiameter | 20 mm | 0.01 | stated | spec disc row; equals shaft D20 (zero gap) |
| volume | 612610.6 mm³ | rel 0.002 | derived | π/4·(280² − 20²)·10 = π·19500·10 |
| surface area | 131946.9 mm² | rel 0.005 | derived | 2·π·(140² − 10²) + π·280·10 + π·20·10 = 122522.1 + 8796.5 + 628.3 |
| centre of mass | (0, 0, 0) | 0.05 | derived | axisymmetric, mirror about z = 0 |
| mass | 4.778 kg | — | derived | 7800 kg/m³ × 612610.6e-9 m³ (informational) |
| section midZ (z = 0) | 61261.06 mm², 1 loop, 1 hole | rel 0.002 | derived | π·(140² − 10²) |
| section midX (x = 0) | 2600 mm², 2 loops | rel 0.002 | derived | 2 × (140 − 10) × 10 |
| face areas top/bottom | 61261.06 mm² each | rel 0.002 | derived | annulus area |
| blockout band | 600000 – 620000 mm³ | — | derived | full disc π·140²·10 = 615752.2 (no bore) down to the finished 612610.6, with margin |
| edit test discThickness +2 | ΔV = +122522.1 mm³, Δbbox (0, 0, 2) | rel 0.01 | derived | annulus area × 2 |

Edit test: only `discThickness` is edit-tested (+2 mm; sweep 8, 10, 12; infeasible delta -10 gives zero thickness and must fail an assert). Feasible interval: discThickness > 0 (sweep stays in 8–12). Bore and rim diameters are interface dimensions (`boreSeat`, `rimSeat`) and are deliberately not edit-tested, because a diameter edit would move a pinned interface. The model should still assert `discBoreDiameter < discOuterDiameter` and both positive.

Interfaces: `discMount` = `boreSeat` (D20 hole on the z axis, no length) + `midPlane` (z = 0 symmetry); `rimGauge` = `rimSeat` (D280 pin, no length). None moves under the thickness edit because the faces stay symmetric about z = 0.

## 6. Defaults retained

- Envelope tolerance 0.05 mm and parameter tolerances 0.01 mm: digital comparison thresholds, adequate for a plain turned disc with exact stated dimensions.
- Symmetry band about z = 0 (max 0.1 mm, p95 0.05 mm): exemplar values; the geometry is exactly symmetric.
- `release_status: reconstruction` kept from the template.

## 7. Unrepresentable or low-confidence features

None. The disc is a plain annulus fully described by three stated dimensions. The zero-gap fit to the shaft is a nominal coincident D20; no fit class is stated (open question). Analysis loads, boundary conditions and operating speeds (spin test 10,000 rpm) belong to the assembly and simulation stages, not to the part geometry.

## 8. Blockout checkpoint log

| iteration | bbox measured | volume measured | verdict | adjustment |
|---|---|---|---|---|
