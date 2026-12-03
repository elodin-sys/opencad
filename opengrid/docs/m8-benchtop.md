# M8 benchtop: plate rows, square edges, plate tips and the full annulus (order 072; D73, D77)

M8 meshes the two benchtop machines, BabyJet (rotor | stator) and BabyJet-T1 (nozzle | rotor |
supports), from their stated dimensions, as rows and as the full annulus in one OpenFOAM region
(FR-2, FR-10, FR-13, GUIDE §6.3, §6.10). The constructions are order 067's
(`results/_spikes/opengrid/067-m8-benchtop-design-spike/algorithm-benchtop.md`, cited below as
067 §n), the reference for every number below; order 072 ported them as code defaults (no
`OPENGRID_067_*` switch remains) and added the streaming machine writer, the AMI pair record and
D77's outlet break columns. 067's reference arrays (`reference/index.json`, `9fde022a…7ea11b`)
reproduce at f0.5 except where 068's row fixes (D72) or this port's QT-6 search move a row (below).

## Rows from stated dimensions: `plate/1` (`opengrid.cad`)

`plate_row_spec(PlateRow)` builds a sealed `BladeRowSpec` from a plate's stated dimensions: the
rectangle loop of axial depth d and tangential thickness t, each section the same (y, z) at its own
radius (radii from the design's millimetre values, rounded to 12 decimals in metres), linear u, and
corner anchors (067 §2.1): the extreme corner along the axis, the lower-θ corner on a tie. A strut
or support row is `plate/1` with d along the axis and t the tangential thickness (067 §4).

**Span rule.** `plate_span_count` evaluates the loft exactly as `BladeSurface::cubic` does
(`plate_loft_error_m`, 801 samples per span interval) and stores the fewest of 9 / 17 / 33 / 65 /
129 spans whose modeled error is under 0.25 µm. BabyJet's rotor (45° stagger) takes 129, its stator
and T1's supports 65. T1's nozzle is 067's Candidate-A formula (`_babyjet_t1_nozzle_evaluator`).
The cases are `cases/babyjet/{rotor,stator}.json` and `cases/babyjet-t1/{nozzle,supports}.json`;
every field but `provenance` equals 067's sealed specs bit for bit.

## Square edges in the O-block

- **Anchors at corners** (067 §2.1): a square LE or TE is anchored at a corner, so the BladeRowSpec
  anchor rule holds for any stagger and the probe solves stay fast.
- **E3** (067 §2.2, `layout.rs`, `corners.rs`, `FixedLayout::corner_sharp`): a control's hole
  corner within 1e-12 of the loop length of a sharp wall vertex is attached to it by the vertex's
  rank; at a span whose bracketing controls attach the same corner to the same rank, the corner is
  placed on the vertex instead of at its interpolated fraction. Computed for every control.
- **Blunt-TE wakes** (067 §3): the OH passage's rows between the TE hole corners are the wake
  block; no separate block is built.

## Span cap (067 §3)

Under `openfoam`, when the sliver test fails and thinner layers help, `stack::build_capped(plan,
cap)` re-plans and rebuilds at the refusal's passing span spacing (the `remedy` rounds that
`stack::confirm` shares) and records it: `StackPlan`, `RowMesh`, `StackRecord` and `PlanSummary`
carry `span_cap: SpanCap`, omitted when unused. The spec's `confirm_refusal` (default on) selects
it; off, the row refuses with the estimate as before. When the refusal says thinner layers do not
help, the cap does not apply.

## Clearance footprints (067 §5, `stack/gap.rs`)

- **E1, balanced ends** (default): the narrower butterfly end widens one node at a time about its
  landmarks, on the side with the shorter wall arclength beyond them, so a round edge's end stays
  centred. `gap::EqualEnds { Balanced, Parity }` on `InnerRing` and `StackParams.ends`; every
  butterfly records `ends` and `parity_ends_differ`.
- **Parity-ends fallback** (`opengrid_quality::retry_parity_ends`): E1 loses LSRR R1 at f0.5 (its
  round edges move the chosen candidate from 8 layers to 4; both profiles FAIL, where the parity
  rule passes). A row whose audit fails while its footprint's balanced and parity ends differ is
  re-planned with `ends: Parity`, built and audited, and the rebuild stands when it does not fail
  (stage `parity_ends`). Called after `audit_row_mesh` in every row path: the CLI's `run_row`
  (mesh, repeat, development sets, bench), the machine's `build_row`, Python's row mesh and the
  clearance golden's regeneration.
- **E4, square ends**: an edge landmark on a wall corner of at least `SQUARE_CORNER_DEG` (60°),
  joined by a straight run (`STRAIGHT_RUN_DEG`, 1°) of at most `SQUARE_FACE_SHARE` (15 %) of the
  loop to another such corner, is a square edge; the end spans both corners.
- **E5, the rectangle core**: when all four footprint corners are such wall corners, each core
  corner sits at the median side inset from both faces (the miter) and every side's core node at
  its wall node's arclength share.
- **E8, thin single-layer footprints**: when no v4 candidate passes its planned prisms at the
  row's span cap, single-layer rings at insets 0.10, 0.07 and 0.05 join the test, best planar
  weight first. Every row whose v4 choice passes is unchanged by construction.
- **E6, the gap-layer cap**: only when neither set passes, the best-weight candidate that passes
  with the gap layers capped at 0.75 / 0.5 / 0.35 / 0.25 of the span cap
  (`FootprintChoice.gap_cap_m`, omitted when unused).

Retired and not ported: E5c, E7, E9, E10 / E10b (067 §5.5).

## QT-6: the bracketed 1-D search (`stack/audit.rs`)

When a wall node's projection is still above `RECHECK_NODE_M` (0.25 µm) after the neighbour
rechecks, or a blade face's above `RECHECK_FRACTION` × its chordal threshold, the audit searches
u on the foot's stream surface: `BRACKET_SAMPLES` (64) intervals over ±`BRACKET_U` (0.01),
`GOLDEN_STEPS` (60) golden-section steps, a Gauss–Newton polish. The foot is replaced only when the
new one is nearer; every projection below the triggers is unchanged. T1's nozzle, whose Newton
projection stalled at Candidate-A's slope break (067's open question 6, QT-6 FAIL at every level),
passes at every level (node 0.13 µm at f1).

## D77: outlet break columns (`conventional/passage.rs`, `conventional/mod.rs`)

BabyJet's rotor hub ramps between slope breaks at z 25 and 35 mm, inside the outlet block. The
outlet law marks each break with dense spacing, and at f1.5625 that leaves a fourfold in-plane edge
jump in the first hub layers about 3 mm upstream of the z 25 break: 71 skewness notes, max 3.125
(this tree reproduces 067's numbers). Moving the ramp to z 32…42 removes them, so the ramp inside
the outlet block is the cause.

`row.outlet_break_columns` (MeshSpec, off by default) puts a grid column on each such break
instead of marking it:

1. `outlet_break_columns` keeps the breaks the outlet law would mark that lie past the block's
   hole-side column and before the station; no spacing mark is placed for them at any span.
2. `break_pin_weight` is 1 on the endwall whose polyline turns at the break's z and falls linearly
   to 0 at `BREAK_PIN_SPAN` (0.1 of the span) from it; `OhSection.span_eta` carries the span.
3. `solve_grid_warm` solves the passage freely, then `pin_break_columns` moves the outlet column
   nearest each break toward it by its weight, along x only, and a second solve
   (`feedback_steps: 0`) holds the moved columns fixed (`solver_grid(.., held)`).

Dropping the marks without a column also clears the notes, but the break then lies inside hub
faces and the chordal fidelity falls to 23.0 µm against its 24.4 µm threshold at f1.5625.
Holding the column at the endwall alone, without the fade, sheared the first layer (1,271
impossible cells, a 0.51 mm endwall first-layer bound, then the span cap); the fade removes that.
The lever is off by default so 067's reference rows stay bit-identical; `cases/devset-benchtop.toml`
turns it on for both BabyJet rows.

| BabyJet rotor, adapter law | cells | skew max | notes | chordal (µm, threshold) | native |
|---|---|---|---|---|---|
| f1.5625 marks (067's construction) | 2,186,900 | 3.125 | 71 | 15.2 (24.5) | — |
| f1.5625 break columns | 2,139,020 | 1.685 | 0 | 5.8 (24.4) | `Mesh OK` |
| f1.25 break columns | 1,097,288 | 1.853 | 0 | 9.0 (24.4) | `Mesh OK` |
| f1 break columns | 557,404 | 1.770 | 0 | 13.3 (24.4) | `Mesh OK` |

The hub line is unchanged: the column moves only along x, the endwall polyline's nodes stay on it,
and the built walls are within 0.16 µm of `rotor.step` (`wall_cad.py`, f1.5625).

## Full annulus (067 §7, order 065's composition)

Rows at explicit stations, station nodes snapped to the plane, `replicate` merging periodic faces by
index (the full annulus drops both periodic patches), one OpenFOAM region with every row-to-row
interface a disconnected pair typed `cyclicAMI` (`neighbourPatch`, `transform noOrdering`), and a
cell zone per rotating row. No `createPatch` step. AMI coverage stays a gate (`ami_coverage`).

`MachineRecord::ami_pairs` lists every pair for DS-4's `openfoam_sliding` checks (`AmiPair`):
station and z, both patches, coplanarity, both radial extents and their difference, the two-sided
weight-sum ranges, the area relative difference and `covered`.

## Streaming machine writer (`opengrid-io`, `opengrid-quality::machine`)

`OpenfoamRegionStream` (`create`, `push_zone`, `finish`) spools each zone's points, faces, owners,
neighbours, boundary-patch faces and cell-zone ranges to scratch files beside the output and then
concatenates them in the in-memory writer's order; `write_boundary` and `write_cell_zones` are
shared by both paths. `MachineOptions::stream` (`None`: automatic above `STREAM_ABOVE_CELLS`, 8 M
composed cells) runs each zone as replicate → audit → push → drop, and `region_summary` aggregates
the composed audit per zone. `MachineRecord.streamed` records the path. CLI `mesh-machine --stream
auto|always|never`; Python's `mesh_machine` takes the automatic choice.

The streamed region is byte-identical to the in-memory one (all six polyMesh files; test
`a_streamed_region_is_byte_identical_to_the_assembled_one`): BabyJet f1 1.63 GiB against
2.99 GiB peak, T1 f0.5 427 against 837 MiB.

## Development set and bench

- `cases/devset-benchtop.toml`, `just devset-benchtop` (`opengrid devset-benchtop`): the 3-D set's
  schema with `law = "metres"` (`LawUnit`, default `chord`), opencad's DS-2 adapter law, the
  `S-foam-ml` configuration, the five benchtop rows on the 1 / 1.25 / 1.5625 ladder, then both
  machines as the full annulus (`[[machine]]`: BabyJet 1 / 1.25 / 1.5625, BabyJet-T1 1 / 1.25).
  `DevsetMachines` takes its rows from the same file (`DevsetMachines::spec`).
- Bench fixture `babyjet-t1-annulus-f0.50` (kind `machine`, 1,630,900 cells, budget 81.5 s).

## Evidence (order 072's release binary; shared machine, indicative timings)

| machine | f | cells | verdict | native | skew max (notes) | AMI weight min | wall | peak RSS |
|---|---|---|---|---|---|---|---|---|
| BabyJet | 1 | 6,014,532 | PASS_WITH_NOTES | `Mesh OK` | 1.770 (0) | 0.9789 | 38 s | 3.0 GiB |
| BabyJet | 1.25 | 11,699,310 | PASS_WITH_NOTES | `Mesh OK` | 1.853 (0) | 0.9837 | 66 s | 3.6 GiB |
| BabyJet | 1.5625 | 22,924,032 | PASS_WITH_NOTES | `Mesh OK` | 1.685 (0) | 0.9861 | 116 s | 5.8 GiB |
| BabyJet-T1 | 0.5 | 1,630,900 | FAIL (supports QT-6, as 067) | `Mesh OK` | 1.512 (0) | 0.9545 | 9 s | 0.85 GiB |
| BabyJet-T1 | 1 | 11,051,252 | PASS_WITH_NOTES | `Mesh OK` | 1.919 (0) | 0.9748 | 47 s | 2.5 GiB |
| BabyJet-T1 | 1.25 | 19,602,828 | PASS_WITH_NOTES | `Mesh OK` | 1.906 (0) | 0.9800 | 84 s | 5.2 GiB |

Every AMI weight sum, both sides and both checkers (`ami_pairs` and `checkMesh`), is within
[0.95, 1.05]. Every benchtop row at every level is natively `Mesh OK` in at most 39.5 s (NFR-3's
60 s); f1 repeats are bitwise identical. The built walls of the five f1.5625 rows are within
0.31 µm of the placed STEPs, and y+ equals 067's (first layers 27.5–28.6 µm on the blades).
BabyJet-T1 at f1.5625 (about 38 M cells) is above the 48 GiB native cap by order 049's law and is
listed for DS-4's Azure checks.

## Constants

| constant | value | where |
|---|---|---|
| `PLATE_LOFT_ERROR_M`, `PLATE_SPAN_COUNTS` | 0.25 µm; 9, 17, 33, 65, 129 | `opengrid.cad` |
| `SQUARE_CORNER_DEG`, `STRAIGHT_RUN_DEG`, `SQUARE_FACE_SHARE` | 60°, 1°, 0.15 | `stack/gap.rs` |
| `THIN_CHUNKY_INSETS` (E8) | 0.10, 0.07, 0.05 | `stack/gap.rs` |
| `GAP_CAP_FRACTIONS` (E6) | 0.75, 0.5, 0.35, 0.25 | `stack/gap.rs` |
| `RECHECK_NODE_M`, `RECHECK_FRACTION` | 0.25 µm, 0.25 | `stack/audit.rs` |
| `BRACKET_U`, `BRACKET_SAMPLES`, `GOLDEN_STEPS` | 0.01, 64, 60 | `stack/audit.rs` |
| `BREAK_PIN_SPAN` | 0.1 | `conventional/passage.rs` |
| `STREAM_ABOVE_CELLS` | 8,000,000 | `opengrid-quality::machine` |
