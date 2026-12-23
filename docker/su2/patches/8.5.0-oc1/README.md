# OpenCAD SU2 8.5.0 patch set `oc1`

Base: SU2 v8.5.0 commit
`12eb826f049ef7f67df974dfcb44cf36ee07c0f8`.

The files in `series` are applied in order. `SHA256SUMS` binds their exact
bytes. Features that need an explicit configuration key or environment
variable remain inert by default.

1. Rotate periodic momentum on multigrid coarse levels.
2. Supply Giles boundary states on multigrid coarse levels.
3. Construct sliding-mesh duals for quadrilateral surface faces.
4. Support periodic images in sliding interpolation.
5. Fix the HB368 mixing-plane counter, compressor loss output and send-buffer
   leak; add the opt-in Stage 35 outlet-ring selector and trace.
6. Populate static station temperature output.
7. Resume a steady Giles pressure ramp at an absolute update.
8. Add opt-in mixing-plane and SST-k restart checkpointing.
9. Allocate FGMRES basis storage on demand.
10. Add opt-in `MOVING_WALL_ROTHALPY_ENERGY` moving-wall energy formulation
    eliminating the discarded `u_grid · R_mom` work source and coupling the
    implicit moving-wall no-slip row (`Δ(ρu) = u_grid Δρ`).
11. Add opt-in `MIXING_PLANE_CONSERVATIVE_BIAS` subtracting the ring
    area-vs-mixed-out characteristic bias (`c_bias = L(V_area - V_mix)`) on
    `MIXING_IN`/`MIXING_OUT` Giles BCs and computing the endwall relaxation ramp
    width from true span height `(r_max - r_min) * spanPercent`.

The outlet-ring selector is enabled only with
`OPENGRID_STAGE35_RING_MODE=area`; `audit` records the decision without
changing it. Coupled restart checkpointing is controlled by the
`SU2_RING_*` and `OPENCAD_SST_K_*` variables documented in
`docker/su2/hb368/stage35-coupled-restart.md`. The moving-wall rothalpy energy
formulation is enabled only with `MOVING_WALL_ROTHALPY_ENERGY= YES` (default
`NO`) and leaves stationary walls (`|u_grid| = 0`) bit-for-bit unchanged. The
mixing-plane conservative bias is enabled only with
`MIXING_PLANE_CONSERVATIVE_BIAS= YES` (default `NO`), leaving stock Giles
behavior bit-for-bit unchanged when off.
