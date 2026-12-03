# M5 integration: the stacked row as the product's 3-D path (order 045)

`opengrid_grid::stack` ([`m5-stacking.md`](m5-stacking.md)) is wired through the spec, the CLI,
the Python API, the three writers, the quality audit, the manifest and the bench.

## Spec

A `MeshSpec` (schema version 2) with a `row` block is the 3-D form; without it the spec is a 2-D
section and nothing changes. `cases/lsrr/s1-foam-3d.json`:

```json
"spacing": { "first_layer_m": 7.19e-6, "first_layer_rule": { "kind": "d32_margin", "margin": 1.25 },
             "growth": 1.18, "le_te_m": 1.80e-4, "max_tangential_m": 3.60e-3, "core_m": 3.60e-3,
             "inlet_outlet_m": 7.19e-3 },
"row": { "endwall_first_layer": { "kind": "d32_margin", "margin": 1.25 },
         "max_span_spacing_m": null, "clearance": { "kind": "excluded" }, "confirm_refusal": true }
```

- `spacing` is absolute at factor 1 and divided by `refinement_factor` like every 2-D spec
  (`SpacingLaw::from_spec`); `first_layer_rule` `spacing` takes `first_layer_m` (S-su2-3d),
  `d32_margin` the 3-D bound of the planned blade faces (S-foam-3d, 1.25).
- `row.endwall_first_layer`: `blade` (the blade's first layer) or `d32_margin` (the 3-D bound of
  the planned endwall cells). `max_span_spacing_m` caps the spanwise spacing (unset: the core
  spacing). `clearance`: `excluded` (the span between root and tip only) or `gap` (the declared
  gap meshed, M6: [`m6-clearance.md`](m6-clearance.md), with the endwall split and the hub-leak
  strip). `confirm_refusal` runs the sliver confirmation.
- `StackParams::from_spec` maps the form onto the library; `opengrid devset-3d --write-specs`
  writes every development-set row's factor-1 specs in both configurations.

## CLI

- `opengrid predict --case <row> --spec <3-D spec> [--factor]`: counts, sector counts, law, first
  layers and their rounds before any coordinate; a plan-time refusal writes its record and fails.
- `opengrid mesh … --output <dir> [--write-formats] [--bulk-evidence]`: `row-mesh.json` with
  `points.npy` (`<f8`, `(points, 3)`) and `cells.npy` (`<i8`, `(cells, 8)`, VTK hexahedra),
  `case.json`, `quality.json`, `manifest.json`; with `--write-formats` also `constant/polyMesh`,
  `mesh.su2` with `config.cfg`, and `mesh.cgns`; with `--bulk-evidence` every nonempty failed or
  noted set as `set-<name>.npy` beside the manifest ([`m4-exporters.md`](m4-exporters.md),
  NFR-5). A refusal writes `refusal.json` and fails.
- `opengrid check <dir> [--native]`: OpenGrid's audit and stock checkMesh; on a `config.cfg`, the
  SU2 dry run. The oracle's container is sized from the mesh's cells (below).
- `opengrid repeat …`: two clean pipelines with every writer; identical files, polyMesh semantic
  hash, raw point hash, manifest, quality and write records.
- `opengrid devset-3d`: `cases/devset-3d.toml` (seven rows, S-foam-3d and S-su2-3d at factor 1,
  the D47 ladders of LSRR S1 S-foam-3d and Rotor 37 S-su2-3d at 1 / 1.25 / 1.5625 with 0.5 as a
  diagnostic), every writer, the native oracle of each profile, an in-process bitwise repeat, the
  fail-closed demos, one table (`--output`: `devset-3d.json`, `devset-3d.md`, manifests,
  transcripts, refusal records).

## Python

`opengrid.predict_row(case_json, spec_json, profile=None)` returns the prediction as JSON.
`opengrid.mesh_row(…)` returns a `RowMesh`: `points` `(points, 3)` and `cells` `(cells, 8)` as
NumPy views of the Rust arrays (no copy; `points_address`, `cells_address`), `span_fractions`,
`counts`, `patches`, `verdict`, `semantic_sha256`, `manifest_json()`, `quality_json()`,
`write_manifest(directory, bulk_evidence=False)` (`manifest.json`, with the sets beside it when
asked), `write_record`, `write_openfoam`, `write_su2`, `write_cgns`. `opengrid.check_row(mesh)`
re-audits it. A refusal raises `InfeasibleSpecError(message, refusal_record_json)`. The boundary is
its own perf stage (`py_boundary`).

The quality report records each failed or noted set as a count, a canonical hash and its three
worst members located by layer, η and site; `non_orthogonality_groups` is the number of owner
sites with faces above 70° and the three largest groups.

## Writers (through `HexMesh`)

- polyMesh: patches `inlet`, `outlet` (patch), `blade`, `hub`, `shroud` (wall), `periodic1` /
  `periodic2` (`cyclic`, `transform rotational`, axis +z through the origin, `matchTolerance`
  1e-6); one cellZone named after the row.
- SU2: `MARKER_PERIODIC= ( periodic1, periodic2, 0, 0, 0, 0, 0, 360/N, 0, 0, 0 )`; the dry-run
  configuration integrates explicitly (`TIME_DISCRE_FLOW= EULER_EXPLICIT`), since the implicit
  Jacobian alone exceeds an 8 GiB container at about 1.8 M points.
- CGNS: one unstructured hexahedral zone (`Zone1`) with a boundary condition per patch.
- The writers take the patches' oriented faces from the audit's poly view instead of rebuilding
  the face inventory (Rotor 37 S-su2-3d, factor 1: peak 4.59 → 3.55 GB, identical bytes).

## Perf stages

Each stage is a `tracing` span (`opengrid_stage`) and a record in the manifest's perf:
`normalize`; `plan_3d_row` (row and control sections), `plan_3d_layout`, `plan_3d_probes` (the
probe C2 solves), `plan_3d_first_layer` (the first-layer rounds); per span `section`,
`plan_span`, `passage` (TFI), `smooth_2d`; `stack`; `sliver` (`openfoam`); `confirm` (a sliver
refusal's rebuilds, when requested); `record`; `audit_independent`, `audit_fidelity`, `poly_view`,
`audit_exact`; `write_openfoam`, `write_su2`, `write_cgns`; `py_boundary` in Python. There is no
projection stage: blade nodes are evaluated on the analytic surface while each span is planned.

## Refusals

`refusal.json` (`RowRefusalRecord`) names the kind, the message and the record:

- `d32_first_layer`: a law first layer under `openfoam` below the 3-D bound of the planned prisms
  (plan time); names the first layer that passes.
- `d32_sliver`: the per-layer sliver test; with `confirm_refusal` the spanwise count a rebuild
  passed (`confirmation_ran`, rebuilds and time recorded), else the estimate, marked unconfirmed.
- `folded_section`: a probe, end-section or span solve that did not untangle; the solve, η, the
  scaled Jacobians before and after, and the worst folded cell. Nothing is recommended. Before
  the ring look-ahead bridge (D48, order 047) LSRR S1 S-foam-3d at factor 1.5625 was refused this
  way at plan time (its mid-span probe); it now meshes.

## Memory (order 048)

- **Poly view.** 32-bit labels whenever every label and the face count fit (the 64-bit layout
  is the checked fallback), quads stored as `[u32; 4]` for hexahedral meshes: 24 B per face
  with owner and neighbour, against 72 B before. Points and cell zones are shared with the
  `HexMesh` (`Shared`, copy-on-write). The face inventory matches each cell face through the
  cells around a diagonal vertex pair, so its transient is the point-to-cell incidence (about
  40 B per cell) instead of a hash index and records (about 1.1 KB per cell).
- **Exact audit.** The geometry (face centres and areas, magnitudes, cell centres and volumes,
  the cell-to-face CSR) is the only whole-mesh state; every row is evaluated in 4,096-face
  chunks and folded at once into the report, so no per-row array exists. The folds reproduce
  the full-row report bit for bit (reference tests in `opengrid-quality`).
- **Writers** stream through a hashing file (1 MiB blocks): no whole-file string, no read-back
  for the SHA-256; SU2 reads the `HexMesh` in place; CGNS writes coordinates and connectivity
  in hyperslabs from borrowed arrays.
- Rotor 37 S-su2-3d at factor 1.5625 (6,919,822 cells, 20.9 M faces): process peak 3.2 GiB RSS
  (12.0 GiB before), 59 s (73 s). The peak is the exact audit's geometry (1.6 GiB) over the
  record, `HexMesh` and poly view (1.2 GiB).
- **Telemetry.** Each stage's memory high-water, including what it holds on entry, is
  `rates.peak_mib` (macOS: the physical footprint's interval maximum, restarted at every stage
  boundary; Linux: `VmHWM` after `clear_refs`), judged per stage by `bench compare` like the
  time rates once a baseline carries it. Memory moves with page and allocator granularity, so a
  `peak_mib` spread or change of at most 16 MiB (`PEAK_FLOOR_MIB`) is neither noise nor a
  regression. `peak_rss_mib` stays the process high-water at the stage's close.
- **macOS allocator.** The default allocator keeps freed large blocks resident and reuses them
  only for requests of the same size, so a process's peak RSS is its live high-water plus its
  distinct large transients (`MallocLargeCache=0` turns the cache off). Keep large transients
  few and same-sized.

## Read-back (order 049)

- **Reader.** `read_poly_mesh` streams each object once in 1 MiB blocks: every byte is hashed
  (file and aggregate SHA-256) and checked for ASCII as it arrives, comments are removed with the
  semantics of the former regex pair (all block comments first, then line comments of the rest),
  and tokens are byte slices parsed straight into the compact poly view (`[u32; 4]` quads, `u32`
  owners while labels fit). `cellZones` keeps only label values. The "declared count exceeds the
  remaining object" checks are judged at the object's end, so values and error messages are the
  whole-text reader's (`poly_mesh_reference.rs`, test-only, is that reader verbatim).
- **Semantic hash.** Points are ranked once by rounded coordinates; cell signatures and face
  cycles are fixed-width rank keys (`[u32; 8]`, `[u32; 4]`) sorted in place, so no set or vector
  exists per cell or face. The digest is the same byte stream (`diff_reference.rs`).
- **`diff`.** Cell point rows in compressed rows, face keys sorted and merged, zone members as
  sorted vectors; the large arrays are dropped before the two semantic hashes.
- **`repeat`** hashes files in blocks and keeps only the compared fields of the first run.
- Rotor 37 S-su2-3d at factor 1.5625 (6,919,822 cells): `check` of the polyMesh 3.0 GiB RSS
  (33 s), of the stored record 3.0 GiB, self-`diff` 3.3 GiB (83 s), `repeat` 3.6 GiB (191 s);
  before, the factor-1 mesh alone needed 3.0 / 4.2 / 4.7 GiB.

## Oracle containers (order 049)

The native runner sizes its container from the mesh's cells: the oracle's fitted peak (least
squares over the pinned images on 0.10–6.92 M-cell rows; within 2.1 % from 0.7 M cells up) with a
quarter of margin and 512 MiB for the guest, rounded up to GiB, at least 8 GiB and at most the
machine's memory less 16 GiB (OpenGrid's 8 GiB and the host's).

| oracle | fitted peak | 8 GiB floor until | 6.92 M cells |
|---|---|---|---|
| SU2 8.5 dry run | 79.6 MiB + 1,888 MiB per million cells | 3.21 M cells | 17 GiB |
| stock checkMesh | 55.7 MiB + 1,260 MiB per million cells | 4.83 M cells | 12 GiB |

The limit is in the recorded command (`native.command`, `-m <N>g`); the SU2 report also carries
`container_memory` (limit, cells, law, the law's size, the cap, and whether it came from the law
or from `OPENGRID_CONTAINER_MEMORY`, which still overrides it). The oracle's memory is the solver
image's, not OpenGrid's budget.

## Bench

`lsrr-s1-oh3d-f0.50` (kind `stack-3d`): LSRR S1 S-foam-3d at factor 0.5 through the pipeline and
its three writers; its stages time themselves inside the library, so it runs without a detached
control. `bench sample --collector attached|detached` gives both halves of a fixture's overhead
control argument lists of the same length; the launch layout alone moved the 2-D solve by up to
4 %.

The development-set fixture's stages carry no `peak_mib`: one process meshes all 32 sections, so a
stage's high-water there is what the earlier meshes left in the allocator (117.8–160.2 MiB across
fresh processes on an idle machine), not the stage's. Its process peak still meets the fixture's
memory budget, and the single-mesh fixtures judge stage memory.
