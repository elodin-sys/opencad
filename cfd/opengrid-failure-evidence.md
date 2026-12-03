# OpenGrid failure evidence and replay guide

**December 1, 2026.** None of the three public machines has passed the independent validation campaign. On saved records from several builds, 10 of 24 short engineering checks pass, 11 fail, and three lack inputs. A short check can answer a question such as “did any blade point fall below 100 K in these 20 updates?” The answer applies to the named mesh, starting field and time span. A full validation requires one identified release, its healthy comparisons, refinement across mesh sizes and an independent score. [24 measured checks][inventory] · [Campaign rules][qualification] · [Stage 35][formal-stage] · [Rotor 37][formal-rotor] · [LS-89][formal-ls]

“Replay” below means reading a saved measurement or recomputing it from retained files. “New measurement” means the required solver state, later time span or rig observation has yet to be collected. The short-check names can be supplied to the reader one at a time. The recorded numbers in the tables also let someone use this guide without the large run archive. [Reader instructions][repro-readme] · [Experiment register][attempts]

## Stage 35 — two compressor rows

| Failure and classification | What the trials establish | Shortest useful replay and remaining question |
|---|---|---|
| Cold blade tips in developed flow. **Coarse short test passed. Fine-grid failure open.** | With the ordinary mesh the developed rotor reached 63.55 K by update eight. Reshaping the tip raised the eight-update minimum to 120.73 K. Completed #293 measured both full fields at update 20. The minimum was **103.70 K**, stage mass mismatch was **0.087%** (limit 0.40%), and all four between-row balances held through update 20. The coldest vertex cooled at every update. The unchanged control ends at update eight. | Read the #293 full-field receipt and the paired #292 comparison. On the fine grid `mature-peak-eight-update` still fails. Keep the #278 warm restart to trace the first bad native point. Behavior beyond coarse update 20 requires new measurement. [Completed #293 and replay script][stage-293-complete] · [Paired control][developed-eight-pair] · [Fine restart][full-restart] |
| Cold tips and flow during ordinary startup. **Open.** | A wall-energy change kept one vertex warm but increased the cold-point count from 3 to 14. Shaping the tip improved the full-field minimum to 92.11 K at update 12, below 100 K. Whole-stage flow error reached 2.48%. Moving an already cold field onto that mesh left four points below the floor. A fresh coarse checkpoint passed its temperature check. | Run the recorded twelve-update reader below or select `five-update-tip-flow`. Select `prepared-checkpoint` to see the original fine input already cold (7.67 K). Check the native point before and after the wall-speed operation. Keep the cold return and the separately acquired warm control. [Twelve-update return][relocated-twelve] · [Transfer][direct-transfer] · [Wall treatment][wall-work] · [Coarse checkpoint][checkpoint-290] |
| Peak pressure, mass flow and near-stall search. **Open. Three candidate inputs missing.** | Peak pressure missed by 2.305% (limit 2%), peak flow by 1.004% (0.40%). Near-stall flow was 13.15–13.93% high. Startup ramps got the stator alone to 0.285%, while whole-stage errors remained 0.926–0.962%. | Inspect peak and near-stall histories first. Fresh evidence must bind the exact two-zone fields to the issue that produced them. `nearstall-first-final` needs the coarse search-step-12 pair and a separate healthy source. `final-entrance-packet` needs the fine first-final input and winning receipt. `pressure-repeat` needs that input plus the fine pair after 8,339 final updates. Their missing-input report identifies the shortest prospective captures. [Peak][october-wide] · [Near stall][stall-search] · [Ramps][both-rows] · [Missing packets][missing-inputs] |
| Outlet pressure at startup and later. **Open.** | Repairs reduced unresponsive outlet rings from 41 to 3. Across the historical series 557 of 6,401 readings still missed ±250 Pa. | Select `final-start` (26 existing rows, largest error 314.88 Pa) and `outlet-window` (44 rows, 764.13 Pa). The histories locate failures. A native rerun of the same windows needs the two fine-grid inputs above. [Full series][pressure-means] · [Ring repair][ring-switch] · [Short checks][inventory] |
| Transfer between the two rows. **Developed mass and energy checks passed. Startup and paired comparison open.** | Six long endpoints passed mass and energy. At startup the two errors were 1.24% and 1.23% (each limit 0.20%). Two developed comparisons put tangential momentum error at 0.131% and 0.109% (limit 0.12%). One restart had a 6.97 kW energy leak. | Compare `mature-interface` with `paired-interface` using the same candidate. Keep the early and developed station histories and the signed flux measurements from each side. A single end value cannot identify where energy was lost. [Endpoints][flow-audit] · [Startup][stage222] · [Momentum][frozen-107] · [Leak][face-scale] |

## Rotor 37 — one compressor row

| Failure and classification | What the trials establish | Shortest useful replay and remaining question |
|---|---|---|
| Pressure near stall. **Peak mesh spread passed. Near-stall spread open.** | The matched peak-pressure spread was 0.528% (limit 0.55%). Near stall it was 1.85% (0.50%) and numerical uncertainty was 8.42% (5%). One common outlet setting produced 17.79–19.40 kg/s across the meshes. | Select `peak-pressure-ladder` for the healthy control. Read the common-command near-stall comparison before interpreting spread at a matched flow. The near-stall ladder still needs a reproducible operating point. [Peak][rotor-limit] · [Near stall][profile-grid] · [Common command][nearstall-shared] |
| Low efficiency and high casing temperature. **Open. Rig evidence needed.** | Efficiency reached 86.11% (minimum 86.72%). Probe and turbulence changes did not explain the bias. Widening the tip gap moved casing means −0.028 to +0.069 K over five steps. The outlet change cooled its own station by 0.399 K but changed the blade exit by 0.000004 K in three steps. All 84 casing estimates remained at least 2 K high. | Select `matched-thermal` or run the portable temperature reader below. Preserve both short experimental arms and the midspan control. Comparing against the physical rig needs same-shot pressure, temperature and probe calibration near 20.31 kg/s. [Official score][rotor-score] · [Gap][clearance-rings] · [Outlet][radial-outlet] · [Rig inputs][rotor-rig] |
| Terminal settling and solver memory. **Criterion missed. Resource repair demonstrated for 50 updates.** | The density residual fell 90-fold against a 1,000-fold criterion. The memory repair used 155 GiB within a 348–349 GiB limit during 50 of 15,625 intended updates. | Read the five terminal windows and memory-growth record. The 50-update measurement establishes initial headroom. Whole-run memory and terminal convergence require a later field or a longer observation. [Settling][rotor-stop] · [Memory][fourth-headroom] |

## LS-89 — stationary turbine vane

| Failure and classification | What the trials establish | Shortest useful replay and remaining question |
|---|---|---|
| Pressure, integrated load and outlet instruments. **Decided model-form/source failures; rig evidence needed.** | MUR47 pressure-derived Mach error was 0.0482 (limit 0.030). MUR43 and MUR45 loads fell 1.65% and at least 2.88% below the lab bands. The periodic control-volume momentum balance fixes the load near the computed value at the prescribed pressures, and independent RANS codes miss on the same side. The same six of 24 outlet readings miss on all three grids and cannot be tied to the scored shots. | Preserve `pressure-load` and `outlet-station` as failures; do not tune another periodic outlet model. Reopen on the shot IDs, channel map, calibrations, pitch origin and tailboard geometry in the records request, or a prospectively specified finite five-vane rig model. [Records request](ls89-rig-record-request.md) · [Pressure][mur47-bound] · [Loads][ls45-vector] · [Reynolds match][ls-reynolds] · [Outlet coordinates][outlet-coordinate] |
| Local blade speed. **Engineering mesh check passed.** | With the nonsingular `max(5%, 0.005 Mach)` station limit, the archived stock finest pair and the new VAN_ALBADA_EDGE 0.8/0.64 pair pass every station. Candidate 0.64/0.512 pairs also pass MUR43 and MUR47 at every common station. The three-level GCI remains ill-conditioned at isolated nonmonotone knots and is reported separately. | Keep the finest-pair check and the four-level diagnostic; the official experimental pressure-profile score is unchanged. [Saved fixture and command][mach-reader] · [Station readback][blade-mesh] |
| Heat during startup and under refinement. **Mean and restart checks passed on the candidate.** | VAN_ALBADA_EDGE cold starts converged on all three grids at 576.37 / 577.04 / 578.65 W/(m²·K), GCI 1.49% against 5%. Final-1,000-update heat variation was below 0.010% on every level. A five-update same-grid fine restart changed terminal heat by 0.000017%, against 0.25%. | Retain the registered fields and histories for release qualification. Laboratory heat accuracy remains optional and model-form dependent. [Qualification][qualification] |
| Matched-wall heat and geometric fidelity. **Numerical spacing sensitivity explained. Heat accuracy open.** | The earlier 15% same-polygon spacing response came from the frozen node limiter making faceted wall nodes first order. Edge-based Van Albada reduced the matched-strip difference to 0.8% and the formal three-grid mean spread to 0.4%. The mesher’s wall-outline option remains useful for nose fidelity, but a third spacing run is no longer needed to explain the original response. | Preserve the matched pair as the failing control and the registered limiter ladder as the repair. The optional lab comparison still needs transition/turbulence-scale evidence. [Mesh pair][fixed-polygon] · [Heat pair][same-wall-heat] · [Earlier lab comparison][heat-profile] |

## Secondary failures

| Case and classification | Findings and next discriminating comparison | Smallest saved replay |
|---|---|---|
| Sliding annulus. **Interface coverage repaired. Energy and drift open.** | Rounding the rims cleared the 94.5% coverage floor. Energy imbalance was 36.65% (limit 5%), and viscous work accounted for 87% of the gap. Flow and torque changed 19.93% and 2.50% across turns (limit 1%). The separate rotating-cylinder test had a larger wall offset than the flowing annulus. Check a subsequent matched turn for drift and the wall-work contribution over complete turns. | Read the saved per-turn energy and run the period-drift reader on the 1,192-step history. Retain the compressed instrument CSVs, signed energy terms and original rejection. [Energy][mesh-work] · [Period integrals][fuel-evidence] · [Drift reader][slide-read] · [Cylinder control][cylinder] |
| BabyJet-T1 shaft power. **Open. Short intervention measured.** | A full revolution missed energy balance by 1.90 W (allowance 0.459 W). Midpoint interpolation reduced the gap to 0.743–0.802 W over three developed intervals, almost entirely through temporary storage of kinetic energy. A complete developed revolution measures persistence after storage settles. | Run the four-row developed fixture below. It includes both original native CSV histories. [Full-turn intervals][baby-angles] · [Developed native comparison][baby-developed] · [Fixture][baby-read] |
| Delft row-to-row transfer. **Startup open. Developed control passed.** | The first treatment passed 8/9 startup tests but reversed one row. A revision passed 2/9 at startup and 9/9 in developed flow. Switching at update 10 reduced final mass error from 3.50% to 3.16%, while mean energy error grew by 5.44 kW/m. The next comparison needs each row’s signed mass and energy on the same incoming state. | Apply the one-step reader to the two archived paths listed in the policy. Then inspect the later selector and 40-update stock comparison. [Policy and native paths][delft-policy] · [One-step reader][delft-read] · [Revision][delft-live] · [Mass][delft-matched] · [Energy][delft-energy] |
| File writers. **Content passed. Timing repeatability open.** | All 18 outputs matched. CGNS throughput rose 49% on the plain mesh and fell 39% on the tip-gap mesh (0.017 s on a 3.23 s run). Each has its own baseline. Attached timing variation reached 12.13–25.03% for CGNS and 8.01% for one OpenFOAM writer (6% limit). A faster patch check saved under 0.06% overall. | Recompute timing from the 20 saved process records. A fresh same-build comparison on independent storage would test whether storage variability dominates. [Byte checks][writer-installed] · [Timing and raw samples][writer-quiet] · [Timing reader][writer-read] · [Patch check][writer-rotation] · [Storage trial][storage] |

## Replaying saved evidence

Run from the primary OpenCAD checkout with its retained archive. Some native readers assume its original location, `/Users/stdio/dev/opencad`. The first command uses the project Python environment, takes about 24 seconds on the recorded host and returns 2 because three inputs are missing. For a single named control append `--case stage-35 --control outlet-window`, substituting the case and control of interest. The archived mixed candidate is a diagnostic inventory. The remaining Stage 35 controls that passed were `periodic-leak-wall`, `mature-interface`, `checkpoint-temperature` and `portable-images`. Rotor 37 passed its other six controls. [Candidate][inputs] · [Inventory][inventory] · [Control meanings][repros]

```sh
review=results/_spikes/opengrid/_recovery-review
m9="$review/m9-takeover"
manifest="$m9/stage35-incremental-points/coarse-checkpoint-290/mixed-short-checks/candidate.json"
.venv/bin/python -IB opengrid/bench/reproductions/run.py --candidate "$manifest" --archive-root "$PWD"
```

For a short, saved example on each machine, use these commands in the same shell. A failing scientific check in the first three commands returns 1. The secondary readers print the measured outcome. A successful computation can report a physical failure.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/nominal_pair.py --through-twelve
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/reproduce.py --short-stress
python3 -IB opengrid/bench/reproductions/ls89_outlet_instruments/check.py
python3 -IB opengrid/bench/reproductions/babyjet_turbine_energy/check.py --phase developed
.venv/bin/python -IB "$review/hb368-rollout/foam-restart-validation/flow-circular-rims-20261130/period-drift/read.py"
python3 -IB "$review/m10-release-candidate/cgns-hex-block-delivery-20261201/two-fixture-quiet/quiet-after-contention/reduce.py"
```

This Delft example reads the prospective acceptance rules and both independent one-step readbacks. The adverse case reproduces eight of nine passes and returns 1. The developed comparison passes nine and returns 0. The revision's two-of-nine startup result is in a separate selector record. [Original policy][delft-policy] · [Revision][delft-live]

```sh
python3 -IB - "$m9/failure-reproductions-20261129/delft-blade-minimum-policy-20261130.json" <<'PY'
import json
from pathlib import Path
import subprocess
import sys

policy = json.loads(Path(sys.argv[1]).read_text())
for name, source in policy["runs"].items():
    result = subprocess.run([sys.executable, "-IB", policy["reader"], source["run"]])
    print(name, "exit", result.returncode)
PY
```

## What must travel with the evidence

The [historical archive guide](opencad-archive-retention.md) lists the complete signed editions, the retained Stage 35 native inputs, and the compact records for older campaigns.

- **Portable replay inputs.** Keep the readers, fixture histories and manifests under `opengrid/bench/reproductions/`, the exact mixed-candidate manifest, its named dependencies and the independent scorecards. Several saved comparisons use original relative paths or verify file hashes. [Short suite][repro-readme] · [Candidate][inputs] · [Qualification][qualification]
- **Native restart evidence.** For #293 retain both arms, the reversible field archives, mesh identity, three histories, issue and collection records, host and guest endpoint receipts and the independent verifier. The untreated control ends at eight updates. Keep the warm #278 fine pair and its reconstruction inputs separately. For Rotor 37 and LS-89 retain matched case identities and both sides of the operating-point or mesh-spacing experiment. [#293 package][stage-293-complete] · [#278 fine input][full-restart] · [Casing pair][clearance-rings] · [LS-89 pair][fixed-polygon]
- **Short comparisons and historical results.** The secondary readers need their native histories. For sliding energy also keep the two compressed observer streams, their native witness and the original period terms. Delft needs both files in each policy-listed directory (`read-01.json` and `independent-readback.json`). Writer timing needs both raw run records, process samples, host controls, qualification and writer manifests. One-line verdicts preserve decisions but cannot regenerate these comparisons. [Sliding records][mesh-work] · [Delft policy][delft-policy] · [Writer records][writer-quiet]
- **Missing evidence.** The three Stage 35 candidate inputs, missing experimental channels, and unobserved future states remain explicit gaps. Preserve the record of what was searched, each physical acceptance limit, and the failed trials. [Gap inventory][missing-inputs] · [Rotor rig][rotor-rig] · [LS-89 rig][ls-rig] · [Experiment register][attempts]

[inventory]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/coarse-checkpoint-290/mixed-short-checks/all-24.json
[qualification]: ../opengrid/bench/reproductions/CAMPAIGN-QUALIFICATION.md
[formal-stage]: ../results/build123d/stage-35/scorecard.json
[formal-rotor]: ../results/build123d/rotor-37/scorecard.json
[formal-ls]: ../results/build123d/ls-89/scorecard.json
[repro-readme]: ../opengrid/bench/reproductions/README.md
[attempts]: ../truth/calibration-log.yaml
[stage-293-complete]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-relocated-twenty/qualified-return/RESULT.md
[developed-eight-pair]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-stock-relocated-eight/comparison.json
[full-restart]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/fine-u201-complete-restart-278/RESULT.md
[relocated-twelve]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/relocated-tip-twelve-updates/native-12/verified.json
[direct-transfer]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/original-mature-field-on-relocated-tip/RESULT.md
[wall-work]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/two-ring-wall-work/RESULT.md
[checkpoint-290]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/coarse-checkpoint-290/mixed-short-checks/RESULT.md
[october-wide]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/october-wide-rotor-loading-257/RESULT.md
[stall-search]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-terminal-routing/search-boundary/ordinary-guard-20261201/RESULT.md
[both-rows]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/two-row-startup-ramp-274/portable/replayed.json
[missing-inputs]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/missing-input-recovery-20261201/final-entrance-campaign-scope/RESULT.md
[pressure-means]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/pressure-response-by-row-20261130/pressure-window-bias.json
[ring-switch]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/giles-outlet-span-switch-20261201/RESULT.md
[flow-audit]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/matched-peak-flow-history-20261201.json
[stage222]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fresh-start-onset/steady-restart-phase/physical-issue/independent-readback/RESULT.md
[frozen-107]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/mature-frozen-station-107-current-limits-20261201.json
[face-scale]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/peak-surface-audit-20261130/assembled-interface-physical-scales-20261201.json
[rotor-limit]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/operating-point-jump/common-pressure/flow-sensitivity/three-grid-matched-target-168-policy-055-20261201.json
[profile-grid]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/nearstall-original-flow-20261201/RESULT.md
[nearstall-shared]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/nearstall-original-flow-20261201/same-command-search.json
[rotor-score]: ../results/build123d/rotor-37/scorecard.json
[clearance-rings]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/flow-match-search/matched-flow-thermal-readiness/clearance-window-custody/paired-wall-distance/connected-gap/wall-consistent/native-five/guest-local-recovery/axial-temperature-response/physical-rings/readback.json
[radial-outlet]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/radial-outlet-u242/three-update-window/axial-response/readback.json
[rotor-rig]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/MATCHED-INSTRUMENTS.md
[rotor-stop]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/search-step-recovery/terminal-admission/exact-terminal-window/final-five-windows-20261130/readback.json
[fourth-headroom]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/fourth-grid-process-memory-20261201/repaired-final-growth-headroom.json
[mur47-bound]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur47-design-rms-tap-count-bound-20261201.json
[ls45-vector]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur45-force-vector-steady-windows-20261201.json
[ls-reynolds]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur43-settled-reynolds-132/RESULT.md
[outlet-coordinate]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur43-outlet-coordinate-audit-146/RESULT.md
[endwall-capture]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/outlet-fig3/endwall-station-receiver/RESULT.md
[ls-rig]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/rig-operating-records/shot-traverse-custody/RESULT.md
[mach-reader]: ../opengrid/bench/reproductions/ls89_blade_ladder/README.md
[blade-mesh]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/canonical-wall-coordinate/station-sampling/RESULT.md
[nose-layer]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur43-fixed-wall-normal-ladder-replay/RESULT.md
[cold]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-crossed-grid-03951/observed-windows.json
[three-stable]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-fixed-wall-coarse-middle-seed-142/three-way-stability.json
[two-gradients]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-two-gradient-coarse-startup/RESULT.md
[three-blade]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-middle-core-third-blade-cap-144/RESULT.md
[fixed-polygon]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-same-polygon-nested-strip/RESULT.md
[same-wall-heat]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-same-polygon-nested-strip-heat/comparison-U3251.json
[heat-window]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-same-polygon-nested-strip-heat/paired-window-U3251.json
[crossed-heat]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-nested-crossed-wall-operator/readback.json
[heat-engineering]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-nested-crossed-wall-operator/engineering-readback.json
[sensor-admission]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-frozen-sensor-admission-20261201.json
[wall-product]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/planar-wall-deviation-product-20261201/public-156.json
[heat-profile]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/mur235-heat-profile-design-policy-floor-20261201.json
[mesh-work]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/corrected-energy-prefix-20261130/complete-revolutions/RESULT.md
[fuel-evidence]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/corrected-energy-prefix-20261130/complete-revolutions/periods.json
[slide-read]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/flow-circular-rims-20261130/period-drift/read.py
[cylinder]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/rotating-cylinders-work/wall-face-location/RESULT.md
[baby-angles]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/babyjet-sst-viscous-work-20261130/energy-phase-intervals-20261130.json
[baby-developed]: ../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/babyjet-convection-schemes-20261201/mature-four-update/verified.json
[baby-read]: ../opengrid/bench/reproductions/babyjet_turbine_energy/README.md
[delft-policy]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/delft-blade-minimum-policy-20261130.json
[delft-read]: ../opengrid/bench/reproductions/delft_startup.py
[delft-live]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/delft-fresh-interface-20261201/native-selector/native-03/result.json
[delft-matched]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/delft-fresh-interface-20261201/native-selector/matched-stock-40/result.json
[delft-energy]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/delft-fresh-interface-20261201/native-selector/matched-stock-40/energy-transport-split.json
[writer-installed]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/RESULT.md
[writer-quiet]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/two-fixture-quiet/RESULT.md
[writer-read]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/two-fixture-quiet/quiet-after-contention/reduce.py
[writer-rotation]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/openfoam-cyclic-rotation-20261201/result.json
[storage]: ../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-final-hash-buffer-20261201/RESULT.md
[inputs]: ../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-incremental-points/coarse-checkpoint-290/mixed-short-checks/candidate.json
[repros]: ../opengrid/docs/failure-reproductions.md
