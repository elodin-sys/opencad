# M4 planar-loop intake and the cascade API (order 039, DS-1 part 1)

DS-1 routes `opencad.sim.su2.cascade_mesh` through OpenGrid. The legacy input is a closed OCC
section polyline in (axial, pitchwise) millimetres, cut at mid-span from the placed vane STEP
(`su2.cascade_section`). This note covers the third sealed case kind that takes it (`PlanarLoop`),
the rule that finds its leading and trailing edges, and the Python API the adapter calls
(`opengrid.mesh_cascade`). The adapter itself is the next order.

## The authority: `PlanarLoop` (schema 1, `schemas/PlanarLoop.json`)

```json
{ "schema_version": 1, "semantic_sha256": "…", "name": "ls-89-vane-legacy-loop",
  "points_m": [[-4.666e-06, -8.783e-05], …], "pitch_m": 0.0575, "flow_direction": [1.0, 0.0],
  "length_unit": "m",
  "provenance": { "sources": [{ "path": "designs/ls-89/sources/ls89-vane.step", "sha256": "20aa8af1…", "role": "…" }],
                  "section_plane": { "origin_m": {"x": 0, "y": 0, "z": 0.05}, "normal": {…}, "axial": {…}, "pitchwise": {…} },
                  "authority": "…", "extractor": "opencad.sim.su2.cascade_section: …",
                  "input_length_unit": "mm", "input_scale_to_m": 0.001 } }
```

- The loop's vertices are stored once (no closing repeat), in metres. The flow direction is the
  inlet flow direction, a unit vector with a positive axial component. The section plane records
  where the loop was cut, in the source frame.
- `validate` fails closed on: fewer than 8 vertices; a repeated vertex or closing repeat (closer
  than 1e-9 of the bounding-box diagonal); a self-intersection; a loop that crosses its
  translation by the pitch; a non-unit or upstream flow direction; a non-orthonormal plane; missing
  provenance; and a loop whose edges the edge rule cannot identify.
- The semantic hash is SHA-256 over the canonical JSON (keys sorted) without `semantic_sha256`.
- Rust: `opengrid_geom::PlanarLoop::{from_cut, validate, seal, verify_semantic_hash, landmarks,
  canonical_section}`. CLI: `opengrid loop validate|hash|seal`, `opengrid schema --kind
  planar-loop`. Python: `planar_loop_case`, `seal_planar_loop`, `validate_planar_loop`,
  `planar_loop_semantic_sha256`, `planar_loop_schema_json`, `planar_loop_landmarks`.
- Intake (`from_cut`, `planar_loop_case`) takes the loop in `"mm"` or `"m"` and divides by the
  unit's count per metre. Division gives the correctly rounded metre value of a decimal
  millimetre input (103 mm × 1e-3 is 0.10300000000000001 m; 103 mm / 1000 is 0.103 m), so a cut in
  millimetres and a hand-written metre spec produce the same hashes. A last vertex within 1e-9 of
  the diagonal of the first is the closing repeat and is dropped.

## The pipeline

`SectionSource::PlanarLoop` goes through the existing `predict`, `mesh`, `check`, `write` and
`repeat` (CLI and Python); there is no second pipeline. In `resolve` (the normalize stage):
- a planar loop takes no span fraction;
- the spec's pitch (translational, or rotational `R θ`) must reproduce the authority's to 1e-12
  relative, and `blade_row` is refused;
- the extrusion thickness is explicit;
- stations come from the spec, explicit or `source`. A loop declares no stations, so its axial
  extremes stand for them.

The canonical section (see below) feeds `OhSection::from_canonical` like any stored section. The
edge rule's record (`LoopLandmarks`) is carried in `SectionSelection::landmarks` (and so in
`mesh.json`) and in `Manifest::landmarks`. Both fields are optional and absent for the other
sources, so their outputs are unchanged.

## The edge rule `planar-loop-edges/1`

1. **Anchors.** The most upstream and most downstream vertices along the inlet flow direction:
   the legacy `split_profile` LE and TE.
2. **Curvature check.** The sharp vertices within ±5 % of the anchor chord of arclength around an
   anchor classify its edge. A sharp vertex turns at least 60°, the `OH` wall's sharp-corner
   threshold (`SHARP_CORNER_DEG`, now also `OhParams::sharp_deg`'s source). None means a round
   edge, one a sharp edge, two a blunt edge. More is refused with the count.
3. **Edge points.**
   - Round LE: its anchor, the most upstream point against the inlet flow.
   - Round TE: the extreme along its camber bisector. The bisector is the direction from the
     midpoint of the two loop points one window (5 % chord) before and after the TE to the TE;
     the step is iterated from the anchor until the vertex repeats (a cycle takes its lowest
     vertex and records `converged: false`).
   - Sharp edge: its corner.
   - Blunt LE: the arclength midpoint of its flat.
   - Blunt TE: open, its two corners joined by a straight closure. Interior vertices of the flat
     are dropped only within the wall fidelity tolerance, half of min(0.1 mm, 0.1 % chord);
     otherwise the loop is refused.
4. **Sides.** The lower (pressure) side is the one the loop reaches first counterclockwise from
   the LE; it faces the neighbour one pitch below.
5. **Canonical form.** Each side is resampled LE to TE at 513 points, cosine-clustered by
   arclength toward both edges, linear on the cut polyline, with interior sharp corners kept
   exactly. This is the form `opengrid.cad` stores every extracted section in
   (`STANDARD_SECTION_POINTS` = 1025). The record keeps the cut and canonical point counts and the
   largest distance of a cut vertex from its canonical side (2.0 µm on LS-89).

The record (`LoopLandmarks`) holds the rule identity, the orientation, the window, the flow
extremes, each edge (kind, point, vertex, corners, direction, bisector steps, convergence), the
side counts and the chord.

### Why this rule (measured on the LS-89 legacy loop)

- **No chord extremes.** Extremes along the chord, iterated from the flow direction, converge to
  the loop's diameter pair. The "LE" then lands on the suction-side crest (5.898, 8.875) mm,
  10.66 mm from the nose. LS-89's suction flank rises above its nose along the 55°-staggered
  chord, so no chord-extreme rule finds this LE.
- **LE at the flow extreme.** A camber bisector at the LE drifts with its window over
  0.17–0.52 mm (1–15 % chord) on the asymmetric elliptic nose. The flow extreme is the legacy LE,
  0.088 mm from the VKI LE.
- **TE on the camber bisector.** The bisector TE is vertex 101 for every window from 3 % to 15 %
  chord, 0.020 mm from the VKI TE. With the TE at the flow extreme instead, the f = 1 mesh's
  minimum SCJ falls to 0.233, 13.3 % below the `vane.json` path (the brief's limit is 10 %);
  the bisector TE gives 0.265 (−1.4 %).
- **Canonical form.** `OhParams`' LE cap scales with the edge radius, and `edge_radius` floors its
  offsets at twice the polyline's median segment. On the raw OCC loop (255 vertices, segments
  0.06–5.5 mm, median 0.35 mm) that floor is 0.70 mm, above the ~1 mm nose radius. The LE radius
  then reads 2.32 mm (`vane.json` path: 1.01 mm), the LE cap doubles, the facing blend changes
  from β = 0.25 to 0 and the side arcs gain 12 intervals each: 22,468 cells (+8.0 %) and minimum
  SCJ 0.217 (−19 %). Resampled sides at 257 / 513 / 1025 points give 22,468 / 20,434 / 20,692
  cells and minimum SCJ 0.219 / 0.265 / 0.263. The rule uses 513, the extractors' existing
  standard (the legacy mesher also resamples each side, to 801 points).

### Comparison on LS-89 (`results/_spikes/opengrid/039-ds1-planar-loop-intake/evidence/edges-ls89.json`)

| | LE (mm) | TE (mm) |
|---|---|---|
| this rule | vertex 1 (−0.004666, −0.087829) | vertex 101 (36.481270, −52.303680), 4 bisector steps, direction −72.8° |
| legacy `split_profile` | the same vertex | (36.984583, −51.625037): 0.845 mm away, 0.906 mm along the loop, the axial extreme of the TE circle |
| `cases/ls-89/vane.json` (VKI Table 1) | (0, 0): 0.088 mm away (loop vertex 0) | (36.461, −52.305): 0.020 mm away |

The two definitions differ where they must. `split_profile` takes axial extremes. The VKI
points sit where the camber line meets the profile: the LE lies in the inlet direction (a few
degrees from axial, hence 0.088 mm) and the TE in the exit direction (74°, hence 0.85 mm around
the 0.71 mm TE circle).

### Development set (`devset::tests::planar_loop_edges_on_the_development_set`, ignored test)

Every section's canonical loop, read as a planar loop: the rule finds both edges on 16/16 sections.
Distances to the authority's own anchors are in chords. The authorities' conventions differ:
STEP-cut sections take axial extremes, analytic ones the formula's chord ends, and LS-89 the
designer's points.

| section | LE, TE | LE vs authority | TE vs authority | TE flow extreme vs authority |
|---|---|---|---|---|
| syn-sharp / syn-finite / syn-camber | round, round / round, blunt / round, round | 5.4e-3 / 8.9e-3 / 8.6e-3 | 0 / 0 / 8.1e-5 | 3.4e-3 / 1.3e-3 / 6.7e-4 |
| ls89 | round, round | 0 | 0 | 1.36e-2 |
| r37 hub / mid / tip | round, round | 0 | 1.3e-3 / 2.0e-3 / 1.6e-3 | 0 |
| s35r-mid, s35r-tip, s35s-mid | sharp, sharp | 0 | 0 | 0 |
| lsrr-s1 / r1 / s2 | round, round | 0 | 4.19e-2 / 2.56e-2 / 0 | 0 |
| bj hub / mid / tip | round, blunt | 5.4e-3 / 1.0e-2 / 1.8e-2 | 0 | 1.3e-2 |

The LE differences on the analytic sections are stagger: their formula LE is the chord end, not the
upstream extreme. LSRR S1 and R1 end in an oblique, nearly flat TE face about 5 % chord long, with
no vertex turning more than 2°. Their stored TE is the face's axial extreme; the bisector extreme
is the face's downstream end.

## The cascade API: `opengrid.mesh_cascade`

```python
mesh = opengrid.mesh_cascade(
    points, unit, inlet, outlet, pitch, spacing, level=1.0, profile="su2", *,
    name, sources, plane, authority, extractor,
    flow=(1.0, 0.0), extrusion_thickness_m=0.001, max_cells=100_000, wall_s=5.0)
```

- `points` `(n, 2)` (axial, pitchwise), `inlet`, `outlet`, `pitch` and the plane origin are in
  `unit` (`"mm"` or `"m"`, stated explicitly). `sources` is a list of `(path, sha256, role)`, and
  `plane` is `(origin, normal, axial, pitchwise)`.
- `spacing` is the legacy `passage.Spacing` `(wall, hmax, growth, le, inlet)` in millimetres at
  level 1, mapped as follows. The legacy `outlet_turn` has no `OH` meaning (the stations are
  fixed) and is not taken.

  | legacy `Spacing` | `SpacingSpec` |
  |---|---|
  | `wall` | `first_layer_m` |
  | `hmax` | `max_tangential_m` and `core_m` |
  | `le` | `le_te_m` |
  | `inlet` | `inlet_outlet_m` |
  | `growth` | `growth` |

- `level` is the opencad level factor f: every spacing times f, growth to the power f. That is
  OpenGrid refinement factor 1/f (IF-4); the manifest's spec records `refinement_factor = 1/f`.

Returns a `CascadeMesh`, a frozen Rust owner:
- `points` `(N, 2)` in metres and `quads` `(M, 4)`: read-only zero-copy views.
- `markers`: `inlet`, `outlet`, `blade`, `periodic1` (bottom) and `periodic2` (top), each a
  read-only `(k, 2)` view of edges with the domain on their left. These are the names legacy
  `passage.cascade` uses.
- `blade_rows`: the legacy `blade_rows`, point labels from the LE to the TE. `bottom` is the
  upper side (toward +pitch), `top` the lower side; both start at the LE point and end at the TE
  point.
- `blade_distance_m` returns a fresh list of distances in metres for each key in `blade_rows`. The distances follow the canonical cut that placed the nodes. Each side starts at zero at the OpenGrid leading edge and stops at its own trailing-edge endpoint. An experiment’s reference origin requires independent registration.
- `quality`: the counts `su2.run` gates on (`nonpositive` (area ≤ 0), `nonconvex` (SU2's quad
  convexity), `distorted` (0 in 2-D)), plus `min_area_m2`, the profile verdict, its failed gates
  and the minimum SCJ.
- `counts`; `manifest_json()` (the sealed FR-19 manifest with `perf`, the spec as applied and the
  landmarks); `write_manifest(directory, bulk_evidence=False)` (`manifest.json`, with every
  nonempty failed or noted set beside it as `set-<name>.npy` when asked, NFR-5);
  `manifest_semantic_sha256` (for `MeshProvenance`, IF-2; the same with or without the evidence);
  `semantic_sha256`, `case_json()`, `landmarks_json()`, `mesh_json()`, `quality_json()`.
- Writers: `write_su2(mesh, config)`, `write_openfoam(dir)` and `write_cgns(path,
  blocks_path=None)`, each returning its write record with `perf`.

Refusals raise `ValueError`: the unit, the level, the loop's shape, a loop crossing its
neighbour, the throat check and the cell budget. D32 under `openfoam` raises
`InfeasibleSpecError`. The stages are those of `mesh_section`. The authority intake is part of
`py_boundary`; the extras (the blade wall nodes from `WallNodes::sides`, quad areas, the poly
view) are kept only on this path.

## Frozen fixture: `tests/fixtures/ls-89-legacy-loop/`

- `loop-mm.npy`: the loop exactly as `su2.cascade_section` returns it (256 points, the last
  repeating the first to 3e-13 mm). It is cut from `designs/ls-89/sources/ls89-vane.step` at
  z = 50 mm and stored in C order.
- `loop.json`: its sealed authority (semantic `9ca8cffe…a0da`).
- `cascade-inputs.json`: the adapter's call (stations −55/103 mm, pitch 57.5 mm, the legacy
  spacing).
- `mesh-spec.json`: the same in metres for the CLI.
- `provenance.json`: hashes and the checks. The cut equals `cascade_section` bit for bit on the
  placed `results/build123d/ls-89/export/bodies/vane.step` and on the source STEP, and
  `split_profile` on it returns exactly the LE/TE the legacy level-1 `mesh.json` recorded.

## Results on the fixture (order 039)

Every level the opencad tests and ladder use passes `su2`, with the SU2 8.5 dry run accepted and
no surface re-orientation, and no nonconvex or nonpositive quad. The table is in the order's
`result.md`.

The f = 1 mesh agrees with the `vane.json` path:

| factor | cells | `vane.json` path | minimum SCJ | `vane.json` path |
|---|---|---|---|---|
| 1 | 20,434 (−1.81 %) | 20,810 | 0.2650 (−1.40 %) | 0.2688 |
| 1.25 | 31,830 (−1.45 %) | 32,298 | 0.2874 (+0.95 %) | 0.2847 |
| 1.5625 | 49,628 (−1.16 %) | 50,212 | 0.3057 (+1.80 %) | 0.3003 |

The bench fixture `ls-89-legacy-loop-python-f1.00` (kind `cascade-python`) runs the adapter's
call in a fresh interpreter. Rates are judged for `smooth_2d` and `audit_exact`, as in the LS-89
Python fixture.
