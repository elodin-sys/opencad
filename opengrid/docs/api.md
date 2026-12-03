# OpenGrid API

The Python package (`import opengrid`) and the `opengrid` command line. Both ship in one abi3
wheel (`just wheel`; `just wheel` and `just develop` build the same extension bytes from any
checkout, while a bare `maturin develop` embeds its paths). This page is checked against the code
in both directions: `tests/test_api_docs.py` fails when a public Python name, class member or
signature differs from the entries below, and the CLI crate's `every_verb_is_documented` test does
the same for every subcommand. Algorithms are in [`algorithm.md`](algorithm.md), file formats in
[`m4-exporters.md`](m4-exporters.md).

Conventions: lengths in metres, angles in radians, arrays are NumPy arrays (`float64` points,
`int64` labels) borrowed without a copy on input and returned as read-only views of the owning
Rust value. Specs and authorities cross the boundary as JSON strings, validated and sealed by Rust
against the schemas in `schemas/`. A `profile` is a quality profile, `"openfoam"` or `"su2"`
(GUIDE §2.4): it selects the gates a mesh must pass and the native oracle that confirms them
(stock `checkMesh`, or the SU2 8.5 dry run). Failures raise `ValueError` with the refusal's reason,
or `InfeasibleSpecError` before generation.

## Python: meshing

### `mesh_section(case_json, spec_json, profile=None)`

Generate, smooth and audit one 2-D `OH` section (M3) from a sealed authority (`SyntheticCascade`
or `PlanarLoop`) and a `MeshSpec`. Returns a `SectionMesh`.

### `predict_section(case_json, spec_json, profile=None)`

The section's deterministic block and cell counts and its planned-wall-spacing check, before
generation (JSON).

### `check_section(mesh, profile=None)`

Re-audit a `SectionMesh` under `profile` (default: its spec's); the `SectionQuality` report (JSON).

### `mesh_cascade(points, unit, inlet, outlet, pitch, spacing, level=1.0, profile='su2', *, name, sources, plane, authority, extractor, flow=Ellipsis, extrusion_thickness_m=0.001, max_cells=100000, wall_s=5.0, max_tangential_mm=None, wall_deviation_m=None, wall_deviation_first_layer=None)`

The `OH` mesh of a cut cascade section for opencad's 2-D adapter (DS-1): the loop as cut, sealed
as a planar-loop authority, meshed at `level` and audited. Returns a `CascadeMesh`. Set `max_tangential_mm` to control spacing along the blade independently of the passage core, in millimetres at level 1.

Use `wall_deviation_m` in metres or `wall_deviation_first_layer` as a multiple of the resolved first-cell height to limit the distance between each straight blade face and the canonical section polyline at corresponding arclength. The mesh and prediction APIs take the same control in `section.wall_deviation`, for example `{"kind":"first_layer","fraction":1.0}` or `{"kind":"absolute","metres":0.000001}`. An independent planar section can refine its blade faces within its existing cell and time budgets. The generated section records its measured maximum and applied allowance. Intake resamples the original cut. Its separate `canonical_deviation_m` and `closure_offset_m` are available in the planar-loop landmarks.

When calling a binary or wheel of unknown version with a JSON spec, require the returned `wall_deviation` record with `basis = "canonical_planar_polyline_at_equal_arclength"`. Check its `limit_m` against the requested allowance and `maximum_m <= limit_m`. Older readers can accept an unknown JSON field without applying it.

### `mesh_row(case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None)`

Mesh a stacked blade row (M5, M6): a sealed `BladeRowSpec` and a `MeshSpec` in the 3-D form,
span-consistent `OH` sections stacked on stream surfaces, the declared tip or hub clearance as a
gap, every stage audited. Returns a `RowMesh`. `hub_rotating` and `shroud_rotating` are axial
ranges of rotating endwall; `hub_leak` an axial range of hub leak strip.

### `predict_row(case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None)`

The counts, the planned-prism D32 bounds and a clearance gap's plan of a stacked row, before
generation (JSON).

### `check_row(mesh, profile=None)`

Re-audit a `RowMesh` under `profile` (default: its spec's); the `RowQuality` report (JSON).

### `mesh_machine(machine_json, base, output=None, factor=None)`

Mesh a machine (`MachineSpec`, M7, M8): every row built and audited, its passage replicated into
the sector or full annulus, the station planes joined by interface patch pairs. Row case paths
are relative to `base`; with `output`, writes `machine.json`, the audits and the mesh there.
Returns the `MachineRecord` (JSON).

### `InfeasibleSpecError`

Raised when the quality profile refuses the planned wall spacing before generation (D32); a
subclass of `ValueError`.

## Python: mesh objects

### `SectionMesh`

A 2-D section mesh owned by Rust.

- `.points`: points `(n, 2)`.
- `.connectivity`: quad connectivity.
- `.points_address`: the data address of `points` (zero-copy checks).
- `.connectivity_address`: the data address of `connectivity`.
- `.block_count`
- `.cell_count`
- `.point_count`
- `.perf_total_s`: the pipeline's wall time.
- `.semantic_sha256`: the mesh's semantic hash.
- `.metadata_json()`: the record without its bulk arrays.
- `.to_json()`: the full `SectionMesh` record.

### `CascadeMesh`

A cascade mesh for opencad's 2-D adapter: the section mesh with read-only views of its points,
quads and markers.

- `.points`: points `(n, 2)` in metres.
- `.quads`: counterclockwise quads `(m, 4)`.
- `.markers`: boundary edges `(k, 2)` by marker (`inlet`, `outlet`, `blade`, `periodic1`, `periodic2`).
- `.blade_rows`: the point labels of the blade wall from the LE to the TE, per side.
- `.blade_distance_m` returns a `dict[str, list[float]]` keyed and ordered like `.blade_rows`. Each distance is physical arclength in metres on the common canonical cut, from the OpenGrid leading-edge landmark to that side’s trailing edge.
- `.points_address`
- `.quads_address`
- `.counts`: cells, points, wall nodes, ring layers and the passage array's size.
- `.cell_count`
- `.point_count`
- `.quality`: the SU2 element counts `su2.run` gates on.
- `.perf_total_s`
- `.semantic_sha256`
- `.case_semantic_sha256`: the sealed authority's hash.
- `.manifest_semantic_sha256`: the manifest's semantic hash (`MeshProvenance`).
- `.case_json()`: the sealed planar-loop authority.
- `.landmarks_json()`: the edge rule's record (`planar-loop-edges/1`).
- `.mesh_json()`: the `SectionMesh` record.
- `.manifest_json()`: the sealed manifest.
- `.quality_json()`: the `SectionQuality` report.
- `.write_manifest(directory, bulk_evidence=False)`: `manifest.json`, and with `bulk_evidence` every failed or noted set.
- `.write_openfoam(output)`: a one-cell-thick polyMesh.
- `.write_su2(mesh_path, config_path)`: the SU2 2-D mesh and its `ITER= 0` configuration.
- `.write_cgns(path, blocks_path=None)`

### `refine_tip_mesh(mesh_path, row_manifest, output_path, *, zone=1, split_fraction=None)`

Refine two adjacent, nearly flat blade-tip corners in an exported three-dimensional SU2 row. Supply the ordinary row manifest that accompanied that mesh. The manifest identifies the candidate end geometrically. The function inspects the physical cap, both inward rings and the adjoining passage at every span. Both maximum incident angles must reach 165 degrees and both must improve. The partition must preserve the original cap corner and edge quality floors, certify a positive Jacobian throughout every modified hex, and preserve the surrounding face connections and marker ownership.

`zone` counts from one. With the default `split_fraction=None`, the function tries one eighth along each ray. If that candidate fails a split-dependent geometry check, it tries one sixteenth. An explicit fraction gets one attempt. The new file keeps the original node labels and coordinates, unchanged cell rows and other zones. For a healthy or unsupported row the returned path points to the original. Existing destinations raise `FileExistsError`. Use a fresh flow initialization or a separately validated conservative field transfer for a changed mesh. The original manifest describes the input.

The coarse Stage 35 flow test shows the scope of this geometry result. Two original blade-tip points stayed above 100 K for twelve solver updates. A third point crossed below 100 K on update seven. The full fine mesh passed the geometry and field-transfer checks. Its flow response remains unmeasured.

```python
from opengrid import refine_tip_mesh

tip = refine_tip_mesh("mesh.su2", "rotor-manifest.json", "refined.su2", zone=1)
print(tip.path, tip.reason)
```

### `TipRefinement`

The result of an opt-in tip refinement.

- `.path` identifies the mesh to use.
- `.changed` records whether the function wrote the requested output.
- `.split_fraction` gives the fraction used for a refined mesh, or `None` when the function returns the input.
- `.reason` describes the decision.
- `.original_angles_deg` gives the two measured angles where available.
- `.refined_angles_deg` gives the corresponding angles on an accepted replacement.
- `.added_points` counts inserted native vertices.
- `.added_cells` gives the net increase in native hexahedra.
- `.minimum_jacobian_bound` gives the certified lower bound in cubic metres over the modified cells.

### `RowMesh`

A stacked blade row: the stored record with read-only views of its points and cells.

- `.points`: points `(n, 3)` in metres, level by level from hub to casing.
- `.cells`: VTK hexahedra `(m, 8)`, positively oriented, layer-major.
- `.patches`: boundary quads `(k, 4)` by patch, in the fixed patch order.
- `.span_fractions`: the stream surfaces' span fractions.
- `.points_address`
- `.cells_address`
- `.counts`: cells, points, spans and per-span counts, the layout's counts and the gap's.
- `.cell_count`
- `.point_count`
- `.verdict`: the profile's verdict.
- `.perf_total_s`
- `.semantic_sha256`
- `.case_semantic_sha256`
- `.manifest_semantic_sha256`: the manifest's semantic hash; the case enters it without its extraction telemetry, so a re-extracted row seals the same hash.
- `.record_json()`: the `RowMesh` record without its bulk arrays.
- `.manifest_json()`: the sealed manifest (subject `row`).
- `.quality_json()`: the `RowQuality` report.
- `.write_record(directory)`: the stored record (`row-mesh.json`, `points.npy`, `cells.npy`, `case.json`) that `opengrid replicate` and `opengrid view` read.
- `.write_manifest(directory, bulk_evidence=False)`
- `.write_openfoam(output)`: polyMesh with the rotational `cyclic` pair and the row's cell zone.
- `.write_su2(mesh_path, config_path)`: SU2 3-D mesh with rotational `MARKER_PERIODIC`.
- `.write_cgns(path)`: one unstructured `HEXA_8` zone with a `BC_t` per patch.

### `HexMesh(points, cells, patches, cell_zones=None, face_zones=None)`

A hexahedral mesh for the generic writers, built from VTK hexahedra and typed patches (opencad's
own meshes use it).

- `.boundary_faces()`: the oriented boundary faces per patch as written.
- `.cell_count`
- `.point_count`
- `.semantic_sha256`: the canonical polyMesh inventory hash (label independent).
- `.to_json()`
- `.quality_json(profile=None)`: a fresh generic-mesh audit (`su2` by default), including the
  complete OpenGrid polyMesh gates and independent volume, corner/centre Jacobian and SU2
  distortion rows for the actual VTK hexahedra.
- `.write_openfoam(output)`
- `.write_su2(mesh_path, config_path, euler_walls, far_field)`: one SU2 zone; `MARKER_PERIODIC` from its periodic patches.
- `.write_cgns(path)`

## Python: writers and readers

### `write_section_openfoam(mesh, output)`

A `SectionMesh` as a one-cell-thick OpenFOAM polyMesh.

### `write_section_su2(mesh, mesh_path, config_path)`

A `SectionMesh` as an SU2 2-D mesh and its `ITER= 0` configuration.

### `write_section_cgns(mesh, path, blocks_path=None)`

A `SectionMesh` as an unstructured quad zone and, with `blocks_path`, its structured blocks.

### `write_su2_zones(zones, mesh_path, config_path, euler_walls, far_field, interfaces)`

`HexMesh` zones as one SU2 file (`NZONE`/`IZONE` when there are several), with the mixing-plane
interfaces between them.

### `read_poly_mesh(path)`

An OpenFOAM polyMesh's points, faces, owner, neighbour and patches.

## Python: authorities, specs and intake

### `validate_blade_row_spec(spec_json)`

Validate a `BladeRowSpec`; the list of violations.

### `seal_blade_row_spec(spec_json)`

The spec with its semantic hash sealed in.

### `blade_row_semantic_sha256(spec_json)`

### `canonical_blade_row_spec_without_telemetry(spec_json)`

The canonical spec JSON with its telemetry removed (repeat comparisons).

### `blade_row_spec_schema_json()`

### `evaluate_blade_surface(spec_json, span_fraction, u)`

Points of the parameterized blade surface at one span fraction.

### `benchmark_blade_surface(spec_json, span_fractions, u, repeats)`

The blade-surface evaluation's timing (bench).

### `validate_synthetic_cascade(case_json)`

### `seal_synthetic_cascade(case_json)`

### `synthetic_cascade_semantic_sha256(case_json)`

### `synthetic_cascade_schema_json()`

### `sample_synthetic_cascade(case_json, point_count)`

Points of an analytic synthetic section.

### `planar_loop_case(points, unit, pitch, *, name, sources, plane, authority, extractor, flow=Ellipsis)`

The sealed planar-loop authority (JSON) of a loop as cut.

### `validate_planar_loop(case_json)`

### `seal_planar_loop(case_json)`

### `planar_loop_semantic_sha256(case_json)`

### `planar_loop_schema_json()`

### `planar_loop_landmarks(case_json)`

The edge rule's record of a sealed planar loop (`planar-loop-edges/1`).

### `intake.row_spec_from_geometry(geometry, *, name, stations_mm, rotating, sources, deflection_mm, extraction=None, hub_leak_mm=None, omega_rad_s=None, section_points=1025, edge_regularization=None)`

DS-2 row intake: a sealed `BladeRowSpec` and its record from opencad's extracted row geometry
([`ds2-row-intake.md`](ds2-row-intake.md)). Returns a `RowIntake`; refusals raise `RowIntakeError`.

### `intake.RowIntake`

- `.spec_json`
- `.semantic_sha256`
- `.hub_rotating_m`
- `.hub_leak_m`
- `.to_assembly(points_m)`: mesh points mapped back to the assembly frame.

### `intake.RowIntakeError`

A refused intake: `reason` names the failed check.

### `intake.read_rotor_geometry(directory)`

A frozen extraction fixture (`tests/fixtures/opencad-rows/<row>/`).

### `intake.intake_fixture(directory, *, name=None)`

`row_spec_from_geometry` on a frozen fixture.

### `cad.extract_case(case)`

Regenerate a named development case's `BladeRowSpec` from its original CAD or table sources using OCP. This helper locates the case sources relative to the Python source file. Use the editable source checkout with the corresponding original inputs. The LSRR sources are in `cases/lsrr/sources`. Other named cases also read `designs/` or `results/` from the parent OpenCAD checkout. For normal wheel usage, pass a sealed case and mesh spec to `opengrid.mesh_row`.

### `cad.extract_cases(cases, output_root)`

Write regenerated cases to `output_root` using the same source lookup as `cad.extract_case`.

### `cad.write_spec(spec, path)`

### `cad.write_schema(path)`

### `cad.compare_repeat_specs(first, second)`

### `cad.check_blade_sections(spec)`

The fail-closed section audit; one message per violation.

### `cad.verify_lsrr_source_fidelity(cases_root=None)`

### `cad.verify_qt6_fidelity(case, cases_root=None)`

### `cad.ExtractedSections`

### `cad.PlateRow`

`plate/1`: a straight, untwisted plate extruded radially, in mm (M8 benchtop rows).

### `cad.plate_row_spec(row, points_per_side=512)`

### `cad.plate_span_count(loop_yz_m, root_m, tip_m)`

### `cad.plate_loft_error_m(loop_yz_m, root_m, tip_m, spans, samples=801)`

### `cad.main(argv=None)`

`python -m opengrid.cad` runs the development-case extractor from that source layout. Its `--output-root` option selects the destination for regenerated case files.

## Python: primitives

### `geometric(n, ratio)`

### `tfi2(ni, nj, west, east, south, north)`

Transfinite interpolation of a 2-D block.

### `array_address(array)`

### `__version__`

The package version (the Cargo workspace version).

## Records and schemas

Every record is JSON with a generated schema in `schemas/` (`opengrid schema --kind <kind>`):
`Manifest.json` (the run manifest, `manifest.json`), `BladeRowSpec.json`, `MeshSpec.json`,
`SyntheticCascade.json`, `PlanarLoop.json`, `SectionMesh.json`, `SectionQuality.json`,
`RowMesh.json` (`row-mesh.json`), `RowQuality.json`, `RowRefusal.json`, `MachineSpec.json` and
`MachineRecord.json` (`machine.json`).

## CLI

Verbs emit JSON records. A command error exits 2. The `mesh` command also exits 1 when its
quality verdict is `FAIL`. The `check` command reports quality in its JSON output.
`opengrid <verb> --help` lists every option.

### `opengrid predict`

`--case --spec [--factor --profile --output]`: counts and the planned-spacing check.

### `opengrid mesh`

`--case --spec --output [--factor --profile --write-formats --bulk-evidence]`: a section, or a row
when the spec has the 3-D form; `manifest.json`, the record and, with `--write-formats`, every
native format.

### `opengrid check`

`<path> [--native --profile --output --transcript --bulk-evidence]` audits a saved mesh.
With `--native`, it runs stock `checkMesh` on an OpenFOAM case or the SU2 dry run on a `*.cfg`.
A completed audit can exit 0 with a failing mesh. When gating a saved row, read
`quality.verdict` from the JSON and require an acceptable verdict for the intended solver.
For example, the README's 214,272-cell LSRR row passes its SU2 profile. Auditing that same row
with `--profile openfoam` reports `FAIL` on cell determinants and face tetrahedra.

### `opengrid write`

`<path> --output`: a stored section mesh as OpenFOAM, SU2 and CGNS.

### `opengrid diff`

`<a> <b> [--tolerance-m --output]`: semantic comparison under one numbering.

### `opengrid repeat`

The command runs two clean pipelines and compares their substantive output. Give `--output`
a new or empty directory. The command creates `a/`, `b/` and `repeat.json`. It refuses
occupied directories and output-directory symlinks. Choose a new destination to retry after
a partial run.

### `opengrid replicate`

`--row --passages [--start]`: replicate a stored row's passage and time it.

### `opengrid mesh-machine`

`--machine --output [--factor --base --native --arrays --stream]`: a machine.

### `opengrid view`

`<mesh> --output [--quality | --audit <profile>] [--max-triangles]`: `view.glb`, `view.html` and
`view.json` for review (see below).

### `opengrid schema`

`--kind --output`: write one generated schema.

### `opengrid spec`

### `opengrid spec validate`

### `opengrid case`

### `opengrid case validate`

### `opengrid case hash`

### `opengrid case seal`

### `opengrid case sample`

### `opengrid loop`

### `opengrid loop validate`

### `opengrid loop hash`

### `opengrid loop seal`

### `opengrid devset`

### `opengrid devset-3d`

### `opengrid devset-gap`

### `opengrid devset-machine`

### `opengrid devset-benchtop`

The development sets (`cases/devset*.toml`), each mesh with its native oracle (`just devset*`).

### `opengrid bench`

### `opengrid bench run`

From the OpenGrid source root, activate the wheel’s virtual environment. For the M10 release benchmark run `OPENGRID_VENV="$VIRTUAL_ENV" just bench bench/fixtures-m10.toml`. It runs 462 samples across 17 fixtures and took about 32 minutes on the reference machine. Six fixtures run 30 times per arm. The ordinary `just bench` command uses `bench/fixtures.toml`, which schedules 162 samples in this edition. Both commands build the release CLI with Cargo’s `bench` feature, select the environment’s interpreter unless `OPENGRID_PYTHON` is set, and compare interleaved samples with the collector attached and detached. [M10 release fixture definitions](../bench/fixtures-m10.toml)

For a direct run from the same directory, set `OPENGRID_PYTHON` explicitly. Without it, the two
Python fixtures look for `../.venv/bin/python` even when the checkout's own environment is active.
These commands build the benchmark executable with the reference flags and collect a fresh run.

```sh
export OPENGRID_PYTHON="$VIRTUAL_ENV/bin/python"
bench_output="${OPENGRID_BENCH_OUTPUT_ROOT:-$PWD/bench-runs}"
RUSTFLAGS="$(just --evaluate RUSTFLAGS)" "$OPENGRID_PYTHON" bench/locked_build.py "$bench_output"
"${CARGO_TARGET_DIR:-target}/release/opengrid" bench run \
    --suite bench/fixtures-m10.toml --output-root "$bench_output" \
    --order local --run-id "manual-$(date -u +%Y%m%dT%H%M%SZ)-$$"
```

A timed suite takes nonblocking operating-system locks for the runner account on this host and for
its output root. `just bench` also guards its release build. A busy launch exits before starting a
sample. The files stay in place between runs. The operating system releases the locks when the
last participating process exits, including a surviving sample after the driver is killed.
Keep the D93 idle checks for unrelated CI, other accounts and earlier binaries.

### `opengrid bench sample`

Internal and hidden from `--help`: one fixture's sample in the fresh child process `bench run`
launches.

### `opengrid bench compare`

A run against the accepted and milestone-entry baselines (`bench/baseline.json`).
The comparator checks each reported CGNS, OpenFOAM and SU2 throughput against the bytes and wall time from every child. It verifies the saved medians and deviations before judging the run or accepting a baseline. A missing or inconsistent measurement names the fixture and writer. The comparator flags relative throughput MAD above 6% when stage wall-time MAD also exceeds 50 µs. [November 30 reassessment](writer-repeatability-2026-11-30.md)

Each new child records the executable digest and, on a Python fixture, the loaded extension digest. To verify a specific release, add `--expect-producer producer.json` to the comparison. [Verify a local wheel](local-distribution.md#identify-the-programs-a-benchmark-timed)

### `opengrid bench report`

One run's medians beside the accepted rates.

### `opengrid bench ledger`

The cost ledger, [`performance.md`](performance.md) (`just ledger`).

### `opengrid bench milestone-entry`

## The review viewer

`opengrid view` reads a stored row (`row-mesh.json`), an OpenFOAM case or polyMesh (a row or a
machine region, `cyclic`/`cyclicAMI` pairs included) or an SU2 file (single or multizone) and
writes the boundary only:

- `view.glb`: glTF 2.0, one mesh per patch, coloured by kind (`blade`, `hub`, `shroud`, `wall`,
  `inlet`, `outlet`, `periodic`, `interface`, `empty`, `patch`). Couplings go by OpenFOAM type
  first (`cyclic` periodic, `cyclicAMI` interface), then by the writers' names (`periodic*`,
  `mix*`); the casing and the couplings are translucent so the blades stay visible.
- `view.html`: a self-contained WebGL2 viewer with the GLB embedded (orbit, pan, zoom, patch
  toggles, the overlay's list with a jump to each cell).
- `view.json`: the patches, their kinds and face counts, the decimation applied and the overlay.

Size rule: boundary faces only, fan-triangulated. Above `--max-triangles` (default 1,000,000)
every patch is decimated by vertex clustering on one uniform grid of spacing `h`: a vertex moves
to the mean of its grid cell's vertices in that patch, and triangles that collapse or repeat are
dropped. `h` starts at `sqrt(2 A / max_triangles)` for the boundary area `A` and grows by 1.25×
until the kept triangles fit; `view.json` records it. The overlay (`--quality` reads the stored
report, `--audit <profile>` audits afresh; polyMesh sources only) draws each quality set's worst
cells whole and is never decimated. Output depends only on the mesh, its report and the options
(no time, host or absolute path), so two runs write identical bytes.
