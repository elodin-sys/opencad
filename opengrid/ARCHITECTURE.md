# OpenGrid architecture

OpenGrid is opencad's structured mesher for turbomachinery blade rows: a Rust core with a Python
API (PyO3/maturin) that produces solver-ready OpenFOAM, SU2 and CGNS meshes, audits them with the
solvers' own quality formulas inside the generation pipeline, and seals every result in a
manifest. It lives in `opengrid/` inside opencad and is installed into opencad's environment as an
editable path dependency (D130). [`README.md`](README.md) covers installation and first use.

This document is the single reference for OpenGrid: what it guarantees (§1–§5), how it is built
(§6), how each stage works (§7), the rules for changing it (§8–§10), and the Python API (§11) and
command line (§12). Requirement identifiers (FR, NFR, AR, IF, WA, QT) and decision labels (D*n*,
§10) are cited from code comments; each names a current rule.

---

## 1. Purpose and scope

A blade-row CFD prediction can only be resolved on a mesh family that refines systematically, is
faithful to the CAD, is exactly periodic and passes the consuming solver's own quality checks
without exceptions. OpenGrid provides that mesh family:

1. a block topology matched to the blade row (an O-ring of wall layers around the blade inside a
   pitch-periodic passage, a butterfly footprint over a tip or hub gap) rather than repair of an
   ill-suited topology;
2. every spanwise section evaluated from one parameterized blade surface, so the mesh is faithful
   to the loft by construction;
3. global elliptic smoothing with spacing control, and the solver's exact quality metrics
   evaluated on every mesh;
4. exact rotational or translational periodics and row interfaces from one master topology;
5. byte-deterministic output with its evidence attached.

Users: opencad's simulation adapters (headless, API-first, evidence-emitting); engineers running
OpenFOAM or SU2 on blade rows who need a CLI and a Python package; researchers who need
reproducible refinement ladders for grid-convergence studies. Compared with commercial tools
(Ansys TurboGrid, Cadence AutoGrid, GridPro, Pointwise), OpenGrid's distinguishing properties are
solver-exact metrics in the loop, byte-deterministic output with a hash-bound manifest, refinement
ladders as a first-class parameter, a scriptable Python API and the Apache-2.0 licence. It has no
GUI, only a review viewer (§7.7).

**Non-goals.** General unstructured or hex-dominant meshing of arbitrary bodies; CAD repair or
healing; combustors, volutes, cavities and other non-periodic domains; overset grids; solution
adaptation; structural meshes; running the solvers (opencad's `sim/` adapters do that). Which CFD
predictions opencad has validated, and its open CFD work, are recorded in opencad's
[architecture](../ARCHITECTURE.md#future-cfd-campaign).

## 2. Principles

1. **Topology first, optimization last.** Quality comes from the block layout and the grading; a
   metric failing at a block interface calls for a topology or distribution change, never for
   moving individual nodes. No node-coordinate optimizer exists in the generation path.
2. **Solver-health targets, not threshold survival.** Default targets are tighter than the solver
   thresholds (§5.3); a mesh between target and threshold passes with notes.
3. **Exact periodicity from one master topology.** Side B is side A under the exact transform.
4. **CAD is the authority; sections are derived** from one parameterized blade surface.
5. **Deterministic bytes.** Same inputs, spec and version give identical files on one platform and
   identical semantic hashes across platforms.
6. **Every mesh ships its evidence**: input hashes, spec, version, counts, metric extrema,
   failed-set hashes, native transcript hash and per-stage telemetry.
7. **Ladders are first-class.** One refinement factor scales every spacing; counts are predicted
   before generation.
8. **Fail closed and name the remedy.** No waivers, no threshold relaxation, no geometry healing; a
   refusal names the parameter value that would pass where one exists.
9. **Budgets are instruments, not verdicts.** An exhausted iteration cap is a cost record.
10. **Rust for everything except CAD extraction.** The core links no CAD kernel.
11. **One path per geometry class.** opencad has no alternative mesher setting for a class
    OpenGrid serves; the repository keeps no compatibility shims or superseded algorithms.
12. **Lean repository.** Every crate and dependency has a stated reason; schemas are generated.
13. **Measured, always.** Every run records where its time and memory went; new capability may
    cost time only as a declared, accepted change (§6.10).

## 3. Capabilities

| Geometry class | Construction | Solvers | Section |
|---|---|---|---|
| 2-D cascade section (analytic, profile table or a cut CAD loop) | `OH` section | SU2 2-D, OpenFOAM one-cell extrusion | §7.1, §7.2 |
| 3-D blade row without clearance | span-consistent `OH` sections stacked on stream surfaces | SU2, OpenFOAM, CGNS | §7.3 |
| Tip or hub clearance | gap levels continuing the passage and O-ring; hexahedral butterfly footprint | both | §7.4 |
| Stage (pitch-changing) | one passage per row, station planes | SU2 multizone mixing plane | §7.5 |
| Common sector, full annulus | exact replication, `cyclicAMI` interface pairs, rotating cell zones | OpenFOAM, SU2 | §7.5, §7.6 |
| Flat plates, square edges, struts | `plate/1` rows, square-edge anchors, rectangle cores | both | §7.1, §7.6 |

Section classes: rounded, sharp and blunt leading and trailing edges, thick plates, thin cambered
sections. The development sets (`cases/devset*.toml`) exercise the synthetic cascades, LS-89,
Rotor 37, Stage 35, the LSRR rows and the BabyJet and BabyJet-T1 rows and machines.

## 4. Design rationale

- **One O-H topology (D28, D29).** A single conventional O-H template meshes every development-set
  section. Pure H-grids skew at rounded leading edges; C-H topologies concentrate failures at the
  C-band to farfield interface. The periodic line is an unknown of the elliptic solve, and the hole
  corners face the neighbouring blade so passage-crossing lines do not shear by the stagger angle.
- **Global elliptic smoothing (D33).** Transfinite interpolation gives valid grids but no control
  of orthogonality or spacing at block joints, and local node repair of a fixed topology does not
  converge: clearing one failed set creates failures next to it.
- **Per-stream-surface smoothing in 3-D (D46).** Each stream surface is solved in 2-D under one
  span-consistent layout, warm-started from its neighbour; a coupled 3-D pass gives no consistent
  quality gain.
- **Exact solver metrics (D31, D41).** Independent metrics (scaled Jacobian, pyramid, cosine) can
  all pass on a mesh that fails stock `checkMesh`; OpenGrid reproduces the solver's own formulas in
  the pinned binary's floating-point order, so its verdict equals the oracle's.
- **`Mesh OK` is not enough.** `checkMesh` counts non-orthogonality above 70° as "OK"; such faces
  still cripple a steady solve, so the targets are tighter than the thresholds.
- **The ladder is the same mesh refined (FR-8).** Grid-convergence indices assume systematic
  refinement; independently generated meshes per level are not a ladder.
- **Fidelity tolerances are local (QT-6).** The chordal threshold scales with the local chord and
  the first layer, where a fixed absolute tolerance is too loose on small blades and too tight on
  large ones.

---

## 5. Requirements

### 5.1 Functional requirements

| Id | Requirement |
|---|---|
| FR-1 | A canonical `BladeRowSpec` (JSON and arrays) describes one row: axis, blade count, hub and shroud meridional curves, the blade as a parameterized surface (sections with a common parameterization), leading- and trailing-edge anchors, tip or hub gap, stations, rotation, units and provenance hashes. |
| FR-2 | A `MachineSpec` composes rows with stations and interfaces as a stage, a common sector or the full annulus, with rotating and stationary rows. |
| FR-3 | One topology template, `OH` (D28), with code-default construction parameters (`OhParams`) and spec-level spacing law, stations and periodicity. |
| FR-4 | Meshing on stream surfaces of revolution in the conformal (m′, θ) plane, mapped to Cartesian coordinates. |
| FR-5 | Spanwise sections evaluated from one parameterized blade surface; anchors consistent across span. |
| FR-6 | Wall-normal distribution from a first-layer height and growth, or from the profile's determinant bound with a margin (`d32_margin`); reported in the manifest. |
| FR-7 | Exact periodics: side B generated from side A by the exact rotation or translation; mismatch reported. |
| FR-8 | Refinement ladder: one factor scales every spacing; counts derive from the spacing law (D30) and are predicted before generation; span counts and gap layers scale too. |
| FR-9 | Clearances: tip gap at the casing, hub gap under a cantilevered row, or none; a hexahedral butterfly footprint over the blade end. |
| FR-10 | Multirow interfaces: patch pairs on exact station planes, typed `cyclicAMI` for OpenFOAM and mixing-plane markers for SU2; no conformal common lattice (D107). |
| FR-11 | Replication: exact integer rotation of a passage into a sector or full annulus, periodic faces merged by index, deterministic numbering, disconnected rotor and stator interface pairs. |
| FR-12 | Section classes: rounded, sharp and blunt edges, square plate edges, thick plates, thin cambered sections. |
| FR-13 | Fillet clearance: a declared hub or casing fillet radius is honoured by the ring thickness or the spec is refused (D106); the fillet surface itself is not meshed. |
| FR-14 | Independent audits: closure, connected regions, positive volumes, every external face on exactly one patch, periodic bijection, boundary fidelity per patch. |
| FR-15 | Solver-exact quality metrics: the OpenFOAM v2412 `checkMesh` rows and the SU2 element checks, with analytic gradients of the face metrics. |
| FR-16 | OpenFOAM writer: ASCII `polyMesh` in metres; internal faces upper-triangular with owner < neighbour; typed patches (`patch`, `wall`, `empty`, `cyclic` with ordered mates, `cyclicAMI noOrdering`); `cellZones`; optional `faceZones`. |
| FR-17 | SU2 writer: single-zone and multizone `.su2`, `MARKER_PERIODIC`, mixing-plane and zone-interface markers, the dry-run configuration. |
| FR-18 | CGNS writer in Rust (HDF5, SIDS layout, no cgnslib): unstructured hexahedra and quads, structured section blocks with 1-to-1 connectivity. |
| FR-19 | Manifest per mesh: versions, input hashes, spec, counts per block, patch and zone, metric extrema and failed-set records, native transcript hash, byte and semantic hashes, wall time and budget use. |
| FR-20 | Python API (PyO3) for authorities, prediction, meshing, checking, writing and machines, with NumPy views of points and connectivity; a CLI with the same verbs. |
| FR-21 | Native oracle runner (`opengrid check --native`): stock `checkMesh -allGeometry -allTopology` or the SU2 dry run in the pinned image, in a foreground bounded container, parsed into the manifest. |
| FR-22 | Performance telemetry: every run records a `PerfRecord` in its manifest; `opengrid bench` runs the fixture suite and judges it against the accepted baselines (§6.10). |

### 5.2 Non-functional requirements

| Id | Requirement |
|---|---|
| NFR-1 | Byte-deterministic output for identical inputs, spec and version on one platform; fixed reduction order everywhere. |
| NFR-2 | Semantic hash (sorted canonical inventory, coordinates rounded) identical across platforms; byte hash recorded per file. |
| NFR-3 | Speed: a 2-D section ≤ 5 s end to end and ≤ 5 % of its level's solve (D44); a 3-D row ≤ 60 s per 1.2 M cells on one core, ≤ 5 % of each level's solve (D60), memory ≤ 8 GiB; the LSRR 180° sector ≤ 10 min; Python-API overhead ≤ 5 %. Judged per stage by the bench (§6.10). |
| NFR-4 | No quality override flag. Targets are spec fields with defaults; every value, target and threshold is in the manifest. |
| NFR-5 | Manifest ≤ 1 MB: every failed or noted set is a count, a hash and its worst members; full sets are optional, hash-referenced bulk evidence (D55). |
| NFR-6 | Renders (GLB, HTML) are review artefacts and never acceptance evidence. |
| NFR-7 | CLI commands run in the foreground, write to one output directory and report against their declared budget; no detached processes. |
| NFR-8 | Rust owns meshing, quality, I/O, oracle execution, manifest, viewer and CLI with no CAD-kernel dependency. |
| NFR-9 | One maturin abi3 wheel (CPython ≥ 3.10) carrying the extension and the `opengrid` command. |
| NFR-10 | Tests: Rust unit and property tests, golden hashes, native-oracle tests behind the `native` marker. |
| NFR-11 | Lean: no compatibility shims or vendored superseded algorithms; each workspace dependency carries a one-line justification (enforced by `tests/test_packaging.py`); `schemas/` is generated from the Rust types. |

### 5.3 Quality gates

Two layers. **Thresholds** are the solver's pass criteria; failing one fails the mesh.
**Targets** are OpenGrid's defaults for a solver-healthy mesh; a mesh past a target but within
every threshold is `PASS_WITH_NOTES`, with the notes in the manifest. Targets may be changed in
the spec, visibly; thresholds never change. Notes that are quantified, localized and stable across
the ladder are acceptable results.

| Metric (OpenFOAM v2412 semantics unless noted) | Threshold (fail) | Default target |
|---|---|---|
| Literal `Mesh OK` from stock `checkMesh -allGeometry -allTopology` (`openfoam`) | required | required |
| Non-orthogonality (face) | errors at 90° and past fail; > 70° is reported as checkMesh reports it | max ≤ 65° |
| Skewness (face) | > 4 | max ≤ 2.0 |
| Cell determinant | < 0.001 | min ≥ 0.01 |
| Face interpolation weight | < 0.05 | min ≥ 0.2 |
| Face pyramids, face-tet decomposition, concave cells | any | none |
| Volume ratio across a face | < 0.01 | — |
| Face concavity, face flatness | reported | none |
| Scaled corner Jacobian (independent) | ≤ 0 | min ≥ 0.2 bulk, ≥ 0.5 in the O-ring |
| SU2 quad convexity (2-D), positive and undistorted hexahedra (3-D) | any failure | none |
| Wall-normal expansion ratio | — | ≤ 1.2 |
| In-plane adjacent-cell area ratio, bulk (D42) | — | ≤ 3 (a note when exceeded) |
| Periodic node mismatch after the exact transform | > 1e-9 m | ≤ 1e-12 m |
| Boundary fidelity QT-6, every wall patch (D53) | node-to-surface > 1e-6 m; face chordal deviation > max(0.1 % local chord, 0.1 × first layer) | reported per patch, p50 / p95 / max |
| Moving-wall short edge (row audit): a moving-wall first cell's shortest edge over its as-built wall-normal height | < 0.037 under `su2`; reported only under `openfoam`. Midway (log) between the Stage 35 rotor at a 2 µm first layer (0.034), whose blade tip leading edge went cold under SU2 and a second node-centred solver, and its 3 µm rebuild (0.040), the lowest of the rows that started (Rotor 37 and two LE-spacing variants, BabyJet, BabyJet-T1, Stage 35 at 3 and 4 µm) | — |
| Moving-wall corner angle (row audit) | reported only, limit 150°: rows with 173° moving-wall corners started | — |
| AMI coverage, every `cyclicAMI` face (polyMesh audit) | weight sum outside [0.945, 1.05] | — |
| Closure, connected regions, patch ownership | any violation | none |
| Cell count | over the declared budget | built = predicted |

**Quality profiles (D31).** The consuming solver selects the profile; the manifest records it,
and a mesh is judged only by its own profile's hard gates.

- `openfoam`: every threshold row above, with literal `Mesh OK` from stock `checkMesh`.
- `su2`: SU2 8.5 accepts the mesh (dry run, every element correctly oriented, markers present);
  every 2-D quad is convex and every hexahedron positive and undistorted under SU2's
  test-tetrahedra check. Periodicity, fidelity, determinism, closure and budget rows apply
  unchanged. The OpenFOAM determinant, weight, skewness and non-orthogonality are reported, each
  determinant beside the value an orthogonal cell of the same aspect ratio would have.

**The determinant is an aspect-ratio test.** For an orthogonal 2-D cell with four coupled faces
the OpenFOAM cell determinant is \(8r^2/(1+r)^4\) for aspect ratio \(r\), so the 0.001 threshold
caps \(r\) at 87.4 (138.3 for a wall-adjacent cell, whose wall face is not counted); shear lowers
it by about \(\sin\varphi\). In 3-D the cap is 26.2 for an interior pancake cell and 46.7 next to a
wall. A wall-resolved boundary layer (first cells of a few micrometres under tangential spacings of
tenths of a millimetre) therefore cannot pass `openfoam` under any topology. Wall-resolved meshes
use `su2`; OpenFOAM meshes use a determinant-feasible wall spacing.

**Feasibility before generation (D32).** `predict` evaluates the profile's aspect-ratio bound from
the planned wall spacing (first layer \(h_w\), growth \(g\), largest tangential wall spacing
\(s\)). In 2-D, `openfoam` requires \(s \le \min(138.3\,h_w,\ 87.4\,g\,h_w)\); 3-D uses the 3-D caps
on the planned prisms. An infeasible spec is refused before any coordinate exists, and the report
prints the smallest first layer and the smallest tangential interval count that would pass.

### 5.4 Interfaces with opencad

| Id | Interface |
|---|---|
| IF-1 | `opencad.sim.su2` meshes 2-D cascades (`opengrid.mesh_cascade`), single rotors and stage rows (`opengrid.intake` and `opengrid.mesh_row`, stages as SU2 multizone through `write_su2_zones`) with OpenGrid only. `opencad.sim.openfoam` meshes every fluid domain that declares `blade_rows` with OpenGrid (`opengrid.mesh_machine`) and refuses a `mesher` setting; other domains use the general mesher, cfMesh (`opencad.sim.openfoam_cfmesh`; snappyHexMesh is retired). Scorer evidence `independent_native_mesh` follows D59. |
| IF-2 | Every OpenGrid mesh writes a `MeshProvenance` with the manifest's semantic hash, per-file hashes and the manifest's `perf`. |
| IF-3 | Geometry extraction: `opengrid.intake` seals a `BladeRowSpec` from opencad's extracted row geometry (§7.1); `opengrid.cad` regenerates the development cases from their CAD or tables and builds `plate/1` rows. |
| IF-4 | Ladders map one to one: an opencad level factor \(f\) multiplies every spacing, so it is OpenGrid refinement factor \(1/f\) (opencad's `[1.0, 0.8, 0.64]` are OpenGrid factors 1, 1.25, 1.5625; D47). |
| IF-5 | `opencad.sim.openfoam_sliding` consumes OpenGrid's full-annulus meshes with typed `cyclicAMI noOrdering` pairs as written, checking the pairs listed in `MachineRecord.ami_pairs`. |

opencad's mesh cache key includes `opencad.sim.su2.opengrid_build()` (the installed extension's
and Python modules' hashes), so a rebuilt extension regenerates meshes on their next request.

---

## 6. Architecture

### 6.1 Repository layout

```
opengrid/
  README.md  ARCHITECTURE.md  LICENSE (Apache-2.0; the same file sits at the opencad root)
  Cargo.toml                 workspace (edition 2024); rust-toolchain.toml pins Rust 1.98.0
  Justfile                   develop, wheel, test, authorities, native, lint, bench, view, devset*
  crates/
    opengrid-geom/           polylines, splines, blade surfaces, stream surfaces, (m′, θ) maps, the sealed
                             authorities (BladeRowSpec, SyntheticCascade, PlanarLoop), SHA-256
    opengrid-topo/           MachineSpec, machine kinds, quality profile names
    opengrid-grid/           spacing laws, TFI, the elliptic solver, the OH template (`conventional`),
                             row stacking and clearance gaps (`stack`), replication and machines
    opengrid-quality/        solver-exact OpenFOAM rows, SU2 checks, QT-6, AMI coverage, profiles,
                             failed-set records, metric gradients, machine audits
    opengrid-io/             OpenFOAM, SU2 and CGNS writers and readers, manifest, semantic hashing,
                             `perf` collector, diff
    opengrid-py/             the PyO3 extension (`opengrid._opengrid`), NumPy interop
    opengrid-cli/            the `opengrid` binary: verbs, native oracle runner, development sets,
                             bench, review viewer
  python/opengrid/           binding re-exports, `cad` (OCP extraction), `intake` (opencad row intake),
                             the opt-in SU2 tip refinement (`refine_tip_mesh`)
  schemas/                   JSON schemas generated from the Rust types
  cases/                     public geometry authorities, mesh specs, development-set definitions,
                             LSRR authority files (cases/lsrr/sources)
  bench/                     fixtures.toml, fixtures-release.toml, baseline.json, bench inputs,
                             the synthetic-cascade flow preflight
  tests/                     pytest suites and golden fixtures (tests/fixtures/SOURCES.md)
```

The PyO3 crate uses `pyo3` and `numpy` 0.23 with `crate-type = ["cdylib", "rlib"]` and the
`publish` feature (`pyo3/extension-module`, `pyo3/abi3-py310`). maturin is pinned to `1.12.6` (the
Justfile checks it), because later versions have produced zero-byte editable extension artefacts
on macOS.

### 6.2 Data model

```
BladeRowSpec        name, axis, blade_count, rotation; hub and shroud meridional curves; the blade
                    surface (sections on a common parameterization u: TE → side A → LE (u = 0.5) →
                    side B → TE, span fractions, LE/TE anchors, `sampled_cubic_loft`); clearance
                    (none | tip | hub); stations; provenance (sources and hashes, branch id,
                    extractor, authority statement incl. declared regularization, D36); semantic hash
SyntheticCascade    an analytic 2-D section (formula, chord, stagger, pitch)
PlanarLoop          a closed section polyline as cut, pitch, flow direction, section plane (D43)
MeshSpec (v2)       topology OH; profile; spacing; stations; refinement_factor; periodic; section;
                    row (the 3-D form, §7.3); targets; budget
MachineSpec (v1)    rows[] {id, case, spec, passages}, stations_m[], interfaces[] {datum}, end datums
SectionMesh, RowMesh, MachineRecord   the built records; HexMesh and PolyMesh views feed the writers
QualityReport       per gate: role, value, threshold, target, failed-set record; verdict
                    PASS | PASS_WITH_NOTES | FAIL
Manifest (layout 3) everything above by hash, versions, counts, native check, perf (outside the seal)
```

The structured representation is primary; the polyhedral view is derived once, deterministically,
for the OpenFOAM and SU2 writers and for the exact metrics. JSON is parsed exactly
(`float_roundtrip`, D39), so seals do not depend on a lossy float parser.

### 6.3 Pipeline stages

1. **Normalize.** Resolve the authority and the spec: the section or blade surface, stream surfaces
   between hub and shroud, m′ along each, stations, pitch and the spacing law. Validation fails
   closed.
2. **Plan.** Wall nodes from one spacing law, the hole corners, the ring (first layer, growth,
   thickness cap R3, throat check), the count prediction and the profile's feasibility check (D32).
   In 3-D: one span-consistent layout for the row (D46), first-layer rounds, endwall marks, span
   fidelity marks, the gap plan and footprint choice. `predict` stops here.
3. **Section mesh** (per stream surface, in (m′, θ)): the O-ring marched from the wall (with the
   look-ahead bridge and outer-layer fairing, D48), the passage array by TFI from prescribed
   boundary distributions, then the Winslow elliptic solve with controls from the prescribed 1-D
   distributions, periodic wrap in the pitchwise index, fixed or sliding station nodes, a
   deterministic sweep order, and every accepted sweep positive (D33). Node (i, J) is node (i, 0)
   plus the pitch by construction.
4. **Stack.** Sections mapped back to (z, r, θ) and (x, y, z), hub and shroud clustering, gap
   levels and the butterfly footprint, the per-layer `openfoam` sliver test.
5. **Audit.** Independent checks (FR-14), QT-6 fidelity per wall patch, the polyhedral view, the
   exact metrics of FR-15 and the profile's verdict. A failure reports its sets and their location
   in the template; a refusal names the passing parameter where one exists.
6. **Write.** OpenFOAM, SU2 and CGNS (all Rust) and the manifest.
7. **Machine.** Plan the rows at the machine's stations and datums, replicate passages into sectors
   or the full annulus, snap station nodes onto their planes, build the interface pairs, audit the
   composed zones or region, write the multizone or single-region outputs (streamed zone by zone
   above 8 M cells).
8. **Oracle.** `opengrid check --native` runs stock `checkMesh` or the SU2 dry run in the pinned
   image and attaches the parsed transcript; `opengrid repeat` regenerates from clean directories
   and compares byte and semantic hashes.

Cost: TFI is O(N); the elliptic solve is a sparse-LU Picard iteration per section; the metrics are
O(faces). Every stage is a `tracing` span recorded in the manifest's `PerfRecord`.

### 6.4 Architecture rules

- **AR-1.** The Rust core consumes `BladeRowSpec`, `PlanarLoop`, `SyntheticCascade` and
  `MachineSpec` only; CAD extraction is Python.
- **AR-2.** No node-coordinate optimizer in generation. Quality comes from template parameters,
  distributions and the elliptic solve.
- **AR-3.** The elliptic solve treats the passage array as one system: every node off the fixed
  boundaries is an unknown, the periodic rows are one unknown under the transform, and controls come
  from prescribed distributions (D33). In 3-D each stream surface is solved under spanwise-consistent
  controls (D46).
- **AR-4.** Spanwise correspondence comes from the blade-surface parameterization: (u, v) on the
  blade is a mesh line's only identity across span.
- **AR-5.** Solver-exact metrics run in Rust on every mesh; the native oracle runs once per
  candidate, for the record.
- **AR-6.** Exact-metric gradients are a diagnostic; they never move nodes.
- **AR-7.** Deterministic numbering: blocks in template order; points by (block, k, j, i); faces by
  owner then neighbour; patches in a fixed template order; replication by passage index.
- **AR-8.** f64 everywhere; the semantic hash rounds coordinates to 1e-12 (of the chord for
  sections, metres for polyMesh inventories) so it is platform independent; byte hashes are per
  platform. Angles go through one `opengrid_geom::sin_cos`, a non-inlined function compiled at
  `opt-level = 3` in every profile, so debug and release builds agree.
- **AR-9.** Python holds no meshing algorithm: the package is the binding plus `cad` (OCP has no
  Rust binding), `intake` (opencad's extracted rows) and the opt-in SU2 tip refinement of an
  exported mesh.

### 6.5 Exact `checkMesh` rows

`opengrid-quality` reproduces every geometry check stock OpenFOAM v2412 `checkMesh -allGeometry`
counts as a failure, plus the two face checks it only reports. The rows are evaluated in
`exact_metrics` (the `audit_exact` stage) on any polyMesh, including the one-cell `empty`
extrusion of a section, in OpenFOAM's operation order, so the failed sets equal the sets
`checkMesh -writeSets` writes.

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
| `non_orthogonality` | `checkFaceOrthogonality`, `nonOrthoFaces` | reported | cosine below cos 70° |
| `face_concavity` | `checkFaceAngles`, `concaveFaces` | reported (note) | a corner turns back by at least 10° |
| `face_flatness` | `checkFaceFlatness`, `warpedFaces` | reported (note) | area over summed centre-triangle areas < 0.8 |

`su2` gates none of these; the `exact_openfoam` report carries them for both profiles. Not
reproduced: high aspect ratio (inside `checkClosedCells`), zero face areas and cell volumes,
boundary openness, coupled-point matching, 2-D edge alignment and the `-allTopology` checks; on
every test fixture each of these fails only together with a reproduced row.

**The pinned binary's arithmetic (D41).** The pinned image (`opencfd/openfoam-default:2412`,
`linux/arm64`, GCC 13.3 at `-O3`) contracts `a*b + c` into fused multiply-adds per call site, so
its results are not the literal source's. Each routine the rows use is transcribed in the binary's
own evaluation order with `f64::mul_add` (module `foam`), which rounds once on every platform, so
OpenGrid's results are the same off arm64. Self-intersecting faces need this: their triangle normals
cancel and the rounding decides the face area. A test compares OpenGrid with raw doubles dumped from
the pinned library (`tests/fixtures/order-038-oracle/`; more cases through `OPENGRID_ORACLE_CASES`):
geometry, every row and the written sets are equal bit for bit (cyclic faces' orthogonality,
skewness and weight differ only in the last bits). If the oracle image or its architecture changes,
the transcription is re-derived and the dump test re-pinned. `audit_exact`'s speed-ups (paired NEON
lanes, `acos` only near a threshold, an allocation-free `PolyMesh::validate`) are exact and tested
against the literal transcription.

**The native 2-D determinant.** For a 2-D mesh OpenGrid sets only the `empty`-constrained
`areaTensor` diagonal to exactly `1.0` and evaluates `abs(det(areaTensor)) / 8`; one-dimensional
meshes return `1`, and zero-area or no-coupled-face cells return finite zero.

### 6.6 Exporters, manifest and identity

All writers live in `opengrid-io`, write metres (unless a `WriteRecord` records another
`length_unit`) and stream through a hashing file in 1 MiB blocks. `HexMesh` is the generic 3-D
input (VTK hexahedra, patches in a fixed order with a `PatchKind`: `patch`, `wall`, `empty`,
`symmetry_plane`, `cyclic` with its transform, `cyclic_ami`; cell zones; oriented face zones). A
2-D `SectionMesh` becomes a `HexMesh` one cell thick (`empty` front and back, translational
`cyclic` periodics with `matchTolerance` 1e-12, one cell zone per region), so one poly builder
serves both.

- **OpenFOAM `constant/polyMesh` (ASCII, v2412).** Internal faces owned by the lower cell, sorted
  by (owner, neighbour); patch faces sorted by (owner, vertex set) and oriented out of the owner.
  Ordered `cyclic` pairs: the second half is reordered so face `i` is the image of the owner's face
  `i` and vertex `(n - j) % n` the image of vertex `j`; a pair that breaks this beyond
  `matchTolerance` is refused. Rotational pairs write `rotationAxis` and `rotationCentre`;
  `cyclicAMI` pairs write `neighbourPatch` and `transform noOrdering`. `faceZones` only when present.
- **SU2 (ASCII, 8.5).** 2-D quads with line markers that keep the domain on their left; 3-D
  hexahedra with quad markers in SU2's orientation. Several zones become one `NZONE`/`IZONE` file
  with `zone_<k>.cfg` files. `MARKER_PERIODIC` entries come from ordered cyclic pairs (a rotational
  pair must turn about a coordinate axis). `Su2DryRunConfig` writes the `ITER= 0` Euler
  configuration that `opengrid check <config.cfg> --native` runs; 3-D dry runs integrate
  explicitly, since the implicit Jacobian alone exceeds an 8 GiB container at about 1.8 M points.
- **CGNS (SIDS layout 4.2, D2)** through statically linked HDF5, no cgnslib. Object timestamps and
  file locking are off, so identical input gives identical bytes. Unstructured base `Base`
  (`HEXA_8` or `QUAD_4`), zone `Zone1`, one `Elements_t` per patch and one `BC_t` per patch
  (`BCWall`, `BCGeneral`, `BCSymmetryPlane`, `UserDefined` for coupled patches). Structured base
  `Blocks` for sections: one zone per block with `GridConnectivity1to1_t` for every shared edge run.

**Manifest.** One type (`subject` `poly_mesh`, `section` or `row`; `schemas/Manifest.json`, layout
3) records versions, input hashes, the spec, counts per block, patch and zone, the verdict with
metric extrema and failed-set records, the native transcript hash, every written file's SHA-256 and
size, cell budget use and `perf`. Its semantic hash is a function of the inputs: a blade-row case
enters by its canonical bytes without extraction telemetry, so re-extracting the same row seals the
same hash; `perf`, every timing field (D106), the native run's transport and the bulk-evidence index
stay outside the seal. `poly_mesh_semantic_sha256` hashes the sorted canonical inventory (cells as
sorted vertex coordinates, faces as cycles, patches, zones; coordinates rounded to 1e-12 m),
independent of numbering.

**Failed and noted sets (NFR-5, D55).** A manifest lists no set. Each is a `SetRecord`: `count`;
`sha256` of the labels in ascending order as little-endian u64 (the hash the gates and checkMesh's
own sets carry); and `worst`, at most three members with label, value and location in the template
(a row cell by layer, η and site; a section cell by block). The labels are bulk evidence written
only on request (`--bulk-evidence`, `write_manifest(directory, bulk_evidence=True)`): every
nonempty set is `set-<name>.npy` beside `manifest.json`, indexed outside the seal.

**Read-back and diff.** `read_poly_mesh` streams each object once, hashing every byte as it
arrives, straight into the compact poly view (32-bit labels while they fit). `opengrid diff a b`
maps `a` into `b`'s numbering through cells whose centroids and vertices agree within
`--tolerance-m`; exit 0 identical, 1 different.

### 6.7 Build, install and editable sync

Inside opencad, `uv sync --locked` installs OpenGrid as an editable path dependency
(`opengrid = { path = "opengrid", editable = true }` in the parent `pyproject.toml`). For a fresh
checkout, and after every Rust change, build the extension and then reconcile the editable install
from the opencad root:

```sh
uv sync --locked                 # fresh checkout only: the parent project and its dependencies
(cd opengrid && just develop)
uv sync --locked
```

Building the extension before the first parent sync lets that sync replace the binary; the order
above keeps it. A repeated sync alone can report every package current while the extension still
holds the previous native code. `just develop` and `just wheel` remap local paths
(`--remap-path-prefix`, the macOS `oso_prefix`, `cmake/reproducible.cmake` for HDF5), so two
checkouts of the same sources produce the same extension bytes, which opencad keys meshes on; a
bare `maturin develop` embeds local paths.

**The wheel.** `just wheel` writes `dist/opengrid-<version>-cp310-abi3-<platform>.whl` (or
`OPENGRID_WHEEL_OUTPUT`) with the release CLI as its `opengrid` script. Install it by file path
(the PyPI name `opengrid` belongs to an unrelated project) and record its SHA-256 wherever it is
handed on. Successive local builds share the workspace version; replace an installed one with
`--force-reinstall --no-deps`.

**Toolchain.** Rust pinned in `rust-toolchain.toml`; maturin `1.12.6`; CMake and a native compiler
for HDF5; Git LFS for the LSRR source STEP files; `just`. `OPENGRID_VENV` names the Python
environment the extension builds against (opencad's `.venv` by default).

| Recipe | What it runs |
|---|---|
| `just test` | Rust workspace tests and the fast pytest suite (`not native and not perf and not authority`); inside opencad, or with `OPENGRID_AUTHORITY_ROOT` set, also `just authorities` |
| `just authorities` | Verifies every external source file named in case provenance by SHA-256 |
| `just native` | The native-oracle suite: stock `checkMesh` and the SU2 dry run in the pinned images |
| `just lint` | `cargo fmt --check`, `clippy -D warnings`, `cargo machete` |
| `just bench [suite]` | The timed bench suite and its comparison against the accepted baselines (§6.10) |
| `just devset`, `devset-gap`, `devset-machine`, `devset-benchtop` | The development sets with their native oracles |
| `just view <mesh> <output>` | The review viewer (§7.7) |
| `just develop`, `just wheel` | The editable extension; the abi3 wheel in `dist/` |

Changes that touch Rust run `just test`, `just lint` and `just bench` before handback.

### 6.8 Testing

| Layer | Tests |
|---|---|
| Rust unit and property | spacing laws, TFI, the elliptic solver on analytic grids (Cartesian, polar at second order, folded start, periodic channel, sliding stations, prescribed first spacing), ring construction, periodic round trips, metric formulas, numbering determinism |
| Golden hashes | `tests/fixtures/devset-golden.json` (2-D), `stack-golden.json` (3-D rows), `gap-golden.json` (clearance rows); regenerated by the product path with `OPENGRID_WRITE_GOLDEN=1`, never by hand |
| Exact metrics | the `order-097`, `order-107`, `order-004-2d-determinant` and `order-038-oracle` fixtures as formula oracles |
| Native oracle (`native` marker) | `checkMesh` and OpenGrid agree on every verdict and failed set over the synthetic cascades and a family failing every hard row; the SU2 dry run accepts its meshes |
| Determinism | `opengrid repeat` and in-process repeats: identical bytes and semantic hashes |
| Documentation | `tests/test_api_docs.py` holds §11 to the Python package; the CLI's `every_verb_is_documented` holds §12 to the CLI |
| Packaging | every workspace dependency justified once (`tests/test_packaging.py`) |

Fixture provenance: [`tests/fixtures/SOURCES.md`](tests/fixtures/SOURCES.md).

### 6.9 Native oracle containers

The native runner sizes its container from the mesh's cells: the oracle's fitted peak memory with a
quarter of margin and 512 MiB for the guest, rounded up to GiB, at least 8 GiB and at most the
host's memory less 16 GiB. SU2 8.5 dry run: 79.6 MiB + 1,888 MiB per million cells; stock
checkMesh: 55.7 MiB + 1,260 MiB per million cells. The limit is in the recorded command
(`native.command`, `-m <N>g`), the SU2 report carries `container_memory`, and
`OPENGRID_CONTAINER_MEMORY` overrides the law. Meshes beyond the local cap are checked on remote
hosts. The pinned images and their digests are in `tests/fixtures/solver-images.json`; native
tests verify the local index digest before executing a mutable tag.

### 6.10 Performance telemetry

**Instrumentation.** Every pipeline stage and writer is a `tracing` span with structured fields.
The collector in `opengrid-io::perf` aggregates a run's spans into the manifest's `PerfRecord`
(CLI, Python API and opencad adapters alike; it cannot be turned off): machine class (a hash of
CPU model, cores, memory and OS, hostname excluded), build (version, source hash, rustc, profile,
features, threads), input counts, per-stage wall time, memory, iterations and derived rates
(µs/cell, µs/face, ns/node/sweep, MB/s, passages/s), total wall and budget use. `oracle_native` is
recorded but not judged; `py_boundary` measures the Python binding overhead.

**Memory.** `peak_rss_mib` is the process high-water at a stage's close (`getrusage`). A product
build records each stage's physical-footprint high-water as `peak_mib` (macOS: the footprint's
interval maximum, restarted at every stage; Linux: `VmHWM` after `clear_refs`). A bench build (the
CLI's `bench` feature, with a counting allocator) records the live heap's resettable high-water as
`heap_peak_mib` instead (D127), which is reproducible process to process.

**Bench suite.** `bench/fixtures.toml` lists one or more fixtures per geometry class;
`bench/fixtures-release.toml` is the full release suite. `opengrid bench run` executes each
fixture in a release build, single-threaded, in fresh child processes, interleaving runs with the
collector attached and detached (five repeats; 30 for the six detached-control fixtures, D128), and
records medians and MADs per stage. Sub-millisecond stages are timed in batches (`stage_repeats`,
`write_repeats`) whose repeated work is the denominator. A debug-profile invocation is refused.
Each sample records the CLI's and, for Python fixtures, the extension's SHA-256. `just bench` writes
each run's halves under `$OPENGRID_BENCH_OUTPUT_ROOT/<order>/<run-id>-attached/` and `…-detached/`
(default: `bench-runs/` under the Cargo target directory) and refuses a second launch while its
locks are held.

**Baselines.** `bench/baseline.json` holds, per fixture and machine class, an append-only
acceptance history (run hash, build, accepting change, reason, date), the current accepted run and
the entry baseline that bounds drift. `bench compare --accept` records an acceptance (with
`--reset-entry` it also becomes the entry baseline); `bench set-entry` points the entry baseline at
an accepted run with its reason. Accepting a new cost never erases the old reason.

**Gate.** `bench compare` judges each stage rate and the total against the accepted baseline and
the entry baseline:

- ≤ +10 % on every stage: PASS; +10 to +20 % on any stage: NOTE, with the stage and cause stated;
  > +20 % on any stage, or a total over its NFR-3 budget: FAIL unless the change declared the cost
  and its reason, in which case `baseline.json` records the acceptance with that reason.
- Accepted drift since the entry baseline may not exceed +25 % on any stage rate; crossing it
  requires restoring the rate before new capability lands. Absolute NFR-3 budgets always apply.
- Peak memory over the fixture's budget (8 GiB for the current fixtures) is FAIL.
- Repeatability: writer throughput (CGNS, OpenFOAM, SU2) may spread by 6 % relative MAD inclusive,
  and fails repeatability only when its stage wall-time MAD also exceeds 50 µs; other judged rates
  and the total use 5 %. A memory spread or change of at most 16 MiB, or a time rate whose stage
  wall moves by at most 50 µs, is neither noise nor regression. A repeatability failure is
  `INVALID_NOISE`, not a performance FAIL; the run is repeated.
- Collector overhead (attached against detached) is judged with its standard error (D128): a
  fixture fails when its overhead exceeds 1 % by two standard errors and is `UNRESOLVED` within
  them; the mean over the detached-control fixtures must stay under 1 % by two standard errors.
- Scaling: the 2-D ladder is judged on the linear generation stage (`passage`) by the fixed-cost
  law T(N) = a + bN (a, b ≥ 0, fit residual ≤ 5 %, slope drift ≤ 25 %; D23, D38); `audit_exact`
  rises in a fresh process from cold memory and `smooth_2d` grows faster than N by algorithm, so
  neither is the scaling stage. In 3-D the stages linear by construction are judged and the
  elliptic smoother is held to the absolute budget (D49). `replicate` follows the same law from 2 to
  14 passages with passages/s flat within 10 %.
- Idle machine (D93): no local solver container, no other opencad `sim`, `assembly` or `truth` job
  beyond a remote poller, no other build or bench process, and a one-minute load under 4.5 on two
  checks 60 s apart. Desktop background load is recorded with the run, not stopped.

**Production telemetry.** opencad copies `manifest.perf` into each simulation's `MeshProvenance`,
so pipeline runs and `sim study` ladders carry mesh wall time per level.

---

## 7. Algorithms

### 7.1 Authorities

Every mesh starts from a sealed authority: a JSON record validated by Rust, sealed by the SHA-256
of its canonical JSON (keys sorted, without `semantic_sha256`) and verified on every read.

**Synthetic sections (D12).** `cases/synthetic-cascade/` holds three analytic sections, each sealed
before any mesh was generated: `qualification-case.json`, the qualification authority (the
NACA-0012 open-trailing-edge thickness law, chord 0.100 m, stagger 30°, pitch 0.080 m, finite
trailing edge with a straight closure); `case.json`, the sharp-edge stress fixture (a smooth
cosine-class section rotated 30° about mid-chord); `camber-case.json`, the cambered vane
(`y_c = 4 m c s (1 − s)`, `m = 0.08`, stagger 25°). The parameter runs from the lower trailing-edge
endpoint at `u = 0` through the leading edge at `u = 0.5` to the upper endpoint at `u = 1`; a
finite trailing edge's closure is explicit. The spec's pitch must reproduce the authority's within
1e-12 relative. Hashes: [`cases/synthetic-cascade/README.md`](cases/synthetic-cascade/README.md).

**Planar loops (`PlanarLoop`, schema 1, D43).** A closed section polyline as cut from CAD (opencad
cuts the placed vane at mid-span), the pitch, the inlet flow direction and the section plane.
Vertices are stored once, in metres; intake takes `"mm"` or `"m"` and divides by the unit's count
per metre (the correctly rounded value of a decimal millimetre input), and drops a closing repeat
within 1e-9 of the bounding-box diagonal. `validate` fails closed on fewer than 8 vertices, a
repeated vertex, a self-intersection, a loop crossing its translation by the pitch, a non-unit or
upstream flow direction, a non-orthonormal plane, missing provenance, or unidentifiable edges. A
loop takes no span fraction, refuses `blade_row` periodicity, needs an explicit extrusion
thickness, and lets its axial extremes stand for undeclared stations.

The edge rule `planar-loop-edges/1`:

1. **Anchors**: the most upstream and most downstream vertices along the inlet flow.
2. **Classification**: sharp vertices (turning ≥ 60°, `SHARP_CORNER_DEG`) within ±5 % of the anchor
   chord around an anchor: none is a round edge, one sharp, two blunt; more is refused.
3. **Edge points**: a round LE is its anchor; a round TE is the extreme along its camber bisector
   (iterated until the vertex repeats); a sharp edge is its corner; a blunt LE is its flat's
   midpoint; a blunt TE stays open with a straight closure.
4. **Sides**: the lower side is the one reached first counterclockwise from the LE.
5. **Canonical form**: each side resampled LE to TE at 513 cosine-clustered points, sharp corners
   kept (`STANDARD_SECTION_POINTS` = 1025, the form every extracted section uses).

The record (`LoopLandmarks`) is carried in `mesh.json` and the manifest. Chord extremes would put a
high-stagger LE on the suction crest, a bisector LE drifts on an asymmetric nose, and the raw cut
inflates the measured LE radius; hence the rule. On flat oblique trailing edges (LSRR S1, R1) the
rule's TE is the face's downstream end, 2.6–4.2 % chord from a stored axial-extreme TE; settle the
convention before meshing such a loop through this path.

**Blade-row specs.** `opengrid.cad` regenerates the named development cases from their CAD or
tables and audits them (`check_blade_sections`). Where a supplied blade surface folds (Stage 35),
extraction bridges each fold with a declared, bounded C1 curve recorded in `provenance.authority`
(D36); QT-6 is strict outside the declared zones.

**Row intake (`opengrid.intake`).** opencad's adapters mesh every blade row from
`opencad.sim.su2.rotor_geometry`'s output; `row_spec_from_geometry` seals a `BladeRowSpec` from it
with no case constants (provenance kind `opencad-extracted-row/1`, record
`opengrid-row-intake-record/1` sealed by its own SHA-256). Refusals raise
`RowIntakeError(reason, message)` with `reason` one of `frame`, `flowpath`, `clearance`,
`fractions`, `end-extrapolation`, `blade-count`, `stations`, `provenance`, `extraction`,
`section-shape`, `section-surface`, `section-open`, `section-edges`, `section-simple`,
`regularization`, `spec`. The rules:

1. **Frame**: axis +z through the origin, radial reference x; θ = θ_opencad + atan2(u·e₂, u·e₁).
2. **Chart**: each cut projected radially onto its stream surface and mapped to its conformal
   plane; a projection beyond min(0.1 mm, 0.1 % chord) is refused.
3. **Cleaning**: vertices within 1 % of the deflection merge; tessellation spikes go.
4. **Edges**: `planar-loop-edges/1`; a blunt TE under half the deflection is closed at its midpoint.
5. **Regularization `polyline-folds/1`** (D36 on polylines): folds (a vertex behind the side's
   running chord position by more than half the deflection) and 2° kinks against the ±0.25 %-chord
   secant are bridged by a C1 graph over the chord, re-tested for up to four rounds.
6. **Canonical form**: each side resampled at 513 points and mapped back onto its stream surface,
   LE at u = 0.5, `sampled_cubic_loft`.
7. **Spans**: cuts stored at v = (η − η₀)/(η_n − η₀); the mesher's extended evaluation (at most
   0.045 beyond) reaches the root and tip.
8. **Validation** of frame, flow path, gaps, fractions, cuts, edges and sections, then
   `opengrid.cad`'s section audit, the Rust seal and the schema.

`tests/fixtures/opencad-rows/` holds `rotor_geometry`'s output for Rotor 37 and both Stage 35 rows.

**Plate rows (`plate/1`).** `cad.plate_row_spec(PlateRow)` seals a plate from its stated axial
depth and tangential thickness: the same rectangle at every radius, linear u, corner anchors. Struts
and supports are plate rows. `plate_span_count` stores the fewest of 9 / 17 / 33 / 65 / 129 spans
whose loft error (`plate_loft_error_m`, 801 samples per interval) is under 0.25 µm: QT-6 checks a
mesh against its spec, so this is the spec-to-CAD check for plates.

### 7.2 The `OH` section template

`OH` (D28, D35) is the only section template. A 2-D `MeshSpec` (version 2; example
`cases/ls-89/mesh-spec.json`) has these fields:

| field | meaning |
|---|---|
| `profile` | `openfoam` or `su2` (D31) |
| `spacing` | the absolute law (D30) in metres at factor 1: `first_layer_m`, `growth`, `le_te_m`, `max_tangential_m`, `core_m`, `inlet_outlet_m` |
| `spacing.first_layer_rule` | `spacing` (as given) or `d32_margin` with `margin`: `margin ×` the smallest first layer the `openfoam` determinant bound admits |
| `stations` | `explicit` inlet/outlet (optional `inlet_theta_rad`, `outlet_theta_rad`, §7.5), or `source` with `min_axial_chords` |
| `refinement_factor` | `f` divides every spacing and takes the growth to `growth^(1/f)` |
| `periodic` | `translational` (`pitch_m`), `rotational` (`radius_m`, `angle_rad`) or `blade_row` (`2π r_ref / blades`) |
| `section` | `span_fraction` of a stored blade-row section, the OpenFOAM view's `extrusion_thickness_m`, an optional `wall_deviation` limit |
| `targets`, `budget` | quality targets (notes, never relaxed gates); the cell and wall-time budget |

`MeshSpec::validate` and `resolve` fail closed on a wrong schema version, non-positive spacings,
growth ≤ 1, a non-positive factor or margin, inlet ≥ outlet, a non-positive pitch, radius or angle,
a span outside [0, 1], a non-positive extrusion, a pitch that does not reproduce the authority's,
and a blade-row span that is not stored.

| stage | work | rate | refusals |
|---|---|---|---|
| `normalize` | resolve the section, stations, pitch and law | – | invalid source or spec |
| `wall` | wall nodes, D32 check on the nodes as built | µs/wall node | `D32Infeasible` (passing first layer or interval count) |
| `ring` | ring plan and layers, throat check | µs/ring cell | `ThroatClearance` (largest admissible thickness) |
| `plan` | the count prediction | µs/cell | `StationInsideRing`, cell budget |
| `passage` | TFI initial passage | µs/passage cell | – |
| `smooth_2d` | the elliptic solve (Picard steps, residual-history SHA-256) | ns/node/sweep | solver failure |
| `audit_independent`, `audit_exact` | SU2 convexity; the poly view and exact metrics | µs/cell | – |
| `write_openfoam`, `write_su2`, `write_cgns` | the writers | MB/s | – |

`predict` reports every count, the first layer, the planned wall spacing, the ring plan and the D32
record before any passage coordinate exists; the built mesh must reproduce the prediction.

**Construction** (`opengrid_grid::conventional`). The wall loop carries exact LE/TE landmarks,
sharp-corner vertices and side identity. Four hole corners split it into lower and upper arcs (equal
counts) and LE and TE arcs (equal counts); `facing` placement (D35) blends, per passage-crossing
pair, between the end of a fixed LE/TE cap and the foot on the neighbouring blade
(β ∈ {0, ¼, ½, ¾, 1}), keeping the blend whose crossing is closest to normal at both walls. Wall
nodes follow one law `h = min(cap, min_L(h_L + (g−1)|s−s_L|))` with LE/TE spacing at landmarks and
sharp corners. The ring is marched along smoothed normals; ring rule R3 puts its outer layer at the
core spacing over the growth and caps its thickness at min(0.25 × the narrowest blade-to-blade gap,
0.5 × the clearance to the nearer station); the throat check fails closed when the outer layer
comes within the clearance of the neighbouring ring. The passage array (columns inlet to outlet,
rows periodic with period J, a hole bounded by the ring) starts from TFI of its four regions and is
solved with C2 controls: the prescribed 1-D distributions plus hole-edge spacing feedback toward the
ring's next spacing for 60 Picard steps, then held fixed.

- **Corner grading (D37).** An arc whose equalized spacing is lowered below the law grades back to
  the law at both ends with the law's growth (a uniform plateau when it is too short); a lower or
  upper arc whose law at a hole corner exceeds 3× the adjacent LE or TE end interval grades into it
  (D72).
- **Corner hand-off (D42).** At each hole corner five cells meet and the crossing columns are
  composed of separately planned pieces. `OhParams::corner_handoff` starts the corner columns at a
  hand-off spacing, lets an over-counted column fall from it with the law's growth to a plateau,
  drives the corner columns with C2 and continues the LE/TE feedback along them for eight nodes. It
  changes no count and no ring node; the bulk adjacent-cell ratio (target 3) is reported.
- **Ring bridge and fairing (D48).** The march's direction smoothing reaches less as the wall
  refines, so over a concave stretch much smaller than the ring is thick the columns would cross.
  On every layer an interval is short when the directions would shrink it below
  `BRIDGE_TRIGGER` = 0.6; each short run gets directions rotating linearly in arclength between two
  anchors, widened until every interval keeps a target growing from 0.6 to `BRIDGE_TARGET` = 0.9
  with severity, so neighbouring spans get neighbouring rings. The outer layer is faired where it
  turns faster than 0.4 rad per first passage spacing (never below 1.5 / ring thickness) while the
  last ring layer keeps its scaled Jacobian.

**Numerical policy.** Kernels: `planar`, `spacing_law`, `elliptic` (Winslow/Thomas–Middlecoff
Picard solve with inactive, fixed, free and sliding nodes and periodic wrap). Every formula has a
fixed operation order. Linear systems use faer sparse LU (COLAMD, partial pivoting), the symbolic
factorization once per grid; a later Picard system reuses the numeric factorization with iterative
refinement while each sweep cuts the residual at least 4×, else it refactors; every accepted solve
satisfies ‖b − Ax‖∞/‖b‖∞ ≤ 1e-12. Single thread, fixed orderings: two builds are bitwise identical.
`OhError`: `D32Infeasible`, `ThroatClearance`, `StationInsideRing`, `InvalidSection`, `InvalidLaw`,
`Invariant`, `Solver`; `untangle_failed` and `positivity_limited` are reported terminations.

**Section mesh (`SectionMesh` schema 2).** Passage nodes `H[i, j]` (i-major, hole skipped), then
ring nodes `R[k, l]`; counterclockwise quads, ring first; regions `ring`, `inlet`, `lower`, `upper`,
`outlet`; boundaries `inlet`, `outlet`, `blade`, `periodic1`, `periodic2` with the domain on their
left. `semantic_sha256` rounds coordinates to `1e-12 × chord` and excludes solver telemetry; a stored
`mesh.json` reads its coordinates exactly, so `check`, `write` and `diff` verify the hash.

**Development set** (`cases/devset.toml`, `just devset`): sixteen sections (synthetic ×3, LS-89,
Rotor 37 ×3, Stage 35 ×3, LSRR ×3, BabyJet-T1 rotor ×3), one law relative to chord, configurations
S-su2 (`su2`) and S-foam (`d32_margin` 1.25, `openfoam`), the ladder f = 1 / 1.25 / 1.5625 / 2, both
native oracles, bitwise repeats and the fail-closed demos.

### 7.3 Stacked rows

`opengrid_grid::stack` meshes one blade row (D46): `stack::plan` (refuses before any 3-D
coordinate), `stack::build`, and `stack::confirm` for an `openfoam` sliver refusal.

- `stack::stream`: the family `r = root + η (tip − root)` (root = hub + hub gap, tip = shroud − tip
  gap), the conformal plane `s = z0 + r_ref (m′ − m′0)`, `t = r_ref θ`, and the blade section on a
  surface by Newton on the span parameter (extrapolated to ±0.05 in span), evaluated analytically at
  every wall node.
- `stack::layout`: one span-consistent layout: feet continued outward from mid-span, one β per
  crossing pair by minimax over five probe spans, counts as the largest over the probes, corners and
  wall fractions at 17 control spans interpolated in η; a cusp at any control span is a cusp at every
  control span (D72).
- `stack::mesh`: stacked points with every `periodic2` node the exact rotation of its mate, positive
  VTK hexahedra, patches `inlet`, `outlet`, `blade`, `hub`, `shroud`, `periodic1`/`periodic2`
  (cyclic ±2π/N about +z, `matchTolerance` 1e-6).

Each control span's section, wall, corner frame and curvature marks are computed once; a change of
first layer re-plans only the probe rings and counts. Probe solves stop at a warm tolerance of 1e-6
c_ref, since their C2 terms are fixed by the first 60 steps. A solve that ends `UntangleFailed`
refuses the stack (`folded_section`, with η, the scaled Jacobians and the worst cell); a span whose
solve ended unconverged is re-solved from a converged neighbour, nearest the master first (D72).

- **Curvature tolerance.** `δ = δ₁ / f²` up to `2 δ₁` = min(0.1 mm, 0.1 % chord), so the
  curvature-limited spacing `√(4Rδ)` scales as `1/f` until the marks' sagitta reaches half the
  fidelity screen. Factor 0.5 rounds small integer counts up and sits off f³: a diagnostic level
  (D47).
- **Endwall marks.** A face straddling a polyline endwall break sags by about `|Δ(dr/dz)| h / 4`.
  A break is marked when a face of the inlet/outlet spacing would sag past min(0.1 mm, 0.1 %
  chord); the decision is the row's, so every span marks the same breaks, and a marked break holds
  each span's sag to `δ`. A break with another turn within one cap is judged by the joint sag of a
  cap-long face over every window containing it (D72), which catches a sharp break that a sampled
  flow path splits across two samples.
- **Span fidelity (D72).** Every layer's wall-node lines may bow off their spanwise chord by at most
  `max(0.1 % c_ref, 0.1 h_w) − δ/2`; a layer bowing past it gets marks, re-planned for at most 6
  rounds, then refused (`span_fidelity`, with the passing spacing). In the audit a face or node
  whose QT-6 projection is poor is re-projected from neighbouring feet and then by a bracketed 1-D
  search on u (64 intervals over ±0.01, 60 golden-section steps, a Gauss–Newton polish).
- **Sliver test (`openfoam`).** After the span solves, every hexahedron's `cellDeterminant` is
  evaluated with OpenFOAM's coupling; a failure refuses (`d32_sliver`) with the worst cell and a
  spanwise spacing estimated on the failed cells. `stack::confirm` rebuilds up to three times until a
  spacing passes; with `row.confirm_refusal` on (default) the row is then built under that span cap
  (`span_cap`, D73), off it refuses with the estimate marked unconfirmed. A law first layer below
  the planned-prism bound refuses at plan time (`d32_first_layer`).

**3-D spec form.** A `MeshSpec` with a `row` block (`cases/lsrr/s1-foam-3d.json`):
`endwall_first_layer` (`blade` or `d32_margin`), `max_span_spacing_m` (unset: the core spacing),
`clearance` (`excluded` or `gap`, §7.4), `confirm_refusal`, and the optional `hub_rotating_m`,
`shroud_rotating_m`, `hub_leak`, `fillet` and `outlet_break_columns`. A declared fillet radius `r_f`
is honoured or refused (D106): the ring must be at least `r_f + 2 h₁` thick within `r_f` of the
filleted endwall, gaining layers where its R3 cap allows, else `predict` refuses
(`fillet_clearance`) with the largest radius that fits.

**Memory and determinism.** The poly view uses 32-bit labels where they fit and shares points with
the `HexMesh`; the exact audit keeps only the geometry and folds every row in 4,096-face chunks, so
Rotor 37 at 6.9 M cells peaks near 3.2 GiB. Repeats are bitwise identical;
`tests/fixtures/stack-golden.json` pins LSRR S1 and Rotor 37 at factor 0.5.

### 7.4 Clearances (D52, D54, D64)

`stack::gap` meshes a declared tip or hub clearance by construction v5: gap levels continue the
row's passage array and O-ring, and the blade footprint is a hexahedral butterfly. A row whose spec
does not mesh its clearance, or whose case declares none, is the plain stacked row.

- **Levels.** Gap surfaces `ξ_1 … ξ_n` beyond the blade end repeat the blade-end span's planar nodes
  at `r = r_tip(z) + ξ g` (or `r_root(z) − ξ g`), `periodic2` nodes re-rotated from their mates.
- **Butterfly** (planned on the blade-end span), for an inner ring
  `InnerRing { inset, layers, first_factor, end_arc_m }`: corners at count shoulders about each
  edge's apex; ends that widen until their wall arclength reaches `end_arc_m` (ends with a true wall
  corner, one turning more than `SHARP_CORNER_DEG` and more than its two neighbours together, keep
  their count width), then balanced (§7.6); the core boundary inset along the outer ring's
  first-layer direction; fanned columns beside sharp convex nodes; an inner O-ring of `L_f` layers
  with straight columns; and the core along its medial axis, filled by a two-way strip of blocks and
  wedges planned by dynamic programme (even wedges keep the width, odd ones toggle it). Every cell is
  a hexahedron. A footprint is refused (`footprint`) for an odd wall loop, ends that cannot be
  equalized, a core under 2 × 1 intervals, or no strip path (`no_strip`).
- **Nose block** (`openfoam`, tried only after every other candidate fails, kept only if it passes):
  an apex that is a single wall node with a wedge under `NOSE_WEDGE_DEG` (30°) and one inner layer
  takes one apex cell across the tip, its far corner on the apex bisector, raised by a guarded
  pattern search.
- **Per profile.** `su2` uses **the near-edge ring** (`InnerRing::NEAR_EDGE`): first layer
  `NEAR_EDGE_FIRST` = 3 × the outer ring's, the law's count from it, and ends of at least
  `MIN_END_WIDTH` × the spec's LE/TE spacing at factor 1, held in metres so the near-edge cells do
  not thin with refinement. The spec's `row.clearance` (`kind: gap`) may override both:
  `near_edge_first_factor` and `near_edge_end_arc_m` (metres, not scaled by the factor); unset,
  the defaults above hold and the mesh is unchanged. `openfoam` chooses among the graded ring at `L_law`, `L_law − 1`, …, 2
  and the one-layer chunky ring by planar interpolation weight and then by testing each candidate's
  planned gap prisms at the determinant threshold; none passing, the benchtop fallbacks (§7.6) and
  the nose block.
- **Gap layers (D30)** follow the gap's law with the row's growth and span cap. `su2`: the endwall
  first layer at both gap ends; `openfoam`: 1.25 × the gap's planned-prism bound, with the blade
  region re-spaced to meet it. The gap cells' sliver result is recorded (`gap.sliver`), not refused
  on.

**Patches.** `inlet`, `outlet`; `blade`; `blade_tip` / `blade_root` (the footprint); `hub_leak`
(when stated); `hub`, `hub_static`, `shroud`, `shroud_static` (the endwall split by face centroid at
the stated rotating ranges); `periodic1`, `periodic2`. The hub-leak strip is the narrowest band of
stationary hub faces ending at `z_end` whose free nodes carry dual area of at least
`gap × band area / band axial length`; a band that reaches the inlet refuses the row (`hub_leak`).
`row.hub_rotating_m`, `row.shroud_rotating_m` and `row.hub_leak` come from the case's machine,
never from the mesh; the CLI options and Python keywords replace them.

**QT-6 on every wall patch (D53).** Both profiles gate `wall_fidelity_node` (every node within
1e-6 m of its surface) and `wall_fidelity_chordal` (every face centre within max(0.1 % local chord,
0.1 × the first layer off the patch)) on `blade`, `blade_tip` / `blade_root` and every `hub*` and
`shroud*` patch. The blade is judged against the spec surface, every other patch against its surface
of revolution, with the nearest blade section's chord as local chord; `walls` reports each patch's
p50 / p95 / max.

**The near-edge screen** (`stack.gap.near_edge`; D64, D65), recorded for every gap row and never
gated: ρ, the depth of the inner ring's first cell across the blade edge over the gap's first layer,
at the LE apex (`apex`) and its minimum over the ends (`ends_min`), each with its site. The tip-face
cells beside the blade edge at the LE apex are where a cold SU2 start of a transonic rotor with a
sub-millimetre gap is weakest: on Rotor 37, footprints whose cold solves diverged had ρ ≤ 0.97 at
the apex and ≤ 0.62 at an end cell, footprints whose solves finished ρ ≥ 2.89 and ≥ 1.76. A larger
first factor overfills the end columns; a larger end arclength, or widening a 20° wedge nose, folds
the footprint. Under `openfoam` ρ is small by design. The `su2` gate on the cold tip is the moving-wall
short edge (§5.3), not ρ: ρ separates the Stage 35 meshes that went cold (0.044) and started (0.051)
slightly less widely and exists only at a gap, while the short edge covers every moving cell and its
worst on Stage 35 is the tip footprint's cell at the LE apex.

**Records.** `RowMesh.gap` (`GapRecord`: layers, spacings, bound, footprint, near-edge screen,
footprint choice, gap sliver test) and `RowMesh.hub_leak`; `CellSite::Inner` and `CellSite::Core`
locate footprint cells; `footprint_adjacency` reports D42 over the footprint. Stages `plan_gap`,
`butterfly`, `assemble_gap`. `tests/fixtures/gap-golden.json` pins the clearance rows.

### 7.5 Multirow machines (D69)

```
MachineSpec (schema_version 1)
  name
  rows[]                 upstream to downstream
    id?                  the row's label and, rotating, its OpenFOAM cell zone (default: the case's)
    case {path, semantic_sha256}   sealed BladeRowSpec, path relative to the specification
    spec                 MeshSpec in the blade-row form; its stations are replaced
    passages             1 ..= blade count
  stations_m[]           rows + 1: machine inlet, the interfaces, machine outlet
  interfaces[]           rows − 1 {datum_theta_rad?}
  inlet_datum_theta_rad? outlet_datum_theta_rad?   sector ends
```

The kind follows from the rows: one passage per row with unequal pitches is **pitch-changing**
(SU2's mixing plane); `passages / N` equal for every row is a **sector** of `Φ = passages 2π/N`;
`passages = N` everywhere is the **full annulus**. Anything else is refused, as is a pitch-changing
machine under `openfoam` (no mixing plane in the pinned image, D4) and a row whose case declares a
clearance it does not mesh. Every row's profile must agree.

- **Rows and datums.** Row `k` meshes between `stations_m[k]` and `stations_m[k+1]`; the R3 cap's
  station part keeps the ring clear of a close interface. An interface datum is given, or the angle
  minimizing the largest tangential shift of both rows over their probe spans; a machine end's datum
  is given, or the midrange of its row's own angles (a fixed angle removes the lever of a far outlet
  node). Each row takes the representative `A + k α` nearest its own mid-span angle as its
  `inlet_theta_rad` / `outlet_theta_rad`, so the periodic surface never jumps a pitch between spans.
  A ladder pins its datums in the specification.
- **Replicate and snap.** Copy `m` is rotated by `(m + s) α` about +z; periodic faces merge by
  index, never by geometry; a sector's periodic2 nodes are the exact rotation of its periodic1 nodes
  by `Φ`; numbering is copy-major (AR-7). Station nodes are snapped onto `z = z_s` exactly, and in a
  sector each row's first copy starts its inlet arc where the upstream outlet arc does.
- **Interfaces.** Each inner station's pair records both sides' geometry and, for a sector or
  annulus, the AMI weight sums by exact Sutherland–Hodgman clipping in the station plane; coverage
  holds when every sum lies in [0.945, 1.05]. A conformal common lattice would need the same radial
  levels, `N_a J_a = N_b J_b`, uniform station columns and a common phase; only patch pairs are
  built (D107).
- **Writers.** Zone names follow opencad's `su2.zone_markers(k, n)` (`inlet` or `mixin{k}`, `outlet`
  or `mixout{k}`, `blade{k}`, `hub{k}`, `shroud{k}`, `periodic1_{k}` / `periodic2_{k}`, …). SU2: one
  multizone file written zone by zone with the turbomachinery block (`MARKER_MIXINGPLANE_INTERFACE`,
  `MARKER_ZONE_INTERFACE`, `MARKER_GILES`, `MARKER_TURBOMACHINERY`, `MARKER_PERIODIC`,
  `LINEAR_INTERPOLATION`) and `zone_k.cfg` (`ROTATING_FRAME` with the still casing in
  `MARKER_SHROUD`, or `GRID_MOVEMENT= NONE`). OpenFOAM: one `polyMesh`, rows disconnected at their
  interfaces, the pairs as `cyclicAMI` (`neighbourPatch`, `transform noOrdering`), one `cellZone` per
  rotating row named by its id (D4's MRF zone).
- **Audits.** Each row keeps its own audit; SU2 zones are audited as composed and the OpenFOAM
  region whole, with `cyclicAMI` faces as uncoupled boundary faces. `connected_regions`: the
  `cyclicAMI` pairs must join the rows' regions into one. `ami_coverage` (hard): every pair face
  covered, because stock checkMesh prints `Mesh OK` with uncovered faces. The machine verdict is the
  worst of all.

`MachineRecord` (`machine.json`): kind, profile, writer, stations, datums, rows, interfaces, the
composed audits, `ami_pairs` (what opencad's sliding-mesh checks read), verdict, counts, files and
`perf`. Stages `plan_machine`, `replicate`, `interface`, `assemble`, `audit_machine`. The machine
development set (`cases/devset-machine.toml`) holds Stage 35, the exact LSRR 11/14/14 sector and
BabyJet-T1's rotor annulus.

### 7.6 Benchtop rows and the full annulus (D73, D77)

BabyJet (rotor | stator) and BabyJet-T1 (nozzle | rotor | supports) are meshed from their stated
dimensions (`plate/1`; T1's nozzle is the Candidate-A formula) as rows and as full annuli.

- **Square edges.** A square LE or TE is anchored at a corner. E3: a hole corner on a sharp wall
  vertex is attached to it by rank and placed on the vertex wherever the bracketing controls agree.
  A blunt TE's wake is the passage rows between the TE hole corners.
- **Footprint fallbacks.** E1, balanced ends (default): the narrower end widens on the side with the
  shorter wall arclength, keeping a round edge's end centred; a row whose audit fails while balanced
  and parity ends differ is rebuilt with parity ends (`retry_parity_ends`, stage `parity_ends`). E4,
  square ends: corners of at least 60° joined by a straight run of at most 15 % of the loop. E5, the
  rectangle core at the median inset. E8, single-layer rings at insets 0.10, 0.07 and 0.05 when no
  regular candidate passes at the span cap. E6, gap layers capped at 0.75 / 0.5 / 0.35 / 0.25 of the
  span cap when neither set passes.
- **Outlet break columns (D77, D82).** An endwall slope break inside the outlet block, marked with
  dense spacing, leaves an in-plane edge jump beside it. `row.outlet_break_columns` (off by default)
  instead pins the nearest outlet column to the break along x, with weight 1 on the turning endwall
  fading to 0 at `BREAK_PIN_SPAN` (0.1 of the span), in a second solve that holds it. The endwall is
  unchanged. Without a column the break falls inside hub faces and fails chordal QT-6; without the
  fade the first layer shears. opencad's OpenFOAM adapter enables the lever where a break lies in
  the outlet block.
- **Full annulus.** Every row-to-row interface a disconnected `cyclicAMI noOrdering` pair, a cell
  zone per rotating row, no `createPatch` step, `ami_coverage` gated.
- **Streaming writer.** `OpenfoamRegionStream` spools each zone's arrays to scratch files beside the
  output and concatenates them in the in-memory writer's order. Above `STREAM_ABOVE_CELLS` (8 M
  composed cells), or with `--stream always`, each zone runs replicate → audit → push → drop; the
  result is byte-identical at about half the peak memory (`MachineRecord.streamed`).

`cases/devset-benchtop.toml` (`just devset-benchtop`) meshes the five benchtop rows on the
1 / 1.25 / 1.5625 ladder at opencad's adapter law, then both machines as full annuli. opencad's
OpenFOAM adapter builds its machines from the placed STEPs (flat rows from stated dimensions,
cambered rows through `opengrid.intake`), so its counts differ.

### 7.7 The review viewer

`opengrid view` reads a stored row, an OpenFOAM case or polyMesh (`cyclic`/`cyclicAMI` pairs
included) or an SU2 file and writes the boundary only: `view.glb` (glTF 2.0, one mesh per patch,
coloured by kind: `blade`, `hub`, `shroud`, `wall`, `inlet`, `outlet`, `periodic`, `interface`,
`empty`, `patch`; couplings by OpenFOAM type, then by name; casing and couplings translucent),
`view.html` (a self-contained WebGL2 viewer with the GLB embedded) and `view.json` (patches, kinds,
face counts, decimation, overlay). Above `--max-triangles` (default 1,000,000) every patch is
decimated by vertex clustering on one uniform grid whose spacing starts at
`sqrt(2 A / max_triangles)` for boundary area `A` and grows by 1.25× until the triangles fit. The
overlay (`--quality` reads the stored report, `--audit <profile>` audits afresh) draws each quality
set's worst cells whole and is never decimated. Output depends only on the mesh, its report and the
options. Renders are review aids, never acceptance evidence (NFR-6).

---

## 8. Working rules

- **WA-1. Evidence is hashed and repeated.** A mesh claim needs clean A/B repeats; inputs and
  outputs are recorded by SHA-256.
- **WA-3. Topology before optimization.** A failing metric at a block interface is a topology or
  distribution change, never a node-motion request.
- **WA-4. Budgets are instruments.** Iteration, node and wall budgets are recorded
  (`budget_exhausted`), never pass/fail criteria.
- **WA-5. Truth is sequestered.** No OpenGrid parameter is chosen with reference to a truth case's
  outputs without a `truth/calibration-log.yaml` entry.
- **WA-6. Thresholds and targets live in one place** (`opengrid-quality`'s profile definitions,
  mirrored in `schemas/`); relaxing a target is a visible spec change; thresholds are the solver's.
- **WA-7. Exact metrics on every mesh, the native oracle at the end.** Containers run in the
  foreground, once per candidate, with stdout, stderr, exit status and runtime retained.
- **WA-8. Never edit `src/opencad` while a pipeline segment runs.**
- **WA-9. No commits, amendments, pushes or pull requests by agents** ([AGENTS.md](../AGENTS.md)).
- **WA-10. Visuals are review aids** (GLB, HTML), never acceptance evidence.
- **WA-13. Lean repository.** No compatibility layers, legacy modules, commented-out code or
  hand-mirrored schemas; a new dependency carries its justification in `Cargo.toml`.
- **WA-14. Speed is a gate.** Every change that touches Rust runs `just bench` and states
  `bench compare`'s verdict; a regression is declared and accepted with its reason or fixed.
- **WA-15. One development set.** Spatial changes are developed against, and report a table for,
  the development sets with one parameter set; no single case is a development target.
- **WA-16. Retirement needs a mechanism.** An approach is retired only with a measured invariant,
  a necessary-condition bound or a proof.
- **WA-18. Identify sources by content.** Record the worker image and exact source digest of a
  result; keep build caches in the shared target directory and native CFD scratch on Azure.
  [Source capsules](../cfd/source-capsules.md) · [Azure CFD](../cfd/azure-cfd.md)

## 9. Known limits

- One topology; rows are joined by patch pairs only (D107). Pitch-changing machines are SU2 only
  (the pinned OpenFOAM v2412 has `MRFZone` and `cyclicAMI`, no mixing plane; D4).
- Wall-resolved boundary layers fail the OpenFOAM determinant check by construction (§5.3);
  `predict` reports the feasible spacing.
- Sharp trailing edges under the O-ring leave a few high-angle corner cells, reported as notes.
- Clearance footprints: on Rotor 37 the near-edge cells at the LE tip edge remain the solution's
  weakest region; deeper end cells would need fewer inner layers at the ends than along the sides,
  a topology change that is not built. A corner column leans, so its first cell holds about 60 % of
  the apex's ρ; Stage 35's 20° wedge tips keep ρ 0.03–0.4. Footprint adjacency ratios are notes
  above the target of 3.
- The moving-wall short-edge limit (§5.3) rests on one pair of Stage 35 meshes whose ratios differ
  by 18 %: the footprint scales with the first layer, so no measure tried separated them more widely.
- Fillet surfaces, cavities and splitters are not meshed (FR-13).
- Uncovered rows are not supported. A row is uncovered where its passage coverage κ =
  solidity / sin(stagger) = c² / (τ |Δt|) falls below 1 at any control span. Such rows include
  low-solidity, high-stagger fans: opencad's fan-01 rotor has κ below 1 from about 20 % span and
  0.32 at the tip. Every qualified row has κ ≥ 1.43 (LSRR S1 1.43, Rotor 37 1.50, Stage 35 rotor
  1.48).
  - **Why they fail.** In an uncovered passage the facing rule's channel feet collapse, so a side
    keeps only the floor arc while carrying the opposite side's node count. The `openfoam` sliver
    test then refuses the row (`d32_sliver`).
  - **What the prototype reached** (order of 2026-12-11, not merged). It gated three rules on κ < 1:
    a channel-arc floor of 0.3, the side count taken from the uncovered probes only, and station
    slopes fitted smoothly across span. With them, fan-01 meshed at factor 1 with no span cap
    (479 k cells per passage). A synthetic NACA row (κ 0.31, tip stagger 66°) also meshed.
  - **Where the prototype stopped.** QT-6 chordal still failed at the round leading edge
    (radius about 0.5 mm): 0.19 mm on fan-01 and 0.46 mm on the synthetic row, against a limit of
    about 0.06 mm. Fan-01 also kept a few negative face tetrahedra, and at factor 1.5625 it was
    refused on 1,528 sliver cells at the tip LE. Any LE spacing fine enough for QT-6 folds the 2-D
    probe at the upper LE hole corner, which sits downstream of the LE on the suction side, where
    the hole edge runs parallel to the inlet block's grid lines. A fix needs a different
    hole-corner hand-off.
  - **What such rows use instead.** opencad meshes them with its general OpenFOAM mesher.
- Native checks of the largest meshes need more memory than a local container provides (§6.9);
  BabyJet-T1's full annulus at factor 1.5625 (about 38 M cells) is checked on remote hosts.
- OpenGrid meshes are a prerequisite for CFD evidence, not evidence of prediction accuracy; opencad
  records which predictions are validated in its
  [validation envelope](../docs/validation-envelope.md).

## 10. Decision labels

Short labels cited by code comments and records. Each states the current rule.

| Id | Rule |
|---|---|
| D1 | Licence: Apache-2.0, the same text in `opengrid/LICENSE` and at the opencad root. |
| D2 | CGNS is written in Rust through HDF5, with no cgnslib. |
| D4 | opencad's OpenFOAM adapter couples rows by MRF zones and `cyclicAMI` patch pairs; full annuli use disconnected `cyclicAMI noOrdering` pairs. Stage 35 keeps SU2's mixing plane. |
| D12 | The finite-trailing-edge NACA-0012 synthetic case is the synthetic qualification authority; the sharp-edge case is a stress fixture. |
| D23 | Ladder scaling is judged by T(N) = a + bN on the linear generation stage; raw µs/cell flatness is a note. |
| D28 | One section template, conventional O-H (`OH`). |
| D29 | `H` and `C-H` are not templates. |
| D30 | Counts follow spacing; the ladder factor scales spacings. |
| D31 | Two quality profiles, `openfoam` and `su2`, chosen by the consuming solver. |
| D32 | `predict` refuses a spec whose wall spacing the profile's determinant bound rejects, naming the passing first layer and interval count. |
| D33 | The elliptic solver: Winslow with controls from prescribed distributions, periodic wrap, fixed and sliding boundaries, every accepted sweep positive. |
| D35 | `OH` defaults: `facing` hole corners, ring rule R3, C2 controls held after 60 Picard steps, fixed stations. |
| D36 | Where a supplied blade surface folds (Stage 35), extraction bridges the fold with a declared, bounded C1 regularization recorded in provenance; QT-6 is strict outside the declared zones. |
| D37 | Corner grading at hole corners is a default. |
| D38 | Bench scaling is judged on the `passage` stage, not `audit_exact` or `smooth_2d`. |
| D39 | Authority and mesh JSON are parsed exactly (`float_roundtrip`). |
| D41 | The exactness reference is the pinned oracle binary's arithmetic. |
| D42 | Corner hand-off at the hole corners; the bulk adjacent-cell ratio ≤ 3 is a reported target. |
| D43 | `PlanarLoop` authority and its edge rule `planar-loop-edges/1`. |
| D44 | 2-D speed gate: mesh time ≤ 5 % of the level's solve and ≤ 5 s. |
| D46 | Per-stream-surface smoothing under one span-consistent layout is the 3-D construction. |
| D47 | Ladders use OpenGrid factors 1, 1.25, 1.5625; 0.5 is a diagnostic level. |
| D48 | The ring march bridges concave runs and fairs its outer layer (`ring_bridge`). |
| D49 | 3-D scaling is judged on stages linear by construction; the smoother on the absolute budget. |
| D52, D54, D64 | Clearance construction v5: gap levels continue the passage and O-ring; hexahedral butterfly footprint with medial-axis core, two-way strip and corner fans; under `su2` the near-edge inner ring. |
| D53 | QT-6 gates every wall patch, with the nearest blade section's chord as local chord. |
| D55 | Manifest set records: count, SHA-256 of ascending labels, up to three worst members; full sets as bulk evidence outside the seal. |
| D59 | `independent_native_mesh` holds only for an OpenGrid mesh written natively for the scoring solver, passing that solver's profile under the solver's own check, rerun by the scorer on the exact file the solve read, hash-matched to its `MeshProvenance`. |
| D60 | 3-D speed gate: mesh time ≤ 5 % of each level's solve, inside the absolute budgets. |
| D64, D65 | The near-edge ratio ρ is recorded for every gap row (`stack.gap.near_edge`), not gated. |
| D69 | Machine construction: `MachineSpec`, stations, datums, replicate-and-snap, interface pairs, SU2 multizone and OpenFOAM region writers. |
| D72 | Row rules: unconverged spans re-solved from a converged neighbour; QT-6 re-projection; span-fidelity marks; joint-sag endwall breaks; corner grading at hole corners; cusps consistent across spans. |
| D73 | Benchtop constructions: `plate/1` rows, square edges, balanced footprint ends, thin single-layer footprints, the gap-layer cap, the span cap. |
| D77, D82 | Outlet break columns (`row.outlet_break_columns`, off by default); opencad's OpenFOAM adapter enables them where an endwall slope break lies in the outlet block. |
| D93 | The bench's idle-machine rule (§6.10). |
| D106 | Fillet clearance is honoured or refused; timing fields stay outside the manifest seal. |
| D107 | No conformal common lattice; patch pairs only. |
| D127 | Bench builds record stage memory as the live heap's high-water (`heap_peak_mib`). |
| D128 | Collector overhead is judged against its standard error; six fixtures run 30 repeats. |
| D130 | OpenGrid stays an in-tree editable dependency of opencad. |

opencad's SU2 adapter cites further labels for its own solve methods: D66 and D70 (the hub leak
enters through a nominal strip of area gap × 2π r_hub / N), D76 (an oscillating monitor is judged
on its period mean), D84 (a held level may start from an explicitly named coarser solution) and
D118 (the settle stop also requires the density residual to fall three decades below its
cold-start peak). These are opencad method rules, documented with the adapter.

---

## 11. Python API

The Python package (`import opengrid`) and the `opengrid` command line (§12) ship in one abi3 wheel
(§6.7). This section is checked against the code in both directions: `tests/test_api_docs.py`
fails when a public Python name, class member or signature differs from the entries below, and the
CLI crate's `every_verb_is_documented` test does the same for every subcommand in §12.

Conventions: lengths in metres, angles in radians, arrays are NumPy arrays (`float64` points,
`int64` labels) borrowed without a copy on input and returned as read-only views of the owning
Rust value. Specs and authorities cross the boundary as JSON strings, validated and sealed by Rust
against the schemas in `schemas/`. A `profile` is a quality profile, `"openfoam"` or `"su2"`
(§5.3): it selects the gates a mesh must pass and the native oracle that confirms them. Failures
raise `ValueError` with the refusal's reason, or `InfeasibleSpecError` before generation.

**Meshing.**

### `mesh_section(case_json, spec_json, profile=None)`

Generate, smooth and audit one 2-D `OH` section from a sealed authority (`SyntheticCascade`
or `PlanarLoop`) and a `MeshSpec`. Returns a `SectionMesh`.

### `predict_section(case_json, spec_json, profile=None)`

The section's deterministic block and cell counts and its planned-wall-spacing check, before
generation (JSON).

### `check_section(mesh, profile=None)`

Re-audit a `SectionMesh` under `profile` (default: its spec's); the `SectionQuality` report (JSON).

### `mesh_cascade(points, unit, inlet, outlet, pitch, spacing, level=1.0, profile='su2', *, name, sources, plane, authority, extractor, flow=Ellipsis, extrusion_thickness_m=0.001, max_cells=100000, wall_s=5.0, max_tangential_mm=None, wall_deviation_m=None, wall_deviation_first_layer=None)`

The `OH` mesh of a cut cascade section for opencad's 2-D adapter: the loop as cut, sealed as a
planar-loop authority (§7.1), meshed at `level` and audited. Returns a `CascadeMesh`.

- `points` `(n, 2)` (axial, pitchwise), `inlet`, `outlet`, `pitch` and the plane origin are in
  `unit` (`"mm"` or `"m"`). `sources` is a list of `(path, sha256, role)`; `plane` is
  `(origin, normal, axial, pitchwise)`.
- `spacing` is opencad's `su2.Spacing` `(wall, hmax, growth, le, inlet)` in millimetres at level 1:
  `wall` → `first_layer_m`, `hmax` → `max_tangential_m` and `core_m`, `le` → `le_te_m`, `inlet` →
  `inlet_outlet_m`, `growth` → `growth`.
- `level` is the opencad level factor f: every spacing times f, growth to the power f, so OpenGrid
  refinement factor 1/f (IF-4).
- `max_tangential_mm` controls spacing along the blade independently of the passage core, in
  millimetres at level 1.
- `wall_deviation_m` (metres) or `wall_deviation_first_layer` (a multiple of the resolved
  first-cell height) limits the distance between each straight blade face and the canonical section
  polyline at corresponding arclength; the mesh and prediction APIs take the same control in
  `section.wall_deviation` (`{"kind":"first_layer","fraction":1.0}` or
  `{"kind":"absolute","metres":0.000001}`). The section refines its blade faces within its cell and
  time budgets and records its measured maximum and allowance. With a binary of unknown version,
  require the returned `wall_deviation` record with
  `basis = "canonical_planar_polyline_at_equal_arclength"` and `maximum_m <= limit_m`: a reader that
  predates the field accepts it without applying it.

### `mesh_row(case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None)`

Mesh a stacked blade row: a sealed `BladeRowSpec` and a `MeshSpec` in the 3-D form,
span-consistent `OH` sections stacked on stream surfaces, the declared tip or hub clearance as a
gap, every stage audited. Returns a `RowMesh`. `hub_rotating` and `shroud_rotating` are axial
ranges of rotating endwall (`[(z0, z1)]`); `hub_leak` the hub leak strip `(z_end, gap)`. A refusal
raises `InfeasibleSpecError(message, refusal_record_json)`.

### `predict_row(case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None)`

The counts, the planned-prism D32 bounds and a clearance gap's plan of a stacked row, before
generation (JSON).

### `check_row(mesh, profile=None)`

Re-audit a `RowMesh` under `profile` (default: its spec's); the `RowQuality` report (JSON).

### `mesh_machine(machine_json, base, output=None, factor=None)`

Mesh a machine (`MachineSpec`): every row built and audited, its passage replicated into the sector
or full annulus, the station planes joined by interface patch pairs. Row case paths are relative to
`base`; with `output`, writes `machine.json`, the audits and the mesh there. Returns the
`MachineRecord` (JSON); a refused row raises `InfeasibleSpecError(message, refusal_json)`.

### `InfeasibleSpecError`

Raised when the quality profile refuses the planned wall spacing before generation (D32); a
subclass of `ValueError`.

**Mesh objects.**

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
- `.markers`: boundary edges `(k, 2)` by marker (`inlet`, `outlet`, `blade`, `periodic1` (bottom), `periodic2` (top)), the domain on their left.
- `.blade_rows`: the point labels of the blade wall from the LE to the TE, per side (`bottom` is the upper side, toward +pitch; `top` the lower side).
- `.blade_distance_m` returns a `dict[str, list[float]]` keyed and ordered like `.blade_rows`. Each distance is physical arclength in metres on the common canonical cut, from the OpenGrid leading-edge landmark to that side’s trailing edge; an experiment's reference origin requires independent registration.
- `.points_address`
- `.quads_address`
- `.counts`: cells, points, wall nodes, ring layers and the passage array's size.
- `.cell_count`
- `.point_count`
- `.quality`: the SU2 element counts `su2.run` gates on (`nonpositive`, `nonconvex`, `distorted`), the minimum area, the profile verdict, its failed gates and the minimum SCJ.
- `.perf_total_s`
- `.semantic_sha256`
- `.case_semantic_sha256`: the sealed authority's hash.
- `.manifest_semantic_sha256`: the manifest's semantic hash (`MeshProvenance`), the same with or without bulk evidence.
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

Refine two adjacent, nearly flat blade-tip corners in an exported three-dimensional SU2 row. Supply
the row manifest that accompanied that mesh; it identifies the candidate end geometrically. Both
maximum incident angles must reach 165 degrees and both must improve; the partition must preserve
the original cap corner and edge quality floors, certify a positive Jacobian throughout every
modified hex, and preserve the surrounding face connections and marker ownership. `zone` counts
from one. With `split_fraction=None` the function tries one eighth along each ray, then one
sixteenth; an explicit fraction gets one attempt. The new file keeps the original node labels and
coordinates, unchanged cell rows and other zones. For a healthy or unsupported row the returned
path points to the original. Existing destinations raise `FileExistsError`. Use a fresh flow
initialization or a separately validated conservative field transfer; the function certifies
geometry only, so measure the flow response on the refined mesh before relying on it.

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
- `.counts`: cells, points, spans and per-span counts, the layout's counts and the gap's (`gap_layers`, `footprint_quads`, `footprint_nodes`, `blade_cells`, `gap_cells`, `footprint_cells`).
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

**Writers and readers.**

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

**Authorities, specs and intake.** Functions without a description validate, seal, hash or return
the schema of the authority they name.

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

Row intake (§7.1): a sealed `BladeRowSpec` and its record from opencad's extracted row geometry
(`rotor_geometry`'s output, or a mapping with `hub_z`, `hub_r`, `case_z`, `case_r`, in mm).
`stations_mm` are the row's inlet and outlet planes, `sources` the placed bodies read,
`deflection_mm` the tessellation's chordal deflection, `hub_leak_mm` the leak's `(z, gap)`.
Returns a `RowIntake`; refusals raise `RowIntakeError`.

### `intake.RowIntake`

- `.spec_json`
- `.semantic_sha256`
- `.hub_rotating_m`
- `.hub_leak_m`
- `.to_assembly(points_m)`: mesh points mapped back to the assembly frame.

### `intake.RowIntakeError`

A refused intake: `reason` names the failed check.

### `intake.read_rotor_geometry(directory)`

A stored extraction fixture (`tests/fixtures/opencad-rows/<row>/`) as the intake's mapping, with the
call, stations, leak and sources.

### `intake.intake_fixture(directory, *, name=None)`

`row_spec_from_geometry` on a stored fixture.

### `cad.extract_case(case)`

Regenerate a named development case's `BladeRowSpec` from its original CAD or table sources using
OCP. The helper locates the case sources relative to the Python source file, so use the editable
source checkout with the corresponding original inputs: the LSRR sources are in
`cases/lsrr/sources`; other named cases also read `designs/` or `results/` from the parent opencad
checkout. For normal wheel usage, pass a sealed case and mesh spec to `opengrid.mesh_row`.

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

`plate/1`: a straight, untwisted plate extruded radially, in mm (§7.1).

### `cad.plate_row_spec(row, points_per_side=512)`
### `cad.plate_span_count(loop_yz_m, root_m, tip_m)`
### `cad.plate_loft_error_m(loop_yz_m, root_m, tip_m, spans, samples=801)`
### `cad.main(argv=None)`

`python -m opengrid.cad` runs the development-case extractor from the source layout; `--output-root`
selects the destination for regenerated case files.

**Primitives.**

### `geometric(n, ratio)`
### `tfi2(ni, nj, west, east, south, north)`

Transfinite interpolation of a 2-D block.

### `array_address(array)`
### `__version__`

The package version (the Cargo workspace version).

**Records and schemas.** Every record is JSON with a generated schema in `schemas/`
(`opengrid schema --kind <kind>`): `Manifest.json` (`manifest.json`), `BladeRowSpec.json`,
`MeshSpec.json`, `SyntheticCascade.json`, `PlanarLoop.json`, `SectionMesh.json`,
`SectionQuality.json`, `RowMesh.json` (`row-mesh.json`), `RowQuality.json`, `RowRefusal.json`,
`MachineSpec.json` and `MachineRecord.json` (`machine.json`).

---

## 12. CLI

Verbs emit JSON records. A command error exits 2. `mesh` also exits 1 when its verdict is `FAIL`;
`mesh-machine` exits 1 on `FAIL` and 2 on a refused row. `check` reports quality in its JSON output.
Every verb writes only to the output directory it is given; `opengrid <verb> --help` lists every
option. With opencad's editable install, run a verb as `cargo run --release -p opengrid-cli --
<verb>` from `opengrid/`.

### `opengrid predict`

`--case --spec [--factor --profile --output]`: counts and the planned-spacing check before any
coordinate exists; for a row also sector counts, first layers and a gap's plan
(`prediction.gap`). A plan-time refusal writes its record and fails.

### `opengrid mesh`

`--case --spec --output [--factor --profile --write-formats --bulk-evidence]`: a section, or a row
when the spec has the 3-D form. Writes `manifest.json`, the record (for a row `row-mesh.json`,
`points.npy` (`<f8`, `(points, 3)`), `cells.npy` (`<i8`, `(cells, 8)`, VTK hexahedra) and
`case.json`) and `quality.json`; `--write-formats` adds `constant/polyMesh`, `mesh.su2` with
`config.cfg`, and `mesh.cgns`; `--bulk-evidence` adds every nonempty set as `set-<name>.npy`. A
refusal writes `refusal.json` and fails. For rows, `--hub-rotating z0,z1`, `--shroud-rotating
z0,z1` (repeatable) and `--hub-leak z_end,gap` replace the spec's fields (also on `predict` and
`repeat`).

### `opengrid check`

`<path> [--native --profile --output --transcript --bulk-evidence]` audits a saved mesh (a stored
row or section, an OpenFOAM case or polyMesh). With `--native`, it runs stock `checkMesh` on an
OpenFOAM case or the SU2 dry run on a `*.cfg` (§6.9). A completed audit can exit 0 with a failing
mesh: when gating a saved row, read `quality.verdict` and require an acceptable verdict for the
intended solver. The README's 214,272-cell LSRR row passes `su2`; under `--profile openfoam` the same
row reports `FAIL` on cell determinants and face tetrahedra.

### `opengrid write`

`<path> --output`: a stored section mesh as OpenFOAM, SU2 and CGNS.

### `opengrid diff`

`<a> <b> [--tolerance-m --output]`: semantic comparison under one numbering (§6.6).

### `opengrid repeat`

Runs two clean pipelines with every writer and compares their substantive output (files, polyMesh
semantic hash, raw point hash, manifest, quality and write records). Give `--output` a new or empty
directory; it creates `a/`, `b/` and `repeat.json` and refuses occupied directories and
output-directory symlinks.

### `opengrid replicate`

`--row --passages [--start]`: replicate a stored row's passage and time it.

### `opengrid mesh-machine`

`--machine --output [--factor --base --native --arrays --stream]`: a machine (§7.5);
`--stream auto|always|never` chooses the streaming region writer (§7.6).

### `opengrid view`

`<mesh> --output [--quality | --audit <profile>] [--max-triangles]`: `view.glb`, `view.html` and
`view.json` for review (§7.7).

### `opengrid schema`

`--kind --output`: write one generated schema.

### `opengrid spec`
### `opengrid spec validate`

Validate a `MeshSpec`.

### `opengrid case`
### `opengrid case validate`
### `opengrid case hash`
### `opengrid case seal`
### `opengrid case sample`

A synthetic case: validate its geometry, formula identity and stored hash; compare the hash; reseal
it as deterministic JSON (`--output`); sample its curve and closure (`--points`, default 129).

### `opengrid loop`
### `opengrid loop validate`
### `opengrid loop hash`
### `opengrid loop seal`

A planar loop: validate it, its edges and its stored hash (printing the edge rule's record);
compare the hash; reseal it.

### `opengrid devset`
### `opengrid devset-3d`
### `opengrid devset-gap`
### `opengrid devset-machine`
### `opengrid devset-benchtop`

The development sets (`cases/devset*.toml`, §7): every mesh in every format with its native oracle,
an in-process bitwise repeat and the fail-closed demos, summarized in one table (`just devset*`).
`--output <dir>` keeps the tables and per-mesh evidence; options such as `--section`, `--row`,
`--configuration`, `--factor`, `--no-native` and `--no-repeat` restrict a run, and
`devset-3d --write-specs` writes every row's specs.

### `opengrid bench`
### `opengrid bench run`

`--suite --output-root --order --run-id`: run the suite (§6.10) as `<run-id>-attached` and its
collector-detached control `<run-id>-detached`, their fresh child processes interleaved fixture by
fixture. From `opengrid/`, with the environment active, `OPENGRID_VENV="$VIRTUAL_ENV" just bench`
runs `bench/fixtures.toml` (162 samples) and compares the result; `just bench
bench/fixtures-release.toml` runs the release suite (462 samples across 17 fixtures, about 32
minutes on the reference machine). Both build the release CLI with Cargo's `bench` feature and
select the environment's interpreter unless `OPENGRID_PYTHON` is set. A direct run:

```sh
export OPENGRID_PYTHON="$VIRTUAL_ENV/bin/python"
bench_output="${OPENGRID_BENCH_OUTPUT_ROOT:-$PWD/bench-runs}"
RUSTFLAGS="$(just --evaluate RUSTFLAGS)" "$OPENGRID_PYTHON" bench/locked_build.py "$bench_output"
"${CARGO_TARGET_DIR:-target}/release/opengrid" bench run \
    --suite bench/fixtures-release.toml --output-root "$bench_output" \
    --order local --run-id "manual-$(date -u +%Y%m%dT%H%M%SZ)-$$"
```

A timed suite takes nonblocking operating-system locks for the runner account and for its output
root, and `just bench` also guards its release build; a busy launch exits before starting a sample.
The locks do not see unrelated CI, other accounts or other binaries; the idle-machine rule (§6.10,
D93) covers those.

### `opengrid bench sample`

Internal and hidden from `--help`: one fixture's sample in the fresh child process `bench run`
launches.

### `opengrid bench compare`

`--run --detached-run [--expect-producer --baseline --output --accept --fixture --reset-entry
--order --reason --date]`: a run against the accepted and entry baselines (`bench/baseline.json`)
under the gate of §6.10. The comparator verifies each reported writer throughput against the bytes
and wall time of every child before judging or accepting; a missing or inconsistent measurement
names the fixture and writer. `--accept` (optionally per `--fixture`) records the run with its
`--order`, `--reason` and `--date`; `--reset-entry` also makes it the entry baseline. Every repeat
in both halves must have used the same programs (reported under `producer`); to require an
installed wheel's programs, take their hashes from the wheel (omit `python_extension_sha256` for a
CLI-only suite):

```sh
python - dist/opengrid-*.whl > producer.json <<'PYTHON'
import hashlib, json, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as wheel:
    cli, = (n for n in wheel.namelist() if n.endswith(".data/scripts/opengrid"))
    ext, = (n for n in wheel.namelist() if n.startswith("opengrid/_opengrid.") and n.endswith((".so", ".pyd")))
    print(json.dumps({"cli_sha256": hashlib.sha256(wheel.read(cli)).hexdigest(),
                      "python_extension_sha256": hashlib.sha256(wheel.read(ext)).hexdigest()}))
PYTHON
opengrid bench compare --run "$ATTACHED" --detached-run "$DETACHED" --expect-producer producer.json
```

`just bench` builds a separate command with heap instrumentation, so its CLI digest belongs to that
build.

### `opengrid bench report`

`--run --markdown --html [--baseline]`: one attached run's medians beside the accepted rates.

### `opengrid bench set-entry`

`--fixture --run-sha256 --order --reason --date [--baseline]`: point a fixture's entry baseline at
one of its accepted runs and record why.

---

## 13. Glossary and references

- **(m′, θ)**: conformal meridional coordinate m′ = ∫ ds/r along a stream surface, paired with the
  circumferential angle; angles are preserved.
- **O-H**: the O-ring around the blade inside an H-type passage array.
- **Butterfly**: the inner O-ring plus core blocks filling the blade-end footprint over a gap.
- **TFI**: transfinite interpolation. **Elliptic smoothing**: solving the Winslow equations with
  control functions.
- **Mesh OK**: the literal line stock OpenFOAM `checkMesh` prints when no check fails.
- **Native**: in the solver's own format, checked with the solver's own tools.
- **S-su2 / S-foam**: the development-set configurations (the law under `su2`; the `d32_margin`
  first layer under `openfoam`), with `-3d` for stacked rows.
- **Entry baseline**: the accepted baseline that bounds cumulative drift (`bench set-entry`).

Methods: Thompson, Thames and Mastin (elliptic grid generation); Steger and Sorenson, Hilgenstock
(control functions); Vinokur 1983 (two-sided stretching); Gordon and Hall (transfinite
interpolation); Knupp (algebraic mesh quality metrics); OpenFOAM v2412 `checkMesh` sources
(`primitiveMeshCheck`, `polyMeshCheck`). Related tools: Ansys TurboGrid, Cadence AutoGrid, GridPro,
Pointwise; ONERA Cassiopee (LGPL) and MDO Lab pyHyp (Apache-2.0), studied for algorithms only, with
no code copied. opencad: [`ARCHITECTURE.md`](../ARCHITECTURE.md),
`src/opencad/sim/{su2,openfoam,openfoam_sliding}.py`, `src/opencad/truth/native_mesh.py`.
