# Stage 35 five-update tip temperature and flow

Use `stage-35/five-update-tip-flow` to test a solver change on the original coarse peak operating point. The short run starts from the same healthy rotor and stator checkpoints as attempt 37. The reader replays an existing handback locally. It starts zero solver steps.

The moving-wall work replay runs on a clean checkout. It shows how the blade tip [cleared the temperature floor at update eight](#replay-eight-updates-with-moving-wall-work-enabled) and [fell below it at update nine](#follow-the-same-treatment-through-update-12).

From the repository root, replay the historical wall-work change with the following command. The retained native archive must be present.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py \
  --candidate opengrid/bench/reproductions/stage35_five_update/attempt37-on.json \
  --case stage-35 --control five-update-tip-flow
```

The command exits **1** for this example. The rotor minimum rose from **99.628096 K** to **113.161405 K**, and the stator minimum was **278.292987 K**. The original apex gained **10.938951 K** on row 1. All three healthy blade locations and independent station/history comparisons passed. The four allowed flow imbalances are each at most 0.4% of the candidate inlet flow. The measured rotor, mixing interface, stator and whole-stage results were **+1.26522%, −0.67694%, +0.62543% and +1.21371%**. Fresh stock and disabled wall work had identical seven-file returns and both reproduced the original row-4 cold tip. [Candidate manifest](attempt37-on.json) · [Original limits](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/wall-update/criteria.json) · [Original native result](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/wall-update/runs/on/receipt.json)

## Reproduce a cold tip from a developed, mass-balanced restart

Run these commands from the repository root. Each reads the two archived sets of eight updates and reports the result for the selected mesh.

```sh
replay=opengrid/bench/reproductions/stage35_five_update/developed_restart.py
.venv/bin/python -IB "$replay" --arm stock
.venv/bin/python -IB "$replay" --arm relocated
```

The original coarse mesh exits 1. One fixed physical location starts at 104.895 K, crosses the 100 K floor on update three and ends at 63.550 K. On the changed mesh that location ends at 199.032 K. The temperature transferred to that physical position was 13.630 K warmer to start with. The measured response after accounting for that offset is +121.852 K. All six fixed sites and eighteen monitored mesh vertices stayed warm on the changed mesh, and both whole-field endpoint scans found zero cold points. Its rotor minimum was 120.732 K and its stator minimum was 244.746 K. The changed eight-update result exits 0. An input error exits 2.

Both runs used the ordinary Van Albada flow limiter at the same developed coarse operating point. The original and changed whole-stage mass errors were −0.24582% and −0.18587%, including the measured hub injection. All four interface checks passed on each of the eight native rows. The developed starting state was obtained using an earlier eight-update Barth–Jespersen treatment. The earlier startup test on this same changed mesh failed at update ten. The earlier and developed starts used different incoming fields, mixing-plane relaxation settings and adaptive CFL ceilings. The two arms within the developed comparison used matching settings.

The 51,107-byte fixture retains the native probe and solver logs, validated interpolation weights, signed port reductions, original whole-field scan reports, and binary restart rows at both zone minima. The reader verifies the physical locations and reconstructs all temperatures from the retained probes. The original full-volume readback separately checks all four complete restart files and every port face. The compact reconstruction took 0.08–0.10 s in two checkouts. The native pair took 63.37 s and 63.39 s on eight cores. [Compact inputs](developed-restart.zip) · [Matched results](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-stock-relocated-eight/RESULT.md) · [Independent complete-field read](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-stock-relocated-eight/portable-replay/peer/readback.json)

Run `.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/developed_twenty.py` to replay the completed 20-update extension (exit 0). All three native histories reproduced the eight-update reference and the earlier 17-update return byte for byte. At update 20 the full rotor minimum was 103.70 K, the rotor minimum at prescribed wall speed was 101.57 K, and the full stator minimum was 244.78 K. The coolest of the six fixed physical samples was 117.87 K. The five measured port flows included 0.050663 kg/s of hub injection and gave a signed whole-stage mass error of −0.0870%. The portable fixture includes two independent full-field scans and the original binary rows at the reported minima. The complete volumes were measured at updates 0, 8 and 20. The matched original-mesh control ends at update eight. Add `--partial` to replay the earlier 17-update return (exit 2), when the complete endpoint was still unavailable. [Complete 20-update result](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-relocated-twenty/qualified-return/relocated/verified.json) · [Independent native-file replay](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-relocated-twenty/qualified-return/replay.json)

To check the next native solver change on either developed mesh, point the following command at its rotor history, issued rotor configuration and native log. It verifies the physical probe coordinates and the vertex SU2 actually selected, then stops on the first observed cold vertex or interpolated physical location.

```sh
case_dir=results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-stock-relocated-eight/stock
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/developed_probes.py \
  --arm stock --history "$case_dir/retained/history_0.csv" \
  --rotor-deck "$case_dir/case/zone_1_warm.cfg" --native-log "$case_dir/retained/native.log"
```

The original run returns exit 1 at update three (86.077 K) in about 0.07 s. The changed mesh returns exit 0 for its eight and seventeen measured updates when supplied with `--arm relocated` and the corresponding native files. A warm prefix covers the measured blade points through its last complete row. The full-field temperature, mass balance and long-run decision need their own evidence. An incomplete healthy row or a mismatched sensor returns exit 2. [Timed native checks](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/developed-stock-relocated-eight/portable-replay/wall-speed/native-prefix-replay.json)

## Supply another candidate

Set `controls.stage-35.five-update-tip-flow` in the candidate manifest to an object with `packet` and its independently recorded `packet_sha256`. Relative paths start at the containing manifest or packet. The example packet lists every file and digest. [Packet layout](attempt37-on-packet.json)

- Issue a distinct role and registration. Put the registered `role`, `registration`, `elf_sha256` and complete `input_sha256` map in the arm's `entry.json` before execution. The incoming two-zone state, mesh, master deck, two zone decks and leak profiles must match this comparison. When the candidate selects a wall marker at runtime, record its value in this entry. The reader checks it on every live rank. A binary-only change can use the empty marker.
- Keep the observed executable digest, all eight rank identities, native log, observer and exit. Use the original five-update output and observer layout. The log must locate all three probes on the original native point IDs and identify a two-zone, second-order Roe warm start.
- The completed arm's `receipt.json` carries the same `role` and `registration`, the issued `entry_sha256`, and `run_evidence_sha256` for the exit, native log, executable digest file, observer and rank witness. Its `returned` map binds the master history, both zone histories, both native surfaces and both full restart volumes. Its `histories` map holds the numeric rows from all three CSVs. List the external handback digests under `evidence_sha256` in the packet. For the three historical attempt-37 arms, the reader recognizes the original frozen entry, operator and receipt editions through their exact digests. [Matched stock and original issue hashes](reference.json)

## What a pass covers

All three tip probes must stay at or above 100 K on rows 0–4. The row-1 apex must warm relative to stock, and every point in both terminal volumes must meet the floor and have a physically valid state. The reader matches coordinates to the original entering zone, reconstructs the eight final quantities at each tip and checks pressure, density and temperature at the three original healthy blade points against stock within 0.2%.

The reader independently integrates signed whole-annulus mass flow from the two native volumes on five mesh markers, including the actual rotor hub injection. It compares four stations to their native history within 0.2% of candidate inlet flow. Rotor, mixing interface, stator and whole-stage imbalances must each meet the 0.4% bound. The report includes signed changes from stock and all failed physical checks in sorted order. Exit **0** passes this five-update comparison, **1** records physical failure, and **2** indicates missing, inconsistent or unverifiable evidence. Sustained operation, other operating points, mesh convergence and the official score require separate evidence.

## Replay the density-coupled moving wall

From the repository root, use `--candidate opengrid/bench/reproductions/stage35_five_update/attempt72-on.json` with the same case and control. The recorded eight-rank run took 85.03 s. The maximum returned rotor blade slip was approximately 2.28e−13 m/s. The original apex first dropped below 100 K on row 3 and ended at 76.570770 K. A second rotor point ended below the floor. Four signed balance errors ranged from −0.711% to +1.324%, and two of the three healthy locations exceeded at least one tolerance. The reader returns **1** for this candidate. [Candidate manifest](attempt72-on.json) · [Sealed public packet](attempt72-on-packet.json)

Stage 72 used an earlier issue format. Its original entry bound the registered method, the 120-file release and the executable command. The release bound the inputs through its original dry-run record. The entry digest was independently recorded while the guest was running. A packet created after the return separately pins the native outcome and its seven custody files. The reader recognizes only that exact historical occurrence and verifies those original files in place. New candidates use the prospective entry and receipt format described above.

## First failed temperature reading

Run the bundled cap-face sensor check with the Python standard library from the repository root.

```sh
python3 -ISB opengrid/bench/reproductions/stage35_five_update/first_crossing.py --cap-sensor
```

Seven fresh Python 3.12 processes in each of two isolated source-only checkouts took median wall times of **0.043 s** and **0.040 s**, including interpreter startup. Each checkout used 13 files totaling 108,076 bytes. No solver or third-party Python package is required.

Immediately before update five, all 20 reconstructed sides of the ten selected tip-cap edges were inside their neighboring temperature and pressure ranges. The smallest margins were **5.830 K and 169.387 Pa**. The proposed rule would have changed none of those faces for any incoming fallback-counter value. Its synthetic overshoot control does trigger. The stock apex fell from **109.449 K to 99.628 K** at the next accepted update. The command exits **1** for that measured temperature failure and reports successful evidence verification separately. Missing or changed evidence exits **2**. The 19.9 kB fixture contains the original point-indexed native bytes, geometry metrics and source digests. Output includes the nearby chordwise control and three blade-side locations outside the cap. [Captured operands](pre-crossing-cap.json) · [Replay calculation](cap_sensor.py)

Recover the first crossing directly from the conserved density, three momentum components and total energy recorded at the moving wall. This diagnostic uses only the Python 3.9+ standard library. From the repository root, run

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/first_crossing.py
```

On the original coarse rotor, the apex entered update five at **109.449 K**. SU2 assigned blade velocity to the old momentum at fixed density and total energy. That old vector implies **98.362 K**. The accepted gas increment then warmed it to **99.628 K**. The two adjacent probes finished at **122.382 K** and **123.775 K**. The bundled 6.3 KB extract identifies the original rank, zone, solver phase and source hashes. The reader checks the three conserved states against the native wall velocity, solved increment and accepted probe histories. [Captured rows and provenance](first-crossing.json)

The same donor passed the **0.40% whole-stage mass limit**. Subtracting measured inlet and hub injection from outlet and dividing by inlet gives **+0.156000%** at entry, **+0.280918%** after update one and **+0.579885%** after update two. The stock rotor minimum was still **128.232 K** at that first mass failure. The registered two-zone returns supply those three mass flows and both zone minima. [Three-state extract and source hashes](early-mass.json)

The separate, genuine #37 wall-work arm finished at **119.510 K at the apex**, with a **113.161 K whole-rotor minimum** and no points below 100 K in either zone. Its whole-stage signed mass error was **+1.213709%**, compared with **+1.213708%** on stock and the **0.4%** allowance. Its four intermediate station monitors omitted the hub leak, so its update-two whole-stage balance is unavailable. The portable command uses archived full-volume reductions and signed station integrals for this comparison. Exit 0 means the recorded diagnosis was reproduced.

Replay the original five accepted rotor-probe readings from the repository root. The bundled 5 KB fixture works without the large native archive. The command exits 1. The last healthy reading is update 4 and the first failure is update 5, at rotor point 2406162. Its accepted temperature was 99.62810 K. After the original wall momentum assignment, every shortening of that same gas correction has an upper temperature bound of 99.65771 K. A different correction would require another solve.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/check.py --original-probes
```

Use `--probe-history path/to/history_0.csv` to screen a consecutive native prefix starting with outer iteration 0. It exits 0 for healthy sampled probes, 1 for a physical failure and 2 for missing fields or unresolved evidence at the printed precision. The report retains the last healthy and first failing states and distinguishes the accepted gas temperature from the reconstructed old-wall state. A history alone cannot establish the wall operator, full rotor or stator minima, off-tip controls, or annular mass and energy balances. The existing `--packet` comparison checks both complete volumes and signed mass flow. For verified original stock and disabled returns it also reports the bound on shortening the original gas correction.

## Replay the masked hub-leak pair

The bundled rotor histories from Stage 103 reproduce the temperature readings on a fresh checkout in about **0.06 s**. The two original eight-rank SU2 runs took **82.34 s** and **81.22 s**. This command exits 0 when it reproduces the expected original failure and corrected five-update probe pass.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/masked_probes.py
```

With the original mesh, rotor tip probe AP1 first fell below 100 K on update 5, at **99.628171 K**. On the corrected mesh and its transferred starting field, AP1 reached **169.276710 K**. The two neighboring probes reached **109.954404 K** and **109.940721 K**. Both runs retained **97.331% of the prescribed hub-leak injection**, from 0.05027038 to 0.04892865 kg/s. That percentage describes the auxiliary hub inlet. Main inlet flow was about 20.57 kg/s.

The portable replay checks all three sampled rotor probes using the original CSV bytes. A separate full-field read found one cold rotor point on the original mesh and none on the corrected mesh. All four corrected mass balances still exceeded the 0.4% limit. The fixture includes the SHA-256 identities of both native CSVs, the mesh and restarts, the issued inputs and the full-field receipts. [Provenance and archived whole-field results](masked-hub-probes/provenance.json)

Add `--sixth` to include Stage 104. This separate **88.66 s** corrected-mesh run started from the same healthy checkpoint. The portable reader verifies that its header and first five rotor rows match Stage 103 byte for byte. The sixth AP1/AP2/AP3 readings were **166.337243**, **105.455509** and **107.973513 K**. The original mesh has five measured updates. The full sixth-update receipt also records a rotor minimum of **105.455509 K**, four failed mass limits, and pressure and temperature changes above 0.2% at two protected blade locations compared with the fifth update. [Sixth-update source and receipt](masked-hub-probes/sixth-provenance.json)

## Replay the original-inlet mesh repair

From the OpenCAD root, run the following command on a checkout with the project’s Python dependencies installed.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/nominal_pair.py
```

Five updates on the original mesh took 88.23 s. The failing tip reached 99.6281 K. The locally refined mesh took 81.28 s and reached 162.5218 K at that same point. At the fifth update, the coolest rotor point was 111.2927 K and the coolest stator point was 278.2930 K. Both arms received the full original 466-point inlet profile.

The replay exits **1** because all four flow checks still fail. The whole stage discharged 1.2140% more mass than entered through the main inlet and hub, against a 0.4% limit. The command reads the actual histories, reuses the original acceptance calculation and reports the temperature and flow verdicts separately. The two volume scans, five integrated station flows and three off-tip controls are saved reductions from the full solver fields. The fixture identifies each original source file and its digest. [Measurement record](nominal-fan/measurements.json)

For a new five-update mesh trial at the same physical inlet, give `nominal_pair.py` the arguments `--candidate DIRECTORY --measurements-sha256 DIGEST`. Use the archived format for the three native histories and the independently measured `measurements.json`, including the two full-field scans, signed flow integrals, healthy probes and native output digests. The command checks the original comparison and all three history digests. Exit 0 means all the measured requirements passed, exit 1 identifies the outstanding physical checks and exit 2 reports missing or inconsistent inputs. Ordinary full-release qualification checks the identity and outputs of the issued job separately. In an engineering inventory, supply the control with `nominal_mesh` and `measurements_sha256`. The complete two-ring trial returned 109.37 K for the coldest rotor point, with a 1.215% whole-stage mass imbalance. [Measured two-ring repair](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/two-ring-coarse-whole-mesh-271/RESULT.md) · [24-check example](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/two-ring-coarse-whole-mesh-271/engineering-inventory/candidate.json)

## Replay the closed cap strip from the same healthy start

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/nominal_pair.py --mesh closed-strip
```

The starting temperature at the original cold point changed by less than 0.000004 K. With the strip, this point crossed below 100 K on update five and reached 91.18271 K. Two neighboring blade points ended warmer than on the original mesh. The whole-stage mass imbalance was 1.21382% against a 0.40% limit. The project Python environment replays the three native histories and the stored reductions from both complete volumes in 0.056 seconds (median of five local runs). Exit 1 records the physical failures. For the earlier mesh that passed this temperature check, use `--mesh exterior-fan`. [Closed-strip measurement record](nominal-strip/measurements.json)

## Compare startup schedules on the two-ring mesh

The same coarse machine ran five updates from identical rotor and stator starting fields in each trial. The ordinary start used full second-order flow reconstruction immediately. The other trials introduced it gradually in the stator or in both rows. Each ramped row reached full reconstruction for the last two updates. The file-only command checks the issued inputs and actual solver logs, rereads all three native histories per trial and applies the existing signed mass, thermal and off-tip checks. Seven invocations in each checkout took a median of 0.071 seconds including Python startup. [Native histories, field reductions and source identities](two-ring-startup.zip)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/nominal_pair.py --startup-comparison
```

| Reconstruction startup | Rotor mass | Between rows | Stator mass | Whole-stage mass | Coldest rotor point | Off-tip controls |
|---|---:|---:|---:|---:|---:|---|
| Ordinary | +1.2590% | −0.6734% | +0.6290% | +1.2147% | 109.37 K | Pass |
| Stator ramp | +1.3091% | −0.6322% | +0.2853% | +0.9622% | 109.37 K | Pass |
| Both rows ramp | +0.8452% | −0.4346% | +0.5152% | +0.9257% | 118.18 K | Temperature and pressure miss at two sites |

The signed mass allowance for each of these five-update checks is ±0.40% of inlet flow. The stage value includes the measured injection through the hub. All three runs cleared 100 K across both complete fields. The stator-only start passed the stator mass check. Adding the rotor ramp reduced the rotor error and brought stator error back above the limit. Exit 1 reports the outstanding checks on the two-row ramp. Exit 2 identifies missing or inconsistent evidence.

## Replay twelve coarse updates on the two-ring mesh

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/nominal_pair.py --through-twelve
```

The original five-update run ended with every rotor and stator point above 100 K. On the same mesh and starting fields, the third rotor probe (2406161) fell from 109.16 K at update 6 to 99.56 K at update 7. At update 12 the two original problem sites (2406162 and 2406416) still measured 149.61 and 143.78 K. Three other vertices were below 100 K. The complete field gave 79.23 K at 2406161, 85.16 K at 2406415 and 86.14 K at 2406669. The latter two have no per-update readings. The earliest renewed crossing anywhere in the mesh after the warm update-5 field is bounded to updates 6–7.

The rotor inlet supplied 20.45667 kg/s, the hub supplied 0.05099 kg/s, and the stator discharged 21.01567 kg/s. The whole-stage mass excess reached +2.48339% against the ±0.40% allowance. Only the between-row balance passed among the four signed mass checks. The three protected blade sites ended at 285.99, 318.66 and 317.60 K. Assessing their change against untreated stock would require a same-update stock endpoint. A separate original-mesh stock control ends at update 8 and first crossed 100 K at update 5.

The native twelve-update run took 102.52 seconds on eight ranks. Seven runs of this checkout-only replay took a median of 0.06–0.07 seconds in both checkouts, including Python startup. It checks the mesh and both starting-field identities against the earlier run, the single change to the requested update count, and all three byte-identical five-row history prefixes. It then reads the native probe histories, rechecks the independently scanned terminal minima against binary restart samples and recomputes the stage balance with the measured hub flow. Exit 1 reproduces the physical failures. Exit 2 identifies unavailable or inconsistent evidence. [Portable native evidence](two-ring-through-twelve.zip) · [Five-update control](two-ring-startup.zip)

### Locate the first cold wall update

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/first_crossing.py --two-ring
```

The native seven-update diagnostic took 70.35 seconds on eight local ranks. Its master, rotor and stator histories match the twelve-update untreated control through update seven. At vertex 2406161, setting blade speed in the implicit update's starting state lowered temperature from 109.160 to 99.332 K. The accepted update reached 99.557 K. At two other monitored points the same operation left more than 150 K. The command reads the original momentum and energy records, reconstructs each change, and verifies both endpoints against the native probe history. It exits 1 for the measured cold crossing and 2 for invalid evidence. [Native rank records](two-ring-wall-row.zip)

### Measure a new twelve-update mesh candidate

Use the original native files to test a new mesh. The following command also reproduces the recorded two-ring trial against its full fields. Set `archive` to the checkout containing the original results. Future candidates supply their own manifest path and its independently recorded SHA-256.

```sh
archive=.
replay=opengrid/bench/reproductions/stage35_five_update
.venv/bin/python -IB "$replay/nominal_pair.py" --through-twelve \
  --candidate "$archive/$replay/two-ring-280-native.json" \
  --measurements-sha256 22f5b0723fff0232f8ce39f6385661e249fb766decbf40043e3165c5495e6ced
```

The manifest names a returned job directory containing the mesh and its `case/` files. It pins the original issue, exit, native rank record and solver log. Its `native_return` points to a receipt binding the issue SHA, native log SHA, exit record and seven returned file digests. Its `transfer` points to the independent transfer report for the candidate mesh and both U0 fields. The reader checks the original donor identities and seven conserved-field errors, the nominal settings and inlet profile, and both complete U12 volumes. It uses the native log to match the three probes to their physical coordinates. Supply `healthy_point_ids` keyed by original site ID if the mesh renumbers the three protected sites. [Example native manifest](two-ring-280-native.json)

When an independent five-update run exists for this candidate, include its directory, issue digest and three history digests in `five_update`. The reader requires the same candidate mesh, donors and physics, and matches all five history rows byte for byte. A new geometry can have its own history. When a twelve-update untreated original-mesh control exists, add `matched_stock_U12` with `path` and `sha256` for its native manifest. The reader checks the original mesh and donors and compares temperature, static pressure and density at the three protected physical sites within 0.20%. The two-ring archive has an original-mesh control through update 8. Its update-12 protected-site comparison remains unmeasured.

Exit **1** reports a measured thermal, flow or protected-site failure. Exit **2** reports missing or inconsistent evidence, including a missing matched U12 control when all measured checks otherwise pass. Exit **0** requires all measured checks and the matched protected-site comparison to pass. The native candidate command reads the large files for the first assessment. The packaged historical replay above needs only the checkout for subsequent investigation.

### Compare wall work with stock on the same two-ring mesh

The following command reads both native returns, verifies the treated executable and the wall setting on all eight ranks, and compares the three protected sites at update 12. It checks identical starting fields and operating settings. The treated rotor deck adds three temperature probes.

```sh
archive=.
replay=opengrid/bench/reproductions/stage35_five_update
.venv/bin/python -IB "$replay/nominal_pair.py" --through-twelve \
  --candidate "$archive/$replay/two-ring-wall-287-native.json" \
  --measurements-sha256 c1ab2142b79573e6e23df62fa23307cf6a356694af02abcb8effc93b4f6fc158
```

The command exits **1**. The treated arm first fell below 100 K at update 7, at point 2406669 (99.29449 K). At update 12 it had 14 cold rotor points and a minimum of 83.27685 K. Stock had three cold points and a minimum of 79.23029 K. All three protected sites passed their 0.20% comparison. Including measured hub flow, the treated and stock whole-stage mass errors were +2.48423% and +2.48339%. The native runs took 105.45 and 102.52 seconds, respectively. [Paired native manifest](two-ring-wall-287-native.json)

### Measure fixed physical locations after a blade surface moves

The relocated-blade reader uses the original three-dimensional coordinates of nine sites. Five now fall on a face between four native blade vertices. Four coincide with individual vertices. The reader checks the actual blade faces, independently admitted transfer, both original and transferred donor identities, and the full native rotor field. It reports temperature derived after interpolation of the conserved gas state and a separate interpolation of the four nodal temperatures.

```sh
archive=.
replay=opengrid/bench/reproductions/stage35_five_update
.venv/bin/python -IB "$replay/fixed_sites.py" \
  --candidate "$archive/$replay/relocated-286-native.json" \
  --measurements-sha256 86eff2a6a79b17343292bd1b4361bc2eb43c41017a5293618336306a016ef97e
```

At the original location of 2406161 the incoming field gives **159.96180 K** from the conserved state and **159.90586 K** from the four nodal temperatures. The moved mesh vertex with that ID is at **178.21694 K**. For a later snapshot, append `--rotor-field PATH --rotor-sha256 SHA256`. An issued return can supply the digest directly with `--rotor-field PATH --native-return VERIFIED_JSON --return-sha256 SHA256`. That mode also matches the issued mesh and both starting fields, reads the original sampling manifest, and checks the output digest. The reader checks all native rotor coordinates against the admitted starting field. Each call measures the supplied snapshots. A continuous temperature history requires measurements at the face support for each update. [Starting-field manifest](relocated-286-native.json)

The following command reads the actual seven-update return on the relocated blade. It streams the retained lossless rotor field and keeps the native rows required by the nine receivers. It also displays the producer's six seven-update trajectories, checks their start against the admitted transfer, and checks their endpoint against the decoded volume. The six original physical locations stayed above 100 K through this short run. Point 2406161 ended at 121.96074 K. The producer's separate full-field and flow reductions give a rotor minimum of 110.64857 K and a whole-stage mass imbalance of +1.64698%.

```sh
archive=.
replay=opengrid/bench/reproductions/stage35_five_update
.venv/bin/python -IB "$replay/fixed_sites.py" \
  --candidate "$archive/$replay/relocated-288-native.json" \
  --measurements-sha256 2668d750cf35ab8e028f266827c4565c94f5a977a8f85d65d899d1094472656d
```

### Screen both complete fields and the fixed-location histories

For a pass/fail temperature decision on the relocated mesh, add `--check-thermal`. The reader verifies every rotor and stator point from the lossless restart files and reconstructs the physical-location temperatures from the native history probes. Exit 0 means the monitored temperatures stayed at or above 100 K and both endpoint fields passed the temperature, gas-state and turbulence checks. Exit 1 identifies a measured failure. Exit 2 identifies incomplete or inconsistent evidence.

```sh
archive=.
replay=opengrid/bench/reproductions/stage35_five_update
.venv/bin/python -IB "$replay/fixed_sites.py" --check-thermal \
  --candidate "$archive/$replay/relocated-289-native.json" \
  --measurements-sha256 a3ded7d836a94fee0155d6731accddba3c469ee459f6a89ba660f8114259899a
```

The seven-update return passes the thermal screen. On the twelve-update return the first observed cold mesh vertex crossed at update 10. A fixed physical location first crossed at update 11. Two rotor vertices finished below 100 K and the minimum was 92.106 K. The corresponding untreated field had three cold vertices and a minimum of 79.230 K. The separate whole-stage mass errors were +2.483% on both meshes. The intermediate updates contain observations at the registered vertices. The complete fields establish the extent of the failure at the endpoint. [Twelve-update native measurement](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/multilayer-cap/column-prefix/flank-split/local-passage-fan/relocated-tip-twelve-updates/RESULT.md)

## Replay the settled choke temperature repair

Run `python3 opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --settled-pressure` for the first 12 native outlet-pressure readings from the same coarse choke comparison. The stock run first passed outside the 100,000 ± 250 Pa engineering band on update 9, at 100,266.8187 Pa. A separate eight-update Barth–Jespersen run from the same donor cleared 100 K throughout both zones. In the 51-update Barth–Jespersen run, the first pressure excursion occurred on update 12, at 100,838.0535 Pa, or 588.0535 Pa above the upper limit.

The pressure view authenticates both complete 51-update native histories, uses the original full-precision printed outlet readings, and exits **1** for the observed candidate excursion or **2** for incomplete or altered evidence. The first 12 readings reproduce the excursion. Across all 51 readings, the stock missed the band nine times and the candidate once. The candidate stayed in band from updates 13 through 51. Mean absolute error fell from 173.40 to 107.89 Pa, worst absolute error fell from 1,518.76 to 838.05 Pa, and final pressures were 99,905.99 and 99,925.21 Pa. A steady operating-point decision requires its own terminal window and field checks. Both cases used mixed-out averaging. Their native logs retained no negative outlet-average warning at the excursion and no matched per-span area-fallback trace. [Original native histories](settled-choke-pressure.zip)

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py
```

Stage 178 compared two flow limiters on the same coarse mesh and the same already-cold settled choke checkpoint. At each endpoint the native runs differed by one limiter setting. Both the choke and original mature peak prescribed **100,000 Pa** outlet pressure. The choke rotor speed was **1,803.29513 rad/s** and the peak speed was **1,792.70796 rad/s**. The separate eight-update peak comparison is described below.

| Saved update | Stock minimum, K | Barth–Jespersen minimum, K | Candidate interface mass gap | Candidate interface energy gap |
|---:|---:|---:|---:|---:|
| 8 | 35.74 | 103.11 | 0.09744% | 0.12957% |
| 51 | 35.74 | 116.44 | 0.08627% | 0.11860% |

Both zones cleared **100 K** at the two candidate endpoints. The rotor was still at **61.35 K** at update 2. The runs to 8 and 51 each began from the original donor. Temperatures between saved fields are unknown. At 51, both station mismatches pass their **0.20%** limits. The stator received 0.01797 kg/s less mass and 8.423 kW less total enthalpy flow than the rotor discharged.

The replay uses the recorded conserved gas and turbulence values at each archived zone minimum, identified by scans of all 4,493,957 rotor and stator points. It recomputes the between-row balances from four original native history columns. The fixture includes original paths, byte offsets and SHA-256 digests. The command exits **0** when the 51-update candidate clears the current thermal and interface limits, **1** for a miss and **2** for missing or altered evidence. It adds no campaign gate. [Portable operands and source identities](mature-limiter.json)

The exploratory 0.2% preservation screen also failed. At 51 the three off-tip temperatures changed by **+1.90%, −1.72% and +4.83%** and the largest paired station-flow change was **0.398%**. A separate pressure-search donor at update 201 still exceeded both interface limits (0.51296% mass and 0.66536% energy). These comparisons do not establish peak performance, a choke plateau or mesh convergence.

## Replay the first thermal failure at peak speed

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --peak
```

This standard-library command replays attempts 179–180 from a fresh checkout. Two eight-update runs started from identical rotor and stator files after 4,000 warm-up updates. The only changed setting was the flow limiter. Both used the same coarse mesh, 1,792.70796 rad/s rotor speed, 100,000 Pa outlet pressure and 0.3 mixing-plane relaxation.

| Measurement | Stock (van Albada) | Barth–Jespersen | Limit |
|---|---:|---:|---:|
| Rotor tip probe AP1 at update 5 | 99.628 K | 151.257 K | ≥100 K |
| Whole rotor minimum at update 8 | 85.344 K | 106.296 K | ≥100 K |
| Whole stator minimum at update 8 | 267.346 K | 269.258 K | ≥100 K |
| Rotor–stator interface mass gap | 0.45251% | 0.43059% | ≤0.20% |
| Rotor–stator interface enthalpy-flow gap | 0.36801% | 0.35092% | ≤0.20% |
| Whole-stage mass imbalance as a percentage of inlet flow | +1.85053% | +1.73665% | absolute value ≤0.40% |
| Inlet mass flow | 20.55563 kg/s | 20.57249 kg/s | 20.82 kg/s ±0.2% |

The stock tip first crossed below 100 K on update 5. Both candidate probes stayed above 132.30 K for all eight recorded updates. Full-field scans covered all 4,493,957 points at entry and update 8. At update 8 the candidate rotor minimum occurred at point 2406415, away from both probes. The intermediate full-field minima are unknown.

The output includes all eight probe rows per run, their interface gaps, and signed rotor, mixing-plane, stator and whole-stage mass balances at update 8. All four mass balances missed the 0.40% limit. The command exits **1** for the remaining physical misses and **2** for missing or altered evidence. The original candidate host separately refused the run when free disk space fell below its 768 MiB reserve at teardown. The solver, observer and container had exited successfully and all seven native files were complete. The separate mature peak restart below used mixing relaxation 1.0. [Portable native rows, minimum-state operands and source identities](peak-limiter.json)

## Replay the half-sized gas update on the coarse peak

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py
```

The 20% and 10% gas-update caps started from the same healthy rotor and stator. Both first crossed the 100 K floor at the AP1 blade probe on update 5 (99.62810 and 99.57755 K). Only AP1 and AP2 were recorded at each update. The complete rotor and stator fields were checked at update 8. The 10% cap gave a rotor minimum of 85.27470 K, with one point below 100 K, and a stator minimum of 267.27160 K, with none. The three protected blade sites stayed within 0.00251% of stock in temperature, pressure and density. The signed interface mass and enthalpy-flow discrepancies reached −0.45310% and −0.36931% against ±0.20%. The leakage-corrected whole-stage mass discrepancy was +1.85083% against ±0.40%.

The command exits **1** for this measured physical failure. Use `--json` to inspect all eight probe and interface readings, the complete endpoint counts and all three healthy controls. Exit **2** identifies missing or damaged evidence. The separate slope-limiter trial above passed the eight-update thermal check. [Native CSVs, compact endpoint operands and original source hashes](coarse-peak-half-cap.zip)

## Replay eight updates with moving-wall work enabled

The original coarse Stage 35 peak run started with every rotor and stator point above 100 K. By update five, the stock solver had cooled one rotor point below the floor. Attempt 241 enabled the earlier moving-wall work correction and ran eight updates from the same two checkpoints. All three recorded tip temperatures stayed at or above 100 K, and the complete endpoint scans found **zero cold points among 4,493,957**. The combined diagnostic still fails its flow-balance checks.

```sh
python3 -ISB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py --wall-work
python3 -ISB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py --wall-work --thermal-only
```

| At update 8 | Stock | Moving-wall work | Registered limit |
| --- | ---: | ---: | ---: |
| Whole rotor minimum | 85.34441 K | 101.00617 K | ≥100 K |
| Whole stator minimum | 267.34564 K | 267.34551 K | ≥100 K |
| Cold points, rotor and stator combined | 1 | 0 | 0 |
| Between-row mass error | −0.45251% | −0.45260% | ±0.20% |
| Between-row enthalpy-flow error | −0.36801% | −0.36861% | ±0.20% |
| Whole-stage mass error including the measured hub injection | +1.85053% | +1.85048% | ±0.40% |

The coldest treated rotor vertex was 2,406,669. The three tip probes ended at 105.83435, 113.60698 and 119.18610 K. Three separate protected blade sites stayed within 0.04227% of stock in temperature, pressure and density against a 0.20% allowance. Across all 29,648 previously warm blade vertices, 13,541 changed by over 0.20% in at least one of those quantities. That wider comparison describes the reach of the treatment.

The local command reads the three original native history files and recomputes the between-row errors. It decodes the two candidate minimum states and verifies their temperatures against two archived full-volume scans at update eight. Intermediate full-volume temperatures were not saved. The second command returns **0** for the registered thermal check. The first returns **1** for the measured flow failures. Missing or altered evidence yields **2**. Add `--json` for each probe reading, the signed station errors at every update, and all four endpoint mass balances.

The original run took **120.87 seconds on eight local ranks**. The 18,333-byte fixture replay took **0.052 seconds** (median of five fresh Python processes) and uses zero solver updates. The result applies to this coarse starting field and covers eight updates. [Native histories and independent endpoint scans](coarse-wall-work-eight.zip) · [Reader](wall_work.py)

### Follow the same treatment through update 12

Attempt 242 restarted from the original healthy donor, extended the run through update 12, and added two temperature probes at points just above the 100 K floor in the earlier terminal field. The replay checks every previously recorded column in all three native histories through update eight and checks both added probes against the original full fields at updates five and eight.

```sh
python3 -ISB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py --wall-work --through-twelve
```

| Measurement on the treated run | Update 8 | Update 12 |
| --- | ---: | ---: |
| Full rotor minimum | 101.00617 K | 89.79250 K |
| Full stator minimum | 267.34551 K | 262.80387 K |
| Points below 100 K out of 4,493,957 | 0 | 12, all in the rotor |
| Between-row mass error | −0.45260% | −0.17816% |
| Between-row enthalpy-flow error | −0.36861% | −0.15324% |
| Whole-stage mass error, measured hub injection included | +1.85048% | +2.48412% |

Both added probes crossed on **update 9**. Point 2,406,669 reached **98.71437 K** and point 2,406,412 reached **99.27830 K**. The original apex first crossed on update 10. Complete terminal scans found zero invalid gas or turbulence states. Between full scans, the readings cover five rotor points. By update 12 both between-row errors were within ±0.20%, while the whole-stage mass error exceeded ±0.40%. The stock endpoint is available only through update eight, so the update-12 data cannot measure a treatment-versus-stock effect on the protected sites or whole-stage mass.

The combined and `--thermal-only` commands both return **1** through update 12. Omitting `--through-twelve` preserves the original eight-update results. Missing or damaged evidence returns **2**. Use `--json` for the five complete temperature histories, terminal measurements at the three protected sites, both volume scans and all four mass balances. The original run took **114.32 seconds on eight local ranks**. The **12,781-byte** extension replayed in **0.054 seconds** (median of five fresh Python processes). [Native measurements and independent full-volume summaries](coarse-wall-work-twelve.zip) · [Reader](wall_work_twelve.py)

### Measure a new twelve-update solver return

Use the native reader for a new repair on the same healthy coarse rotor/stator donor. Supply the original case directory, native histories, both full endpoint restarts and the externally recorded digest of the return packet. The reader uses NumPy from the OpenCAD environment. It measures the candidate's own readings starting at update one. The historical eight-update pass and twelve-update failure above remain available as reference controls.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py \
  --wall-work --through-twelve --candidate /path/to/candidate.json --candidate-sha256 "$packet_sha256"
```

On a checkout with the original #242 native archive, exercise the same reader with these inputs:

```sh
.venv/bin/python -IB opengrid/bench/reproductions/stage35_five_update/coarse_half_cap.py \
  --wall-work --through-twelve \
  --candidate opengrid/bench/reproductions/stage35_five_update/wall-work-242-native-packet.json \
  --candidate-sha256 fa63cc4c4c7b915d0297572cf42ee4326815720fcbdef064dd3dbbd0d96892e0
```

For a new run, create a packet using the layout of the linked example. Its `directory` resolves relative to the packet. `case` and the three `{path, sha256}` references (`issue`, `receipt`, `exit`) resolve relative to that directory. If the case contains absolute guest symlinks under `/source`, `container_source` points to the archived host directory that was mounted there. Each newly issued repair uses the following native records.

| Record | Required evidence |
| --- | --- |
| Issue, written before running | `role`, `registration`, `ranks`, `elf_sha256`, `wall_marker` (empty string for a binary-only mode), and `input_sha256`. The map covers the original mesh, both entering volumes, both inlet profiles, the twelve-update master and the two issued zone decks. A change to numerical solver settings can be evaluated at the registered operating condition. |
| Return | The same `role` and `registration`, the issue's byte digest in `entry_sha256`, and `returned` mapping all seven native outputs to their digests. `run_evidence_sha256` binds `exit.json` and `case/{native.log,binary.sha256,observer.json,wall-ranks.json}`. |
| Packet | The `input_sha256` map from the issue, `witness_sha256` with the four case witness files keyed by basename, and paths and hashes for the three records above. Independently retain the packet's SHA-256 before requesting a result. The exact #242 packet also supports its original pre-existing issue format. |

The reference holds the stator outlet at **100,000 Pa** and the rotor at **1,792.70796 rad/s** from the first update. In stock SU2 8.5, enabling an outlet or frame ramp replaces the nominal boundary value with its starting coefficient before iteration. The reader checks effective master and zone settings. It accepts a disabled ramp and a valid constant ramp starting at the reference value. A ramp starting at 90,000 Pa or zero shaft speed changes the test even when the nominal pressure and speed still match. The rotor origin, axial motion, stationary shroud and hub, inlet turbulence and hub-profile mapping must also match. CFL and slope-limiter changes remain available to a repair. [Original three #242 decks](wall-work-242-decks.zip) · [Operating-condition regressions](test_wall_work_candidate.py)

The reader verifies the executable and wall mode reported for each rank against the candidate issue. It uses the **issued rank count**, including 368 when that many ranks are witnessed. The historical eight-rank ARM executable identifies only its own run. For each update the reader checks the five real probe identities and reconstructs the signed between-row station errors. It scans the complete terminal gas and turbulence states, compares all coordinates to the entering rotor and stator, and integrates rotor inlet, rotor exit, stator inlet, stator exit and hub leakage. Temperatures at five probes and both full zones must meet 100 K, native station mass and enthalpy must meet ±0.20%, and all four leakage-aware flow balances must meet ±0.40%. The three protected-site endpoint observations are reported unpaired. No stock result at update 12 is required.

Exit **0** passes this short comparison, **1** reports a measured failure, and **2** indicates missing or inconsistent input. Add `--thermal-only` for a temperature-only exit or `--json` to obtain the observed `native_elf_sha256`, `native_ranks`, `issue_sha256`, `terminal_sha256`, and all measurements. The full native #242 read took **2.25 seconds**. [Native packet example](wall-work-242-native-packet.json) · [Reader and Python API](wall_work_candidate.py) · [Reader controls](test_wall_work_candidate.py)

## Replay recovery from the mature coarse peak

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak
```

To test the temperature failure in isolation, run each arm separately. The stock command returns exit 1 for two cold points. The candidate returns exit 0 for zero cold points. Each command verifies the archived inputs and prints the whole-zone temperature counts. The combined command above also checks outlet pressure and the mass and energy balance.

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak-temperature stock
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak-temperature candidate
```

Attempt 185 restarted the actual 8,000-update coarse peak field twice at 1,792.70796 rad/s, 100,000 Pa outlet pressure and mixing-plane relaxation 1.0. The two rotor tip points entered at 37.296 K and 79.549 K. Each run used 368 active solver ranks on 368 distinct sampled CPUs.

| Eight-update result | Stock (van Albada) | Barth–Jespersen |
|---|---:|---:|
| First tip, AP1 | 37.301 K | 104.792 K |
| Second tip, AP2 | 79.575 K | 156.855 K |
| Points below 100 K across both zones | 2 | 0 |
| Stator minimum | 244.389 K | 245.774 K |
| Between-row mass / enthalpy-flow gaps | 0.10276% / 0.13763% | 0.09610% / 0.12754% |
| Whole-stage mass imbalance, including hub injection | −0.20851% | −0.23883% |
| Native elapsed time | 74.02 s | 76.06 s |

The candidate’s AP2 first reached 100 K at update 2. AP1 reached it at update 7, after measuring 99.960 K at update 5 and 96.957 K at update 6. Both arms passed the current 0.20% between-row limits and the 0.40% whole-stage mass limit at update 8. The command imports the maintained pressure and station limits and reports the original station verdicts separately.

Both arms exceeded the 100,250 Pa upper outlet limit on the first update, reaching 100,364.469 Pa stock and 100,324.687 Pa with the candidate. The remaining seven updates were inside the pressure band. The command exits **1** for this observed excursion and **2** if the evidence is unavailable or altered. Eight updates establish short recovery on this particular grid. The design’s terminal pressure window and finer-grid behavior require separate evidence.

The replay reads the six original native CSV histories and recomputes the temperatures of both original tip points and every archived zone minimum from packed conservative and turbulence states. The point counts and minimum locations come from the archived full-field scans of 4,493,957 rotor and stator points at each saved endpoint. Intermediate whole-volume temperatures are unknown. The evidence includes original restart, history, and receipt SHA-256 digests. [Original native histories](mature-peak-native.zip) · [Source identities, selected states and archived counts](mature-peak-evidence.json)

## Replay the fine mature peak temperature

The original fine peak field at update 12,500 contained three rotor points below the 100 K floor. The coldest was 1.17615 K and the stator minimum was 243.58143 K. The archived census covered all 9,397,683 rotor points and 7,645,869 stator points. The file-only command reconstructs the measured minima and three tip temperatures from the saved native state. Exit 1 indicates a temperature failure, exit 0 indicates a thermal pass, and exit 2 indicates unavailable evidence. [Original fine-grid scan](fine-peak-donor.json)

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak-temperature donor --grid fine
```

Attempt 187 used the same 12,500-update fine field for the planned stock and Barth–Jespersen comparison. Stock completed eight updates on 368 active ranks and reproduced all three cold rotor points. The stock command returns exit 1. It prints the eight measured temperatures at each of the three original locations and the endpoint temperatures of the eight healthy controls. Those controls were 140.31–388.92 K at the stock endpoint. [Original stock history, census, and verified intake](fine-peak-native.zip)

| Fine-grid temperature | Original 12,500-update field | Stock after eight restart updates |
| --- | ---: | ---: |
| Rotor tip 8898380 | 1.89606 K | 1.86739 K |
| Rotor tip 8898784, whole-zone minimum | 1.17615 K | 0.83587 K |
| Rotor tip 8899188 | 44.31887 K | 44.40658 K |
| Stator minimum | 243.58143 K | 243.58048 K |
| Number below 100 K, rotor / stator | 3 / 0 | 3 / 0 |

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak-temperature stock --grid fine
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --mature-peak-temperature candidate --grid fine
```

The candidate process returned exit 1 after four native history rows became visible. Its four point-temperature rows and its eight-update whole-zone endpoint were unavailable. The candidate replay returns exit 2 and explains the missing measurements. Only the donor and stock have thermal verdicts. The compact packet contains the original stock rotor history, census receipt, and verification records. The whole-field restart files stayed in the original archive or on the runner. [Temperature and census reader](mature_peak.py)

## Replay the captured fine-grid candidate failure

```sh
python3 -IB opengrid/bench/reproductions/stage35_five_update/mature_limiter.py --fine-candidate-capture
```

Attempt 189 repeated the fine Barth–Jespersen candidate from the original 12,500-update peak field at 1,792.70796 rad/s and a 100,000 Pa outlet command. The 368 active MPI ranks occupied 368 distinct physical cores. After four complete updates in all three histories, SU2 reported a NaN in `CSolver::SetResidual_RMS` and exited 1 at 110.834 s. Rank 356 reported the MPI abort. The printed rows were finite. The originating variable, equation and zone remain unknown.

| Native rotor tip | Entering temperature | Stock at update 4 | Candidate at update 4 |
| --- | ---: | ---: | ---: |
| 8898380 | 1.8961 K | 1.9878 K | 42.2688 K |
| 8898784 | 1.1761 K | 0.8734 K | 76.1510 K |
| 8899188 | 44.3189 K | 43.4094 K | 296.2121 K |

Only tip 8899188 crossed 100 K, first at update 3. The command prints all four matched updates and their candidate outlet pressures. Stock came from attempt 187 on a different boot using the same two original restart files and native executable. No candidate eight-update endpoint or whole-zone temperature verdict exists. The earlier fine candidate command still reports the measurements available from 187 alone.

The replay returns **1** for this authenticated failure and **2** for missing or changed evidence. To exercise a real thermal success, use `--mature-peak-temperature candidate` on the coarse grid. This example is a replay of the engineering diagnosis. The campaign receives no formal score from it.

The 30,520-byte packet contains the original 94,341-byte native log, all three CSVs, the enrollment, issued deck identities, startup, exit and verified capture. Its SHA-256 is `273a8da728be77d5cd90385a45c2b37ea8e27b100bab8eb788a5508a190c06f4`. The independent settlement is `e2b6c6579f0bb5dc257bbfbf92c49732e904504ea0d9cd396928b53f6f9e2d02`. The existing stock packet supplies the comparison. [Fine candidate capture](fine-peak-candidate-189.zip) · [Verified stock return](fine-peak-native.zip) · [Replay](fine_candidate_abort.py)

## Qualify an eight-update mature peak candidate

Use `stage-35/mature-peak-eight-update` to check whether a new solver treatment can complete eight real updates from the original fine peak restart and bring every rotor and stator point to at least 100 K. The fine rotor has 9,397,683 points and the stator has 7,645,869. The separate healthy scenario starts from the coarse mature peak. The original coarse limiter treatment completed eight updates with a rotor minimum of 104.79 K. On the fine donor, attempts 187 and 189 both stopped after four. A same-implementation healthy return can satisfy the existing campaign healthy role for the configuration it exercised. [Archived coarse and fine readings](mature_peak.py) · [Captured fine failure](fine_candidate_abort.py)

In a candidate manifest, supply `packet` and `packet_sha256`. Each packet names the actual native `issue`, `start`, and `exit` files with `{"path": "...", "sha256": "..."}`. The three issued decks belong under `decks/candidate/` next to the issue. A successful packet also provides digest-pinned `arm` (candidate receipt), `end` (guest completion), and a `histories` object mapping `run.csv`, `history_0.csv` and `history_1.csv` to their original paths. The native receipt already pins their contents. A failed solver return supplies its `child` receipt with the same issue, VM and boot, plus any complete three-stream `histories`. The earlier attempt 187 is accepted as a recorded failure only through its original, pinned issue and process-exit pair. Relative paths start at the packet. [Reader](mature_endpoint.py) · [Working historical packet](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/stage35-mature-fine-native-189.json)

```sh
python3 -IB opengrid/bench/reproductions/run.py --candidate candidate.json \
  --case stage-35 --control mature-peak-eight-update
```

A completed child must return three consecutive native histories through update eight and matching full-field lengths, hashes, point counts and whole-zone censuses. The reader recomputes each minimum from the packed dimensional SST state. A verified solver abort or a cold endpoint returns 1. Missing or inconsistent evidence returns 2. The single-control command exercises the fine donor. The campaign qualifier selects the independent coarse donor for the healthy role and checks the candidate’s enrolled executable and native output identity for each occurrence. It also checks the issued 100,000 Pa outlet, inlet stagnation conditions and shaft speed. Outlet pressure error, sustained convergence, station balances and the official score have their own checks. [Qualification](../CAMPAIGN-QUALIFICATION.md) · [Portable regression](test_mature_endpoint.py)

This same-state comparison uses the original mesh and both original restart files. A geometry repair that changes the mesh requires a validated transfer of those states and a reader that can verify its correspondence. Ordinary design exploration remains available outside this campaign comparison.

### Replay the located fine-grid failure

The fixed-CFL10 fine run (#191) and its instrumented repeat (#194) both completed five updates before SU2 aborted. In #194 the native log identifies one NaN in the rotor SST turbulent-kinetic-energy residual at outer index 5, global point 8,907,632 on rank 350. There is no eight-update temperature census. The reader checks the platform and dispatched executable against the grant, issued input, child start and executable inode of the actual process on each of 368 distinct advancing physical cores. It reports the instrumented executable separately from the stock executable installed in the image.

From the repository root, extract the 50 kB fixture to a fresh directory and run the ordinary check. It returns 1 for the observed failure. Select the `191` directory to replay the preceding stock-executable failure. [Original native records and portable candidate packets](mature-endpoint-fixed-and-reporter.zip)

```sh
python3 -m zipfile -e opengrid/bench/reproductions/stage35_five_update/mature-endpoint-fixed-and-reporter.zip stage35-replay
python3 -IB opengrid/bench/reproductions/run.py --case stage-35 --control mature-peak-eight-update --candidate stage35-replay/194/candidate.json
```
