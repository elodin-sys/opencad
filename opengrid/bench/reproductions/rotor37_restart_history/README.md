# Checking a steady SU2 restart

Use an uninterrupted history as the reference and compare the first updates after a restart. The original solver can load the saved flow while resetting its outlet-pressure schedule and numerical step size (CFL). A working restart carries both settings forward. This test compares the printed monitors at the same point in the run.

These two commands replay a small one-core solver experiment on a 192-cell duct. The first returns exit 1. The ordinary restart changed 36 of the 42 monitored columns, beginning at global update 20. The second returns exit 0. Restoring the pressure and step size reproduced every printed value across 12 updates and two pressure changes. The compressed fixture contains the five native CSV files for this comparison. [Native experiment and separate full-field checks](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/phase-continuation/block/RESULT.md)

```sh
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/check.py --example original
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/check.py --example restored
```

For an actual single-zone, steady case, supply the uninterrupted history, the zero-based index of the next update, the expected number of updates, and the restarted history. Repeat `--segment` in issue order when the run resumed in pieces. For example, after 50 completed updates the next global index is 50.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/check.py \
  --reference uninterrupted/history.csv --first-update 50 --updates 1 \
  --segment resumed/history.csv
```

Exit 0 means the requested printed columns matched. Exit 1 gives the first difference and counts by column. Exit 2 identifies incomplete or invalid inputs. Only the segment-local inner iteration counter is renumbered. Column names, steady counters, finite values and the complete requested span are checked. Compare output from the same native writer with identical units and output precision. A monitor match leaves full-field equality, convergence and agreement with experiment as separate questions.

## Compare both pressure conditions

Use the `steady-restart-pair` control in the campaign runner for a candidate that must resume under constant and changing outlet pressure. Supply a comparison file and its SHA-256 from the issuing record. The file gives the first resumed global update, how many updates are expected, and the independently identified uninterrupted and restarted CSVs for both runs. Each CSV path resolves from the comparison file and carries its own SHA-256. Supply multiple resumed segments in the order in which they ran. The per-arm output preserves a measured failure even if the companion's evidence is incomplete. [Actual fine-grid comparison file](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/rotor71-physical-restart-pair.json)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py --case rotor-37 \
  --candidate results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/with-restart71-and-pressure-load.json \
  --control steady-restart-pair
```

## Check the compressor's two loss measurements

On a single axial rotor, the whole-stage and blade-row pressure and kinetic-energy loss coefficients refer to the same inlet and outlet. A solver can reproduce an uninitialized value on every restart. Run the following on the original and repaired two-rank examples. They use the same native case and both complete solver histories fit in a 1,676-byte compressed fixture. The original returns 1 and the repaired example returns 0. Use `--deck run.cfg --history history.csv` for another single-row return. The comparison checks consistency of the reported coefficients. The separate analytic test checks their physical definitions and units. [Native runs and analytic controls](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/phase-continuation/block/one-process/amd64-qualification/portable-v3/stage-reports/RESULT.md)

```sh
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/losses.py --example original
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/losses.py --example repaired
```

## Use the tested pressure-continuation patch

OpenCAD includes the opt-in outlet-pressure ramp patch for SU2 8.5.0. Its three patched source files reproduce the bytes used in native qualification. The matching AMD64 reporting build also includes the compressor loss output fix. [Outlet ramp patch](../../../../docker/su2/hb368/steady-outlet-ramp-offset.patch) · [Loss output patch](../../../../docker/su2/hb368/compressor-stage-loss-output.patch) · [Source verification](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/maintained-opt-in-offset-patch.json) · [Two-rank qualification](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/phase-continuation/block/one-process/amd64-qualification/portable-v3/stage-reports/RESULT.md)

Keep the original ramp endpoints, update interval and final index. Set `STEADY_OUTLET_RAMP_OFFSET` to the absolute index of the next SU2 update. For example, after saving the output of 50 updates, the next zero-based index is 50. Resume from that checkpoint and carry the applicable CFL setting separately. The option defaults to zero and is scoped to steady, single-zone, direct runs with one supported Giles outlet-pressure ramp. Use both pressure arms and a common executable for the reference and return when checking continuity.

The pressure-clock code completed the manufactured one- and two-rank tests. A multi-update comparison on the actual fine Rotor 37 mesh would qualify the change for that workload. The previous fine-grid test used the original binary with the required pressure supplied for one update.

## Check the station static-temperature output

SU2 8.5.0 reported 0 K for both station static temperatures on the original fine-grid Rotor 37 return. On two manufactured inlet and outlet states, reading the static temperature immediately after setting the fluid pressure and density restored 290/322 K and 305/359 K. The other 52 first-call quantities agreed exactly. Apply the separate output patch after the compressor loss patch to reproduce the tested source. OpenCAD computes the benchmark efficiency from the native surface flow fields. The station printout diagnoses a separate reporting defect. [Static-temperature patch](../../../../docker/su2/hb368/static-station-temperature-output.patch) · [Measured original and repair](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/phase-continuation/block/one-process/amd64-qualification/portable-v3/stage-reports/cloud-archive/physical-expected/static-report/RESULT.md) · [Independent surface check](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/phase-continuation/block/one-process/amd64-qualification/portable-v3/stage-reports/cloud-archive/physical-expected/stagnation/RESULT.md)

## Replay the terminal convergence check

Run these from the checkout root. The 120 KB extract holds five physical signals and the density residual for every row needed by the three scheduled stopping checks and the actual final row. The fine replay exits 1 and names every failed channel. The coarse control exits 0.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/terminal.py --level fine
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/terminal.py --level coarse
```

On the original fine grid all five physical quantities were steady at the last three checks, but the density residual improved by 1.954 decades against the required 3. The coarse run improved by 4.838 decades and passed on its actual final row, 79 updates after its last scheduled check. Its starting reference was reconstructed from the original stop record. The fine reference was observed in all four earlier pressure-search histories. The extract retains the residual peak of the omitted fine prefix. These archived windows reproduce the numerical decision. A fresh production result also needs its own complete final history, applied settings, surface and run identity. [Full histories and extraction parity](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/search-step-recovery/terminal-admission/portable-terminal-windows/extraction.json) · [Timed independent replay](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/search-step-recovery/terminal-admission/portable-terminal-windows/cli.json)

## Rotor 37 at 137,000 Pa during the first full-pressure window

The original 368-rank fine-grid run returned 303 updates. The restart reference was 137,804.729 Pa. SU2 reached its full 137,000 Pa command at update 302. The test required the printed inlet flow to establish more than 20.52 kg/s throughout updates 302–501. At update 302, native `Inner_Iter=301` printed `0.5696912517` kg/s per passage. With 36 passages and half a last printed unit on either side, the whole-annulus interval is 20.50888505940–20.50888506300 kg/s. That one sample rules out the first window. One more update completed while the stop propagated. The solver took 225.35 s. The fixed-pressure control was ineligible. A later settled operating point remains unmeasured.

The same 303-update run returned a genuine fine-grid restart and inlet/outlet surface. The final integrated inlet was 20.509129 kg/s, pressure ratio was 2.05397606, temperature ratio was 1.26521373 and station-reduced efficiency was 86.09060%. The independent signed-volume inlet was 20.509038 kg/s. There were two readings at fully applied pressure. This transient passed the ordinary ±0.4% final flow allowance. A stable endpoint above 20.52 kg/s would support an optional same-flow interpolation.

All three original peak surfaces passed the ordinary final flow allowance, and their search signals passed ±0.2%. At their two different outlet settings, the original three-grid pressure-ratio span was 0.78748%. Comparing the two available grids at each shared setting gives 0.04820% at 136,791.479 Pa (coarse and middle) and 0.12936% at 137,804.729 Pa (continued middle and fine). Both paired differences fall below 0.5%. Neither pressure has a matched three-grid terminal series. The original coarse run passed its residual stop, while original middle and fine reached their caps. The higher-pressure continuation on middle reached stable physical monitors with a 0.75149-decade density drop. [Three-grid spread calculation](../public_cases.py) · [Campaign requirements](../CAMPAIGN-QUALIFICATION.md)

No retained coarse terminal field matches 137,804.729 Pa. The nearest measured higher coarse setting, 138,363.414 Pa, produced 20.352342 kg/s. Interpolation to the proposed setting with the original 136,791.479 Pa surface gives 20.407690 kg/s, below the 20.437920 kg/s final lower edge. Other measured coarse chords give 20.380112–20.427873 kg/s. These estimates only screen the value of a new run.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/pressure_hold.py
python3 -IB opengrid/bench/reproductions/rotor37_restart_history/test_pressure_hold.py
```

The first command reproduced the archived failure in 0.056 s and exits 1. Use `--history PATH` for an uncompressed native CSV from the same changed-pressure trajectory. The reader checks all 56 original column names and every printed token in the first 200 rows against the independently issued shorter run. Its raw header and prefix also match byte-for-byte in the supplied example. A fully observed window above the threshold exits 0, a definite failure exits 1, a partial or rounding-limited window exits 2, and invalid evidence exits 3. The tests include a manufactured healthy 200-update window and a threshold hidden by output rounding. This command verifies inlet history. The independent checks of full fields, signed surfaces, leakage and the original issued run remain in the owner assessment.

The 78,549-byte fixture contains the complete native CSV, including its original precision. These SHA-256 identities locate the primary records for run `r37peak-1398f5f1c7274ce4`, public Rotor 37 attempt 90.

| Source | SHA-256 |
| --- | --- |
| Original 200-update changed-pressure CSV, attempt 31 | `080f37486d4d4014d87baa496c0e2d2a840c212cd147a52f6a40816ee65665e6` |
| Original 200-update native manifest | `0c1d1fe21963897af316347c2784cba1be15f9f702871e8d960f372fdac52f6a` |
| Attempt 90 registration | `0b8fc265ea291e21d48836e0f4cc53c215ba6b98f883ee3bc9095a340b0f8406` |
| Native arm issue | `919d325333dfa738e9c376bd1a89c0c48a4979ac6bfb454c07e672dac41f54ca` |
| Returned native manifest | `564014a5c6126695e4dd6f127f7f3bdd68e7b415f790769b4ba5711a9dcbb0e8` |
| Uncompressed 303-update CSV | `9559221b47bdf3ee5b57f03044d7b341b8e3385065a16fc5ad3b8220d734e8b9` |
| Source-bound native gate | `4826395c83af9cf127b4b761b6e69caff2282884b763bd72e786ef301216b3fe` |
| Post-settlement scientific assessment | `2fc2035e3cc6f65dbb1146bd35cac49ec86a3cd23444f8ebbf1037c16d37953e` |

## Compare the three grids at the same peak outlet pressure

The original 0.787% pressure-ratio spread failed the 0.50% short check. A 368-core fine calculation measured 2.049278 at the coarse and middle grids’ outlet command of 136,791.479 Pa. That comparison spans 0.193%, inside both the historical 0.50% and current 0.55% limits. Add `--design-limits` with the project Python to apply the current setting. The three corrected inlet flows differ by 0.05244 kg/s, and the fine flow was still changing. The same-pressure result answers the short engineering question. A settled peak comparison at the same corrected flow remains open. [Native evidence and timing](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/rotor37-incremental-points/same-pressure-168/RESULT.md)

```sh
python3 -IB opengrid/bench/reproductions/public_cases.py --case rotor-37 \
  --candidate opengrid/bench/reproductions/rotor37_restart_history/shared-pressure-168.json
```
