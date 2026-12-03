# OpenGrid algorithms

One entry point to the algorithm notes, in pipeline order. Each note is the authority for its
stage; this page only says where to look. Requirements, gates and decisions are in
[`GUIDE.md`](../GUIDE.md) (§2.4 the quality profiles, §6 the architecture, §11 the decisions); the
API is in [`api.md`](api.md).

| Stage | Note | What it settles |
|---|---|---|
| Authorities | [`m3a-synthetic-section.md`](m3a-synthetic-section.md) | Analytic synthetic sections and their sealing |
| Authorities | [`m4-planar-loop.md`](m4-planar-loop.md) | Planar loops as cut, the edge rule `planar-loop-edges/1`, the cascade API |
| Authorities | [`ds2-row-intake.md`](ds2-row-intake.md) | A sealed `BladeRowSpec` from opencad's extracted row geometry (frame, chart, cleaning, D36 regularization) |
| 2-D section | [`m3-oh-template.md`](m3-oh-template.md) | The `OH` template: `MeshSpec` 2, the pipeline stages, corner grading, ring bridge and fairing |
| 2-D section | [`m3-oh-conventional-port.md`](m3-oh-conventional-port.md) | The elliptic solver kernel and its numerical policy |
| 2-D section | [`m3a-metric-api-scaling-hardening.md`](m3a-metric-api-scaling-hardening.md) | The native 2-D determinant, the owning Python API, section scaling |
| 3-D row | [`m5-stacking.md`](m5-stacking.md) | Span-consistent stacking on stream surfaces (D46), single-pass planning, endwall marks, the sliver test |
| 3-D row | [`m5-integration.md`](m5-integration.md) | The stacked row as the product path: spec, refusals, memory, read-back, oracle containers |
| Clearances | [`m6-clearance.md`](m6-clearance.md) | Tip and hub gaps, construction v5 (rings, ends, footprints, the near-edge screen), QT-6 on wall patches |
| Multirow | [`m7-multirow.md`](m7-multirow.md) | `MachineSpec`, replicate and snap, interface stations, machine writers and audits, the row fixes of D72 |
| Benchtop | [`m8-benchtop.md`](m8-benchtop.md) | Plate rows (`plate/1`), square edges, plate tips, D77 outlet break columns, the full annulus |
| Streaming | [`m8-benchtop.md`](m8-benchtop.md#streaming-machine-writer-opengrid-io-opengrid-qualitymachine) | The zone-by-zone machine writer and audit (`mesh-machine --stream`) |
| Writers | [`m4-exporters.md`](m4-exporters.md) | OpenFOAM, SU2 and CGNS formats, the manifest and mesh identity, bulk evidence |
| Writers | [Writer repeatability](writer-repeatability-2026-11-30.md) | Measured throughput variation for the OpenFOAM, SU2 and CGNS writers |
| Audits | [`m4-openfoam-checks.md`](m4-openfoam-checks.md) | OpenGrid's exact `checkMesh` rows (v2412) and their agreement test |
| Review | [`api.md`](api.md#the-review-viewer) | `opengrid view`: boundary GLB, decimation rule, quality overlay |
| Validation | [Failure reproductions](failure-reproductions.md) | Replay archived failures and check candidate files against the same limits |
| Cost | [`performance.md`](performance.md) | The cost ledger, M1–M10 (generated, `just ledger`) |
| Installation | [Local OpenGrid package](local-distribution.md) | The verified wheel, installation commands and package checks |
