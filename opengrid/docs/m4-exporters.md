# M4 exporters: formats and conventions

Order 032. All writers live in `opengrid-io`; coordinates are metres unless a
writer records another `length_unit` in its `WriteRecord`.

## Mesh inputs

- `HexMesh` (generic 3-D): VTK hexahedra, patches in their fixed `boundary`
  order with a `PatchKind` (`patch`, `wall`, `empty`, `symmetry_plane`,
  `cyclic` with its transform onto the neighbour, `cyclic_ami`), cell zones and
  oriented face zones. `HexMesh::faces()` is the oriented inventory every
  writer shares; `HexMesh::poly_mesh()` the OpenFOAM view.
- `SectionMesh` (2-D sections): `HexMesh::from_section` (one cell thick,
  `empty` front/back, translational `cyclic` periodics) then
  `HexMesh::poly_mesh` for OpenFOAM, so one poly builder serves both mesh
  kinds (order 030); `Su2Zone::from_section` for SU2, with 2-D markers that
  keep the domain on their left; `CgnsBase::from_section` /
  `from_section_blocks` for CGNS.

## OpenFOAM `constant/polyMesh` (ASCII, v2412)

- Internal faces owned by the lower cell, sorted by (owner, neighbour).
- Patch faces sorted by (owner, vertex set) and oriented out of the owner.
- Ordered `cyclic` pairs: the lower-index half is sorted as above; the other
  half is reordered so face `i` is the image of the owner's face `i` and vertex
  `(n - j) % n` the image of vertex `j` (OpenFOAM's coupling rule). The writer
  refuses a pair that breaks this beyond the patch `matchTolerance`
  (`check_cyclic_order`). Rotational pairs write `rotationAxis` and
  `rotationCentre`; OpenFOAM computes the angle.
- `cyclicAMI` pairs write `neighbourPatch` and `transform noOrdering`; their
  face counts may differ.
- `faceZones` is written only when the mesh has face zones; it then joins the
  aggregate `poly_mesh_sha256`, so meshes without it keep their hashes.

## SU2 (ASCII, 8.5)

- 2-D: quads (VTK 9) and line markers; 3-D: hexahedra (VTK 12) and quad
  markers in SU2's orientation (against the outward normal; SU2 re-orients
  outward quads).
- Several zones become one `NZONE`/`IZONE` file; the configuration is then the
  master of `MULTIZONE= YES` with `zone_<k>.cfg` files and
  `MARKER_ZONE_INTERFACE` / `MARKER_FLUID_INTERFACE` pairs.
- `MARKER_PERIODIC` entries come from ordered cyclic pairs:
  `( marker, donor, centre (3), angles in degrees about x, y, z (3),
  translation (3) )`, the rotation carrying `marker` onto `donor`; a rotational
  pair must turn about a coordinate axis.
- `Su2DryRunConfig` writes the `ITER= 0` (`OUTER_ITER= 0` multizone) Euler
  configuration that `opengrid check <config.cfg> --native` runs in
  `opencad/su2:8.5.0`.

## CGNS (HDF5, SIDS layout 4.2)

Written through statically linked HDF5 (`hdf5-metno`, `static`); no cgnslib.
Every node is an HDF5 group with `name`, `label` (33-byte strings), `type`
(3 bytes) and `flags` attributes and its data in a ` data` dataset, dimensions
reversed from the SIDS Fortran order. Object timestamps and file locking are
off, so identical input gives identical bytes.

- Root: `HDF5 MotherNode`, ` format` = `IEEE_LITTLE_32`, ` hdf5version`,
  `CGNSLibraryVersion` = 4.2.
- Unstructured base `Base` (`[3, 3]` hexahedra, `[2, 3]` section quads with
  z = 0), zone `Zone1`: `ZoneType`, `GridCoordinates`, `GridElements`
  (`HEXA_8` = 17 or `QUAD_4` = 7), one `Elements_t` per patch (`QUAD_4` or
  `BAR_2`) numbered after the cells, and `ZoneBC` with one `BC_t` per patch
  (`BCWall`, `BCGeneral`, `BCSymmetryPlane`, `UserDefined` for coupled
  patches), `GridLocation` `FaceCenter` (3-D) or `EdgeCenter` (2-D) and a
  `PointList` of its element numbers.
- Structured base `Blocks` (sections): one zone per block, coordinates shaped
  `(nj, ni)`, `ZoneBC` point ranges and `ZoneGridConnectivity` with a
  `GridConnectivity1to1_t` (donor, `PointRange`, `PointRangeDonor`,
  `Transform`) for every maximal shared edge run, both directions.
- meshio 5.3.5 reads only `Base/Zone1/GridElements` with 4-node cells (it
  calls them `tetra`); its CGNS reader refuses hexahedra. h5py reads every node.

## Manifest and identity

`Manifest` (one type, `subject` `poly_mesh`, `section` or `row`; generated
`schemas/Manifest.json`, layout version 3) records versions, input hashes, the
spec, counts per block, patch and zone, the verdict with metric extrema and
failed-set hashes, the native transcript hash, every written file's SHA-256
and size, cell budget use and `perf`. `poly_mesh_semantic_sha256` hashes the
sorted canonical inventory (cells as sorted vertex coordinates, faces as
cycles, patches, zones; coordinates rounded to 1e-12 m), independent of
numbering.

### Failed and noted sets (NFR-5, order 054)

A manifest is at most 1 MB however many cells fail, so it lists no set. Each
failed or noted set is a `SetRecord`:

- `count`;
- `sha256`: the SHA-256 of the labels in ascending order, each a
  little-endian u64 (the empty set: `e3b0c442…b855`). It is the hash the
  metric summaries (`failed_set_sha256`), the gates (`failed_sha256`) and
  checkMesh's own sets (`native.sets.*.canonical_label_sha256`) carry.
- `worst`: at most three members, the worst first (equal values by label),
  each with its label in the written polyMesh's numbering, its value in the
  units of its metric summary (non-orthogonality and face concavity in
  degrees, non-orthogonality errors as the cosine) and its cells located in
  the template: a row cell by layer, η (ξ in a gap) and site, a section cell by
  block, none for a bare polyMesh. A face's cells are its owner, then its
  neighbour.

Records: `quality.exact_openfoam.failed_sets` (checkMesh's eleven sets, every
mesh kind and profile), the 2-D `failed_cells_by_block` (per block, no worst
members). The 3-D `non_orthogonality_groups` keeps the group count and the
three largest groups. The independent checks keep counts and hashes
(`hexahedra.*_sha256`, `quad.nonpositive_sha256`,
`topology.open_cells_sha256`), and so does the sliver test
(`stack.sliver.failed_sha256`, `stack.gap.sliver.failed_sha256`, numbered as
its `worst.cell`).

The labels are bulk evidence, written only on request:
`opengrid mesh|check … --bulk-evidence`, `opengrid devset|devset-3d|devset-gap
--bulk-evidence` (beside each evidence manifest) and, in Python,
`CascadeMesh.write_manifest(directory, bulk_evidence=False)` and
`RowMesh.write_manifest(directory, bulk_evidence=False)`. Every nonempty set is
`set-<name>.npy` beside `manifest.json` (`<u8`, shape `(count,)`, ascending),
and `manifest.bulk_evidence` maps the name (`exact_openfoam.<set>`,
`exact_openfoam.determinant_below_threshold_as_orthogonal_box`, a gate's name
for an independent set, `failed_cells_by_block.<block>`, `stack.sliver`,
`stack.gap.sliver`) to `{file, count, sha256}`; the SHA-256 of the file's data
bytes is the record's hash. The index is outside the seal, like `perf`, so a
manifest has the same `semantic_sha256` with or without its evidence.
`opengrid diff a b` maps `a` into `b`'s numbering through cells whose
centroids and vertices agree within `--tolerance-m` and reports counts,
patches, zones, points and connectivity (exit 0 identical, 1 different).
