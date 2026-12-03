# DS-2 row intake: a sealed `BladeRowSpec` from opencad's extracted row geometry

Order 056 (M6, DS-2 part 1), the 3-D counterpart of the planar-loop intake
([`m4-planar-loop.md`](m4-planar-loop.md), D43). DS-2's adapter meshes every opencad blade row,
single rotors and stage rows alike (D51), from the pipeline's own geometry:
`opencad.sim.su2.rotor_geometry`. Until now OpenGrid built a `BladeRowSpec` only through the
per-case extractors of `opengrid.cad`, which read each design's source files. `opengrid.intake`
builds it from `rotor_geometry`'s output, with no case constants.

## The API

```python
from opengrid.intake import RowIntake, RowIntakeError, row_spec_from_geometry, read_rotor_geometry, intake_fixture

intake = row_spec_from_geometry(
    rg,                        # rotor_geometry's output (its Flowpath, or a mapping with hub_z, hub_r, case_z, case_r), mm
    name="rotor-37-rotor",
    stations_mm=(z_in, z_out), # the row's inlet and outlet planes (a stage row: its station planes)
    rotating=True,
    sources=[{"path": ..., "sha256": ..., "role": ...}],  # the placed bodies rotor_geometry read
    deflection_mm=0.005,       # the tessellation's chordal deflection (blade_deflection_mm)
    extraction={...},          # the call, kept in the record
    hub_leak_mm=(leak["z_mm"], leak["gap_mm"]),           # su2.hub_leakage with the row's geometry, or None
)
intake.spec          # the sealed BladeRowSpec (dict); intake.spec_json is what mesh_row reads
intake.record        # the authority and provenance record, sealed by its own SHA-256 (record_sha256)
intake.hub_rotating_m, intake.hub_leak_m   # the case positions for mesh_row(hub_rotating=…, hub_leak=…)
intake.to_assembly(mesh.points)            # mesh points back in the extraction's assembly frame
```

`read_rotor_geometry(directory)` loads a frozen output (`tests/fixtures/opencad-rows/<row>/`) as
that mapping, with the call, stations, leak and sources; `intake_fixture(directory)` runs the
intake on it. Refusals raise `RowIntakeError(reason, message)`; `reason` is one of `frame`,
`flowpath`, `clearance`, `fractions`, `end-extrapolation`, `blade-count`, `stations`,
`provenance`, `extraction`, `section-shape`, `section-surface`, `section-open`, `section-edges`,
`section-simple`, `regularization` and `spec` (the seal's own audit).

## The authority

The spec's provenance names the kind, `opencad-extracted-row/1`: `branch_id`
`opencad-rotor-geometry`, `extractor_version` `opengrid-row-intake-1`, the placed bodies (and, from
a fixture, its files) as sources, and an `authority` statement of the frame, the span map, the edge
kinds, the cleaning and every bridge with its deviation. The record (`opengrid-row-intake-record/1`)
holds the same in structure: the extraction call, the frame, the flow path, the clearance, the
stations, the positions, the span map, the regularization (criteria, sections, windows, largest
deviation), the validation values and one entry per cut (points, projection, cleaning, edges,
chord, side defects and bridges, fidelity both ways). It carries the spec's semantic hash and is
sealed by the SHA-256 of its canonical JSON.

## The rules

1. **Frame.** The stacked-row mesher reads a spec whose axis is +z through the origin; Rust's
   `Axis::frame` takes the radial reference x (y for an axis near x). The intake stores the row in
   that canonical frame, θ = θ_opencad + atan2(u·e₂, u·e₁) exactly, so the spec is the assembly
   frame whenever the extraction's axis is +z through the origin (Rotor 37, Stage 35: opencad's
   `u` is +y there, the offset π/2). The record keeps origin, axis, u, v, e₁, e₂ and the offset.
2. **Chart.** Each cut is projected radially onto its stream surface, the flow path's
   r = (h + hub gap) + η ((c − tip gap) − (h + hub gap)), the family the mesher builds from the
   spec, and mapped to that surface's conformal plane (s = r_ref m′, t = r_ref θ). The projection
   is refused beyond QT-6's screen min(0.1 mm, 0.1 % chord): cut points are linear interpolations
   along facet edges and sit up to 27 µm off the piecewise-linear family on Stage 35.
3. **Cleaning.** Vertices within 1 % of the deflection merge; a vertex turning back over 90° within
   half the deflection of its neighbours' chord is a tessellation spike (the cut crossing slivers
   at a sharp edge, up to 180° in µm) and goes. A real corner moves by at most its short arm.
4. **Edges.** D43's `planar-loop-edges/1`, the Rust rule. Rotor 37 is round/round; Stage 35 has a
   sharp LE and a sharp TE (at a fishtail, the sharp vertex is the TE edge where the two faces
   meet, upstream of the hairpin tips). A blunt TE whose closure is under half the deflection is
   below the cut's resolution (seven stator cuts, 0.1–1.5 µm) and is closed at its midpoint.
5. **Regularization, `polyline-folds/1` (D36 on cut polylines).** On each side, from the LE to
   the TE, with s along the LE→TE chord:
   - a **fold**: a vertex behind the side's running maximum of s, or beyond the minimum still to
     come, by more than half the deflection;
   - a **kink**: D36's 2° between the tangent and the ±0.25 %-chord secant. On a polyline the
     tangent is the secant over half that window (symmetric in arclength, so a smooth curve's
     vertices give its tangent), measured on the side simplified at half the deflection (below the
     cut's resolution the direction is noise), where the whole secant fits, and outside a round
     edge's window (its facets turn up to 30°);
   - the test starts at the side's minimum of s; on a round TE it stops at the side's maximum
     (the cap beyond is the edge rule's).

   Each run of defects is bridged on the dense side by a C1 graph over the chord: a base curve
   plus D36's least-squares envelope through the window's vertices. Between two strand points the
   base is the cubic Hermite of their tangents; so is a window ending at the TE while the last half
   window before it is clean strand, with the strand's own TE tangent (the corner keeps its wedge:
   with a free end slope the stator's root wedge opened from 40° to 63° and folded the hub-gap
   footprint). Where the side passes the TE station, D36's convex cut-back with TE tangent 2d − m
   and no fit; otherwise that parabola with the fit faded over the window's last 5 %. Windows widen
   until the bridge secant is within D36's 10° of the strand; the bridged side is re-tested for up
   to four rounds.
6. **Canonical form.** Each side is simplified at half the deflection (Douglas–Peucker), resampled
   at 513 cosine-clustered points by arclength and mapped back onto its stream surface: TE → side A
   (lower θ) → LE → side B → TE, common u, LE at u = 0.5, `sampled_cubic_loft`.
7. **Spans.** The cuts are stored at v = (η − η₀)/(η_n − η₀): no geometry is synthesized, and the
   mesher's extended evaluation reaches the root and tip surfaces. More than its 0.045 Newton range
   is refused (`end-extrapolation`); Rotor 37's stepped tip cut (η 0.9904) needs 0.0097.
8. **Validation before sealing.** The frame orthonormal and right-handed; the flow path strictly
   axial with positive radii and the hub plus its gap below the casing less its gap; one gap at
   most; fractions strictly increasing in [0, 1]; each cut finite, closed (the closing segment no
   longer than every other) and on its stream surface; D43's edges; the bridged side free of folds
   and kinks; the canonical section simple; the end extrapolation; the casing at least the tip gap
   above the tip cut and the hub at least the hub gap below the root cut. Then `opengrid.cad`'s
   section audit, the Rust seal and the schema validation.

## Fixtures

`tests/fixtures/opencad-rows/{rotor-37-rotor,stage-35-rotor,stage-35-stator}/` freeze
`rotor_geometry`'s output for Rotor 37 (`rotorRans`) and both Stage 35 rows (`stageRans`), frozen
read-only by `results/_spikes/opengrid/056-ds2-row-intake/scripts/freeze_rotor_geometry.py`, which
reproduces `su2.run`'s geometry preamble: `geometry.json` (the call, stations, leak and every scalar
and small array, exact float reprs), `sections-zrt.npy` (26 sections, (z mm, r mm, θ rad)) and
`provenance.json` (SHA-256 of the placed bodies, their catalog sources and parts inputs, the
assembly handoff STEP where it exists, the contract, placements, domains and the opencad sources;
value hashes). Two freezes are byte-identical.

## Results (order 056)

| row | edges | regularized cuts | largest deviation | raw → section elsewhere | on-surface projection |
|---|---|---|---|---|---|
| Rotor 37 | round/round | none | – | ≤ 2.5 µm | ≤ 5.0 µm |
| Stage 35 rotor | sharp/sharp | η 0.96, 0.9942 (fishtail, cut back) | 0.385 mm (D36: 0.396) | ≤ 4.1 µm | ≤ 27.2 µm |
| Stage 35 stator | sharp, 7 µm-blunt TEs closed | 15 (hub, mid-span, tip pleats) | 0.0705 mm (D36: 0.075) | ≤ 3.4 µm | ≤ 10.4 µm |

Against the per-case authorities, cut by their own stream surfaces at the 49 audit spans: Rotor 37
10.4 µm both ways, Stage 35 rotor 40.6 µm (14.8 µm outside the authority's D36 zones), stator
79.7 µm (7.8 µm outside); no span over 0.1 mm. The flow paths differ by 13.0 / 7.4 µm (Rotor 37
hub / casing) and 22.5 / 20.5 µm on Stage 35, at the table's sharp z = 0 break, which the 241-point
sampled flow path splits between two samples.

**Endwall marks (D56).** The split break changes the decision: for Stage 35 the per-break trigger
falls from 71.0 µm to 39.4 µm (screen 55.8 µm), so the intake's rotor is unmarked where the
authority is marked, and at the legacy spacing (2 mm extension) Rotor 37 and the stator flip the
same way. The intake's endwalls stay inside QT-6 at the M6 development-set spacing (Stage 35 rotor
48.2 / 48.1 µm against 56.4 / 56.1 µm); at the legacy spacing its shroud reaches 57.7 µm against
56.1 µm, two half-breaks 0.56 mm apart sagging together within one extension cell, which the
per-break trigger does not see.
