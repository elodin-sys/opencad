# M7 multirow: machines from blade rows, and the row fixes they need (order 068; D69, D72)

A machine composes M5/M6 blade rows into a stage, a common sector or a full annulus (FR-2, FR-10,
FR-11, GUIDE §6.3 step 7). The construction is order 065's
(`results/_spikes/opengrid/065-m7-multirow-design-spike/algorithm-machine.md`) with order 066's
station rule for sector ends; the row fixes are order 066's
(`results/_spikes/opengrid/066-m7-row-fixes-spike/algorithm-rows-m7.md`). Both authorities are the
reference for every number below; order 068 ported them and reproduced both spikes' reference
arrays bit for bit.

## `MachineSpec` (`opengrid_topo`, schema `schemas/MachineSpec.json`)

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

The kind follows from the rows (`MachineKind::of`): one passage per row with unequal pitches is
**pitch-changing** (SU2's mixing plane); `passages / N` equal for every row is a **sector** of
`Φ = passages 2π/N`; `passages = N` everywhere is the **full annulus**. Anything else is refused,
as is a pitch-changing machine under `openfoam` (the pinned image has no mixing plane, D4) and a row
whose case declares a clearance it does not mesh (its station patch would stop at the blade end).
Every row's profile must agree: `su2` writes SU2, `openfoam` writes OpenFOAM. Rotation and speed
come from `BladeRowSpec`; endwall splits and the hub leak from each row's `MeshSpec.row`.

`MeshSpec`'s `StationSpec::Explicit` carries two optional angles, `inlet_theta_rad` and
`outlet_theta_rad` (omitted when unset, so older specs parse and hash as before): where the
periodic line meets each station, at every span.

## Rows in a machine

- **Stations.** Row `k` meshes between `stations_m[k]` and `stations_m[k+1]` as explicit stations.
- **R3 station cap** (`OhParams::r3_station_fraction` = 0.5): the ring thickness cap is
  `min(0.25 × throat gap, 0.5 × station gap)`, the station gap being the span's clearance from the
  wall loop to the nearer station. Without it Stage 35 folds at its own 43.75 mm interface (2.2 to
  2.6 mm from the blade edges against a 4.5 mm ring); it is dormant wherever the stations lie
  farther than twice the ring (every development-set `source` station).
- **Datums** (sectors, stage `plan_machine`). Each row is planned once without station angles; its
  own station nodes are read at its probe spans and at mid-span from the span's initial grid (the
  passage places them before its solve, and fixed stations keep them, so no extra solve runs).
  - An interface datum is given, or the angle `A` in `[0, 2π)` minimizing the largest tangential
    shift `r |A + k α − θ_own|` of both rows over their probe spans (`minimal_shift_datum`: exact,
    over the intervals where no representative jumps, evaluating every interval end and every
    crossing of a rising and a falling line).
  - A machine end's datum (order 066's rule B) is given, or the midrange of its row's own angles
    at its probe spans: a far outlet's own node is extrapolated over the whole outlet block (a
    35× lever on LSRR S2 at 826.95 mm), which a fixed angle removes.
  - Every row takes, at each station, the representative `A + k α` nearest its own mid-span angle,
    so every span agrees and the periodic surface never jumps a pitch between spans. Datums are
    machine properties: a ladder pins them in the specification (the machine record lists them).
- **Clearances.** A row whose case declares a gap meshes it, so both sides of every interface span
  the endwalls.

## Replicate, snap and the copy chain

`replicate(row, p, s)` (`opengrid_grid::machine`) makes `p` copies, copy `m` rotated by `(m + s) α`
about +z with `x' = x c − y s'`, `y' = x s' + y c`, `z' = z` (`opengrid_geom::sin_cos`), so a
station plane stays bitwise planar. Periodic faces merge by index, never by geometry: copy `m`'s
periodic2 node `b` is copy `m + 1`'s periodic1 node `a` for every level and every pair `[a, b]` of
the row's numbering; the full annulus closes onto copy 0. A sector's periodic2 nodes are the exact
rotation of its periodic1 nodes by `Φ`. Numbering (AR-7): points copy-major without the periodic2
nodes, then a sector's periodic2 nodes; cells copy-major; patches in the row's order, faces
copy-major; a sector keeps periodic1 of copy 0 and periodic2 of copy `p − 1` (rotational ±Φ), the
full annulus neither. The record keeps the seam mismatch and the sector side's.

Station nodes are then snapped onto `z = z_s` exactly (≤ 3.3e-16 m moves). In a sector, row 0's
first copy is `round((A_1 − θ_out,0)/α_0)`, so its outlet arc starts at the first interface datum,
and each next row's is `round(wrap(arc − θ_in,r)/α_r)`, so its inlet arc starts where the upstream
outlet arc does (unequal blade counts share arc starts only on the `2π / lcm` lattice).

## Interfaces (stage `interface`)

Every inner station's pair is recorded: each side's faces, nodes, `max |z − z_s|`, radial extents,
area and radial levels; the radial-extent difference; area per radian of annulus (the measure of a
pitch-changing pair); and, for a sector or annulus, the arc start mismatch with its spread over the
levels and the **AMI weight sums**: each face's overlap with the other side over its own area, by
exact Sutherland–Hodgman clipping in the station plane (the crossing interpolates signed
distances, so collinear edges never divide by zero; the other side bucketed in 720 angle × 64
radius bins). The instrument conserves area (both sides' overlap totals agree to ≈1e-14).
Coverage holds when every face's sum lies in [0.945, 1.05] (`AMI_WEIGHT_BAND`, opencad's
`openfoam_sliding.ami_evidence`); the only faces off 1 are the hub and casing rings, whose chords
differ. No conformal common lattice exists on any development-set pair (order 065 §3.5), so v1
builds patch pairs only.

## Writers and names

Zone `k` of `n` takes opencad's `su2.zone_markers(k, n)` names: `inlet` (k = 1) or `mixin{k}`,
`outlet` (k = n) or `mixout{k}`, `blade{k}` (joined by `blade_tip` / `blade_root`), `hub{k}`,
`hub_static{k}`, `hub_leak{k}`, `shroud{k}`, `shroud_static{k}` (no `zone_markers` name yet),
`periodic1_{k}` / `periodic2_{k}`.

- **SU2** (`su2_multizone`). One `NZONE`/`IZONE` file written zone by zone
  (`Su2ZoneStream`: the machine holds one zone at a time), `config.cfg` with opencad
  `stage_config`'s turbomachinery block (`MARKER_MIXINGPLANE_INTERFACE` and
  `MARKER_ZONE_INTERFACE` on every `(mixout{k}, mixin{k+1})`, `MARKER_GILES`,
  `MARKER_TURBOMACHINERY` on every zone's `(inlet, outlet)`, `MARKER_PERIODIC` in zone order with
  each zone's `periodic1_k` first, which SU2 8.5's spanwise detection reads,
  `LINEAR_INTERPOLATION`, `OUTER_ITER= 0`) and `zone_k.cfg` (`ROTATING_FRAME` at the row's
  `omega_rad_s` with its still casing in `MARKER_SHROUD`, or `GRID_MOVEMENT= NONE`). A single-row
  machine writes the single-zone dry run.
- **OpenFOAM** (`openfoam_region`). One `polyMesh`; rows disconnected at their interfaces; patches
  `inlet`, `outlet`, then each zone's walls and cyclic pair, then the interface pairs as
  `cyclicAMI` with `neighbourPatch` and `transform noOrdering`; one `cellZone` per rotating row,
  named by its id (D4's MRF zone); no face zones.

## Audits

- **Rows.** Each row keeps its own audit (QT-6, its profile's gates, the exact metrics); the
  machine moves no node but the station snap.
- **Composed.** SU2: each replicated zone as composed (`audit_poly_mesh` of its poly view: its
  merged seams); a one-passage zone is its row, renumbered and snapped, so the row's audit stands
  for it (and the machine holds one audit at a time: Stage 35 at f1.5625 is about 25 M cells).
  OpenFOAM: the whole region. `cyclicAMI` faces are uncoupled boundary faces, as in checkMesh
  (`cyclicAMIPolyPatch::coupled()`), so the exact metrics use the boundary formulas there.
  - **`connected_regions`** (replacing `single_region`): cells joined through internal faces and
    ordered cyclic pairs form regions (`topology.regions`), and the `cyclicAMI` pairs must join them
    into one (`topology.interface_components`): one region per row, connected through the pairs.
    A mesh without pairs passes only as one region, as before.
  - **`ami_coverage`** (hard, polyMesh audits): every face of every `cyclicAMI` pair inside the
    band (`PolyMeshQualityReport.ami` lists each pair's sums). Stock checkMesh prints `Mesh OK`
    with sums down to 0 (order 065's unaligned control), so OpenGrid gates coverage itself. A pair
    whose faces are not quads on one axial plane is refused (`QualityError::AmiPairGeometry`).
- The machine verdict is the worst of every row's and every composed audit's.

## Row fixes (D72)

- **F1, rule A** (`stack::build`): spans whose 2-D solve ended unconverged are re-solved nearest
  the master first, warm-started from a converged neighbour (nearer the master, ties to the lower
  index), with the master's tolerance for the master; a converged re-solve replaces the span and
  adds both solves' counts, and its record says `resolved`. Rule B is the machine's end datum
  above.
- **F2.1** (`stack::audit`): a blade face whose QT-6 projection reports more than ¼ of the chordal
  threshold is projected again from each corner's foot, a wall node above 0.25 µm from its
  neighbour's and its previous span's foot; a start 0.1 % closer replaces the first foot.
- **F2.2** (stage `plan_3d_span_fidelity`): every layer's wall-node lines must bow off their
  spanwise chord by at most `max(0.1 % c_ref, 0.1 h_w) − δ/2`; a layer `Δ` thick bowing `d` past it
  gets marks at its ends and middle with spacing `0.9 Δ budget / d`, re-planned for at most 6
  rounds, then refused (`StackError::SpanFidelity`, refusal kind `span_fidelity`, with the spacing
  that passes). `PlanTimings` records `span_fidelity_s`, the marks and the evaluations.
- **F3** (`conventional::passage::break_marks`): a meridian break with another endwall turn within
  one cap is judged by the joint sag of a cap-long face over every window containing it (513
  uniform starts plus the turn-centred ones); isolated breaks keep D56's `|Δ| cap / 4` bit for bit.
- **F4.1** (`conventional::wall_nodes`): where a lower or upper arc's law at a hole corner exceeds
  3× the adjacent LE or TE arc's end interval, it grades into it (mark `g ×` that interval); LE and
  TE arcs are placed first.
- **F4.2** (`stack::layout`): a wall vertex that turns past the cusp angle at any control span is
  a cusp at every control span.

## Records, telemetry and verbs

`MachineRecord` (`schemas/MachineRecord.json`, `machine.json`): kind, profile, writer, stations,
datums with their source, each row (hashes, station angles, own station nodes, verdict, unconverged
spans, replicate record with the snap), each interface, the composed audits, the verdict, counts,
the written files and the run's `PerfRecord`. Stages: the rows' (summed by name), `plan_machine`,
`replicate` (`passages_per_s`), `interface`, `assemble`, `audit_machine`, `write_su2` /
`write_openfoam`.

- CLI: `opengrid mesh-machine --machine M.json --output DIR [--factor f] [--base DIR] [--native]
  [--arrays]` (exit 1 on FAIL, 2 on a refused row); `opengrid replicate --row ROW --passages p
  [--start s]`; `opengrid devset-machine` (`just devset-machine`).
- Python: `opengrid.mesh_machine(machine_json, base, output=None, factor=None)` returns the
  record; a refused row raises `InfeasibleSpecError(message, refusal_json)`.
- Bench: fixtures `stage35-multizone-f0.50` and `lsrr-sector-f0.445` (kind `machine`); `just
  bench` refuses a second launch while its lock exists (D65).

## The machine development set (`cases/devset-machine.toml`)

Rows take their development-set spec (the clearance set's when the case declares a gap) in the
machine's configuration, with the machine's stations. Stage 35 (SU2 multizone, the D47 levels);
LSRR's exact 11/14/14 sector with the authority's outlet at 826.95 mm at the M7 window level, its
datums pinned (order 065's interface datums, order 066's outlet datum) and the same sector with
every datum computed; BabyJet-T1's rotor as the full annulus at factor 0.5.

## Constants

| constant | value | where |
|---|---|---|
| `r3_station_fraction` | 0.5 | `OhParams` |
| AMI band | [0.945, 1.05] | `machine::AMI_WEIGHT_BAND` |
| weight-sum bins | 720 angle × 64 radius | `machine::weight_sums` |
| AMI pair plane tolerance | 1e-9 × the pair's outer radius | `opengrid_quality::ami` |
| cyclic match tolerance | the row's (1e-6) | `zone_hex` |
| SU2 mixing-plane kind | `LINEAR_INTERPOLATION` | dry-run `config.cfg` |
| re-solve order | nearest the master first | `stack::build` |
| `RECHECK_FRACTION`, `RECHECK_NODE_M`, `RECHECK_GAIN` | 0.25, 0.25 µm, 1e-3 | `stack::audit` |
| `SPAN_FIDELITY_MARGIN`, `SPAN_FIDELITY_ROUNDS` | 0.9, 6 | `stack` |
| `JOINT_WINDOWS` | 512 | `passage::joint_sag` |
| `CORNER_STEP` | 3 | `wall_nodes` |
