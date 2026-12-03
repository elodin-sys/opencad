# Stage 35 coarse near-stall native abort

Replay the first failed November 27 final from an 8.2 kB packet of original SU2 log and monitor excerpts. The same mesh’s successful peak final is the finite-run control. Both used 368 ranks, the original 4,380,059-cell mesh, and initial CFL 10 in both zones.

```sh
python3 -IB opengrid/bench/reproductions/stage35_nearstall/check.py
python3 -IB opengrid/bench/reproductions/stage35_nearstall/check.py --case peak
```

The default exits **1** on the authenticated near-stall failure. SU2 printed finite rotor and stator density residuals at outer index 0. At 142,686.411328125 Pa it reached 14 written history rows (last index 13) before its first retry. The original log reports a NaN at `CSolver::SetResidual_RMS`; MPI rank 39 reported the abort. The first bad cell, equation and rank are unknown. Later retries overwrote the original 14-row CSV. The first-attempt row count comes from the original monitor’s file size, displayed outer index and write time.

The peak command exits **0** on native success at the separate 100,000 Pa operating point. Its density residuals were finite at the last printed index, 7999. The two cases started from different flow fields. This comparator establishes what the solver actually reported on the same grid. It does not qualify either case’s efficiency, temperature or mesh convergence.

**Provenance.** The pinned packet includes original byte offsets and full-file SHA-256 digests for its seven source files. It binds the public case map, both completed driver records, source mesh SHA-256, two native logs and two original monitor records. Use `--archive results/_archive/m9-inflight/20261127T095052Z-stage35-coarse-return` to verify the full source files and every excerpt offset when that archive is available. An absent, changed or substituted packet or archive returns **2**. A fresh checkout needs only the standard library and the included packet. [Original slices and source identities](evidence.json)

Reproducing the crash in a new solver requires the two original volume restarts from the successful pressure-search step 12. The normal driver removed its step checkpoints during cleanup. Neither the November 27 archive nor its earlier retained checkpoint contains the pair. A later near-stall event has a different observed trajectory and no surviving native error transcript. An already-prepared first-failure receiver can preserve the incoming pair, actual decks and native error before another retry. Only a physical replay from that captured state can test the cause. [Historical recovery study](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/coarse-nearstall-crash/RESULT.md)

## Compare a new near-stall repair against stock

`paired.py` accepts a captured first failure and a separate successful peak source from the public capture receiver or the ordinary Stage checkpoint driver. It checks four runs of exactly the same 20-update protocol, with one execution per arm on 368 ranks.

| Arm | Required result |
| --- | --- |
| `stock_high` | The first native attempt starts from both captured high-load fields, prints finite initial rotor/stator residuals and aborts within the window at `CSolver::SetResidual_RMS` with the printed NaN and MPI abort. |
| `candidate_high` | The candidate starts from those same two fields and completes all 20 coupled rows with finite outputs and positive station flow and outlet pressure. |
| `stock_healthy` | The original binary completes 20 updates from the independently captured 100,000 Pa control. |
| `candidate_healthy` | The same candidate binary used at high load completes the same control. |

The original driver selected **142,686.411328125 Pa** for the first final. Its nine-significant-digit formatter writes **142,686.411 Pa** into the native stator outlet deck. The high source must be an unramped `run.cfg` final that consumed the measured output pair of a successful `step.cfg` search in the registered source driver. A ramped or bracket-pressure abort contributes diagnostic evidence only. The comparison establishes recurrence of the printed failure on the fresh occurrence. The original failed component and historical entering volumes remain unknown.

```sh
python -IB opengrid/bench/reproductions/stage35_nearstall/paired.py \
  --comparison /path/to/comparison.json --comparison-sha256 "$COMPARISON_SHA"
```

**Input contract.** Each file reference contains `path` and the SHA-256 of its bytes. Relative paths are resolved from the containing comparison or profile. The comparison (`opengrid.stage35-nearstall-comparison/1`) references a separate `profile` and maps all four `roles` to their native `issue`, independent `return` and `files` for `log.su2`, `run.csv`, `history_0.csv` and `history_1.csv`. The profile (`opengrid.stage35-nearstall-profile/1`) names the Stage 35 mesh, stock and candidate program digests, four unique occurrence UUIDs, rank count, update and wall-time limits, independent receiver digest, and both source states. Each state supplies the unrounded selected `pressure_pa`, receiver `receipt`, independently issued `occurrence` and `rank_proof`. The original source directory must contain the two complete SU2 binaries, three decks, native error log and three fresh histories named by that capture.

Before issuing any arms, the coordinator registers the profile SHA in a Stage 35 calibration entry under `stage35_nearstall_profile_sha256`. Each actual issue and independent return binds this entry’s canonical digest, the role, UUID, source receipt, ELF, mesh/field/deck/inlet hashes, pressure, CFL, budget and native argv. The return also supplies all 368 rank ELF hashes, newly collected source log/CSV digests, observed input hashes, first-attempt timing and native exit. An independent subsequent entry binds `source_profile_sha256` and `stage35_nearstall_comparison_sha256`. The reader uses the checkout’s coordinator ledger. The regression test builds a small executable-file-format example of these objects. [Reader](paired.py) · [Packet and negative examples](test_stage35_nearstall_pair.py)

Exit **0** means this bounded near-stall symptom and healthy control passed. Exit **1** means the authenticated candidate failed its high or healthy run. Exit **2** means unavailable, unverified, a nonqualifying original, or a diagnostic-only operating condition. Authenticated complete panels expose all four `native_output_sha256` log digests, separate per-role `issue_sha256` and `return_sha256`, and `profile_sha256`. None of these results authorizes an ordinary case or qualifies the compressor’s other physical quantities. Using the original `evidence.json` as a comparison returns **2**, because the genuine entering pair and crash histories were lost.

## Ordinary driver sources

A source state with `kind: ordinary-checkpoint` uses the archived guest `manifest.json` as its `receipt`. It supplies the separately pulled sibling `guest_witness`, an independent preissued `occurrence`, the four actual `prepared` files (`cases.json`, `started.json`, `drive.py`, `su2_checkpoints.py`) and two independent `rank_samples`, each as a path and SHA-256. Preserve the staged files before another wave replaces them. The reader recomputes the enabled guest against the checkout's ordinary driver. Use the source edition that prepared the job. The field read requires NumPy in the Python environment. [Ordinary checkpoint options](../../../../cfd/su2-stage-checkpoints.md)

Before the source occurrence, the coordinator registers the SHA of its actual `stage35.ordinary-checkpoint-issue/1` under `stage35_ordinary_source_issue_sha256` in a Stage 35 calibration row. The owner issues a fresh UUID, VM DMI UUID and Linux boot UUID. The issue includes the case, level, solve key, guest checkpoint occurrence, immutable image, stock ELF, 368 ranks, unrounded `pressure_pa`, mesh SHA, the full prospective `expected_final_sha256`, and the SHA map of the four prepared files plus the observer code digest. For the healthy fixed-pressure peak the issue must also name both approved `entering_pair_sha256` values in rotor/stator order. Compute the expected `run.cfg` from the original warm master with the ordinary outlet formatter. Register the subsequent four-role comparison only after both original sources have been captured and independently checked. [Source intake](ordinary_source.py) · [Executable fixture and schema](test_stage35_nearstall_pair.py)

During the first actual `mpirun -np 368 SU2_CFD run.cfg`, an independent owner supervisor sharing that Linux PID/mount namespace takes two distinct snapshots. Identify the launcher from its actual command and case directory in the owner's live census. Each call checks the launcher PID, its kernel birth tick, process ancestry, case working directory, observed rank environment and actual executable. Each reads the native input bytes, including the two fields. Choose a second instant when all 368 physical ranks have accumulated CPU. Use separate output names. A missed process, inaccessible DMI or incomplete progress leaves the source unavailable. The observer reads `/proc` and files and does not start a solver.

```sh
python3 checkpoint_observer.py /case/nearstall "$LAUNCHER_PID" issue.json "$ISSUE_SHA" source-sample-1.json
python3 checkpoint_observer.py /case/nearstall "$LAUNCHER_PID" issue.json "$ISSUE_SHA" source-sample-2.json
```

The checkpoint also retains the selected search producer’s actual master, solver executable identity, launcher PID and birth tick, native log and three histories. The reader independently checks its clean exit, original CFL, pressure, actual update count, mesh and signed station history. The high source requires the genuine first native residual-NaN within 20 updates at the unramped registered pressure and verified outputs of successful search step 12 as its entering pair. The fixed-pressure 100,000 Pa source requires its preissued entering states, at least 20 clean positive-flow updates, finite SST inputs and an independently measured minimum of 100 K in both entering zones. The reader applies this same temperature screen to the old receiver's healthy source. Its successful 25-update neighbor uses an immutable pair with a measured 37.30 K rotor minimum. The existing stock 100 kPa success remains historical evidence. Only a separately acquired supported healthy source can establish comparator credit. Four new native repair/stock arms and their independent issue/return records remain required. [Original neighbor and entering fields](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128/stage35-public-short-divergence/nearstall-recovery/physical.json)

Both healthy replay arms also issue `restart_0.dat` and `restart_1.dat` as initially absent native outputs. On a successful return they must appear in the independently observed files and output digests. The reader verifies both writes in that occurrence’s native log, checks the full SST field rosters and point counts, and measures both endpoint minima. Each zone must have finite fields, positive density and an SST-derived minimum temperature of at least 100 K. A cold stock endpoint cannot establish a healthy comparison (exit 2). If the stock qualifies and the candidate is cold, the measured candidate fails (exit 1), even if all 20 station rows are positive. An actual first-attempt native abort is assessed from its original log and histories. The report includes both endpoints and each zone’s signed difference in kelvins. Temperatures at intervening pseudo-time updates are unmeasured. Budget about 421 MB per successful coarse healthy return for the native fields.


The archived November cases use different rotor speeds and measured leakage tables. The high-load source uses 1,803.1171 rad/s. For the 100 kPa control, the reader accepts either that same rotor/leakage combination or the original public peak's 1,792.70796 rad/s rotor with its own inlet table. Both must use the original stator. Each stock/candidate control pair uses its own source's exact inputs, and the report names each edition. A peak rotor with the near-stall leakage, or the reverse, is rejected. [Original owner inventory](../../../../results/_archive/m9-inflight/20261127T095052Z-stage35-coarse-return/manifest.json)

## Replay the pressure-search decision

From the OpenCAD root, run the ordinary controller comparison with Python 3.11 or newer.

```sh
python3 -IB opengrid/bench/reproductions/stage35_search.py
```

The command replays the pressure selections from both original near-stall cases, each with 13 short trials, and both successful peak controls. It reads the archived target, decks, final search observations and native exit codes. Small stand-ins supply the two restart files and reproduce each recorded flow and drift. Complete intermediate flow histories were discarded. The result tests the controller’s choice to start a final solve. [Original search records](pressure-trials.zip) · [Replay code](search_boundary.py)

On the coarse grid, every finite trial exceeded the requested flow by at least 13.15%. On the middle grid the minimum miss was 13.93%. The upper pressure in each close pair produced a native error. The current driver stops with `target_beyond_numerical_boundary` and returns the last complete restart in `pressure-search-recovery`. A measured collapse with a successful solver exit retains its separate stall handling. A process interruption records its status and ends the trial. The existing final flow allowance applies at its inclusive limits.

The two successful peak controls still request 100 kPa. An explicit checkout digest or a prepared-job receipt tests the supplied driver with the same four cases. The separately selected `--archived` mode reproduces only the earlier correction for exhausting the short-trial budget. The high-load residual failure and its 20-update scientific comparison are separate.

## Run the first stock final after the production search stops

When the November coarse near-stall search stops at a numerical boundary, its `done.json` has exit 5 and no final pressure. An owner can now issue its first stock final separately for **20 updates**. First request `completed_search_step: 12` for `nearstall`, level `1`. The small producer packet preserves the native log, histories and output identities. The separate `pressure-search-recovery` directory holds the two complete restart files. Both handbacks are required. [Producer options](../../../../cfd/su2-stage-checkpoints.md)

Prepare the case on a filesystem with room for the mesh and a private copy of both fields. Supply the original November near-stall leakage table. The two manifest digests must come from independently received records. This command only stages files. It publishes a fresh directory after checking the actual native pressure step, its full rotor and stator fields, mesh, zone decks and both copies of the inlet.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_nearstall/split_source.py stage \
  --producer "$CHECKPOINT_DIR" --producer-sha256 "$CHECKPOINT_SHA" \
  --recovery "$RECOVERY_DIR/manifest.json" --recovery-sha256 "$RECOVERY_SHA" \
  --mesh "$COARSE_MESH" --inlet "$NEARSTALL_LEAK" --destination "$NEW_DIRECTORY"
```

The producer's native 1,500-update master includes the original outlet ramp from 142,597.399 Pa. The staged `nearstall/run.cfg` is the original stock final at 142,686.411 Pa with no ramp and just 20 updates. The archived November driver’s transformations reproduce both masters byte for byte. Their SHA-256 digests are `560a887e2efa6d9eea7e811f301d66229270d3dc36157a168f9d4a100a54f9be` and `2b7b898448389e1c1e3614faa8e80d0efaf18b5b425911431de7e15e960738b7`, respectively. `ready.json` gives the input hashes and native argv. On a separately authorized 368-core VM, the existing job owner runs that argv once, in the staged `nearstall/` directory, under the issue's wall-time cap. The original rotor and stator bytes are loaded as `initial_0.dat` and `initial_1.dat`. [Native deck comparison and examples](test_split_source.py)

To authenticate the outcome, use source kind `stopped-search-final` for the high side of the paired comparison. Its `pressure_pa` is the original unrounded `142686.411328125`. Its four path-and-SHA references are `producer_issue`, `producer_return`, `occurrence` (the separate stock issue) and `receipt` (its independent return). Register their SHA-256 values in that order, one Stage 35 calibration entry each, before the four-arm profile. Use `stage35_ordinary_source_issue_sha256` for the two prospective issues and `stage35_search_source_return_sha256` for the two subsequent, independently received returns.

1. Issue the producer as `stage35.stopped-search-issue/1` with its original prepared-file hashes, solve key, checkpoint occurrence, stock ELF, immutable image, mesh, pressure, issue/VM/boot UUIDs and observer digest. Take two samples with `checkpoint_observer.py ... --master step.cfg` while the selected pass is running. Each must see all 368 CPU slots and MPI ranks, with positive rank CPU progress between the samples. Each sample hashes the inputs the search is reading at that time.
2. Seal its `stage35.stopped-search-return/1` with the issue hash and references to the `checkpoint` manifest, `guest_witness`, `recovery` manifest, `done` record, four `prepared` files and both `rank_samples`. The reader checks that this occurrence stopped before the first final and that both fresh output hashes equal the two actual recovered fields.
3. Issue the separate stock run as `stage35.separate-stock-final-issue/1`. Include the sealed producer return digest, a fresh issue UUID, the actual new or reused VM/boot identity, the eight staged input hashes, exact argv, update and elapsed limits, and expected empty outputs. Its supervisor checks and records the initially absent output files, input hashes and first native launcher; take two rank samples in this case with the default `--master run.cfg`. The operating system's monotonic clocks are compared within each boot. Hardware fields identify the 368-core Azure SKU and actual visible CPU count. The rank samples record advancing processes; per-rank CPU affinity is unmeasured.
4. Seal its `stage35.separate-stock-final-return/1` with the issue hash, native PID and birth tick, launch and return times, exit code, one native launch, zero retries, the observed inputs and original `log.su2`, `run.csv`, `history_0.csv` and `history_1.csv`. Use the exact field names in the test's two sample issue/return pairs. All file references inside each return resolve relative to that return. [Issue and return fixtures](test_split_source.py)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_nearstall/split_source.py check \
  path/to/source.json --sha256 "$SOURCE_SHA"
```

Exit 0 confirms that the verified first stock final actually printed the residual NaN before update 20. A clean stock run, timeout, missing sample or changed file gives exit 2. The healthy peak source and four repair/control arms still have their own verdicts. The middle-grid search and the original missing November volumes retain their separate status. [Joined source reader](split_source.py)

