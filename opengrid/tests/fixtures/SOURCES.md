# OpenGrid golden-fixture provenance

These fixtures are product inputs extracted from the failed BabyJet/LSRR
structured-mesher campaign before that campaign is archived or removed.  They
contain no truth outputs and no tuned OpenGrid result.

## `order-000`

`evidence-summary.json` is the complete compact evidence record from:

`results/_spikes/babyjet-turbine-plan/structured-mesher/000-architecture/evidence.json`

It freezes the first native O-H pilot's authority, counts, fidelity failure,
native OpenFOAM failures, repeat hashes and smallest missing capability.

## `order-097`

The six files under `constant/polyMesh/` are byte-for-byte copies of:

`results/_spikes/babyjet-turbine-plan/structured-mesher/097-ch-native-repeat/run-a/constant/polyMesh/`

The three `system/` dictionaries and `checkMesh.stdout.txt` are from the same
clean run.  `expected.json` freezes the individual and aggregate mesh hashes,
topology inventory, native categories, extrema and both raw-file and
canonical-label hashes.  The aggregate hash is SHA-256 over each fixed-order
file name, a NUL byte and the file bytes for `points`, `faces`, `owner`,
`neighbour`, `boundary`, `cellZones`.

## `order-107`

The four scalar fields and four failed-set files are byte-for-byte copies of:

`results/_spikes/babyjet-turbine-plan/structured-mesher/107-native-quality-sensitivity/native-a/constant/`

They are OpenFOAM v2412's binary64-text fields used to recover the exact
determinant, interpolation-weight, skewness and non-orthogonality formulas.
`expected.json` freezes their byte hashes, extrema, counts and canonical
sorted-label hashes.

## `native-transcripts`

Stock `checkMesh -allGeometry -allTopology` transcripts in the pinned image,
parser fixtures: `annular-sector-mesh-ok.txt` and `folded-cell-failed.txt`
(order 032), `jittered-box-failed.txt` (order 034, the 45 % jitter box of
`_m4_fixtures.py`: face tets and concave cells counted, concave and warped
faces reported) and `swap-nodes-failed.txt` (order 038, the swapped-node
sector of `results/_spikes/opengrid/_recovery-review/034-verify/defects/`:
two non-orthogonality errors, face tets and concave cells counted).

`SU2_CFD` dry runs (`ITER= 0`) in the pinned SU2 8.5 image, parser fixtures
for the zone count: `su2-single-zone-dry-run.txt` is order 035's LS-89 S-su2
run (`results/_spikes/opengrid/035-m4-solver-round-trips/evidence/native/s-su2-su2-dry-run.txt`:
one zone, no "Reading zone" line) and `su2-multizone-dry-run.txt` is order
032's two-zone annulus (`results/_spikes/opengrid/032-exporter-lane/evidence/transcripts/multizone-annulus.su2.log`).

## `order-038-oracle`

Three sector defects of the same `034-verify/defects/` (`swap-nodes`,
`jitter-0.45`, `twist-face`): each `constant/polyMesh` beside a `dump/` that
`dumpGeometry` (`results/_spikes/opengrid/038-audit-exact-performance/binary/dump/`)
wrote in the pinned image. It calls the library's own routines and writes
their results as raw little-endian doubles: points, face centres and areas,
cell centres and volumes, `faceOrthogonality`, `faceSkewness`,
`faceWeights`, `volRatio`, `cellDeterminant`, `cellClosedness`,
`faceFlatness`, `faceConcavity`, `facePyramidVolume` (owner, neighbour), the
base-0 `minQuality` fans, and the `checkFaceTets`, `checkConcaveCells` and
`checkFaceOrthogonality` sets as `int32` labels. The quality crate's oracle
test compares every value bit for bit.

## Solver images

`solver-images.json` records both the OCI index and linux/arm64 manifest
digests observed locally on 2026-11-08.  Native tests verify the local index
digest before executing a mutable tag.

## `ls-89-legacy-loop`

The DS-1 legacy input, frozen by order 039
(`results/_spikes/opengrid/039-ds1-planar-loop-intake/scripts/{cut_ls89_loop,freeze_fixture}.py`).
`loop-mm.npy` is the LS-89 vane's mid-span section (z = 50 mm) of
`designs/ls-89/sources/ls89-vane.step` (SHA-256 `20aa8af1…05e`), cut as
`opencad.sim.su2.cascade_section` cuts it: 256 points in (x, y) millimetres, the last repeating the
first to 3e-13 mm, stored in C order (the cut array is Fortran-ordered; values identical,
`9ddd0613…5936` over the little-endian float64 values). The cut equals `cascade_section` bit for bit
on the placed `results/build123d/ls-89/export/bodies/vane.step` and on the source STEP, and
`split_profile` on it returns exactly the LE and TE the legacy level-1 `mesh.json` recorded.
`loop.json` is its sealed planar-loop authority (pitch 57.5 mm, semantic `9ca8cffe…a0da`),
`cascade-inputs.json` the adapter's call (stations −55/103 mm, the legacy spacing),
`mesh-spec.json` the same in metres for the CLI, and `provenance.json` the hashes and checks.

## `opencad-rows`

The DS-2 row intake's inputs, frozen by order 056
(`results/_spikes/opengrid/056-ds2-row-intake/scripts/freeze_rotor_geometry.py`): the output of
`opencad.sim.su2.rotor_geometry` for Rotor 37 (`rotorRans`) and both Stage 35 rows (`stageRans`),
called read-only after `su2.run`'s own geometry preamble on the placed bodies under
`results/build123d/{rotor-37,stage-35}/export/bodies/`. Per row, `geometry.json` holds the call
(blade and shroud bodies, z range, frame joint, settings), the row's stations and hub leak, and the
frame, flow path (241 samples), rotating ranges, clearances, fractions, blade count and θ reference
as exact float reprs; `sections-zrt.npy` the 26 sections concatenated as (z mm, r mm, θ rad)
float64 rows, split by `output.sections.offsets`; `provenance.json` the SHA-256 of every input (the
placed bodies, their catalog source STEPs and parts inputs, Rotor 37's assembly handoff STEP, the
assembly contract, placements, domains and the opencad sources, `su2.py` `241444b4…8584`), the
value hashes and the call times. Two freezes are byte-identical. `opengrid.intake` reads them
without OCC or the CAD (`docs/ds2-row-intake.md`).
