# MUR235 whole-wall heat-transfer mesh convergence

The control reads the numerical heat flux on both sides of the LS-89 blade for the three native MUR235 meshes. It divides the absolute wall heat flux by the inlet-total to wall temperature difference (413.3 − 301.15 K), weights the resulting coefficient by distance along the blade, and runs OpenCAD's scalar mesh study on the three complete-wall means. Each local heat coefficient is in W/(m² K). This control assesses the whole-wall mean. Local mesh convergence, time convergence, comparison with experiment and the official score have separate evidence requirements.

From the repository root, replay the independently sealed historical simulation.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py \
  --candidate opengrid/bench/reproductions/ls89_mean_heat/historical.json \
  --case ls-89 --control mean-heat-ladder
```

The expected exit is **1**. The 20,434, 31,830 and 49,628 cell meshes give **658.9205, 634.1299 and 616.2833 W/(m² K)**. The grid convergence index is **9.22146%**, above the **5%** limit. Corresponding numerical uncertainty is **56.8303 W/(m² K)**. All three solver returns report their native convergence flag as false. As in the ordinary output, the single final wall profile at each level has no independent temporal spread estimate.

## Use another numerical result

In the candidate manifest, set `controls.ls-89.mean-heat-ladder` to the following object. Relative paths start at that manifest. [Historical example](historical.json)

```json
{
  "directory": "candidate/ls-89",
  "manifest": "candidate/manifest.json",
  "manifest_sha256": "<independently recorded SHA-256 of manifest.json>"
}
```

Supply the ordinary `simulate.json` and `sim/cascadeRans/level-{1,0.8,0.64}` directories. The issued file manifest identifies `case` as `ls-89` and maps each relative path under `files` to its `sha256` and `bytes`. Include each level's `mesh.su2`, `points.npy`, `blade_rows.json`, `mesh.json`, `manifest.json` and `provenance.json`, and `MUR235/{run.cfg,started.json,done.json,result.json,surface_flow.dat}`. Include `markers.json` when the mesh carries the newer canonical blade coordinates. The ordinary per-run return hashes and finished cases must agree with those files. The same public section, physical operating conditions, nominal factor schedule, dimensional units and native blade coverage are checked. The three actual mesh counts and measured profiles come from the supplied result.

Exit **0** means the independent whole-wall means meet the ordinary mesh study's limit. Exit **1** identifies numerical mesh failure. Exit **2** identifies a missing, unverifiable or inconsistent handback. The reader uses no experimental data.

## Five-update whole-blade mean

The MUR235 engineering check accepts a three-grid mesh uncertainty of **5.6%** or less for a five-update whole-blade heat mean. It retains the original convergence and small-spread rules. The signed native wall heat flux and blade arcs for both arms of the fixed U21–25 comparison are included in the compressed fixture. Run from the OpenGrid checkout with the OpenCAD Python environment.

```sh
python -IB bench/reproductions/ls89_mean_heat/window.py --arm guarded
python -IB bench/reproductions/ls89_mean_heat/window.py --arm stock
```

The guarded mean passes at **5.5480%** (exit 0). Stock fails at **9.7152%** (exit 1). An invalid input returns 2. For an independent check of all 15 native surfaces in an arm, add `--native-root /path/to/opencad` pointing to the original run archive. Another independently pinned five-update return of the same schema can be supplied with `--fixture` and `--sha256`.

These results concern the spatial uncertainty of a short time average. Steady convergence, heat at individual blade locations and the measured heat profile have separate checks. The original dated mesh study and the ordinary terminal replay above retain their 5% criterion.

## One-update blade-pressure control

Replay the public MUR235 middle-grid wall-conductivity experiment with Python 3.11 or newer. The compressed extract includes all 316 blade node IDs and coordinates, their initial pressures reconstructed from the native restart, and the printed pressures from the original stock, option-off and option-on returns. The reader uses only the Python standard library.

```sh
python3 -IB opengrid/bench/reproductions/ls89_mean_heat/wall_pressure.py --arm off
python3 -IB opengrid/bench/reproductions/ls89_mean_heat/wall_pressure.py --arm on
```

Both commands exit **0** under the current 0.20% pointwise pressure limit. The unchanged arm had zero change. The wall-conductivity arm changed pressure by at most 0.001281% of local stock pressure across 316 blade points. Its largest absolute change was 1.5 Pa at node 17698. Add `--historical` to the second command to reproduce the earlier exit **1** against the 0.151879 Pa stock-drift and printing allowance. Exit **2** identifies incomplete or invalid evidence.

The pinned extract records SHA-256 identities and repository-relative paths for the mesh, blade chart, original restart, three surface files, native issue/return receipts and independent readback. It identifies original LS-89 attempt 61 and its readback amendment 62. No solver installation or original run archive is needed to replay it. [Pressure extract](wall-pressure.json.gz) · [Original results and source evidence](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/heat-transfer-wall-spacing/wall-property-temperature/native-one/RESULT.md)

## Record the numerical heat during a future stock run

SU2's `TOTAL_HEATFLUX` history sums signed flux times each vertex’s dual area. `AreaAvg` also weights by dual area; its pointwise expressions read flow primitives or solver variables and cannot directly access the isothermal marker's normal-neighbor heat flux. OpenCAD integrates the *absolute* printed blade flux along the two physical wall charts. Opposite heat signs can cancel in the native total, and even a uniformly positive flux has a different quadrature on a curved blade. Stock 8.5.0 can retain that exact reported OpenCAD observable by writing numbered Tecplot surfaces and reducing each through the usual blade reader. [SU2 wall heat and dual-area accumulation](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/include/solvers/CFVMFlowSolverBase.inl#L2624) · [Stock surface file writer](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/src/output/COutput.cpp#L661)

For a scientifically authorized future run, prepare the recording deck from its actual single-zone MUR235 input. The level directory contains the ordinary mesh, chart, metadata, `MUR235/run.cfg`, and original warm `initial.dat` when applicable.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/history.py prepare \
  --level "$LEVEL" --stride 1000 --output-directory "$NEW_PREPARED_DIR"
```

Use the printed plan SHA-256 and freshly prepared deck when the owner issues the normal solver. The native run must have its original relative mesh and warm-start paths. The preparation changes only `WRT_SURFACE_OVERWRITE=NO` and the surface frequency in `OUTPUT_WRT_FREQ`. Keep its separately specified original restart frequency. Retain the genuine `run.cfg`, entering `initial.dat` on warm starts, `history.csv`, `surface_flow.dat` and all `surface_flow_*.dat` files, plus the referenced mesh and chart files. Use the ordinary project environment to collect the trace.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/history.py collect \
  --level "$LEVEL" --run "$NATIVE_CASE_DIR" --plan "$NEW_PREPARED_DIR/plan.json" \
  --plan-sha256 "$PLAN_SHA" --out "$NEW_HEAT_TRACE"
```

Steady single-zone SU2 labels surfaces with the zero-based inner index, starts periodic writes at a positive multiple of the stride, and force-writes at termination. Thus a stride of 1,000 on the original 10,000-update middle case gives 1,000, 2,000, …, 9,000 and 9,999. The sampler independently verifies all scheduled indices through the surviving history, the terminal alias, restarts, full blade connectivity and native arc coordinates. It outputs a separate absolute mean in W/(m² K) for each surface and its content hash. Exit 2 indicates unusable inputs. A completed sequence describes the saved updates; time between them and eventual steady convergence need separate evidence. In an archive or cloud return, the owner must independently attest the actual occurrence, issue, original field and output hashes. This command itself neither issues a solver nor authenticates remote execution.

At ten numbered samples plus the working alias, matching the original middle and fine file sizes needs about **1.81 MB and 2.25 MB** respectively (1,000/1,250 strides). Actual byte counts and write overhead depend on the run. A single physical surface is enough for an endpoint replay but leaves its preceding thermal history unknown.

## Replay the spatial resolution of the MUR235 heat profile

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/spatial.py
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/spatial.py --profiles 121
```

The first command compares the two successive public three-grid studies. It uses the ordinary 5% pointwise mesh rule and exits 1 for the reproduced numerical failure. The 0.64/0.512/0.4096 whole-blade mean reaches 3.684% uncertainty, while 941 of 1,493 canonical blade locations remain unresolved. Across the same 393 historical positions, 243 remain unresolved, compared with 273 on the preceding 0.8/0.64/0.512 ladder. Both finer fields ended at their 2,501-update caps. The replay reports full and truncated coordinate coverage separately. The second command prints all three native HTC profiles, their two signed arc coordinates and input hashes. Use `--profiles 120` for the preceding ladder. Both commands run from the pinned public solver output alone. [Native profile fixture](spatial-121.json.gz) · [Numerical results and scope](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-spatial-refinement/RESULT.md)

## Replay the later MUR235 heat and force windows

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/phase_refinement.py --mean-mesh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/phase_refinement.py
```

The first command checks the whole-blade mean against the 6% engineering limit. It passes all three registered comparisons. With both finer grids at update 2,501 or 4,500, the estimated mesh uncertainty was 3.684% or 5.669%, respectively. With each finer grid 592 updates past its limiter freeze, it was 3.548%. The coarse reference uses its original update 12,500 throughout. The 5.669% reading exceeds the historical 5% limit. [Engineering and historical outcomes](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-grid-04096-paired-phase/engineering-replay-20261201.json)

The second command exits 1 for the local heat profile. At update 4,500, 908 of 1,493 blade positions remained unresolved. The fine-grid final sideways-force monitor was 1.03215 × 10⁻⁷, inside the engineering window of 1.05 × 10⁻⁷ and above the native SU2 limit of 1.0 × 10⁻⁷. The final engineering window passed. Heat still moved 0.246% between the first passing window and the final reading. Both commands use the saved public profiles and monitor histories. [Native measurements](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-grid-04096-paired-phase/RESULT.md)

## Request surface snapshots in a stationary cascade study

Set `cascade_surface_interval: 1000` in the simulation’s `settings` to collect the full Tecplot blade, inlet and outlet surface at native inner indices 1000, 2000 and so on, plus the final index. SU2 counts the first update as index zero. A 2,501-update study writes numbered files at 1000, 2000 and 2500, plus the terminal alias `surface_flow.dat`. The normal binary restart keeps its own frequency. The study result’s `surface_samples` lists the requested files from the surviving solver invocation. Local and cloud collection use the same names. A different cadence gets a separate solve key, and a cached result missing a requested snapshot must run again.

## Separate first-layer and overall refinement effects on blade heating

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/crossed_grid.py
```

Four public MUR235 cold-start runs cross two blade grids with two first-layer heights. Both meshes in each fixed-outline pair share every blade vertex and arc coordinate. Changing the first height also moves the outer passage points by up to 0.130 mm on the middle grid and 0.074 mm on the fine grid. At update 3,951 the thinner layer stack raised the heat-transfer coefficient at +15 mm by 3.95 or 17.14 W/(m²·K). Refining the rest of the grid at fixed first height lowered it by 67.02 or 53.84. The two fine runs still had 7.54% and 1.33% instantaneous inlet/outlet flow difference. This comparison diagnoses a transient mesh effect. [Method, field checks and timings](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-crossed-grid-03951/RESULT.md)

The command returns the point and segment measurements, whole-blade mean, signed wall heat, port flows and differences along both refinement paths. Use `--updates 65` to compare the preflights. Use `--input PATH` for a replacement JSON or compressed JSON following the same four-arm fixture format. The reader verifies the bundled fixture by hash. Replacement packets must supply native source digests, matching wall identities, deck and solver, and the same rank and update counts, cold-start convention and coordinate coverage.

For the warm version, run `.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/crossed_warm.py`. Four saved 101-update runs completed in 16.90 seconds of combined host time. Both changed grids stayed within 1% of the corresponding control’s blade heat from update 9 onward. At +15 mm the two fixed-height middle-to-fine changes were −69.89 and −61.12 W/(m²·K). The warm starts came from the original middle and fine fields. The command reports the initial offsets and the changes after the solver advanced them. [Starting fields and four native endpoints](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-crossed-warm-101/RESULT.md)

Restoring the outer passage while keeping the blade and its first layer fixed changed total blade heat by +0.018% and −0.040% on the two grids after 101 updates. The comparison includes the cells joining the passage to the outer wall layer. [Four paired native returns](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-fixed-passage-warm-101/RESULT.md)


## Along-blade spacing at 101 updates

The four public MUR235 restarts compare two blade-spacing targets, 0.512 and 0.4096 mm, on each of two passage grids. All four use a 0.8192 µm first layer. Run the comparison from a checkout with the project Python environment. It reads the four saved blade profiles in a 38,382-byte fixture and needs no solver or external archive.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/blade_spacing.py
```

| Side and signed distance from the leading edge | Length where both grids predict less heat transfer | Strongest shared decrease by integrated magnitude | Mean decrease there, middle / fine |
| --- | ---: | ---: | ---: |
| Pressure, −65.29 to 0 mm | 46.58 mm | −33.22 to −20.09 mm | 24.03 / 26.61 W/(m²·K) |
| Suction, 0 to +86.53 mm | 42.25 mm | +11.18 to +24.02 mm | 43.96 / 38.72 W/(m²·K) |

At +15 mm, reducing the along-blade spacing lowered the coefficient by 66.75 and 58.23 W/(m²·K) on the middle and fine passage grids. At −21.55 mm the decreases were 2.99 and 4.62. Across the original 7.84 mm suction strip, the mean absolute difference between the two ordinary grids was 44.97 W/(m²·K). Matching their blade spacing reduced that difference to 6.08 at the finer spacing or 8.15 at the coarser spacing. [Native profiles and provenance](blade-spacing-137.json.gz)

Use `--json` for all four absolute profiles' summary measures, original signed blade heats, and every shared-sign region. The reader interpolates between the native knots on each blade side. It splits segments where either spacing effect changes sign or where their magnitudes cross. It ranks each like-sign region by the integral of the smaller magnitude common to the two cores. This gives short spikes less weight and requires no cutoff. The two cores have different warm donor histories, and the changed spacing also affects the outer passage mesh. The measurements describe these 101-update restarts. The four original U101 runs took a combined 12.57 solver seconds and 17.02 host seconds on 15 local MPI ranks. Replaying the packaged profiles in an isolated directory took a median 0.097 seconds across five invocations, including Python startup. [Replay](blade_spacing.py) · [Archive extractor](extract_blade_spacing.py)

## Matched spacing on the middle and fine passage grids

The public #140 replay compares the full blade heat-transfer profiles at updates 101, 2,501, 3,251 and 4,501. Both meshes have a 0.4096 mm blade-spacing target, a 0.8192 µm first height and a limiter freeze at iteration index 3,907. Run the following command from the OpenCAD root. [Portable replay](matched_spacing.py) · [Bound inputs](matched-spacing-140.json.gz)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/matched_spacing.py
```

At update 4,501 the profiles agreed within 5% of the fine-grid heat-transfer coefficient over 148.953 of 151.823 mm. They exceeded 5% over 2.869 mm. The comparison splits each native linear segment where the limit is crossed and measures physical length. It independently replays the accumulated blade-heat change and the outlet mass-flow and two blade-force monitors. Both grids passed those engineering checks together during updates 3,527–4,058 and 4,496–4,501. The fine grid's four native stopping coefficients had yet to meet their stricter condition. The two-grid result supplies neither a three-grid uncertainty estimate nor a sensor comparison. [Native result](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-same-blade-spacing-fine-140/RESULT.md)

For a new capture on these two enrolled meshes, use `--candidate MANIFEST --candidate-sha256 DIGEST`. The manifest names a common one-based update, both capture directories and SHA-256 digests of the files as stored. Each role supplies its applied `run.cfg`, mesh, warm-start field, guest receipt, native CSV history and numbered blade surface. The reader checks their identities, rank and solver record, original chart and connectivity, and the surface-integrated heat against the selected history row. The command exits 0 after a successful measurement, including when some blade length exceeds 5% or the monitors miss. Invalid input exits 2. The packaged demonstration replays without the native archive. [Native manifest example](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-matched-spacing-replay-140/native-index.json) · [Archive extraction](extract_matched_spacing.py)

## Compare local and average heat on three passage meshes

Run `.venv/bin/python -IB opengrid/bench/reproductions/ls89_mean_heat/fixed_passage.py` for the public MUR235 blade. At update 4,501 the production mesh study found 863 of 1,754 positions unresolved across the three passage meshes. The default command returns 1 for this local failure. Adding `--quantity mean` returns 0 for the 0.427% uncertainty in the blade average. Each measurement takes about 0.10 seconds with the packaged data.

To measure new outputs on the same three grids, use `--surfaces COARSE MIDDLE FINE`. Supply the original numbered SU2 surfaces for a common update. Each directory must contain its applied `run.cfg`, `input/mesh.su2` and native `history.csv` (plain or gzip-compressed). The reader checks the applied deck, mesh, physical blade positions and the surface’s signed heat against its history row. A mismatched input returns 2. All three grids use a 0.4096 mm maximum blade spacing and a 0.8192 µm first layer. These comparisons assess the sensitivity to changes in the passage mesh. [Measured run and controls](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-fixed-passage-profile-replay-142/RESULT.md)

### Initial heat after a change in wall spacing

For a public MUR235 warm transfer, `wall_transfer.first_gas_energy` computes the first interior cell’s total energy from the donor’s signed gas-to-wall gradient at the matching physical position along the blade. Supply the target’s measured normal distance and its already reconstructed wall gas temperature. Each donor sample carries its arclength weight, wall gas temperature, first gas temperature and projected first-cell distance. The original and treated native restarts, full blade profiles, independent field reader and gas/port inventories are available in the [two-gradient transfer study](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-two-wall-gradients-143/RESULT.md).

To compare a pinned public heat report’s bounded initial heat to its native donor, run `python -IB opengrid/bench/reproductions/ls89_mean_heat/warm_start.py --report <public-heat.json> --sha256 <sha256>`. The heat check covers the entering field. Mesh convergence and comparison to the rig use subsequent native measurements.
