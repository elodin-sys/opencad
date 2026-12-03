# M6 clearances: tip and hub gaps on the stacked `OH` row (orders 052, 055 and 062; D52, D54 and D64)

`opengrid_grid::stack::gap` meshes a blade row's declared tip or hub clearance by construction v5:
order 050's v3 (`results/_spikes/opengrid/050-m6-clearance-design-spike/algorithm-gap.md`) with
order 053's four footprint changes (`results/_spikes/opengrid/053-m6-gap-robustness-spike/`
`algorithm-gap-v4.md`) and order 061's near-edge footprint under `su2`
(`results/_spikes/opengrid/061-m6-near-edge-spike/algorithm-gap-v5.md`, the latest delta's port
authority). The gap is a per-row option of the stack ([`m5-stacking.md`](m5-stacking.md),
[`m5-integration.md`](m5-integration.md)): a row whose spec does not mesh its clearance, or whose
case declares none, is the M5 row bit for bit, and every `openfoam` mesh is v4's.

## Construction

- **Levels.** Hub to casing: over a tip gap the blade spans `0 … K−1`, then the gap surfaces
  `ξ_1 … ξ_n`; under a cantilevered root the gap surfaces `ξ_n … ξ_1`, then the blade spans. Every
  gap level repeats the blade-end span's planar nodes (passage array and O-ring) at
  `r = r_tip(z) + ξ g` (`r_root(z) − ξ g`), `r_tip`, `r_root` the stream family at span fraction 1
  and 0; every `periodic2` node is re-rotated from its mate, so the periodics are exact.
- **Butterfly** (built at plan time on the blade-end span's planned wall and ring; the build checks
  that the built end span reproduces them), for an inner ring
  `InnerRing { inset, layers, first_factor, end_arc_m }`:
  - corners at count shoulders: [`MIN_END_WIDTH`] intervals about each edge's turning apex, or a
    blunt edge's base corners, sharp wall corners (> [`SHARP_CORNER_DEG`]) within
    [`ABSORB_NODES`] nodes beyond a shoulder absorbed;
  - **ends of physical size** (v5 §3, the ring's `end_arc_m`): an end with no wall corner widens
    one node at a time, on the side with the shorter wall arclength beyond its landmark (the low
    side on a tie), until its wall arclength reaches `end_arc_m` or the end holds half the loop. A
    wall corner turns more than [`SHARP_CORNER_DEG`] and more than its two neighbours together: a
    true corner (Stage 35's 133–165° wedge tips, BabyJet-T1's 89° blunt base, LSRR R1's 33° TE),
    not a discretized round nose (Rotor 37 turns 37–57° per node with neighbours alike). Ends
    with a wall corner keep their count width. Then the narrower end is widened to the wider's
    count;
  - the core boundary inset along the outer ring's first-layer direction by the ring's inset of
    the distance to the opposite side; diagonal corner columns ([`DIAGONAL_SHIFT`] of the corner
    depth, ramped over `clamp(⌈DIAGONAL_RAMP depth / s⌉, 2, A/2)` nodes) at corners that are not
    sharp;
  - **the sharp-node fan** (v4 §3): beside every convex wall node of a side that turns more than
    [`SHARP_CORNER_DEG`], or whose neighbours' columns would cross its own within its inset
    (inset × tan(τ/2) above the smaller adjacent wall spacing), the column angle from the local
    wall normal ramps linearly in wall arclength from the node's to the fan end's over
    [`FAN_REACH`] × the node's column lean, each core point keeping its normal depth (overlapping
    fans: the larger correction wins). Then the end sides at the wall's arclength share;
  - an inner O-ring of `L_f` layers (the ring's count, or the graded law
    `⌈ln(1 + s_med (G − 1) / (q h_med)) / ln G⌉` from the median inset `s_med`, the ring's
    `first_factor` `q` × the median outer first layer `h_med` and the growth `G`, in `[2, L]`),
    straight columns with geometric offsets whose first layer is `min(q h_k, column / L_f)`, `h_k`
    the outer ring's first layer at wall node `k` (uniform layers when the column is overfull); a
    relaxation around inner cells at or below [`RELAX_SCJ`];
  - **the core along its medial axis** (v4 §1–§2): stations of both core sides from the medial
    polyline of nearest-point opposition (both sides' midpoints, ordered along the short side,
    [`MEDIAL_PASSES`] [1 2 1]/4 passes, each node's foot as an arclength share, held monotone);
    **a two-way strip** planned by dynamic programme over (short node, long node, width toggle,
    last move): block steps and wedges with their base on either side, even sizes `2 … min(2(w +
    wf) − 2, WEDGE_UNIT)` keeping the width, odd sizes `3 … min(2w − 1, WEDGE_UNIT + 1)` toggling
    it between `w` and `w + 1`, each followed by a block step, minimizing the summed squared
    station difference plus [`WEDGE_COST`] squared mean long intervals per wedge (ties keep the
    earlier path); blocks filled by TFI, guarded Laplace and the D33 Winslow solve, wedges by three
    quads around the best of 48 centres; edge-mean smoothing of the core.

  Every footprint cell is a hexahedron. A footprint is refused (`StackError::Footprint`, refusal
  kind `footprint`) with its reason: an odd wall loop, ends that cannot be equalized, a core under
  2 × 1 intervals, or no path of blocks and wedges joining the strip's ends (`no_strip`). v3's
  chord stations, greedy walk and remainder rule are gone, and with them the reasons only they
  could raise; every admissible wedge splits into three quads.
- **Footprint per profile.** `su2`: **the near-edge ring** (v5 §2, `InnerRing::NEAR_EDGE`): inset
  [`INSET_SU2`], first layer [`NEAR_EDGE_FIRST`] = 3 × the outer ring's (the D42 target at the
  wall line, where the two first cells share the wall interval), the law's count from that first
  layer, and ends of at least [`MIN_END_WIDTH`] × the spec's LE/TE wall spacing at factor 1
  (`law.le_te_m × law.factor`) of wall arclength: v4's end at factor 1, held in metres, so the
  near-edge cells do not thin with refinement. `openfoam` keeps v4 (`q = 1`, count ends):
  under the bound rule **the footprint choice** (v4 §4) among the graded ring
  (`InnerRing::GRADED`) at the law's count `L_law`, `L_law − 1`, …, 2 and then the chunky ring
  (inset [`INSET_OPENFOAM`], one layer), in that order: every candidate's butterfly and its planar interpolation weight
  (`footprint_min_weight`: over the footprint's internal edges and the wall line against the outer
  ring's first cell), then the candidates' planned gap prisms (`gap_prisms`, `assemble`'s
  coupling, at their own bound and gap law) tested at the determinant threshold in decreasing
  weight (stable) up to the first that passes; none passing, the chunky ring. That equals "the
  largest weight with no failing prism, the earlier on a tie". `openfoam` under the law's first
  layers keeps the chunky ring.
- **Gap layers (D30).** `seg_count` / `seg_nodes` of the gap with the row's growth and span cap,
  at least [`MIN_GAP_LAYERS`]; two uniform layers when both first spacings fill the gap. `su2`:
  M5's endwall first layer at both gap ends. `openfoam`: 1.25 × the gap's planned-prism bound
  ([`GapBound`]) of the chosen footprint, each at least M5's endwall first layer; the end span is
  solved for it (frozen interpolated C2, the master tolerance), and the blade region is re-spaced
  to meet the gap's blade-end spacing. Cells that no height passes are counted (`impossible`).
- **Sliver test (`openfoam`).** One pass over every cell with the gap's coupling. A blade-region
  failure refuses the stack with M5's spanwise remedy; the gap cells' result is recorded
  (`gap.sliver`), not refused on.

All constants are code defaults in `stack::gap` (`algorithm-gap.md` §7, `algorithm-gap-v4.md`
§6, `algorithm-gap-v5.md` §6); none is a spec field, and nothing switches between v4 and v5. The endwall marks of the inlet and outlet laws (QT-6 below) are M5's,
in [`m5-stacking.md`](m5-stacking.md#endwall-marks-order-055).

## Patches

| patch | type | faces |
|---|---|---|
| `inlet`, `outlet` | patch | passage boundary faces over every layer, gap layers included |
| `blade` | wall | ring layer-0 faces over the blade layers |
| `blade_tip` / `blade_root` | wall | the footprint at the blade-end level |
| `hub_leak` | patch | the hub-leak strip (when stated) |
| `hub`, `hub_static` | wall | level 0 (the footprint too under a hub gap), split at the stated rotating ranges |
| `shroud`, `shroud_static` | wall | the last level (the footprint too over a tip gap), split likewise |
| `periodic1`, `periodic2` | cyclic ±2π/N | periodic faces over every layer |

Without a split the endwalls are `hub` and `shroud`. The split takes a face by its centroid `z`:
inside a stated range it keeps the endwall's name, outside it is `<name>_static` (empty pieces are
dropped). The hub-leak strip follows legacy `passage.leak_strip`: among the stationary hub faces
touching no rotating-hub node, the narrowest band `z_end − h < z_face,max`, `z_face,min < z_end`
whose free nodes (on no other wall face: the rest of the stationary hub, the rotating hub, blade,
footprint, casing) carry dual area (¼ of each band face per node) at least
`gap × band area / band axial length`; `h` starts at one leak gap and widens upstream by a quarter
gap; a band that reaches the inlet refuses the row (`StackError::HubLeak`, refusal kind
`hub_leak`). The SU2 dry-run configuration lists every wall patch as Euler and every `patch` as
far field (a run assigns the leak its own condition).

## QT-6 on every wall patch (D53)

Boundary fidelity is a hard gate of both profiles on the blade, `blade_tip` / `blade_root` and every
`hub*` and `shroud*` patch (`hub_leak` included), for every row, with or without a gap:

- `wall_fidelity_node`: every patch's node-to-surface distance ≤ 1e-6 m;
- `wall_fidelity_chordal`: every patch's face chordal deviation (the face centre's distance) ≤ its
  own threshold max(0.1 % local chord, 0.1 × the first layer off the patch).

The blade is judged against the spec surface with the row's reference chord and the blade's first
layer, as in M5. Every other patch is judged against its surface of revolution `r = r_s(z)` (the
specification has no tip face): the blade-end stream surface for `blade_tip` / `blade_root`, the
casing for `shroud*` and the hub for `hub*` (over or under a gap, the stream family's end offset by
the gap). Its local chord is the nearest blade section's: the tip section's on the casing side, the
root section's on the hub side. Its first layer is the gap's blade-end spacing for the blade-end
face, the gap's endwall spacing for the endwall over or under a gap, and M5's endwall first layer
otherwise. A gate's `failed` counts the failing patches; its worst value and threshold are the
patch's whose value is largest against its own threshold. The report's `walls` lists each patch's
faces, node and chordal p50 / p95 / max, local chord, first layer, threshold and the worst face's
centre (`PatchFidelity`); the blade keeps `fidelity` (`BladeFidelity`, now with p50s). The
development-set tables print one `↳ QT-6` line per row.

The Stage 35 rotor's endwalls were the case that made this a gate (D53): 64.6 µm on the casing and
68.2 µm on the hub against 56 µm, in the M5 row as in the gap row. Located (order 055): inlet
extension faces 2 mm long straddling the polylines' 8.2° (casing) and 9.0° (hub) breaks at z = 0,
meridional (63 µm, the circumferential sag 1.6 µm). The endwall marks resolve them: 41.8 and 39.3
µm against 56.1 and 56.4 µm.

At factor 1 every passing row of the 3-D and clearance development sets is inside every threshold
(order 055's `qt6-table.md`); the closest is the Stage 35 rotor's casing at 0.745 of its threshold.

## Spec

The spec's `row` block (schema version 2, `schemas/MeshSpec.json`):

```json
"row": { "endwall_first_layer": { "kind": "blade" }, "max_span_spacing_m": null,
         "clearance": { "kind": "gap" }, "confirm_refusal": true,
         "hub_rotating_m": [[-0.005, 0.07]],
         "hub_leak": { "z_end_m": -0.005, "gap_m": 0.00075 } }
```

- `clearance`: `excluded` (M5: the blade span only) or `gap` (mesh the case's declared tip or hub
  gap; the layer count follows the spacing, so the block has no count, and `layers` is rejected).
- `hub_rotating_m`, `shroud_rotating_m`: axial ranges `[z0, z1]` (m) of the rotating hub and
  casing; unset, the endwall is one patch. `hub_leak`: the strip's axial end `z_end_m` (where the
  rotating hub begins) and the leak gap `gap_m`. All three are optional and off by default, and
  they apply with or without a meshed gap. They come from the case's machine (the stationary and
  rotating hub ranges and the leak setting of the simulation), never from the mesh.

## CLI and Python

- `opengrid predict|mesh|repeat --case <row> --spec <3-D spec> [--hub-rotating z0,z1]…
  [--shroud-rotating z0,z1]… [--hub-leak z_end,gap]`: the options replace the spec's fields.
  `predict` prints the gap's plan (`prediction.gap`: end, layers, fractions, both first spacings,
  the `openfoam` bound and footprint choice, the footprint) and the counts with `counts.gap`.
- `opengrid devset-gap [--row] [--configuration] [--factor] [--output] [--no-native]
  [--no-repeat]` (`just devset-gap`): `cases/devset-gap.toml`, the five clearance rows in
  S-su2-3d and S-foam-3d at factor 1 and the D47 ladders of Rotor 37 S-su2-3d and LSRR R1 in both
  profiles, every writer, each profile's native oracle, order 050's table columns plus the
  butterfly's inset, reverse and odd wedges and fan nodes, and `↳ QT-6` and `↳ footprint choice`
  lines.
- Python: `opengrid.predict_row(case, spec, profile=None, hub_rotating=None,
  shroud_rotating=None, hub_leak=None)` and `opengrid.mesh_row(…)` with the same options
  (`hub_rotating=[(z0, z1)]`, `hub_leak=(z_end, gap)`); `RowMesh.counts` adds `gap_layers`,
  `footprint_quads`, `footprint_nodes`, `blade_cells`, `gap_cells`, `footprint_cells`; the gap and
  the leak are in `record_json()` and the manifest.

## Record, manifest, audits

- `RowMesh.gap` (`GapRecord`): end, gap, layers, fractions, both first spacings, the largest
  spanwise expansion (the step across the blade-end surface included), the `openfoam` bound, the
  footprint (`FootprintRecord`: inset, inner layers, corners, shoulders, fan nodes, side counts,
  core `A × w`, wedges with the reverse and odd ones, the core blocks' shapes, local nodes, quads
  and planar quality), **the near-edge screen** (`NearEdge`, below), the `openfoam` footprint
  choice (`FootprintChoice`: the law's count, every candidate's inset, inner layers and planar
  weight and, where tested, its planned gap prisms' sliver test with its count, hash and worst
  cell; the chosen index) and the gap cells' sliver
  test (its count, the canonical hash of the failed cells `failed_sha256`, the worst cell and the
  failed layers; the cells themselves are bulk evidence `stack.gap.sliver`); `RowMesh.hub_leak`
  (`LeakRecord`). Points are `[level · points_2d + p]` over every level, then the footprint nodes
  of each footprint level (blade end outward) in ascending level order; cells go layer by layer,
  passage and ring quads first, then the footprint quads. `RowMesh::cell_location`, `point_level`
  and `level_fractions` locate them; the semantic hash adds the gap's identity only for a gap row.
- `CellSite::Inner { k, l }` (inner ring) and `CellSite::Core { block, a, b }` (core block
  `block`, emission order LE to TE, a wedge is three blocks) locate footprint cells in the audit,
  the sliver test, the refusals and the near-edge screen.
- **The near-edge screen** (`GapRecord.near_edge`, manifest `stack.gap.near_edge`; v5 §4, D64),
  recorded for every gap row and never gated: ρ(k), the depth of the inner ring's first cell
  `(k, 0)` across the blade edge (its planar area over its wall interval) over the gap's first
  layer at the blade end (`blade_end_spacing_m`). `apex`: ρ at the LE apex, the LE end's wall node
  farthest from the TE end's midpoint; `ends_min`: the smallest ρ over the ends' cells, `(k, 0)`
  for every wall node `k` of an end (`c3 … c0` at the LE, `c1 … c2` at the TE; each cell runs
  from its node to the next, so an end's last cell is the side's first beyond `c0` or `c2`, the
  range order 061 validated the screen on). Each is `{rho, site, location_m}`: the value, the cell
  (`Inner {k, l 0}`, in every gap layer) and its wall interval's midpoint on the blade-end
  surface, the located layout of D55. The values are the planar butterfly's, the same as order
  061's `scripts/proxy.py`. Order 061 validated the screen against every cold solve on Rotor 37:
  diverged footprints had ρ ≤ 0.97 at the apex and ≤ 0.62 at an end cell, finished ones ≥ 2.89
  and ≥ 1.76. Under `openfoam` the gap's first layer is the bound's, so ρ is small there by
  design (Rotor 37 S-foam-3d at f 0.5: 0.74 / 0.16).
- Manifest: `stack.gap`, `stack.hub_leak`, `stack.hub_rotating_m`, `stack.shroud_rotating_m`;
  blocks `ring`, `passage`, `footprint`; the patches.
- Quality report: `walls` (QT-6 above) and `footprint_adjacency` (D42 at the blade end over the
  footprint and across the wall line, a note above 3, reported, not gated).

## Perf stages

`plan_gap` (the end span's wall and ring, under `openfoam` its solve, the footprint choice's
planned prisms and the bound, the gap law and the re-spacing; work: end-section solves),
`butterfly` (µs per footprint quad over every butterfly built: one, or every `openfoam`
candidate) and `assemble_gap` (µs per cell of the whole row), each recorded only for a gap row;
`GapTimings` also counts the butterflies built and the prisms tested. Bench fixtures
`rotor-37-gap-oh3d-f0.50` (316,810 cells under v5; v4 321,994) and its twin with the clearance
excluded, `rotor-37-oh3d-f0.50` (230,010 cells). The butterfly's price, accepted as their first
baseline (order 055, idle machine, v4): 3.359 against 2.954 s, +13.7 % for +40.0 % cells (10.43
against 12.84 µs/cell); the gap's own stages take 17.8 ms (0.5 %); the shared stage rates move
+0.0 … +4.9 %. The near-edge record costs one pass over the footprint's end cells at plan time.
Under v5 (order 062's judged run `just-20261117T111254Z-16272`, `bench compare` PASS with no
regression) the gap fixture takes 3.344 s, −0.4 % against that accepted baseline, its gap stages
3.4 / 9.4 / 4.7 ms; the twin 2.976 s.

## Parity with order 061 (factor 0.5, v5)

The five S-su2-3d sets v5 changes (Rotor 37, Stage 35 rotor and stator, LSRR R1, BabyJet-T1;
order 061's `reference/index.json` `6e8c2b5d…7fac`) reproduce on the port bit for bit: identical
counts and cell arrays, every point's bits equal, span and gap fractions bitwise (order 062). The
port adds no floating-point path: the first-layer argument and the corners change, nothing else.
Every written file of the ten factor-0.5 configurations equals order 061's run but the manifest,
the native record and `row-mesh.json`, which gains `gap.near_edge`; every S-foam-3d set equals v4's.

## Parity with order 053 (factor 0.5, v4)

The six v4 reference sets (Rotor 37, Stage 35 stator and LSRR R1 in both profiles,
`reference/index.json` `725febc9…e024`) reproduce on the port with identical counts, cell arrays
and span and gap fractions. Rotor 37 and Stage 35 stator S-foam-3d are byte-identical in every
point; the others differ only in the inner ring's column interiors, by at most 1.4e-16 m (1.1–2.2
ulps of the points' coordinates): the product's columns are straight lines `W + f (C − W)`, where
the spike sampled the same line as a cubic Hermite at 64 points (D53). The endwall marks then
change the Rotor 37 and Stage 35 stator sets at this factor (their endwall breaks); LSRR R1's
endwalls are straight and its sets still match.

## Status (order 062, v5, native oracles)

- Factor 1: 7/10 pass, every verdict v4's: LSRR R1 and Rotor 37 in both profiles, Stage 35 rotor
  S-su2-3d, Stage 35 stator in both. Stage 35 rotor S-foam-3d fails checkMesh on 8 nose cells
  (determinant 3.90e-4) and BabyJet-T1 S-su2-3d keeps 63 cells SU2 refuses as distorted (v5 removes
  its 63 nonpositive ones; v4's one fold per gap layer at the LE corner, D54), both deferred to M8
  with their mechanisms; BabyJet-T1 S-foam-3d is refused by M5. Factor 0.5: 9/10, as v4.
- Ladders at factors 1 / 1.25 / 1.5625 pass at every level: Rotor 37 S-su2-3d (2,474,342 /
  4,852,200 / 9,450,678 cells; v4 2,524,238 / 4,943,592 / 9,612,116), LSRR R1 S-foam-3d (989,141 /
  1,913,719 / 3,678,425, v4's meshes) and LSRR R1 S-su2-3d (2,997,687 / 5,850,681 / 11,510,758; the
  top level's SU2 dry run in a 28 GiB container).
- Every `openfoam` mesh and every row without a clearance is byte-identical to v4; the S-su2-3d
  rows have 1.6–2.8 % fewer cells (fewer inner layers).
- QT-6 on the changed rows: every wall patch inside both thresholds, the closest the Stage 35
  rotor's casing at 0.745 of its threshold (v4's value).
- A/B: LSRR R1 and Rotor 37 at factor 1 in both profiles rebuild byte-identical in fresh
  processes (every written file).
- Rotor 37 S-su2-3d footprint notes, factors 1 / 1.25 / 1.5625 (order 053's attribution):

  | spacing | D42 | skewness max (faces > 2) | inner SCJ min (cells < 0.5) | non-orthogonality max |
  |---|---|---|---|---|
  | opencad legacy (levels 1 / 0.8 / 0.64) | 16.3 / 17.0 / 16.5 | 2.43 / 2.26 / 2.24 | 0.483 / 0.492 / 0.518 | 71.7 / 67.3 / 63.2 |
  | M6 development set | 17.2 / 23.2 / 18.8 | 3.59 / 2.23 / 2.52 (198 / 168 / 240) | 0.288 / 0.399 / 0.439 (429 / 210 / 159) | 68.0 / 61.6 / 58.7 |

  v4 had D42 13.7 / 16.1 / 16.7 (legacy) and 14.9 / 22.0 / 33.3 (M6). Every worst D42 pair is
  v4's kind (an end column's last inner layer against the end block's corner cell).

## The near-edge footprint (orders 057, 058, 061 and 062; D61, D63, D64)

**What failed under v4.** A cold SU2 start of Rotor 37 at opencad level 1.6 (order 057's de-risk
case: the real `rotorRans` peak case through opencad's adapter, the ramp shortened to 600 iterations)
diverged near iteration 1,400. The collapsing node was not the footprint's largest D42 pair (the
inner ring's last layer against an end block's corner cell, 165 µm away) but the inner ring's first
node on the tip face beside the blade edge at the LE apex (z 6.517 mm, r 251.866 mm). Its cells
were the inner ring's first layer, mirrored from the outer ring's (3.2 µm), under the first gap
layer (3.25 µm), 85–106 µm along the edge. Order 058 graded the inner-ring-to-core transition,
which cut that D42 jump but thinned these cells and diverged earlier (about iteration 1,178); its
`evidence/src/graded-footprint.patch` is the graded rule, not in the product.

**v5** (order 061, ported by order 062) makes those cells thicker and keeps them so under
refinement: the `su2` inner first layer is three times the outer ring's, the inner count is the
law's from that first layer (Rotor 37 at the legacy spacing: 10 / 15 / 19 / 23 layers at factors
0.625 / 1 / 1.25 / 1.5625, v4 14 / 21 / 26 / 33), and an end with no wall corner spans at least
four of the spec's LE/TE intervals at factor 1 of wall arclength, so it no longer shrinks as 1/f
(Rotor 37 legacy-spacing end widths 4 / 5 / 5 / 6 / 8 / 10 at f 0.625 … 2.5; v4 4 / 5 / 5 / 6 / 4 /
4). A larger end arclength folds (1.5 × at legacy f 1, 2 × at f 1.5625), and widening Stage 35's
20° wedge noses folds them, hence the true-corner test.

**The screen.** The recorded near-edge ρ (above) separates every known cold solve on Rotor 37
(order 061, legacy spacing):

| footprint, level | cold solve | ρ apex | ρ ends min |
|---|---|---|---|
| v4, 1.6 | diverged ~1,400 | 0.97 | 0.62 |
| 058 graded, 1.6 | diverged ~1,178 | 0.97 | 0.62 |
| v5, 1.6 | finished 2,000 | 2.89 | 1.76 |
| v5, 1 | finished 900 + 1,000 | 2.94 | 1.90 |
| legacy, 1.6 | finished | ≈ 16 (a collapsed footprint prism) | |

**The cold solves on the product build** (order 062, after `just develop`; 15 ranks, 20 GiB
container, 057's configurations): the level-1.6 case's `mesh.su2` is order 061's byte for byte
(`f17aee9d…da0b`), and the solve finishes its 2,000 iterations (rms ρ −8.024 at 1,999), its history
and restart bit-identical to order 061's run. The weakest node is p 29.1 kPa, ρ 0.331 kg/m³ at the
mid-chord tip edge (z 31.16 mm, r 245.00 mm); the LE tip region holds 33.7 kPa (v4 collapsed there:
3.9 kPa, 40 K). Level 1 (`mesh.su2` order 061's, `62baf457…73ac`) finishes 900 cold and 1,000
restarted iterations (rms ρ −7.13 / −7.60), again bit-identical to order 061's; its weakest node is
the LE tip edge, p 28.0 kPa, ρ 0.336 kg/m³ (z 6.501 mm, r 251.870 mm; v4 4.8 kPa, 0.072).

**Still open, with mechanisms** (`algorithm-gap-v5.md` §9):

- **The LE tip edge at level 1 is OpenGrid's weakest node, short of legacy.** v5's weakest node at
  level 1 is the LE tip edge (p 28.0 kPa, ρ 0.336 kg/m³; v4 4.8 kPa, 0.072); legacy's minimum in
  the same region is 48.2 kPa, ρ 0.559 (its domain minimum is the hub LE, 35.0 kPa). Legacy's
  tip-face cells beside the edge are ρ ≈ 16 under a 1.6 × thicker first gap layer, against v5's 3.
  q = 3 sits on the wall-line D42 target, and a larger q overfills the end columns (`q h L_f`
  against their 55–120 µm). Going further needs fewer inner layers at the ends than along the
  sides; in an O-ring every column carries `L_f` layers, so that is a topology change (the side
  ring's extra layers as the core's end side, making the strip `w + 2 (L_s − L_e)` wide). Not
  built.
- **Two corner cells sit in the screen's unproven band**, between the diverged ≤ 0.97 and the
  finished ≥ 1.76: ρ 1.73 at the legacy spacing f 1.25 (opencad level 0.8, a production level;
  apex 2.83) and 1.46 at the M6 spacing f 0.5 (the diagnostic factor; apex 2.67). A corner column
  leans, so its cell holds about 60 % of the apex value in every footprint. Sizing the first layer
  by its depth normal to the wall (`q h_k / cos θ_k`) would lift it but overfills the end columns
  further. The fixed-back-pressure ladder (D61) runs level 0.8 cold and will show it.
- **Stage 35's sharp LEs** keep ρ 0.03–0.4 at their wedge tips in every footprint (corner columns
  of 1–8 µm, the 20° wedge's thickness): the nose-block mechanism D54 defers to M8, not near-edge
  layering. No cold solve exists for those rows.
- **Rotor 37's footprint D42 at the M6 spacing is bounded but not monotone**: 17.2 / 23.2 / 18.8 at
  f 1 / 1.25 / 1.5625 (v4 14.9 / 22.0 / 33.3); at the legacy spacing it is flat (16.3 / 17.0 /
  16.5). At f 1.25 the 4-interval end just clears the end arclength (176 against 174 µm) with the
  shortest corner columns; at f 1.5625 the widened LE corner adds skewness 2.52 (240 faces > 2) and
  inner scaled Jacobian 0.439 (159 cells < 0.5) at `Inner {k 270–271, l 24}`, both under their
  thresholds. LSRR R1 S-su2-3d's D42 grows 11.0 / 17.1 / 29.0 at its TE, an end with a wall corner
  that keeps v4's count end.

## Speed against legacy at equal counts (M6 DS-2 item)

Rotor 37 S-su2-3d with its 0.356 mm tip gap: OpenGrid at factor 1 against legacy
`su2._rotor_mesh` (`passage.oplane(fill)` and `orotor`, the same gap; order 050's
`scripts/legacy_gap.py`) at level scale 0.97, medians of three fresh single-threaded processes on
an idle machine (order 055, measured on v4; v5's row has 2.0 % fewer cells):

| path | cells | gap layers | generation s | µs/cell | audits s | total s | µs/cell |
|---|---|---|---|---|---|---|---|
| OpenGrid (plan 1.82 + build 5.25) | 2,524,238 | 33 | 7.07 | 2.80 | 3.06 | 10.14 | 4.02 |
| legacy (sections 0.96 + `_rotor_mesh` 10.09) | 2,545,968 | 16 | 11.04 | 4.34 | 3.79 (`passage.quality`) | 14.84 | 5.83 |

At counts within 0.9 %, OpenGrid generates 1.55× faster per cell (1.42× against `_rotor_mesh`
alone) and is 1.45× faster with each path's audits.
