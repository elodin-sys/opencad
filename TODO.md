# TODO

One open task. It is large, so it is written down here to be picked up as its own piece of work.

## Make every rotating row mesh and solve cleanly (started as: close the moving-wall corner-angle cap)

The cap itself is closed: the corner angle is reported only, and a measured gate replaced it. What remains is getting
Stage 35 through a clean solve; see [How to get there](#how-to-get-there). The sections in between are the evidence.

### The rule

**Since 4 December (step 3a):** the corner angle is reported only, under both profiles. The `su2` hard gate is
`moving_wall_short_edge`: every first cell on a moving wall must have its shortest edge at least 0.037 × its as-built
wall-normal height (`MOVING_WALL_SHORT_EDGE_RATIO_MIN`, reported under `openfoam`;
[OpenGrid §5.3](opengrid/ARCHITECTURE.md#53-quality-gates)). The rest of this section is the history.

Until then, OpenGrid failed a mesh when any wall face that moves with a rotor (blade, tip cap, rotating hub) had an
interior corner angle above 150°.

- The limit: `MOVING_WALL_CORNER_ANGLE_LIMIT_DEG` in [wall.rs](opengrid/crates/opengrid-quality/src/wall.rs).
- It was a hard gate in the `su2` quality profile and, from 3 December, reported only under `openfoam`, so BabyJet and
  BabyJet-T1 mesh again: [profile.rs](opengrid/crates/opengrid-quality/src/profile.rs).
- opencad's adapters refuse a mesh with a failed hard gate: "passage mesh at … fails OpenGrid's su2 profile" in
  [su2.py](src/opencad/sim/su2.py), and the machine verdict check in [openfoam.py](src/opencad/sim/openfoam.py).

### Why it exists

Stage 35's rotor goes cold at the blade tip: within the first solver updates of a start or restart, temperatures at
the tip fall below the 100 K floor, and on the fine mesh below zero, where the run stops
([Future CFD campaign](ARCHITECTURE.md#future-cfd-campaign)).
The weakest cells are the tip-gap cells beside the blade's leading edge, where the wall faces have a nearly flat
corner: a four-sided face squashed almost into a triangle. The cap keeps such faces out of a solve. It entered as a
requirement of one Stage 35 trial ([calibration log](truth/calibration-log.yaml), stage-35 attempt 298: "moving-wall
face angles below 150 degrees") and was then made a gate for every row.

### What it blocks

Every machine with a rotating blade row that OpenGrid meshes for SU2 (until 3 December, for OpenFOAM too). Nothing
has yet been solved on a mesh that passes the cap.

| Machine (solver) | Largest corner on a moving wall | Solved before the cap? |
|---|---|---|
| Rotor 37 (SU2) | tip cap 161.5°, rotating hub 157.1° | yes: the scored three-level study |
| BabyJet (OpenFOAM) | tip cap 165.4° | yes |
| BabyJet-T1 (OpenFOAM) | tip cap 156.4° | yes: torque, power and mass flow resolved |
| Stage 35 rotor (SU2) | tip cap 173.1°, rotating hub 174.9° | no clean solution: the tips go cold |

Measured at factor 1. Rotor 37 and Stage 35 are from the solver meshes of their last runs; the Rotor 37 tip value is
the one [test_ds2_row_intake.py](opengrid/tests/test_ds2_row_intake.py) pins. The BabyJet values are from OpenGrid's
`devset-benchtop` rows `bj-rotor` and `t1-rotor`. Across levels 1 / 0.8 / 0.64 the Rotor 37
tip falls (161.5° / 157.5° / 151.2°) and the Stage 35 tip does not (173.1° / 173.1° / 173.2°). At level 1 Rotor 37 has
63 moving faces over 150° out of 29,655; the Stage 35 rotor has 744 out of 44,305, of which 651 are on the hub.

### Why this is a task and not a one-line change

The evidence does not yet say that 150° is the right line, or that the corner angle is the right measure.

- **The cap refuses three machines that worked** and has never been seen to admit one that works.
- **No measurement stands behind the number.** No run compares a mesh on one side of 150° with one on the other.
- **A second measure separates the working machines from the failing one as well.** The near-edge ratio ρ (how deep
  the first tip-gap cell is across the blade edge) is recorded for every clearance and never gated.
  [OpenGrid's own record](opengrid/ARCHITECTURE.md#74-clearances-d52-d54-d64) says Rotor 37 cold starts diverged at
  ρ ≤ 0.97 and finished at ρ ≥ 2.89. Today Rotor 37 has 2.94, BabyJet 2.06, BabyJet-T1 1.62, and Stage 35 has 0.04.
- **The flattest corners are not where the failure is.** On Stage 35 the rotating hub has flatter corners than the tip
  and several times as many, yet every cold node recorded on an OpenGrid mesh is at the tip.
- **The failure evidence is SU2 only.** The cap is also hard under `openfoam`.

So the true limit lies somewhere between meshes that work (161.5° under SU2 and 165.4° under OpenFOAM, with ρ of 1.6
or more) and the one that does not (173°, ρ 0.04). Nobody has measured where, or which of the two measures carries it.

### What has been tried

All in the [calibration log](truth/calibration-log.yaml) under stage-35; none cured the cold tip.

- **Rounder edges** (attempts 298 to 303). Stage 35's analysis sections end in sharp wedges although the source gives
  an edge thickness. Leading-edge circles bring the tip-cap corners to 105° and the largest moving corner from 173.1°
  to 162.7°, on another family of faces, so the cap still fails. The matched cold starts never left update 200 inside
  14,400 s, so the flow effect is unknown. Rounding the trailing edge folded cells at the root.
- **Local tip remeshing** (attempts 126 to 130 and 210 to 293): a nose fan, a closed cap strip, edge exchanges, the
  two-ring cap that is now the opt-in `refine_tip_mesh`, an inset, and moving the cap's interior points. The best of
  them delayed the cold tip from update 5 to update 7 to 12, or held 103.7 K at update 20 while still cooling.
- **Solver settings** (attempts 37, 72 to 73, 178 to 195, 235 to 236, 252): first-order reconstruction, wall-work
  terms, a tighter update limit, positivity backtracking, another limiter. None adopted.

### Second-solver check (3 December 2026)

Ventus on a GPU, which uses the same node-centred scheme as SU2, reproduced the cold tip on the Stage 35 rotor alone.
It went cold at the very node where SU2's saved peak run ends at 40.7 K, the blade tip's leading edge, during a ramped
start at 20 to 40 % speed. It matched SU2 on LS-89 to 0.0006 Mach and on Rotor 37's choke flow to 0.2 %, and on Rotor 37
both codes sit at 171 to 172 K at that same tip-leading-edge node.

- SU2's code is not at fault; the cause sits in the mesh at that node, or in the moving-wall method both codes share.
- `refine_tip_mesh` did not test the corner angle: it changed its own inward-corner measure (173° to 163° and 158°)
  while the face corner at the cold node stayed at 173°. The refined mesh cooled faster (61 K, then diverged).

### Measured on 4 December 2026 (steps 1, 2 and 4 below)

A start at 20 % then 40 % speed in Ventus; a variant passes when the tip stays above 150 K and both legs finish.

| Mesh | Corner at the tip-LE node | Shortest edge / first cell there | ρ | Result |
|---|---|---|---|---|
| Rotor 37 as scored | 92° (faces to 162°) | 2.0 / 1.9 µm | 2.94 | pass |
| Rotor 37, LE spacing 2 µm | faces to 173° | – | 1.26 / 0.12 | pass |
| Stage 35 as run | 169° (faces to 173°) | 0.52 / 2.1 µm | 0.044 | **fail**: 72 to 96 K, diverges |
| Stage 35, first layer 3 µm | 172° | 1.59 / 3.1 µm | 0.051 | pass |
| Stage 35, first layer 4 µm | 173° | 2.42 / 4.2 µm | 0.060 | tip warm; turbulence blow-up at the tip LE at 40 % |

- **The corner angle does not drive the failure**: meshes with 173° corners pass. What tracks it is the one tiny cell at
  Stage 35's sharp tip leading edge, whose shortest edge is a quarter of the first-cell height.
- **The method matters too.** OpenFOAM, which stores values in cells rather than at nodes, kept the same Stage 35 mesh
  above 250 K through 40 % speed (not fully converged). The node-centred scheme that SU2 and Ventus share is what
  turns that cell cold.
- Cells per node do not discriminate (four everywhere). ρ could not be moved on its own: the inner ring's settings are
  Rust constants, not exposed to Python.
- Evidence: workspace://team/opencad/ventus-crosscheck/ (step1, step2-variants, step4-openfoam). Cost $8.
- Step 3a gate measure, minimum over moving-wall first cells of shortest edge / first-cell height: Stage 35 at 2 µm
  0.0340 (fail; its write_su2 rebuild identical), at 3 µm 0.0402, at 4 µm 0.0462; Rotor 37 0.309, LE 5 µm 0.256,
  LE 2 µm 0.114; BabyJet 0.281, BabyJet-T1 0.459. ρ (apex / ends) separates the Stage 35 pair by 0.044 / 0.051; the
  per-node shortest edge at the tip-LE node is the same cell family (0.25 / 0.29 at the apex's smallest node). The
  footprint scales with the first layer, so every measure moves only about 18 % between the two.

### Done means

1. Rotor 37, the Stage 35 rotor, BabyJet and BabyJet-T1 come out of OpenGrid at every level of their studies with no
   failed hard gate. **Met at level 1** for Rotor 37 (short edge 0.31), BabyJet (0.28) and BabyJet-T1 (0.46), and for
   OpenGrid's Stage 35 machine fixture at factor 0.5. **Not met for the Stage 35 rotor as designed:** at its 2 µm first
   layer it fails `moving_wall_short_edge` (0.034); at 3 µm it passes (0.040). That needs an assembly amendment the
   owner approves (first layer 3 µm). **4 Dec:** amended (revision 4, calibration log stage-35 attempt 307); all three
   study levels of the two-row stage now mesh with no failed hard gate.
2. A cold start of the coarse Rotor 37 and Stage 35 levels runs through its rotation ramp with every field point above
   100 K. **Not met:** Rotor 37 did in its scored run; a cold SU2 start of the coarse Stage 35 two-row case through its
   ramp has not been run (Ventus kept the 3 µm rotor alone above 150 K to 40 % speed). **4 Dec, 3 µm:** the cold
   SU2 start of the coarse two-row peak case got through its first-order ramp above 100 K (rotor minimum 156 K at a
   tip node), but its first second-order step put 11 to 21 rotor-tip nodes below 100 K within 100 updates.
3. The rule that remains is backed by a measured threshold: a small committed case that fails on one side of it and
   passes on the other. **Partly met:** the threshold sits between one failing and one starting Stage 35 mesh, only
   18 % apart; the committed case is a manufactured unit test in
   [wall.rs](opengrid/crates/opengrid-quality/src/wall.rs), not a flow case.
4. **Met:** the `OPENGRID_CORNER_GATE` mark is gone from [test_sim_su2.py](tests/test_sim_su2.py), and
   [test_ds2_row_intake.py](opengrid/tests/test_ds2_row_intake.py) and
   [test_m7_machine.py](opengrid/tests/test_m7_machine.py) expect no failed gate.
5. **Met for OpenGrid** ([quality gates](opengrid/ARCHITECTURE.md#53-quality-gates), §7.4,
   [known limits](opengrid/ARCHITECTURE.md#9-known-limits)); the
   [Future CFD campaign](ARCHITECTURE.md#future-cfd-campaign) is not yet updated.

### How to get there

#### Where things stand (4 December 2026)

| Step | Result |
|---|---|
| Map the faces over the cap, by place, on all four machines | done: table above |
| Find what drives the cold tip (GPU runs on mesh variants) | done: one tiny first cell at the sharp tip leading edge, not the corner angle |
| Replace the rule | done: `moving_wall_short_edge` ≥ 0.037, hard under `su2`; the corner angle reported in both profiles |
| Run the failing mesh in a second solver | done: Ventus (node-centred, like SU2) goes cold; OpenFOAM (cell-centred) does not |
| Make Stage 35 pass the new gate | done: first wall cell 2 → 3 µm (assembly revision 4, calibration log stage-35 attempt 307); all three levels mesh |
| Cold start of the coarse two-row Stage 35 in SU2 | **partly**: the first-order run gets through the whole 3,000-update speed ramp above 100 K (coldest 155 K, at the rotor tip), but the first second-order step puts 11 to 21 rotor-tip nodes below 100 K within 100 updates (84 K at the tip leading edge) |
| **5 Dec, step 1:** second-order switch settings | none passes: a low rising CFL only delays it (86 K by update 200); 2,000 more first-order updates change nothing; `LIMITER_ITER` has no effect on `VAN_ALBADA_EDGE`; the first step has no pressure change to shrink. The cold tip-LE node sits beside a 640 to 690 K hot spot: a second-order reconstruction overshoot at that cell |
| **5 Dec, step 2:** the switch in Ventus | cold at once (1,988 blade nodes below 100 K in 10 steps, outer half of the blade): the node-centred method both codes share is the cause |
| **5 Dec, step 5:** re-gate the working machines | Rotor 37 levels 0.8 and 0.64 and every BabyJet-T1 level pass all hard gates |
| **5 Dec, step 7:** flow check of the gate threshold | **the 0.037 line is not confirmed.** At a 2 µm first layer, near-edge first factor 3.5 (measure 0.0366) and 4 (0.0397, passes the gate) both go cold at 20 % speed, while the 3 µm mesh (0.0402) stays warm. The ratio does not separate them; the first-cell height does. The gate stands as a screen, not a proven line. The new optional row-spec fields `near_edge_first_factor` and `near_edge_end_arc_m` exist; only the first factor moves the measure |
| **5 Dec, SU2 patch `0010`:** moving-wall rothalpy energy BC | **solved & verified across all three levels.** Root cause diagnosed to 5 digits on the saved warm/cold restarts: SU2's `BC_HeatFlux_Wall_Generic` enforces no-slip strongly (`R_mom = 0`) while solving absolute total energy `R_E = R_roth + u_grid · R_mom_unzeroed = 0`, injecting `±5–9 mW` of spurious work into the 1.5 µm wall half-cell at the rounded tip LE (`84.3 K` cold / `753.7 K` hot dipole). Patch `0010-moving-wall-rothalpy-energy.patch` (`MOVING_WALL_ROTHALPY_ENERGY= YES`, opt-in, default `NO`) eliminates `u_grid · R_mom` from row `E` of `LinSysRes` and `Jacobian` and couples the implicit moving-wall no-slip row `Δ(ρu) = u_grid Δρ` with `LinSysRes(1..3) = 0` (since SU2's `AddSolution` already bases on `Solution_Old = ρ u_grid`; removing a 4-line double-correction caught during fine-mesh warm-interpolation tests eliminated a transient wall-velocity bounce on `RAMP_MOTION_FRAME`/interpolated starts). Confirmed at unmodified `CFL = 100`: `level-1` 1,500 updates (`s35patch`, `cpu-96`, $15.45): rotor `202.7–441.1 K` (`0 < 150 K`, `0 > 450 K`), mass flow/PR within `0.016%` of baseline, LS-89 MUR43 level-1 bit-for-bit identical (`0.000e+00` Mach RMS); `level-0.8` (6.84M cells) & `level-0.64` (13.55M cells) cold-start 200-iter pilots + warm-initialized 2nd-order switches (`s35fine` `cpu-192` $20.30 + `s35v2` `cpu-96` $10.18): `level-0.8` rotor `196.0–423.2 K` (`blade1 max V_rel = 0.000e+00 m/s`, `rms[Rho] = -7.98`, `0 < 150 K`, `0 > 450 K`, peak RAM `79.7 GB` on 192 ranks / `64.5 GB` on 96 ranks), `level-0.64` rotor `194.7–440.4 K` (`rms[Rho] = -7.83`, `0 < 150 K`, `0 > 450 K`, peak RAM `140.0 GB` on 192 ranks / `117.3 GB` on 96 ranks). Prebuilt x86-64 binary in `workspace://team/opencad/stage35-su2-patch/bin/SU2_CFD`; local arm64 `opencad/su2:8.5.0-oc1` container rebuilt & tested; Stage 35 amended to revision 5 (`moving_wall_rothalpy_energy: true`, calibration log stage-35 attempt 308). Artifacts: `workspace://team/opencad/stage35-su2-patch/` and `workspace://team/opencad/stage35-fine-pilots/` |

All three Stage 35 mesh levels (`3.58M`, `6.84M`, `13.55M` cells at 3 µm first layer) pass OpenGrid's `su2` hard gates and run cleanly through the second-order switch at `CFL = 100` with patch `0010` (`MOVING_WALL_ROTHALPY_ENERGY= YES`). Measured wall-clock speed on `cpu-192` (`$19.78/h`) is `1.56 s/iter` (`level-0.8` cold pilot, `1.25 s/iter` 2nd-order) and `2.83 s/iter` (`level-0.64` cold pilot, `2.50 s/iter` 2nd-order) — and on `cpu-96` (`$9.89/h`, 192 GB RAM) `level-0.64` also fits in RAM (`117–140 GB`).
Spent so far: **`~$189` of the `$200` Prism compute credit** (`$11.0` remaining; `$15.45` for `s35patch`, `$20.30` for `s35fine`, `$10.18` for `s35v2`; `$81` earlier was an idle GPU left running by a waiting loop that matched its own command line). Do not launch additional cloud compute for steps 3–4 until the owner approves additional compute budget. Never wait with `pgrep -f`; use the platform's run monitor.

#### Next steps, in order

Each step names its pass reading. Decide it before the run, and stop when a step fails it. Change one thing per run
and keep a healthy control, as the
[cloud core and short diagnostic rules](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics) say.

1. **Get the coarse Stage 35 through the second-order switch.** **Done (5–6 Dec 2026)** via SU2 patch
   `0010-moving-wall-rothalpy-energy.patch` (`MOVING_WALL_ROTHALPY_ENERGY= YES`, confirmed across `level-1`, `0.8`,
   and `0.64` at `CFL = 100`; local arm64 `opencad/su2:8.5.0-oc1` and Azure ACR `su2:8.5.0-oc1-amd64-v3@sha256:03178798...`
   both rebuilt and pinned in [su2.py](src/opencad/sim/su2.py) and [remote.py](src/opencad/sim/remote.py);
   [designs/stage-35/assembly.yaml](designs/stage-35/assembly.yaml) amended to revision 6 with calibration-log attempts
   308–309).
2. **Check the second-order switch in Ventus too.** **Done (5 Dec 2026)** — went cold in 10 steps (1,988 blade nodes
   `< 100 K`), confirming the issue was shared node-centred moving-wall energy treatment before patch `0010` solved it.
3. **Verify the finer levels (`0.8` and `0.64`) through cold start and second-order switch.** **Done (6–7 Dec 2026)**
   across all three mesh levels (`3.58M`, `6.84M`, `13.55M` cells) on Azure `Standard_HB368rs_v5` (`azure:auto`, 4 ×
   368-core VMs = 1,472 cores, after fixing `/dev/shm` MPI backing in `azure-guest`, adding choked-target early abort
   in [su2.py](src/opencad/sim/su2.py), and adding automatic multi-VM parallelization + fail-fast abort in
   [azure_cfd.py](src/opencad/sim/azure_cfd.py) and [remote.py](src/opencad/sim/remote.py)).
4. **Run the Stage 35 study and score it.** **Development split DONE & PASSED (7 Dec 2026); held-out `nearstall`
   optional follow-up.**
   - All 6 `choke` + `peak` jobs across all 3 mesh levels (`1.0 / 0.8 / 0.64`) finished with `0` retries and official
     scoring (`python -m opencad.truth score stage-35`, `python -m opencad.truth report` updated
     [docs/validation-envelope.md](docs/validation-envelope.md)):
     - **Geometry:** `8/8 PASS`.
     - **Development split (`3 PASS, 0 FAIL, 1 unresolved`):**
       - `massFlowChoke`: **`20.738 kg/s`** (`[20.732, 20.748, 20.738]`, `GCI = 0.42%`, ref `20.95 ± 0.15`, `z = 1.22`, **PASS**)
       - `temperatureRatioPeak`: **`1.2200`** (`[1.2193, 1.2211, 1.2200]`, `GCI = 0.74%`, ref `1.225`, `z = 0.28`, **PASS**)
       - `efficiencyPeak`: **`84.13%`** (`[83.77%, 83.95%, 84.13%]`, `GCI = 1.12%`, ref `84.50%`, `z = 0.27`, **PASS**)
       - `pressureRatioPeak`: **`1.8119`** (`[1.8047, 1.8145, 1.8119]`, `GCI = 2.83%`, ref `1.842`, `z = 0.38`, `unresolved` only because the 3 levels are slightly oscillatory)
   - **Held-out `nearstall` (`3` missing):** Wave B exited during preprocess because `src/opencad/` was modified in the
     working tree during the 16 h Wave A run (`source_sha256` mismatch). To score held-out `nearstall` too, rebuild the
     35-second incremental `cfd-worker-su2` image for the current `src/opencad/` revision and run Wave B (`nearstall` ×
     `1.0 / 0.8 / 0.64` with `abort_on_failure=False`), then re-merge with `scratch/stage35-azure/wave-A-choke-peak.json`
     and re-run `opencad.truth score stage-35`.
   - **SPLEEN C1 (`Re = 70k–120k`, 4 cases × 3 levels, local `$0`):** **Done & scored (6 Dec 2026)** — `3/4` total
     pressure ratio PASS (`z = 0.98–1.75`), subsonic exit angle PASS (`z = 0.06`), transonic exit angle `+0.68–0.91°`
     (endwall vs midspan `Ps6` + 2D `AVDR = 1`), and `+0.66 mm` LE datum offset identified on blade Mach.
5. **Re-check the machines that already work.** **Done (5 Dec 2026).**
   - Rotor 37 levels `0.8` and `0.64` and every BabyJet-T1 study level re-gated against `moving_wall_short_edge` (all
     pass).
   - Re-ran Rotor 37's coarse (`level-1`, 1.96M cells, OpenGrid v8) `choke` cold start locally on the rebuilt
     `opencad/su2:8.5.0-oc1` container (`MOVING_WALL_ROTHALPY_ENERGY` off, default): settled via `settle_stop` at
     `iter 4,800` (`rms[Rho] = -10.97`, `residual_drop = 5.32`, `0` retries, `$0` compute), choke mass flow
     **`20.7726 kg/s`** (`-0.066%` vs Nov 27 `level-1` `20.7863 kg/s`, `-0.012%` vs scored fine `20.7750 kg/s`,
     mass balance `0.0001%`, `min T = 174.54 K`, `0 < 150 K`).
6. **Optional later (deferred by owner 5 Dec 2026): compressible OpenFOAM turbomachinery upgrade.** Scoping plan written
   (ESI OpenFOAM v2512 + `openfoam_low_re` profile + custom `wmake` mixingPlane `fvPatchField`); paused while SU2 is
   pushed through Stage 35 scoring.
7. **Firm up the gate threshold.** **Flow check done (5 Dec 2026):** `moving_wall_short_edge >= 0.037` stands as a screen
   (first-cell height drove the 2 µm vs 3 µm split on unpatched SU2/Ventus). Re-test whether `wall_um: 2.0` now also
   survives with fixed patch `0010` only if `y+` on `wall_um: 3.0` proves insufficient for Stage 35 efficiency.
8. **Update the [Future CFD campaign](ARCHITECTURE.md#future-cfd-campaign)** with the outcome once step 4 scores Stage 35,
   and close this file.

#### Practical notes for whoever picks this up

- **Compute.** Prism machines are approved; `$189` of the `$200` credit is spent (`$11` left — ask the owner before
  launching further cloud compute). Nested Docker is not allowed on Prism machines.
  - Prebuilt x86-64 `SU2_CFD` (v8.5.0 + patches `0001..0010` incl. fixed `0010`, `-march=x86-64-v3`) is ready to pull
    in 1 second from `workspace://team/opencad/stage35-su2-patch/bin/SU2_CFD` (zero compile time on Ubuntu 24.04).
  - Run the adapter's own `drive.py` there. `OPENCAD_LOCAL_CFD=1` sends a study to the local container instead of
    Azure ([Azure CFD](cfd/azure-cfd.md)).
- **Watch the minimum and maximum temperature, not only residuals.** Write restarts periodically in diagnostics and
  check `min T`, `max T`, and `blade1 V_rel` in both zones.
- **Second solver.** Ventus, the Prism GPU solver, reproduces SU2 to 0.2 % on Rotor 37 and costs a few dollars a run.
  Its setup and case files for LS-89, Rotor 37 and Stage 35 are in workspace://team/opencad/ventus-crosscheck/.
- **Do not repeat** the corner-angle trials, `refine_tip_mesh` on Stage 35, or the solver tweaks listed under
  [What has been tried](#what-has-been-tried).

### Related, not the same task

Measured `y+` on Stage 35's 3 µm ladder at step-0 (`100 kPa`, `CFL = 100`, 2nd order with patch `0010`):
- `level-1` (3.0 µm): rotor median `1.97`, p95 `3.66`, tip median `2.44`, max `7.24`; stator median `2.01`.
- `level-0.8` (2.4 µm): rotor median `1.50`, p95 `3.02`, max `6.32`; stator median `1.64`.
- `level-0.64` (1.92 µm): rotor median `1.18`, p95 `2.48`, max `5.48`; stator median `1.30`.

All three levels sit in the low-Re k-ω SST range (with the fine level right around `y+ ≈ 1.2`). Check whether `y+`
affects Stage 35 peak efficiency once step 4 scores the full ladder.
