# M3 `OH` template — Rust port of the order-028 kernels (order 029)

The conventional O-H template chosen in order 028 (D35: `facing` corners, ring rule R3 with wedge
flattening and the throat check, C2 controls frozen after 60 Picard steps, fixed stations) as a
self-contained library in `opengrid-grid`. Authority:
`results/_spikes/opengrid/028-oh-design-spike/algorithm.md` and its spike sources.

Since order 030 it is OpenGrid's only section template, on every product path (spec version 2,
CLI, Python, manifest, writers, development set): see `m3-oh-template.md`. Order 030 changed the
API below: intake goes through `resolve(&SectionSource, &MeshSpec)` (the law from the spec's
absolute spacings, `stations_clear_of_blade` instead of `annular_stations`); `build` is split into
the staged `plan_wall`, `plan_ring`, `plan_counts`, `initial_grid` and `solve_grid`; D32 is judged
on the wall nodes as built; the corner grading of `m3-oh-template.md` is the default
(`OhParams::corner_grading`). The parity evidence below is order 029's; the spike-parity tests were
replaced by the development-set golden hashes.

## Layout

Generic, template-independent kernels:

| module | content |
|---|---|
| `planar` | 2-D vector helpers, cumulative arclength, pairwise sum, `linspace`, `interp`, quad SCJ, closed-polyline crossing and gap |
| `spacing_law` | piecewise-linear law `h = min(cap, min_L(h_L + (g−1)|s−s_L|))`, hidden-mark removal, exact count and inversion, 1-D segment helpers (§4.1) |
| `elliptic` | Winslow/Thomas–Middlecoff Picard solve on a structured array with inactive, fixed, free and sliding nodes, periodic translation wrap, prescribed controls and a feedback hook (§8.1–8.2) |

Template code, `conventional/`: `section` (intake and conventions, §0, §2.4), `wall` (CCW loop,
landmarks, evaluation), `corners` (§3), `wall_nodes` (§4), `ring` (§5), `passage` (§6–7),
`controls` (§8.3–8.4) and `mod.rs` (`build`).

## API

```rust
use opengrid_grid::conventional::{build, OhParams, OhSection, SpacingLaw};

let section = OhSection::from_synthetic(&case, ANALYTIC_SAMPLES_PER_SIDE)?;   // or
let section = OhSection::from_canonical(&canonical, pitch, inlet, outlet)?;   // stored rows
let law = SpacingLaw::relative(section.chord_m(), factor);                    // D30
let grid = build(&section, &law, &OhParams::default())?;                       // OhGrid
```

- Intake: `from_canonical` takes `BladeRowSpec::canonical_section` output (stored order pressure TE
  → LE → suction TE; a TE gap ≤ 1e-12 chord is closed); `annular_pitch` (2π r_ref / blades) and
  `annular_stations` (declared stations moved to ≥ ½ axial chord from the blade) apply the order-028
  rules. `from_synthetic` samples the authority at `u = k/16384` and keeps the formula, so wall
  nodes are evaluated on the curve.
- `OhParams` defaults are the chosen variant. `profile: OpenFoam` enables the D32 refusal;
  `first_layer: D32Margin(1.25)` is S-foam; `ring_outer_layer_m` replaces the R3 target and cap so
  the throat check is the only guard.
- `OhGrid`: the law as used, hole corners (with the legacy/channel positions and each pair's β and
  score), wall nodes, ring plan and ring `R[k][l]`, throat check, the count prediction (made before
  any passage coordinate) and the built counts (equal, or `OhError::Invariant`), the TFI array and
  prescribed distributions, the final passage array `(I+1)×(J+1)` (NaN inside the hole), the solve
  report (iterations, termination, untangle steps, backtracks, step history and its SHA-256, LU
  factorizations and refinement sweeps, largest linear-solve residual) and per-stage wall times.
- `OhError`: `D32Infeasible` (planned spacing, bound, smallest first layer and wall interval count
  that pass), `ThroatClearance` (ring gap, clearance, planned and largest admissible thickness),
  `StationInsideRing`, `InvalidSection`, `InvalidLaw`, `Invariant`, `Solver`. `untangle_failed` and
  `positivity_limited` are terminations in the report, never forced.

## Numerical policy

- Every formula and its operation order follow the spike, so the algebraic stages agree with it to
  roundoff: plain `sqrt(x²+y²)` norms, sequential cumulative sums, pairwise array sums, libm
  transcendentals. `planar::interp` evaluates `slope (x − x_j) + f_j` as one `mul_add`; numpy's C
  `interp` is contracted to the same FMA by clang on arm64, and `mul_add` rounds once on every
  target.
- Linear systems: faer sparse LU (COLAMD, partial pivoting) with the symbolic factorization computed
  once per grid, `Par::Seq`. A later Picard system reuses the last numeric factorization with
  iterative refinement from the current iterate while each sweep cuts the residual at least 4× and
  the relative residual reaches 2e-14 (a fresh factorization gives 5e-15–9e-15); otherwise the
  values are refactored. Every accepted solve satisfies ‖b − Ax‖∞/‖b‖∞ ≤ 1e-12 or the solve fails.
  The tight target keeps step noise well below the 1e-11 c stopping margin.
- Determinism: single thread, fixed orderings; two builds are bitwise identical.

## Evidence (order 029)

Parity with the order-028 reference arrays (`tests/fixtures/order-028-reference`, S-su2, factor 1):

| section | wall nodes | hole corners | ring | TFI passage | final passage / chord | Picard steps |
|---|---|---|---|---|---|---|
| syn-finite | 1.9e-15 m | 1.9e-15 m | 1.9e-15 m | 1.9e-15 m | 2.4e-14 | 78 = 78 |
| ls89 | 0 | 0 | 0 | 0 | 1.2e-13 | 78 = 78 |
| r37-tip | 2.9e-17 m | 2.8e-17 m | 3.2e-17 m | 4.0e-16 m | 3.5e-14 | 74 = 74 |
| bj-hub | 4.2e-17 m | 5.5e-17 m | 6.9e-17 m | 1.3e-16 m | 1.7e-14 | 79 = 79 |

Tolerances 1e-9 m (algebraic) and 1e-8 c (final); every termination `converged`, 0 untangle steps,
0 backtracks, counts identical. Residual causes: the r37-tip/bj-hub pitch uses the production mean
radius (sequential sum; numpy's is pairwise, τ differs by 3.5e-17/2.2e-16 m); the syn-finite loop
differs by 1.4e-17 m because `SyntheticCascade` evaluates x³, x⁴ with `powi` (numpy uses `pow`).
syn-sharp and the frozen s35r-tip notch section are bitwise identical to the spike runs through
the TFI (wall-node, ring and passage SHA-256).

Analytic solver tests (`tests/elliptic_analytic.rs`): a Cartesian grid stays Cartesian (2e-15 m);
a conformal polar sector converges at observed order 1.997 / 1.999 (n = 16, 32, 64); the periodic
channel with a hole converges with zero periodic mismatch and every cell positive; a folded start
(SCJ −0.998) untangles in one step; sliding stations keep x exactly and y_ξ = 0; the C2 feedback
holds the prescribed first spacing within 0.04 %. Ring tests (`tests/conventional_ring.rs`):
circle layers concentric to 4e-17 m, square-plate corner fans positive (min SCJ 0.58), the
re-entrant wedge at its bound SCJ sin 4.05° = 0.0707, and the forced bj-hub ring failing closed with
the admissible thickness 4.6925 mm. D32 (`tests/conventional_d32.rs`) reproduces the order-028
refusal (first layer ≥ 15.05 µm or ≥ 266 wall intervals).

Speed (`tests/conventional_speed.rs`, release, one thread): 0.16–0.52 s per reference section at
factor 1; syn-finite factor 2 (62,430 cells, 84 Picard steps) 2.3 s, budget 5 s.
