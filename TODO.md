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

So the failure has moved: the mesh change fixed the start-up; what fails now is the switch from first-order to
second-order accuracy at full speed. Spent so far: about $47 of Prism compute.

#### Next steps, in order

Each step names its pass reading. Decide it before the run, and stop when a step fails it. Change one thing per run
and keep a healthy control, as the
[cloud core and short diagnostic rules](.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics) say.

1. **Get the coarse Stage 35 through the second-order switch.**
   - Start from the warm first-order checkpoint (update 3,999, in workspace://team/opencad/stage35-3um/; its README
     lists the files and the exact commands). Each try is about 30 minutes, roughly $10, on a 192-core Prism machine.
   - The first suspect is the time step. Stage 35's contract runs second order at a fixed CFL of 100
     (`cfl_min: 100` and `cfl_max: 100` in [assembly.yaml](designs/stage-35/assembly.yaml)), straight from first order.
     Try, one at a time:
     - (a) restart second order at a low CFL (about 5 to 10) and let it rise;
     - (b) a longer first-order phase at full speed before the switch;
     - (c) the slope limiter frozen once the solution has settled (`limiter_freeze`);
     - (d) a smaller first back-pressure step.
   - Pass: every point of both zones above 100 K through 2,000 second-order updates, with mass flow settling inside
     the contract's search band.
   - A pass that needs a contract change goes through an assembly amendment and a calibration-log entry, as the 3 µm
     change did.
2. **Check the second-order switch in Ventus too**, on the same 3 µm mesh, rotor alone, at full speed: a few dollars
   on one GPU. If Ventus also goes cold at the switch, the shared node-centred method is the cause. That points to
   option 6 below if step 1 runs out of settings to try.
3. **Run the finer levels (0.8 and 0.64) from a cold start** with whatever step 1 settles on. Pass: same reading as
   step 1 on each level.
   - Level 0.64 is 13.6 million cells. Expect several seconds per update on 192 cores. Price it from a 200-update
     pilot before committing.
4. **Run the Stage 35 study and score it.** The full three-level peak study through the pipeline, then
   `python -m opencad.truth score`. This is the first resolved Stage 35 prediction the project would have.
   - The Stage 35 scorecard is INCOMPLETE today because its saved predictions are missing.
5. **Re-check the machines that already work.**
   - Rebuild Rotor 37's levels 0.8 and 0.64, and BabyJet-T1's study levels, against the new gate.
   - Re-run Rotor 37's coarse cold start once to confirm nothing moved. Its expected choke mass flow is in its scorecard.
6. **Only if steps 1 and 2 fail: a cell-centred route for compressible rotors.** On the same mesh OpenFOAM kept the tip
   above 250 K through 40 % speed, but that run was not converged and its inlet reversed at that back pressure.
   - A steady compressible OpenFOAM rotor-and-stage adapter is a project of its own: MRF works, the mixing plane does not.
   - Size it before starting.
7. **Firm up the gate threshold.** It rests on one Stage 35 pair, 0.034 failing and 0.040 starting, and every measure
   tried moves with the first-cell height.
   - To get a real flow case behind it, expose the near-edge inner-ring settings (`InnerRing` first factor and end arc
     length, today Rust constants in OpenGrid's `stack::gap`) to the row spec.
   - Then vary the tip cell on its own at a fixed first layer, and commit the smallest pair that fails and passes.
8. **Update the [Future CFD campaign](ARCHITECTURE.md#future-cfd-campaign)** with the outcome, and close this file.

#### Practical notes for whoever picks this up

- **Compute.** Prism machines are approved; stay within the account's remaining credit. Nested Docker is not allowed
  on Prism machines.
  - Build the project's patched SU2 (`docker/su2/patches/8.5.0-oc1`) natively on the machine, from the same commit.
    The stage case needs the patches; stock SU2 8.5 is not enough.
  - Run the adapter's own `drive.py` there. `OPENCAD_LOCAL_CFD=1` sends a study to the local container instead of
    Azure ([Azure CFD](cfd/azure-cfd.md)).
- **Watch the minimum temperature, not only residuals.** Write restarts every 100 updates in diagnostics, and read the
  minimum temperature of both zones from each. The cold node is always at the rotor tip near the leading edge
  (r ≈ 0.250 to 0.252 m, z ≈ 0.007 m).
- **Second solver.** Ventus, the Prism GPU solver, reproduces SU2 to 0.2 % on Rotor 37 and costs a few dollars a run.
  Its setup and case files for LS-89, Rotor 37 and Stage 35 are in workspace://team/opencad/ventus-crosscheck/.
- **Do not repeat** the corner-angle trials, `refine_tip_mesh` on Stage 35, or the solver tweaks listed under
  [What has been tried](#what-has-been-tried).

### Related, not the same task

Wall resolution moved with the 3 µm change. A hand estimate puts y+ at the rotor tip at about 1.5 to 4 at peak,
against the usual SST target of about 1. Check it from the first resolved solution. If it matters to efficiency, a
finer first cell needs a tip footprint whose shortest edge does not shrink with it (step 7).
