# Three public failure checks

For a short Stage 35 startup comparison, the [fine restart collector](stage35_startup/README.md) follows five rotor wall temperatures from U201 through U222 and compares the stage stations with the archived uninterrupted run.

From the repository root, run the following command with Python 3.10 or later.

```sh
python3 -IB opengrid/bench/reproductions/public_cases.py
```

It uses 30,650 bytes of compressed measurements and needs no solver, cloud account or project installation. On the development Mac, seven fresh invocations had a median wall time of 0.05 seconds, including Python startup. The original data give exit 1. Each machine reproduces one specific observed problem.

| Machine | What the command measures | Original result |
| --- | --- | --- |
| Stage 35 | Stator outlet pressure over 44 consecutive updates. | Seven readings miss the ±250 Pa band. The first is at update 8,363. |
| Rotor 37 | Outlet-to-inlet total pressure ratio on three progressively finer meshes, at the public peak operating point. | The change grows from 0.00099 to 0.01525. The full span also exceeds the narrow exception in OpenCAD's mesh study. |
| LS-89 | The full range of predicted Mach number around one passage at the public MUR43 instrument plane. | Ten of 24 published measurements are outside the range on each of three grids, even allowing for the plotted symbol size. |

Rotor 37's **near-stall total-temperature ratio** has a separate, owner-approved mesh-spread limit of **less than 0.56%**. Its three archived values give **0.55210%** and pass that check with the current setting. The estimated mesh uncertainty is 2.43719% against the 5% limit. The current peak-pressure design allows a spread below 0.55%. The original 0.78748% misses both the historical 0.50% limit and the current one. The three shared-pressure readings span 0.19271%. The archived score and the short engineering result use different operating histories. The original scorecard records the earlier decisions. [Rotor 37 numerical settings](../../../designs/rotor-37/assembly.yaml) · [Threshold and scope tests](../../../tests/test_su2_mesh_spread.py)

For one machine, append `--case stage-35`, `--case rotor-37` or `--case ls-89`. To check new measurements, append `--candidate PATH`. For Rotor 37, use the project Python and add `--design-limits` to apply the current peak-pressure setting. The ordinary 24-check candidate command reads this setting automatically. The portable public replay retains its historical numerical limit. Exit 0 means the selected inputs pass these specific checks, exit 1 identifies a reproduced failure, and exit 2 identifies incomplete or unreadable evidence. A full validation still uses the independent scorer, the other observables and the assembly checks. [Campaign handoff](../../HANDOFF.md)

For the Rotor 37 gas-correction experiments, `python3 -IB opengrid/bench/reproductions/rotor37_patch_residuals/check.py` checks seven neighboring cells and their upstream control in about 0.03 seconds. Two alternatives restrict the correction to the shock. [Native measurements and commands](rotor37_patch_residuals/README.md)

## Rotor 37 decision replay and probe audit

The November 28 official score had three required passes, one experimental miss and three unresolved mesh comparisons. On those same nine native returns, the approved near-stall temperature rule gives **four passes, one miss and two unresolved** under the original scoring arithmetic. Near-stall temperature changes to a pass. Peak and near-stall pressure remain unresolved. The separate shadow policy still returns **HOLD** for six of the seven required quantities, including near-stall temperature. Only choke flow passes that policy. All six targeted final inlets met their prescribed flow range. [Archived dispositions and current-rule comparison](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/postscore-route/decision-replay-20261201/readback.json)

With the OpenCAD dependencies installed, point this command at the sealed November 28 directory containing `manifest.json`. In the archive checkout the default path already identifies it. Exit 0 means the evidence replay completed. Missing or inconsistent evidence exits 2.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/rotor37_decision_replay.py --archive "$ARCHIVE"
```

Add `--rake-audit PATH` with a fresh directory to rebuild the current 18-radius probe measurement from all nine original surfaces. The ordinary evidence checker found 15 stale file bindings in the historical record. The new audit binds all nine surfaces and all nine geometry inputs, including the coordinate files that locate the inlet and outlet probes. It passed the exact-measurement-operator check in **19.78 seconds** on one local CPU. All 18 stations had complete sampling coverage. The standalone row comparison took **2.34 seconds** including interpreter startup. [Verified probe evidence](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/postscore-route/decision-replay-20261201/consumer-recheck.json)

The frozen official score remains **FAIL**. Calibration 137 applies the new limit to the numerical comparison and preserves the frozen experimental score. The registered D132 successor requires 12 operating returns on four grids, its own frozen settings and independent receipt. The November campaign supplies nine returns on three grids. The `truth shadow --out` command reads the latest official scorecard, so its output path cannot promote this comparison. [Calibration 137](../../../truth/calibration-log.yaml) · [D132 registration and score custody](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-four-grid-coordinator-registration/README.md)

## Rotor 37 operating-point regression

A final pressure correction can finish successfully yet move the measured flow farther from its target. OpenCAD now keeps the closer completed return and records the attempted pressure and outcome in `done.json`. A rejected correction restores the winning starting field, deck and outputs together. In the controller regression, the first final was 0.30% above target and the attempted correction was 0.90% above. The independent terminal check still uses the actual inlet measurement. Run `python -m pytest -q tests/test_su2_final_corrections.py` to exercise this path without launching SU2. [Correction regression](../../../tests/test_su2_final_corrections.py)

Run this from a checkout with Python 3.11 or newer. It needs only the standard library.

```sh
python3 -IB opengrid/bench/reproductions/public_cases.py --case rotor-37 --operating-point
```

The command returns **0** when it reproduces the old failures and verifies the repair. The archived coarse near-stall run attained **19.306415 kg/s** against **19.410 kg/s**. The November 1 scorecard counted its temperature-ratio ladder as resolved. The current OpenCAD flow check excludes this run and accepts the companion peak at **20.524479 kg/s** against **20.520 kg/s**. The 11,170-byte compressed fixture includes the original mesh metadata, issued cases, both reduced results and the scorecard witness. [Replay source](rotor37_operating_point.py) · [Public measurement fixture](public-rotor37-operating-point.json.gz)

A separate controller check uses manufactured eight-update returns. It runs the archived and current single-row drivers and intercepts their MPI requests. The old driver requested 8,000 updates at an untested 103,000 Pa. The current driver retains the tested 101,000 Pa restart and stops. The same check exercises an accepted short trial, a remaining short trial and a missing restart. The median of seven fresh processes was **0.23 seconds** in the working checkout and **0.25 seconds** in the primary checkout, including Python startup. With the project dependencies installed, `python -m pytest -q tests/test_sim_su2.py -k off_target_terminal_flow` also follows cached station files through the normal adapter, scalar and spanwise mesh studies, and scorer. [Integration tests](../../../tests/test_sim_su2.py)

To screen a new Rotor 37 mesh level at these two public flow targets, append `--candidate PATH/TO/level-1` (or another level). Supply its ordinary `mesh.json`, `cases.json` and both `peak` and `nearstall` directories with their current `started.json`, `done.json` and `result.json`. The screen compares inlet flow times blade count, the stored target bounds and the matching pressure trials. It exits **0** when both flows qualify, **1** for a complete out-of-band result, and **2** for missing or mismatched evidence. This checks terminal operating-point eligibility on one grid. The three-grid physical pressure-ratio comparison has its own command above.

## Replacement input

Use `run.py --candidate candidate.json --fail-fast` for a quick rejection while iterating. It reports the first failed or incomplete check and lists every selected check it skipped. Run without `--fail-fast` to collect the complete list of failures and missing inputs. [Example with measured wall time](../../docs/failure-reproductions.md#check-a-new-candidate)

For Stage 35 `checkpoint-temperature`, supply raw rotor and stator paths with their native SHA-256 digests. For a complete lossless native return, use `native_return` (the path to its `exit.json`), `native_return_sha256`, `rotor_sha256` and `stator_sha256`. The latter two identify the original decoded solver bytes from the same run. The checker verifies both incoming restart files against the issue, decodes the complete outputs in memory one block at a time, and checks all temperatures. A missing zone or mismatched hash leaves the pair unverified.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py --candidate "$MANIFEST" --case stage-35 --control checkpoint-temperature
```

Run `python3 -IB opengrid/bench/reproductions/stage35_search.py --archived` to reproduce the original pressure controller requesting 8,000 untested updates and its historical repair stopping that request. Both use the same two native input-deck and flow-history records. Omit `--archived` to check a recognized local driver. The output identifies the exact repaired driver it ran.

To check a new controller, pass its independently recorded guest-driver digest with `--checkout-sha256 <digest>`. Exit 0 means it stopped the exhausted search, retained the last usable pair and preserved both healthy control decisions. Exit 1 identifies a reproduced controller failure. Exit 2 means the inputs could not reproduce the recorded decks or the source digest differed. The two zone binaries here are structural test fixtures. The full Stage 35 issuer also runs the same decision test on the packaged program identified by the prepared-job receipt. Use `--prepared <input-receipt.json> --prepared-sha256 <coordinator-digest>` to reproduce that check locally.

The current driver also replays the original coarse and middle near-stall pressure searches and their successful peak controls. Checking the 26 near-stall decisions exercises the distinction between a measured collapse and a solver error at the upper pressure. [Original measured flows and restart retention](stage35_nearstall/README.md#replay-the-pressure-search-decision)

The Stage 35 coarse near-stall solver first aborted after 14 written rows. Replay the original failure and its same-grid, 8,000-update peak control from a fresh checkout in about 0.05 seconds per command. The archive lacks both flow fields that entered the failing attempt. The short check reports the recorded failure. A physical correction needs a captured failing restart. [Commands, original readings and provenance](stage35_nearstall/README.md)

The supplemental coarse Stage 35 choke replay checks 201 native outlet pressures against 100,000 ±250 Pa. Stock missed 16 times, including an excursion of 1,630.76 Pa. Using an area average on infeasible stator outlet rings brought every sample inside ±90.41 Pa. Both original solves used eight local ARM64 ranks, identical starting volumes, mesh and decks. Their inlet and outlet flow differences stayed within the registered 1% comparison limit. The complete native CSVs and compact issue, rank and return receipts travel with the reproduction. [Matched native data](public-stage35-coarse-pressure-pair.zip) · [Original engineering comparison](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128/stage35-infeasible-ring-control/paired-201/RESULT.md)

```sh
python3 -IB opengrid/bench/reproductions/stage35_coarse_pressure.py --readings
python3 -IB opengrid/bench/reproductions/stage35_coarse_pressure.py --candidate /path/to/closed-201-return --verified-sha256 DIGEST
```

The second command compares a new completed correction against the original stock. Use the paired-201 collector’s directory layout and supply its independently recorded SHA-256 for `verified.json`. A pressure or flow miss returns 1. Incomplete or incompatible evidence returns 2. The coarse pressure result is supplemental to the separate fine peak check below.

For the fine Stage 35 pressure comparison, register the plan for both windows. As each short solver return arrives, collect its file hashes in a new handback. A verified pressure or flow failure in either window rejects the candidate immediately (exit 1). One passing window and one missing return gives exit 2. Qualification requires both windows to pass. [Two-window command](#before-repeating-the-stage-35-fine-peak-pressure-validation)

For Stage 35, a single authenticated native zone can disqualify a proposed checkpoint. Supply the rotor or stator path and its digest to `checkpoint-temperature`. A single healthy zone leaves the decision incomplete. The two-zone admission command continues to check both full fields. [Subsecond example and candidate inputs](../../docs/failure-reproductions.md)

The candidate manifest accepts 24 short controls, including the short near-stall first-final comparison. They include a two-condition Rotor 37 restart check and a comparison of LS-89 pressure forces with laboratory measurements. The LS-89 whole-wall heat check reads three native surfaces in about 0.37 seconds. The original returned 9.22% grid uncertainty against the 5% limit. [Heat-transfer inputs and command](ls89_mean_heat/README.md) The [five-update Stage 35 check](stage35_five_update/README.md) replayed the candidate with a repaired temperature in 2.34 seconds and caught all four flow failures. The Stage 35 `periodic-leak-wall` check reads the failing and repaired native returns in about 6.6 seconds. [Stage 35 paired inputs](stage35_periodic_leak/README.md) The paired `moving-wall-step` control reads both Rotor 37 initial and single-update fields in about 4.3 seconds. Rotor 37’s changed-grid startup check reads the full initial restart in about two seconds. The original failed at 51,205 wall points, the first repair reduced that to 429 shared boundary points, and the corrected ordinary transfer passed at all 51,218 wall points. [Full-field command and portable sample](rotor37_wall_startup/README.md) · [Candidate manifest fields](../../docs/failure-reproductions.md)

When a worktree shares the original run archive with another checkout, supply that checkout as the archive root.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py --candidate "$MANIFEST" --archive-root "$ARCHIVE_CHECKOUT"
```

The Stage 35 prepared-checkpoint, portable-image, and Rotor 37 first-write controls read their pinned historical inputs from that archive. Candidate files still resolve relative to the manifest, and the invoking checkout supplies the maintained readers and current design settings. The same option works with a standalone `--preflight`. With the option omitted, the command reads the historical files in the invoking checkout. Campaign admission separately requires an enrolled release and its independent returns.

Rotor 37 also has a separate matched-flow station-temperature check. Its public coarse run reproduced a near-casing temperature excess at 20.30217 kg/s, with midspan inside the experimental range. It accepts a completed native candidate and checks its flow, thermal stability and mass balance before comparing temperatures. [Matched-flow temperature reproduction](rotor37_matched_thermal/README.md)

Stage 35 accepts the native CSV header and the 44 complete rows beginning at outer update 8,339. The separate `stage35_pressure_window.py` command also accepts a different starting row and length.

To screen replacements for all three at once, use `--candidate DIR` with files named `stage-35.csv`, `rotor-37.json` and `ls-89.json`. The command requires all three.

The other two cases accept a JSON object with `case`, `condition` and `levels`. Supply the three levels in order with labels `"1"`, `"0.8"`, `"0.64"` and their actual increasing integer `cells` counts.

- For Rotor 37, the condition is `peak`. Each level supplies `inlet_total_pressure_pa` and `outlet_total_pressure_pa` using the same native station reductions as the original case.
- For LS-89, the condition is `MUR43`. Each level supplies matching arrays of `position_in_pitch` and `static_pressure_pa` across a complete passage at x = 53 mm. Positions must increase from zero to one. The diagnostic keeps the public 143,500 Pa inlet total pressure and experimental readings fixed. [De Cosmo and Salvadori, Figure 3](https://iris.polito.it/retrieve/handle/11583/2761079/e384c431-53ef-d4b2-e053-9f05fe0a1d67/ETC2019-413.pdf)

The sample bundle carries the original archive, surface-field and publication digests. The Stage 35 CSV preserves its native columns and order. The Rotor 37 and LS-89 samples contain public development inputs only.

The table gives the observation-level result using the size of the plotted symbols. For LS-89, six of those ten points still fall outside the modeled range on every mesh when each pressure reading also receives an independent ±0.5% allowance. The laboratory array was on an endwall. None of the three two-dimensional meshes contains that physical wall. [Rig and uncertainty check](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/independent-rig-boundaries/REPORT.md)

The separate Rotor 37 inlet regression checks how much mass the original and corrected OpenCAD profiles prescribe through the hub slot on two public meshes. It runs with standard Python. [Reproduce the hub inlet check](rotor37_hub_inlet/README.md)

The original fine-grid Stage 35 final first missed its discharge-pressure band on reading 26. Run `python3 -IB opengrid/bench/reproductions/stage35_final_start.py --rows 25` for the healthy prefix and repeat without `--rows 25` for the first failure. Add `--history path/to/history.csv` to assess a candidate at the same 100 kPa operating condition. [Evidence and later pressure windows](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/production-pressure-window/warning-timing/RESULT.md)

Check the Rotor 37 near-casing temperature at a matched rig flow in about 0.05 seconds. The healthy midspan control is part of the same check. [Run the baseline or examine a native candidate](rotor37_matched_thermal/README.md)

For an enrolled two-zone Stage 35 final, the optional capture saves both entering flow fields and their solver settings before launch. The collector verified all 26 updates of a resumed small case. [Capture and verify a restart](stage35_final_entrance/README.md)

To verify the physical locations of the 27 public LS-89 pressure taps on a historical half-span return, run the [pressure-port reader](ls89_pressure_ports/README.md). It reports stations outside the supported chart and accepts the physical trailing-edge landmark only where the original mesh identifies it.

## Before repeating the Stage 35 fine-peak pressure validation

Use this pressure admission check before repeating the original 368-rank fine-grid Stage 35 peak at 100 kPa for its discharge pressure. It checks the first 26 updates and the 44 updates beginning at outer index 8,339. Every reading must be within ±250 Pa. Both native station flows must stay positive. On the original fine peak, the first 25 readings pass, update 25 (the 26th reading) misses by 314.88 Pa, and seven later readings miss. The original command exits 1.

```sh
python3 -IB opengrid/bench/reproductions/stage35_pressure_repeat.py
python3 -IB opengrid/bench/reproductions/stage35_pressure_repeat.py \
  --candidate "$SHORT_RETURNS" --plan-sha256 "$REGISTERED_PLAN_SHA" \
  --handback-sha256 "$INDEPENDENT_RETURN_SHA"
```

For a two-window qualification, register the candidate's executable, physical inputs, complete master deck, both entering pairs, and both short-phase plans and issue identities **before** measuring either response. Start the 26-update run at the final entrance and the 44-update run from the completed outer 8,338 checkpoint. The original fine return lacks both entering pairs. A future matched public occurrence can preserve them. Fresh native histories start at zero for each short. Both shorts may share one authenticated allocation, boot and issue ID. Smaller local mechanism tests remain available independently. [Final-entrance capture](stage35_final_entrance/README.md)

Supply the coordinator's `plan.json` and full `master.cfg` in the candidate directory. The plan names the scope `stage-35/0.64/peak/100000-Pa/final-discharge`, the `solver_sha256`, the `master_sha256`, and a `physical_inputs` mapping of the two warm zone configurations and both inlet profiles to their SHA-256 values. Its `shorts` entries, `final-start` and `late`, each contain `issue_id`, `origin_sha256` and `phase_plan_sha256`. In each same-named subdirectory, include the genuine origin receipt as `origin.json`, the normal `phase-plan.json`, `phase-permit.json`, `occurrence.json`, `active-ranks.json`, `native-receipt.json` and `case/history.csv`. The first origin is the verified final-entrance manifest. The late origin is the source's returned two-volume receipt at 8,339 completed updates. The independent receiver’s `handback.json` contains `plan_sha256` and a `shorts` mapping for the windows it has collected so far. If only one starting pair exists, a separate prospective plan may enroll just that window to screen for failure. A verified violation rejects the candidate immediately. A clean single window leaves the repeat incomplete. An unregistered companion handback is refused. Full qualification requires the prospectively enrolled two-window comparison. Each returned window supplies the digests of `phase-permit.json`, `active-ranks.json` and `native-receipt.json`. Obtain both top-level digests from their respective authorities. A candidate directory alone supplies no authority.

Exit 0 requires two independently verified windows inside the pressure and flow limits. Exit 1 reports a verified physical failure in either window, even while its companion is missing. Exit 2 reports an invalid plan or handback, or incomplete evidence with no verified failure. The report names each unavailable window. This command reads existing files. The ordinary Stage 35 issuer separately evaluates all-pass feasibility, intake and funding. A passing short component or report-only exit cannot grant pressure eligibility. [Admission code](stage35_pressure_repeat.py) · [Regression controls](test_stage35_pressure_repeat.py)

If the dedicated 44-update diagnostic stops its own solver at the first pressure failure, it can return `case/run.csv` without the full-success receipt. Preserve the signed `short-pressure-grant.json` and put its independently enrolled digest in the late plan’s `stop_grant_sha256`. The independent late handback retains the grant, `case/run.csv`, phase permit and active-rank receipt. Under `short-pressure-result/`, it retains `entry-return.json`, `engineering-window.json`, `entering-fields-verified.json`, `pressure/first-exclusion.json` and `pressure/termination.json`. Each file has its own SHA-256. The receiver verifies the matching native prefix, signed issue, boot, 368 active ranks and both entering fields. A witnessed pressure violation returns exit 1 even if the other window is missing. A partial healthy prefix cannot pass. [Failure-only receiver](stage35_pressure_exclusion.py)

Replay the Stage 35 mature coarse-peak mass and energy mismatch from one genuine solver row. [Original and candidate commands](stage35_mature_interface/README.md)

For ordinary three-machine production, a coordinator-enrolled release and independent native returns must pass the separate campaign qualification. [Full gate and issue-specific command](CAMPAIGN-QUALIFICATION.md)

Replay all 98 physical values from the two-zone Stage 35 restart in about 0.04 seconds. [Original and carried-step-size examples](stage35_restart_history/README.md)

The [public MUR43 pressure-port reader](ls89_pressure_ports/README.md#replay-the-factor-05-cold-start-failure-window) also replays the 751- and 4,413-update cold-start windows from native outputs and checks a fresh returned candidate. Both original windows survived, and the later blade pressure load remained below the experimental range.

## MUR43 outlet pressure instrumentation

The separate instrument-aware check allows the original laboratory pressure uncertainty when comparing all 24 endwall readings to each simulated mesh. It supports the historical example and an independently collected candidate. [Commands and original results](ls89_outlet_instruments/README.md)

## Stage 35 blade-tip diffusion

On the original fine-grid startup, replay the first gas update at four blade points against two separately measured cap settings in about 0.046 seconds. [First-update controls and command](stage35_startup/README.md#replay-one-gas-update-at-the-blade-tip) The companion 20-point check recomputes each tip’s mass imbalance and its healthy controls in 0.030 seconds. [Local mass-flow replay](stage35_startup/README.md#check-local-mass-flow-on-the-same-update)

The fine-grid sixth-update failure and its healthy neighbor can be replayed using 8.5 KB of captured data. The command takes about 0.026 seconds with a standard Python installation. The same data also show whether sharing heat with the first fluid neighbor could restore the 100 K floor. [Wall diffusion and two-cell energy checks](stage35_wall_diffusion/README.md)
