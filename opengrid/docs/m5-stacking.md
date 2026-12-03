# M5 stacked row: span-consistent `OH` sections (order 044, D46)

`opengrid_grid::stack` meshes one blade row without clearance by construction A of order 043:
every stream surface gets its own 2-D `OH` section under one span-consistent layout, solved
warm-started from its neighbour with spanwise-consistent controls, and the sections are stacked
into hexahedra. The port authority is order 043's `algorithm-3d.md` (§1–§9, §11, §12; the opt-in
3-D Winslow pass of §10 is not ported, D46). Order 045 makes it the product's 3-D path (spec,
CLI, Python, writers, manifest): [`m5-integration.md`](m5-integration.md).

## API

```rust
use opengrid_grid::stack::{self, StackParams, StackError};

let params = StackParams::from_spec(&mesh_spec)?; // the 3-D spec form, or StackParams::default()
let plan = stack::plan(spec, &params)?; // Err(FirstLayer) | Err(Folded) before any 3-D coordinate
// plan.counts: cells and points predicted before any coordinate (§9)
let mesh = match stack::build(&plan) {
    Err(StackError::Infeasible(refusal)) => {
        // `openfoam` sliver refusal: rebuild until a spanwise count passes
        let confirmed = stack::confirm(&plan, *refusal);
        return Err(StackError::Infeasible(Box::new(confirmed)));
    }
    other => other?, // Err(Folded): a span solve that did not untangle
};
// mesh.points [k * points_2d + p], mesh.cells (VTK hexahedra), mesh.patches (7, fixed order)
```

Every 2-D solve of the stack (probe, end section, span) that ends `UntangleFailed` refuses it
(`StackError::Folded`): the solve, η, the minimum scaled Jacobian before and after untangling and
the worst folded passage cell. No spacing is recommended, since none is confirmed. Every span's ring
is marched under the `OH` ring bridge (order 047, `docs/m3-oh-template.md`), whose change is
continuous in the geometry so neighbouring spans keep neighbouring rings; under order 028's march
(`StackParams::ring_bridge` false) LSRR S1 S-foam-3d at 1.5625 still folds at its mid-span probe,
which is what the folded-section test uses.

- `stack::stream`: the stream-surface family (`r = root + η (tip − root)`, root = hub + hub gap,
  tip = shroud − tip gap), the conformal plane `s = z0 + r_ref (m′ − m′0)`, `t = r_ref θ` and its
  inverse, the blade section on a surface by Newton on the span parameter (the spec surface
  extrapolated to ±0.05 in span, `BladeSurface::evaluate_extended`), evaluated analytically at
  every wall node (`WallCurve`).
- `stack::layout`: the span-consistent envelope layout (`RowLayout`): feet continued outward from
  mid-span, one β per crossing pair by minimax over the five probe spans, counts as the largest
  over the probes, corners and wall fractions at 17 control spans, interpolated in η
  (`fixed_at(η)` gives the `conventional::FixedLayout` a span is planned under).
- `stack::feasibility`: OpenFOAM's `cellDeterminant` of prisms and hexahedra (exact: equal to
  opengrid-quality's on the stacked cells), the first-layer bounds of §6 and the per-layer
  sliver test.
- `stack::mesh`: the layout's fixed 2-D numbering (`assemble::section_mesh`'s), the stacked
  points with every `periodic2` node the exact rotation of its `periodic1` mate, VTK hexahedra
  oriented positive, patches `inlet`, `outlet` (patch), `blade`, `hub`, `shroud` (wall),
  `periodic1`/`periodic2` (cyclic, ±2π/N about +z, `matchTolerance` 1e-6).
- The 2-D kernels gained what a span needs (`plan_*_with` under a `FixedLayout`,
  `solve_grid_warm` with a shared `PicardCache` and imposed `C2State`); the 2-D path is unchanged
  (the development set and the golden file are bit-for-bit the same).

Defaults are `algorithm-3d.md` §12, with the warm tolerance at 1e-6 c_ref and the two choices
below.

## Single-pass planning

Each control span's section, wall, corner frame and curvature marks are computed once; a change of
the first layer (the `openfoam` rounds of §6) re-plans only the probe rings and passage counts
(the wall plan depends on the first layer only through cusps, which no development-set row has).
LSRR S1 S-foam-3d at factor 1: the layout costs 0.45 s over four plans (order 043: 9.1 s); the
whole plan 12.4 s, of which 5.9 s are the probe C2 solves and 6.0 s the end-section solves and
blade pre-pass of the first-layer rounds. The probe solves stop at the warm tolerance: their C2
terms are fixed by the first 60 feedback steps, which no convergence test can cut short, so the
terms (and the mesh) are bit-for-bit those of a 1e-11 solve.

## Curvature tolerance and the f³ ladder

`FidelityScaling::Scaled` (default): `δ = δ₁ / f²` up to `2 δ₁` = min(0.1 mm, 0.1 % chord), with
`δ₁ = wall_fidelity_tolerance(c_ref)`. The curvature-limited spacing `√(4Rδ)` then scales as `1/f`
until the marks' chord sagitta `δ/2` reaches half the fidelity screen. Relaxing past the screen
(`4 δ₁` at f = ½) folds LSRR S1's coarse LE arc: 5 SU2-distorted hexahedra (S-su2) and 2 face
tets with 6 concave cells (S-foam) beside the hole's LE edge. `Fixed` keeps `δ₁` (order 043).

Counts against f³ (0.5 / 0.71 relative to factor 1): LSRR S1 S-su2 +1.5 / −2.6 %, S-foam
+14.1 / −1.0 %; Rotor 37 S-su2 −2.6 / −2.4 %, S-foam +4.3 / +0.3 %; every mesh passes its profile.
LSRR S1 S-foam's remaining excess at ½ is integer granularity, not the curvature floor: its ring
has 11 layers against 20 (the first layer is a fixed +1 and ⌈9.2⌉ = 10), and `n_lo`, `n_in`,
`n_out` ≈ 10 each round up by 3–5 %.

## Endwall marks (order 055)

The hub and casing are polylines (linear between the case's breakpoints), so a face that straddles
a breakpoint sags off the endwall by about `|Δ(dr/dz)| h / 4` for a face `h` long, centred on it.
At the coarse inlet and outlet spacing this broke QT-6: the Stage 35 rotor's 8.2° casing and 9.0°
hub breaks at z = 0, inside the inlet extension, gave 64.6 and 68.2 µm against 56 µm, in the M5 row
as in the gap row.

- Every span section carries its meridian's breaks (`MeridianBreak`: its planar position, the sag
  per unit planar spacing at that span, and the endwalls' larger slope change there, the same at
  every span); 2-D sections carry none.
- A break is marked when an endwall's slope change would let a face of the law's inlet/outlet
  spacing sag past the fidelity screen min(0.1 mm, 0.1 % chord). The decision is the row's, so
  every span marks the same breaks; a per-span decision switched between two near-hub spans and
  sheared the columns between them (85.9° non-orthogonality on Rotor 37).
- A marked break holds each span's sag across it to the curvature tolerance `δ`. The extension's
  rows (Coons, station to hole-side column) map the break to law distances `[near, near · length /
  near_min]`, each row's spacing scaled by its length, so marks one spacing apart keep the law
  under `h_b t / near`, `h_b = δ / sag_per_spacing`; `law_pieces` grades away at the law's growth.
  Counts (the probe spans include both endwalls) and nodes use the same law.

Effect at factor 1: only the Stage 35 rotor changes, 1,959,516 → 2,053,116 cells (S-su2-3d) and
698,930 → 746,882 (S-foam-3d), hub 39.3 and casing 41.8 µm against 56.4 and 56.1 µm, every verdict
and quality figure kept. Rotor 37's breaks stay under the screen at factor 1 (its 7.2° hub break:
55.1 µm against 55.6 µm at the cap; the built row has 24.8 µm), so Rotor 37 is bit-identical; at
factor ½ its hub break is marked (221,650 → 230,010 cells; hub 87.3 → 45.2 µm), which re-sealed
`stack-golden.json`. Rows whose endwalls are straight (LSRR, BabyJet-T1) never reach the marks.

## The per-layer sliver test (`openfoam`)

After the per-span solves and before the mesh is returned, `build` evaluates every hexahedron's
`cellDeterminant` with OpenFOAM's coupling (hub, shroud, station and blade faces uncoupled). A
failure refuses the stack with the worst cell and a spanwise spacing estimated on the failed cells
(their spanwise extrusions scaled to 1.2× the requirement); `stack::confirm` re-plans and rebuilds
up to three times until a rebuild passes (the `confirm` stage, skipped when the spec's
`row.confirm_refusal` is off, when the refusal names its estimate as unconfirmed):

> 3-D D32: 29 cells in 3 spanwise layers fall below the openfoam determinant 1e-3 (worst 6.654e-4,
> Passage { i: 93, j: 70 } of layer 14: in-plane edge 4.06e-5 m under a 4.49e-4 m layer …) with
> 84 spans at most 4.71e-4 m apart and LE/TE spacing 2.36e-5 m; 120 spans (spanwise spacing at
> most 2.877e-4 m) pass, or a coarser LE/TE spacing thickening the rows it seeds

(BabyJet-T1 S-foam-3d at factor 1; the 120-span stack audits at a minimum of 0.00109.) The test
runs on the solved spans because the slivers are cells of particular spans (η ≈ 0.06–0.07 here)
that no probe section contains: a plan-time test on the five probe solves estimated 0.0018 there.
No LE/TE number is given: a 13 % coarser LE/TE spacing left the TE row at 40.9 µm (the row
follows the integer layout), while doubling it passes (0.00114).

## Determinism and golden hashes

Release builds reproduced order 043's factor-0.5 reference arrays bit for bit (order 044), and
repeats are bitwise identical. Every angle goes through `opengrid_geom::sin_cos`, one non-inlined
function compiled at `opt-level = 3` in every profile, so the fused `sincos` gives the same bits in
debug and release builds. `tests/fixtures/stack-golden.json` holds, for LSRR S1 and Rotor 37 at
factor 0.5 in both configurations, the semantic hash (coordinates at 1e-12 chord, AR-8), the counts
and the raw SHA-256 of the points' bits on the writing platform; `just test` checks them through
the product path in place of order 044's parity tests.
