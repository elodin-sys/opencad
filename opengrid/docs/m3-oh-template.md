# M3 `OH` section template (order 030)

`OH` (D28, D35) is OpenGrid's only section template; the first-search templates (fan O-H, H, C-H
and the canonical O-H mapping) are gone (D29). The kernels and their numerical policy are in
`m3-oh-conventional-port.md`; this note covers the product around them: the spec, the pipeline and
its stages, the section mesh, the writers, the Python API, the development set, the golden hashes,
the corner-grading decision and the bench fixtures.

## Spec: `MeshSpec` version 2

```json
{
  "schema_version": 2,
  "topology": "OH",
  "profile": "su2",
  "spacing": {
    "first_layer_m": 2e-06,
    "first_layer_rule": { "kind": "spacing" },
    "growth": 1.18,
    "le_te_m": 5e-05,
    "max_tangential_m": 0.001,
    "core_m": 0.001,
    "inlet_outlet_m": 0.002
  },
  "stations": { "kind": "explicit", "inlet_m": -0.055, "outlet_m": 0.103 },
  "refinement_factor": 1.0,
  "periodic": { "kind": "translational", "pitch_m": 0.0575 },
  "section": { "span_fraction": 0.0, "extrusion_thickness_m": 0.001 },
  "targets": { "max_non_orthogonality_deg": 65.0, "max_skewness": 2.0, "min_determinant": 0.01,
               "min_weight": 0.2, "min_scaled_corner_jacobian": 0.2, "max_periodic_mismatch_m": 1e-12 },
  "budget": { "max_cells": 100000, "wall_s": 5.0 }
}
```

(`cases/ls-89/mesh-spec.json`, LS-89 at its legacy spacing.)

| field | meaning |
|---|---|
| `profile` | `openfoam` or `su2`: the consuming solver whose hard gates judge the mesh (D31) |
| `spacing` | the absolute law (D30) in metres at factor 1: first layer, growth, LE/TE, maximum tangential, core, inlet/outlet |
| `spacing.first_layer_rule` | `spacing` (the first layer as given) or `d32_margin` with `margin`: `margin ×` the smallest first layer the `openfoam` determinant bound (D32) admits for the planned tangential wall spacing (S-foam uses 1.25) |
| `stations` | `explicit` inlet/outlet, or `source` with `min_axial_chords`: the source's declared stations moved to at least that many axial chords from the blade (the development-set rule uses 0.5) |
| `refinement_factor` | `f` divides every spacing and takes the growth to `growth^(1/f)`; counts scale as `f²` |
| `periodic` | `translational` (`pitch_m`), `rotational` (`radius_m`, `angle_rad`: a translation by `R θ` in the unwrapped section plane) or `blade_row` (`2π r_ref / blades` at the selected section) |
| `section` | `span_fraction` of a stored blade-row section (analytic cases leave it unset) and the one-cell `extrusion_thickness_m` of the OpenFOAM view (unset: the analytic case's own) |
| `targets`, `budget` | quality targets (notes, never relaxed gates) and the cell and wall-time budget |

The algorithm constants of order 028's `algorithm.md` (`facing` corners, ring rule R3, C2 controls
frozen after 60 Picard steps, corner grading), order 040's corner hand-off and order 047's ring
bridge are code defaults (`OhParams`), not fields.
`MeshSpec::validate` fails closed on a wrong schema version, non-positive spacings, a growth ≤ 1, a
non-positive factor or margin, inlet ≥ outlet, a negative station clearance, a non-positive pitch,
radius or angle, a span outside [0, 1] and a non-positive extrusion. `resolve` (normalize stage)
also refuses a synthetic case whose own pitch the spec does not reproduce within 1e-12 relative,
and a blade-row span that is not stored. Generated schema: `schemas/MeshSpec.json`.

## Pipeline and stages

`predict` → `mesh` → `check` / `write` / `repeat` all go through
`opengrid_grid::conventional` (`resolve`, `plan_wall`, `plan_ring`, `plan_counts`, `initial_grid`,
`solve_grid`, `assemble::section_mesh`):

| stage | work | rate | refusals |
|---|---|---|---|
| `normalize` | resolve the section, stations, pitch and law | – | invalid source or spec, pitch mismatch, missing span |
| `wall` | wall nodes, D32 check on the nodes as built | µs/wall node | `D32Infeasible` (location, bound; first layer or wall-interval count that would pass) |
| `ring` | ring plan and layers, throat check | µs/ring cell | `ThroatClearance` (location, gap, clearance, largest admissible thickness) |
| `plan` | the count prediction | µs/cell | `StationInsideRing`, cell budget |
| `passage` | TFI initial passage | µs/passage cell | – |
| `smooth_2d` | the elliptic solve (Picard steps, residual-history SHA-256) | ns/node/sweep | solver failure |
| `audit_independent` | SU2 2-D quad convexity | µs/cell | – |
| `audit_exact` | the poly view and the exact metrics of the profile | µs/cell | – |
| `write_openfoam`, `write_su2`, `write_cgns` | the writers | MB/s | – |
| `py_boundary` | Python entry and input parsing (Python API only) | – | – |

The section sources are the synthetic analytic cascades, stored blade-row sections and, from
order 039, planar loops cut from CAD (`docs/m4-planar-loop.md`): `resolve` turns each into the same
canonical section.

`predict` reports the counts (cells, points, wall nodes, ring layers, ring and passage cells,
`I`, `J`), the first layer, the planned maximum wall spacing, the ring plan and the D32 record
before any passage coordinate exists; the built mesh must reproduce the prediction. Every stage is
a `tracing` span in the manifest's `perf`.

## Section mesh (`SectionMesh` schema 2)

Points are the passage nodes `H[i, j]` (i-major, hole interior skipped), then the ring nodes
`R[k, l]` for layers `l < L` (the outer ring layer is the hole boundary of the passage); quads are
counterclockwise, ring cells first. Regions and blocks: `ring`, `inlet`, `lower`, `upper`,
`outlet`. Boundaries `inlet`, `outlet`, `blade`, `periodic1`, `periodic2` keep the domain on their
left (SU2's 2-D convention); `periodic_pairs` match `periodic1` to `periodic2` by one pitch.

`semantic_sha256` (AR-8) hashes a canonical stream of the inventory with every coordinate rounded to
`1e-12 × chord` as an integer and the solver telemetry excluded, so it is identical across
platforms while byte hashes (faer kernels) are per platform. A stored `mesh.json` reads its
coordinates and chord exactly (`str::parse`, not serde_json's default float parsing), so `check`,
`write` and `diff` on it verify the hash. `case_semantic_sha256` and `spec_semantic_sha256` tie the
mesh to its authority and spec.

## Writers

One poly builder: `HexMesh::from_section` (the one-cell extrusion, `empty` front and back,
`periodic1`/`periodic2` as translational `cyclic` with `matchTolerance` 1e-12, one cell zone per
region) then `HexMesh::poly_mesh` for OpenFOAM; `Su2Zone::from_section` for the SU2 2-D zone (no
surface re-orientation in the SU2 8.5 dry run); `CgnsBase::from_section` (unstructured quads) and
`from_section_blocks` (one structured zone per region; the ring's seam `k = Nw ≡ 0` appears as a
`[ring, ring]` 1-to-1 interface). See `m4-exporters.md`.

## Python API

`predict_section(case_json, spec_json, profile=None)` returns the prediction JSON;
`mesh_section(...)` returns a Rust-owned `SectionMesh` whose `points` and `connectivity` are
read-only zero-copy NumPy views, with `metadata_json()` (including `perf`) and `to_json()`;
`check_section(mesh, profile=None)`, `write_section_openfoam`, `write_section_su2`,
`write_section_cgns`; `HexMesh` and `write_su2_zones` are re-exported. D32 raises
`InfeasibleSpecError` (a `ValueError`); the throat check, the budget and invalid inputs raise
`ValueError` with the same localized message.

## Development set (`cases/devset.toml`, `just devset`)

Sixteen sections (three synthetic, LS-89, Rotor 37 hub/mid/tip, Stage 35 rotor mid/tip and stator
mid, LSRR S1/R1/S2 mid, babyjet-t1 rotor hub/mid/tip), one law relative to chord, two
configurations (S-su2: the law, `su2` profile; S-foam: `d32_margin` 1.25, `openfoam` profile) and
one ladder for every section, f = 1 / 1.25 / 1.5625 / 2 (order 047: opencad's three levels, D47, and
one finer). `opengrid devset` builds
every mesh, writes OpenFOAM, SU2 and CGNS, runs stock `checkMesh` (the literal verdict is the
`openfoam` verdict, D31) and the SU2 8.5 dry run (the `su2` verdict), repeats each mesh in process
for a bitwise comparison, runs the fail-closed demos (every S-foam spec with the D32 first layer
halved; the bj-hub ring forced to four core spacings for the throat check) and prints one table:
verdict beside OpenGrid's own, counts predicted = built, worst metrics, wall ratios, the bulk and
ring wall-normal adjacent-cell ratios, Picard steps and times. `--output <dir>` keeps `devset.json`, `devset.md` and per-mesh evidence;
`--factor-one`, `--section`, `--no-native`, `--no-repeat` and `--keep-meshes` restrict or extend
it. An end span (0 or 1) without a stored section uses the outermost stored one and the table says
so.

## Golden hashes

`tests/fixtures/devset-golden.json` holds the case hash, cell count and mesh semantic hash of every
development-set mesh at factor 1. `cargo test -p opengrid-cli golden` checks the fast subset
(syn-finite, ls89, r37-tip, bj-hub; S-su2); `-- --ignored` checks all 32;
`OPENGRID_WRITE_GOLDEN=1 cargo test -p opengrid-cli golden -- --ignored` regenerates the file.

## Corner grading (measured decision)

Order 028 left a tangential spacing jump at the hole corners: an arc whose equalized spacing is
lowered below the law meets the law's spacing at its ends (worst wall tangential ratio 4.74,
r37-hub). The adopted rule grades each lowered plateau back to the law's spacing at both arc ends
with the law's growth; an arc too short for both ramps keeps the order-028 placement. Factor 1, 16
sections × 2 configurations, with the native oracles:

| | order-028 rule | proposal as written | adopted |
|---|---|---|---|
| `su2` / `openfoam` (literal `Mesh OK`) | 16/16 / 16/16 | 16/16 / 15/16 | 16/16 / 16/16 |
| worst wall tangential ratio | 4.74 (r37-hub) | 8.21 (s35s-mid) | 3.08 (s35s-mid S-foam, unchanged short TE arc) |
| worst / median bulk minimum SCJ | 0.091 / 0.309 | 0.110 / 0.321 | 0.110 / 0.321 |
| worst non-orthogonality | 83.4° | 80.6° | 80.6° |

On the ladders (synthetic ×3 and LS-89, both configurations, three levels) the worst ratio falls
from 3.09 to 1.31 with every verdict and count unchanged. The proposal as written failed because
s35s-mid's 3.9 mm TE arc cannot hold both ramps: the plateau search found none and the arc fell back
to uniform spacing 8.2× finer than its neighbour. Trade-offs: bj-tip's bulk SCJ falls from 0.247 to
0.175 and its non-orthogonality rises from 72.8° to 77.1°; lsrr-s2 gains 280 cells. `OhParams` keeps
`corner_grading` so the order-028 rule stays reproducible (the ring tests use it).

## Corner hand-off (order 040, measured)

Order 035 found a 7:1 adjacent-cell area step in both LS-89 factor-1 meshes, on the outlet-block
row that starts at the suction-side hole corner. Over the whole development set the bulk ratio
(larger over smaller cell area across every internal and periodic edge, the ring's layer edges
apart) was above 3 on 30 of 32 factor-1 meshes, from two mechanisms at the four hole corners:

- **Composite joints.** The inlet and outlet blocks' hole-side columns carry one prescribed
  distribution made of three pieces planned apart: the lower crossing column, the LE or TE arc's
  outer-layer nodes and the upper crossing column. At a hole corner the pieces jumped by up to 8:1,
  because every crossing column takes the widest crossing's interval count and the fitted law was
  scaled down on the narrow ones (LS-89's throat column started at 0.13 mm against the 0.62 mm
  target), or because a cusp or sharp edge inside the corner's arc made the ring side 3–7× finer.
  C1 turns the jump into a control on the corner row clamped at 1.5, and a clamped control holds
  the discrete ratio (1 + 0.75) / (1 − 0.75) = 7 along the whole row.
- **Corner rotation.** At every hole corner five cells meet (two ring, three passage), and the
  Winslow solve closes the inlet or outlet block's corner angle by 10–45° from the TFI, stretching
  the first passage spacing beside the corner from about 1 to 2–8 times its target (the C2
  hole-edge excess). With no controls the angles collapse further; C2's feedback beside the corner
  saturates at its clamp.

`OhParams::corner_handoff` plans a `CornerHandoff` from the ring's outer layer (`RingStage::handoff`)
and uses it in three places. Every hand-off spacing is the passage's first spacing or, where the
outer-layer interval it meets is finer, twice that interval.

- The corner crossing columns start at the hand-off spacing, and a crossing column with more
  intervals than its law needs keeps its hole-end spacing and falls with the law's growth to a
  solved plateau (`spacing_law::seg_nodes_ramp`) instead of the whole law being scaled down.
- C2 also drives the corner columns, toward their hand-off spacings.
- The LE and TE edges' feedback continues along the corner columns from the corner row for eight
  nodes, its gain tapering to zero and its target relaxing from the hand-off spacing to the first
  spacing, decaying into the inlet and outlet blocks at 0.15 per column.

The switch changes no count and no ring node. Factor 1, 16 sections × 2 configurations, with the
native oracles (order 040 `before-after.md`):

| | off | on |
|---|---|---|
| `su2` / `openfoam` (literal `Mesh OK`), ladders | 16/16 / 16/16, 24/24 | 16/16 / 16/16, 24/24 |
| meshes with bulk ratio > 3, worst | 30/32, 7.05 (ls89 S-foam; 7.09 at f = 1.5625) | 2/32, 3.43 (s35s-mid S-foam) |
| LS-89 S-su2 / S-foam, ladder | 7.04 / 7.05, 7.06–7.09 | 2.18 / 2.18, 2.31–2.44 |
| worst hole-edge first-spacing ratio | 8.45 (lsrr-s2) | 4.32 (lsrr-s2) |
| minimum SCJ ring / bulk | 0.124 / 0.110 | 0.124 / 0.146 |
| worst wall tangential ratio, non-orthogonality | 3.30, 80.6° | 3.30, 73.8° |
| Picard steps (all 48 meshes), slowest mesh end to end | 3,708, 2.76 s | 4,876, 3.04 s |

The two meshes left above 3 are s35s-mid's ring tangential step, its wall tangential ratio
(3.06 / 3.30: the 3.9 mm TE arc keeps the order-028 placement, see corner grading), identical with
the switch off. Trade-offs: LS-89's maximum skewness rises from 2.48 to 2.70 and r37-tip's
non-orthogonality from 55.1° to 57.0°; the solve takes up to 171 Picard steps (lsrr-s2, was 77).
After the 60 feedback steps the hand-off grid is still moving about 20× more and the frozen
iteration contracts more slowly (LS-89 0.54 → 0.76 per step), so LS-89 takes 111 steps instead
of 78 and a whole LS-89 mesh about 25 % longer; the time per node-sweep and the `passage` stage
are unchanged.

The hand-off is the default (order 040: every criterion of its brief met). `OhParams` keeps
`corner_handoff` so the order-028 passage stays reproducible (the ring tests use it).

The bulk ratio is a reported target (3, not a gate) in the quality report
(`SectionQualityReport::adjacent_cell_ratio`: the worst bulk face with its location and the two
cells' blocks and indices, the faces above the target, and the worst wall-normal face apart), in
the manifest's `quality`, in `opengrid check` and in the development-set table
(`adj. bulk (ring ⊥)`); a mesh above the target gets a note.

## Ring bridge and outer-layer fairing (order 047, measured)

Extending the development-set ladders to every section and the 3-D plans to f = 1.5625 found five
refusals with one mechanism: the ring's outer layers fold. LSRR S1 S-foam-3d (mid-span probe) and
lsrr-s1 S-su2-3d, lsrr-s2 in 2-D at f = 2 and in 3-D at 1.5625, and s35s-mid S-su2 at 1.5625 and 2
(the stator's S-su2-3d probe at η 0.75) each have a concave stretch of wall whose radius is far
below the ring's thickness: the dip aft of LSRR S1's blunt LE (radius about 1 mm, under a 17.5 mm
ring), lsrr-s2 just past P1, the stator's TE arc. The march smooths its directions by 20 index passes
per layer, so their reach shrinks as the wall refines, while the ring's thickness (about core / ln g,
or the R3 cap) and the wall's curvature do not. Past some factor the columns focus inside the ring,
its outer layers loop (inverted ring cells from layer 26 of 30 on the LSRR S1 probe) and the
passage, whose hole boundary that loop is, cannot untangle. The ring min SCJ shows the onset: lsrr-s2
0.77 / 0.77 / 0.37 / −0.99 over the four factors. The TFI's benign fold in front of LSRR S1's LE
(the inlet block's first column offset along the periodic line's end direction, one untangling step
at every factor) is not the cause.

`ring::MarchRule::Bridged` (`OhParams::ring_bridge`, default true) adds two steps to the march:

- **Bridge.** On every layer, an interval is short when the layer's directions, held over the
  remaining ring thickness, would shrink it below `BRIDGE_TRIGGER` = 0.6 of its length. Each run of
  short intervals gets directions rotating linearly in arclength between two anchor nodes, widened
  (never across a wedge bundle) until every interval between them keeps the run's target. The target
  grows linearly from 0.6, for a run that only just trips, to `BRIDGE_TARGET` = 0.9, for one that
  would invert, so the change is continuous in the geometry and neighbouring spans of a stack get
  neighbouring rings.
- **Fairing.** The outer layer, the passage's hole boundary, is faired where it turns faster than
  `FAIR_CURVATURE` = 0.4 rad per first passage spacing, and never where it turns slower than
  `FAIR_FLOOR` / T = 1.5 / T (T the ring's thickness: a true offset turns at most 1 / T on its convex
  parts, so the floor leaves the LE and TE fans of coarse rings alone). Nodes move toward their
  neighbours' midpoint, each sweep accepted only while the last ring layer's cells keep SCJ ≥
  min(0.05, current minimum). A looped ring cannot be faired, and a bridged ring can still carry a
  sub-passage-scale nub (κ·t 13.7 on the LSRR S1 probe), so both steps are needed.

Measured (order 047 `before-after.md`):

| | order-028 march | bridged |
|---|---|---|
| 2-D development set, 128 meshes (4 factors) | 124 pass, 4 `untangle_failed` | 128/128 PASS with native oracles (`Mesh OK` 64/64, SU2 128/128, repeats 128/128) |
| meshes changed | – | 21 (lsrr-s1, lsrr-s2, s35s-mid); 107 bit-identical; no count changed |
| changed meshes that passed before | – | every metric equal to 3 decimals; lsrr-s2 at 1.5625 ring SCJ 0.34–0.37 → 0.78 |
| 3-D plans at 1.5625 (14) | 9 plan, 5 `folded_section` | 14 plan; the 9 keep their counts |
| LSRR S1 S-foam-3d at 1.5625 | refused (`folded_section`) | 2,779,296 cells, literal `Mesh OK` (determinant min 1.34e-3, D42 6.42 at the dip) |

Choices, each measured on the whole set: passes scaled with f or f² fold or rewrite every ladder
ring and lower its SCJ; widening only after a layer inverts is too late; diffusing the directions
converges to index-linear angles and cannot clear the stator's 6–30 µm TE-arc intervals; a stricter
trigger (0.85) fights harmless large-radius concavity (lsrr-r1 ring SCJ 0.96 → 0.85); a tangential
spread equalizes the hole edge but switches on and off between spans (outer layer jumping 4.2 local
intervals at P4). The trigger works from 0.5 to 0.75 (0.4 leaves s35s-mid's ring inverted at f = 2;
0.9 starts lowering ring SCJ). The target and the fairing bound are chosen for the margin of the
tightest member, LSRR S1 S-foam-3d at 1.5625, whose worst per-layer sliver determinant is 9.3e-4 /
1.02e-3 / 1.15e-3 for targets 0.75 / 0.8 / 0.9 at bound 0.5, 7.9e-4 at bound 0.7, and 1.26e-3 /
1.34e-3 / 1.25e-3 / 1.48e-3 around the chosen point (0.85 and 0.9 at 0.4, 0.9 at 0.45 and 0.35); a
bound of 0.35 would start fairing LS-89 (outer κ·t 0.37), and without the floor a 0.4 bound fairs the
fans of the factor-0.5 ring and fails its sliver test. Every choice in that region changes the same
21 development-set meshes. `OhParams` keeps `ring_bridge` (and `StackParams::ring_bridge`) so order
028's march stays reproducible; the ring tests and the folded-section test use it.

## Bench fixtures

`bench/fixtures.toml`: the synthetic `OH` section at f = 1 / 1.41 / 2 and LS-89 through the CLI
pipeline (`oh-section`; sub-millisecond stages batched with `stage_repeats`, writers with
`write_repeats`), the f = 2 writers (`writers`), LS-89 through `opengrid.mesh_section` in a fresh
interpreter (`oh-python`; rates judged for `smooth_2d` and `audit_exact`, no detached control) and
the development set at factor 1 (`devset`; 32 meshes without writers, stages summed by name, 5 s
per mesh). The ladder check follows D23: the `passage` stage's time per call fits
`T(N) = a + bN` (a, b ≥ 0) within 5 % and its slope stays within 25 % of the accepted baseline's;
the raw µs/cell spread is a note. `audit_exact` is not the judged stage: its µs/cell rises about
12 % at f = 2 in a fresh process (cold memory after the solve; warm repeats are flat within 3 %).
