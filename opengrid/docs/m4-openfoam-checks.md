# M4 OpenFOAM `checkMesh` rows

Order 034. `opengrid-quality` reproduces every geometry check that stock
OpenFOAM v2412 `checkMesh -allGeometry` counts as a failure, plus the two face
checks it only reports. The rows are evaluated in `exact_metrics` (the
`audit_exact` stage) on any polyMesh, including the one-cell `empty`
extrusion of an `OH` section, and follow OpenFOAM's operation order so the
failed sets equal the sets `checkMesh -writeSets` writes. Order 038 added the
non-orthogonality error row and moved every row onto the pinned build's
arithmetic (below).

## Rows

| Gate | checkMesh check, set | `openfoam` role | Fails when |
|---|---|---|---|
| `cell_determinant` | `checkCellDeterminant`, `underdeterminedCells` | hard | determinant < 0.001 |
| `interpolation_weight` | `checkFaceWeight`, `lowWeightFaces` | hard | weight < 0.05 |
| `skewness` | `checkFaceSkewness`, `skewFaces` | hard | skewness > 4 |
| `face_pyramids` | `checkFacePyramids`, `wrongOrientedFaces` | hard | owner or neighbour pyramid volume < `-SMALL` (−1e-15 m³) |
| `face_tets` | `checkFaceTets`, `lowQualityTetFaces` | hard | a face-centre tet is not beyond `minTetQuality` = `sqr(SMALL)` (1e-30) on its side, or no base vertex gives a fan above it for both cells |
| `concave_cells` | `checkConcaveCells`, `concaveCells` | hard | another face centre lies less than `planarCosAngle` (cosine 1e-6) behind a face plane |
| `volume_ratio` | `checkVolRatio`, `lowVolRatioFaces` | hard | smaller/larger cell volume across a face < 0.01 |
| `non_orthogonality_errors` | `checkFaceOrthogonality`, within `nonOrthoFaces` (OpenGrid's set `nonOrthoErrorFaces`) | hard | a face below the severe cosine whose cosine is not above `SMALL` (1e-15): 90° and past |
| `non_orthogonality` | `checkFaceOrthogonality`, `nonOrthoFaces` | reported | cosine below cos 70°, as v2412 compares it |
| `face_concavity` | `checkFaceAngles`, `concaveFaces` | reported (note) | a corner turns back by at least 10° |
| `face_flatness` | `checkFaceFlatness`, `warpedFaces` | reported (note) | area over summed centre-triangle areas < 0.8 |

`su2` gates none of these; the full `exact_openfoam` report carries them for
both profiles. A reported row's faces make the verdict `PASS_WITH_NOTES`.

## Definitions (v2412)

Line numbers refer to the v2412 sources copied into
`results/_spikes/opengrid/034-quality-topology-rows/openfoam-src/`.

- **Non-orthogonality** (`polyMesh::checkFaceOrthogonality`,
  `src/OpenFOAM/meshes/polyMesh/polyMeshCheck/polyMeshCheck.C`): the cosine
  `ortho` of `polyMeshTools::faceOrthogonality` on internal and coupled faces
  (1 on uncoupled boundaries). A face below the severe cosine (line 77) is
  severe when `ortho > SMALL` (line 79) and an error otherwise (lines 90–108);
  both go into `nonOrthoFaces` (`checkGeometry.C:699–700`). Errors make the
  check fail (`***Number of non-orthogonality errors`, lines 157–167); severe
  faces are only counted. The report's `non_orthogonality_errors` minimum is
  the smallest cosine.
- **Face pyramids** (`primitiveMeshTools::facePyramidVolume`): `(1/3)
  face::areaNormal · (C − face::centre)` for the owner (negated) and the
  neighbour centre `C`; coupled and boundary faces check the owner only.
  `face::centre` rounds differently from the mesh face centres, so it is
  evaluated again; `face::areaNormal` follows its own evaluation in the
  pinned build, and the faces where it differs from the mesh face area keep
  their own value.
- **Face tets** (`polyMeshTetDecomposition::checkFaceTets`): tets
  `(p_i, p_i+1, face centre, cell centre)` for the owner (quality must be
  ≤ −1e-30) and the neighbour (≥ 1e-30), then `findSharedBasePoint` (internal
  and coupled faces, the coupled side through the transformed centre of the
  mate's owner) or `findBasePoint` (uncoupled boundary). Quality is
  `tetrahedron::quality`, the signed volume over that of the regular tet with
  the same circumradius. The reported value per face is the lowest oriented
  quality of the face-centre tets and of the first admissible fan (the best
  fan when none is). checkMesh's printed count counts each failing condition
  (`Error in face tets: 12 faces` for 4 faces); the set is what is compared.
- **Concave cells** (`primitiveMesh::checkConcaveCells`): for each face, its
  outward unit normal against the unit direction to every other face centre;
  the reported value is the largest cosine. Planar neighbours (cosine 0) are
  concave.
- **Volume ratio** (`polyMeshTools::volRatio`): `min/(max + VSMALL)` of the
  cell volumes `(1/3) Σ pyr3Vol` across internal and coupled faces; 1 on
  uncoupled boundaries.
- **Face concavity** (`primitiveMeshTools::faceConcavity`, `checkFaceAngles`
  at 10°): the largest sine of a corner turning against the face normal; the
  report converts it as checkMesh prints it, `asin(min(1, sin))` in degrees.
- **Face flatness** (`primitiveMeshTools::faceFlatness`, 0.8): faces with more
  than three vertices and non-zero area.

Not reproduced: checkMesh also counts high aspect ratio (> 1000, inside
`checkClosedCells`), zero face areas and cell volumes, boundary openness,
coupled-point matching, 2-D edge alignment and the `-allTopology` checks. On
every fixture so far each of these failed only together with a reproduced row.

## Arithmetic of the pinned build

The pinned image (`opencfd/openfoam-default:2412`) is `linux/arm64`, built with
GCC 13.3 at `-O3`; GCC contracts `a*b + c` into fused multiply-adds by default
for C++, so the binary's results are not the literal source's. Contraction is
per call site: each routine the rows use was disassembled from the image's
`libOpenFOAM.so` and is transcribed in its own evaluation order with
`f64::mul_add` (module `foam`; for example `a & b` is
`fma(a.z, b.z, fma(a.x, b.x, a.y*b.y))` and `a ^ b` fuses the first product of
each component). `mul_add` rounds once on every platform, so OpenGrid's results
are the same off arm64; only its speed depends on hardware FMA. The oracle is
the arm64 image: an amd64 build of v2412 at the default `-march` has no FMA
and evaluates the literal source.

This is what self-intersecting faces need: their triangle normals cancel, so
rounding decides the face area. On the swapped-node defect the literal
arithmetic gives face 377 an area of exactly zero, while the binary leaves
`4.235164736271502e-22` (checkMesh prints `Minimum face area = 4.23516e-22`),
whose direction then decides that face's orthogonality, skewness, weight and
flatness.

`mesh_checks::tests::every_value_equals_the_pinned_librarys_bit_for_bit`
compares OpenGrid with the pinned library itself: `dumpGeometry` (built in the
image with `wmake`, calling only library functions) wrote the raw doubles of
three sector defects into `tests/fixtures/order-038-oracle/` (more cases through
`OPENGRID_ORACLE_CASES`). Points, face and cell geometry and every row equal
the library bit for bit, and so do the `lowQualityTetFaces`, `concaveCells` and
`nonOrthoFaces` sets; on order 097 (364,664 faces) as well. The exception is the
orthogonality, skewness and weight of cyclic faces, which differ in the last
bits: OpenGrid rotates the mate's cell centre itself, while v2412 applies
`cyclicPolyPatch::calcTransforms`' tensor. No set differs.

## Cost

Order 038 restored `audit_exact` with exact speed-ups only, each tested
against the literal transcription: face pairs (and tet pairs) in two NEON lanes
with lane-wise IEEE arithmetic; a division-free convex test for face concavity
(margin 1e-12 against rounding of a few 1e-15); `acos` only within 1e-9 of a
threshold cosine or 1e-12 of the smallest one; extremes in four interleaved
`min`/`max` chains (exact up to the sign of a zero result, which falls back to
one chain); one normalisation per pair of a cell's faces (the reverse direction
is its exact negation); the faces whose `face::areaNormal` differs from the
mesh area stored as a short list; and `PolyMesh::validate` once on the section
path. Order 097's `audit_exact` went from 0.155 to 0.100 s (single thread, under
load), of which `PolyMesh::validate` is 33 ms and the face tets 19 ms.

## Agreement test

`tests/test_oracle.py::test_m4_check_mesh_and_opengrid_agree_on_verdicts_and_failed_sets`
(native) writes the three synthetic cascades and the 39 meshes of
`_m4_fixtures.verdict_fixtures()` (sectors, boxes, a 2-D slab, every target
note, deliberate failures of every hard row, a near-threshold pass beside each
new one, the swapped-node sector and a 45 % jittered sector), runs
`opengrid check --native --bulk-evidence` on each and requires zero verdict
disagreements, label-equal sets for the ten sets checkMesh writes (the
manifest's count and hash against checkMesh's, and the bulk-evidence labels
hashed in Python) and equal non-orthogonality error counts.

The manifest records each set as its count, canonical hash and three worst
members, never the labels ([`m4-exporters.md`](m4-exporters.md), NFR-5); in
memory the report keeps the labels (`QualityReport::labels`,
`set_labels(name)`), and the gates take the records' counts and hashes.
