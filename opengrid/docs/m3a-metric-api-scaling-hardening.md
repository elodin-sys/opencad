# M3a metric, API and scaling hardening

## Native 2-D determinant

OpenGrid derives constrained Cartesian directions from `empty` patch face
areas. For a two-dimensional mesh it sets only the constrained
`areaTensor` diagonal to exactly `1.0`, leaves all other entries unchanged,
and evaluates `abs(det(areaTensor)) / 8`. Internal and coupled faces retain
the same normalization and selection used by the three-dimensional metric;
one-dimensional meshes return `1`, and zero-area/no-coupled-face cells
return finite zero.

`tests/fixtures/order-004-2d-determinant` freezes the order-004 factor-1
topology and the stock OpenFOAM v2412, scalar64, 17-digit ASCII
`cellDeterminant` field. `expected.json` records every topology/field hash,
the pinned source and image digests, and native displayed extrema.

## Owning Python API

`mesh_section` returns a Rust-owned `opengrid.SectionMesh`. Its `points` and
`connectivity` properties are read-only NumPy views whose base object is the
owner; no coordinate or connectivity copy crosses the Python boundary.
`check_section`, both basic writers, and metadata consume the owner.
`to_json()` is the explicit full serialization path.

The generation `PerfRecord` is retained by the owner. Python boundary
measurements start immediately on Rust entry and end immediately before
PyO3 boxes the owner, so they compare Python wall time with equivalent Rust
work rather than including a JSON round trip.

## Section scaling

Historical (order 004): this section describes the 64-block planners removed
in order 030 (D29); the current fixtures and their batching are in
`m3-oh-template.md`.

The plan owns the fixed 64-block layout, boundary curves, connectivity,
preallocated buffers, and a flat deterministic point-operation schedule.
The section stage evaluates every planned point and materializes every quad
and block label; smoothing and exact audit remain separate stages.

The benchmark repeats this same point/quad generation 128 times into the
preallocated buffers and declares `128 * cells` as work. This is a timing
batch, not a telemetry-disable flag or changed denominator: every counted
cell is actually regenerated, and the final repeat is the mesh audited and
written by the fixture.

No case geometry, topology, distribution, smoothing parameter, or quality
target is changed by this hardening order.
