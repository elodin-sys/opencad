# Watch the first 21 updates after the warm Stage 35 fine restart

This collector follows five rotor-wall temperatures from the genuine U201 checkpoint through U222. It answers where and when the wall first warms or cools during this short restart, and how the stage station readings compare with the same 21 updates of an uninterrupted calculation. It also checks both complete native restart files at the endpoint. The original 100 K floor is the only temperature threshold. Temperature rise is measured in kelvin.

The two original fine choke sites are GIDs 8898380 and 8898784. The third site, 8899188, was cold at the later peak. GIDs 6660469 and 8899592 are warmer comparison sites. Their genuine starting temperatures are 681.2732, 725.1582, 502.8552, 361.3027 and 398.1170 K, respectively. Every rotor and stator point cleared that floor at U201. The corrected 368-rank canary and the uninterrupted run shared all 201 original 63-column station-history rows. The retained continuation provides U202–U222 station measurements. The historical run did not retain subsequent wall temperature readings at those five points. [Source identities, coordinates, donor rows and exact input deck](reference.json)

## Replay the measured alternating wall temperatures

Run from a fresh checkout with Python 3. The packet contains the original #229 rotor history, native log with five zero-distance selections, and completed collector observation. The replay uses only the standard library.

```sh
python3 -IB opengrid/bench/reproductions/stage35_startup/wall_oscillation.py
```

All five temperatures reversed direction 19 times in 19 opportunities. AP1 and AP2 were hotter on odd updates by an average of **166.55 K** and **195.13 K**. The two nearby controls were cooler on odd updates by 35.24 K and 88.07 K. From U201 to U221, the same odd phase changed by just −1.38 K and −0.62 K at AP1 and AP2. Each odd sample is compared with its two neighboring even samples; this removes a linear trend from the gap. No probe crossed 100 K at these 21 updates. The U222 full-field minima were 287.77 K and 288.25 K. The amplitude is a diagnostic measurement with no assigned pass threshold. [Original native data](warm21-native.zip)

To compare a same-phase candidate, put its original `history_0.csv`, `native.log` and this collector's completed `observation.json` in one directory. Supply `--candidate path/to/candidate` to the same command. Add `--json` for per-site amplitude, relative gap, same-phase drift and the separate floor counts. The reader checks the warm donor and mesh identities, ramp phase, each original GID, and native update order. A complete comparison requires all 21 updates; the collector below can still report partial histories. Original native rotor CSV SHA-256 is `e07ce7e26e54eb5333a6a1824e04fc043936b274cc70a26f258d2aca5aaf7afa`, and the independently assessed #229 result is `5b1d1756e974dfb63dfd1a9e7720a4768ef3131e13f27e5e504da158bc5de774`. [Reader](wall_oscillation.py) · [Starting field and GID identities](reference.json)

## Prepare the ordinary native directory

Run from the OpenCAD repository root. The project environment supplies NumPy. The first command works from a fresh checkout without downloaded solver evidence.

```sh
collector=opengrid/bench/reproductions/stage35_startup/collector.py
.venv/bin/python -IB "$collector" reference
cold=results/_spikes/opengrid/_recovery-review/hb368-rollout/v5-qualification/attempts/opencad-hb368val-b1f4e66b174e
.venv/bin/python -IB "$collector" prepare --input "$cold/input" \
  --donor "$cold/candidate/window" --out path/to/new-stage-startup
```

Supply restored copies of these same raw bytes if the archive lives elsewhere. The destination must be new and on the same filesystem as its inputs. Preparation hashes the actual fine mesh, split-zone decks, both inlet profiles and both native U201 volumes. It writes new decks and hard-links the read-only native inputs. The ordinary solver working directory is `window` under the destination. Copying the prepared tree to an execution host produces a normal self-contained SU2 layout. Keep the original mesh/fields intact. This tool stages the observation and reads results. The native runner remains responsible for enforcing its job time limit, recording the true exit, verifying the immutable image and proving the 368 active ranks. A complete observation is separate from release qualification.

The physical inlet and outlet, leakage, turbulence, first-order gas, stator, mixing plane and convergence settings stay at their issued startup values. A steady restart resets the outer counter. The collector sets `RESTART_SOL=YES`, a 21-step cap, entering CFL 100 with the original fixed-100 adaptive bounds, and the existing rotor target of 1,803.29513 rad/s. The bounded ramp starts at 120.21967533333334 rad/s and uses local frequency 19 and endpoint 2,660. Local index 19 ends U221 at 132.24164286666667 rad/s. U222 first uses that next speed. This schedule first differs from the original at local index 38 and is only prepared for 21 updates. The stored U201 lacks coupled mixing-plane and preceding turbulence state. Station agreement measures how well this warm sensitivity follows the prior run.

The rotor zone adds `CUSTOM` to its existing iteration and seven RMS residual columns. SU2 measures temperature at the exact five locations and prints its selected GID and nearest-point distance. The master and stator retain their ordinary histories. The original full-volume and plotted-surface outputs remain at their terminal cadence. At this 21-update cap the study writes them once. [Native rotating test data](rotating-control.zip)

## Read an actual return

Capture native stdout separately as usual and preserve the actual exit code. Read the case before discarding its original mesh and initial files. The optional last argument verifies both terminal files against independently recorded SHA-256 values.

```sh
.venv/bin/python -IB "$collector" read \
  --case path/to/new-stage-startup/window --native-log path/to/native.log \
  --exit-code "$native_exit" --terminal-sha256 "$rotor_sha256" "$stator_sha256"
```

The reader verifies the prepared physics decks, hashes its actual starting inputs, requires exactly one zero-distance match at each declared zone-0 GID and checks the native history order. It reports every selected temperature, first observed crossing, highest value and change from U201. For stations it reports mass and enthalpy-flow mismatch, inlet and outlet flow, pressure and temperature ratios, and original-column differences. The two station mass figures do not alone measure the separately injected hub flow. There is no new allowed deviation or automatic station pass threshold.

A successful native exit, all 21 rows from each of the three histories and both complete endpoint volumes allow the final thermal census. The terminal rotor frame is checked independently at the five coordinates. The reader also compares printed temperature with the terminal conservative state using density, momentum, energy, SST kinetic energy and the issued gas constants. It reports the signed discrepancy and agreement at print precision. Lagged turbulence data can matter, so the discrepancy is visible. Supply the two external digests when available. Otherwise the reader computes and reports its own digests.

Exit 0 indicates a complete observation. The 100 K result has its own output fields. Exit 1 retains a partial observation, including the complete rows collected before an abort or truncated final CSV line. A missing endpoint gives no whole-zone thermal conclusion. Exit 2 identifies invalid source identity, a malformed return or a changed packet. Every update in the JSON uses the original U numbering.

## Development measurements

Five native probes on a separate rotating 191,839-point rotor/stator returned 20 values over four updates. All five selected the correct GID at zero distance. The terminal temperatures agreed with an independent reading of the conservative fields within 4.91 × 10⁻⁸ K. Both final volumes and both surfaces were byte-identical to unmonitored stock. Every original zone-history value agreed. The vanilla build’s two known undefined aggregate compressor-loss outputs were the only changes in its master CSV. The five columns added 475 bytes in total. Including container and MPI startup, the monitored run took 8.62 s and the existing reference took 8.99 s on one local CPU. Those timings cannot establish overhead on the 368-core fine mesh. The regression also reads the authentic four-row fine mature failure and checks that its three-probe packet cannot be mistaken for this five-probe startup. [Portable native fixture](rotating-control.zip) · [Regression tests](test_collector.py)

## Compare the measured 20% and 10% gas updates

From the repository root, replay the original and changed solver settings on the same 21 fine-grid updates.

```sh
python3 -IB opengrid/bench/reproductions/stage35_startup/wall_oscillation.py --candidate opengrid/bench/reproductions/stage35_startup/half-cap-u201
```

The mean absolute temperature swing at two blade points dropped from 166.55 to 48.64 K and from 195.13 to 55.80 K. Compare temperatures at the same phase too. Over 20 updates, those two points cooled by 258.03 K and 276.08 K with the smaller cap. The original same-phase changes were −1.38 K and −0.62 K. The two neighboring checks also cooled, and all 17,043,552 terminal points remained above 100 K. These are numerical solver updates during startup. They do not measure elapsed physical time or establish that the mature cold wall has recovered.

The candidate’s [native temperature history](half-cap-u201/history_0.csv), [probe IDs and solver exit](half-cap-u201/native.log) and [two-zone readback](half-cap-u201/observation.json) occupy 76,499 bytes. The same command took about 0.03 seconds on the development Mac. Generating those readings took 2 min 33 s in SU2 on 368 cores and 12 min 35 s through Azure cleanup.

## Replay one gas update at the blade tip

The fine-grid diagnostic captured the density, momentum and energy update at two hot blade points and two neighboring controls. The solver exited 137 before it wrote a stage-history row. Two separately completed runs from the same starting field provide independent temperatures at the original 20% setting and at 10%. From the repository root, run:

```sh
python3 -IB opengrid/bench/reproductions/stage35_startup/first_update.py
```

At the two tips, the 10% cap changed the first-step temperatures from 514.78 to 590.51 K and from 529.73 to 618.61 K. The first control stayed at 396.27 K and the second changed from 484.87 to 447.31 K. The reader reconstructs all five accepted stock gas values before comparing both settings against the native temperatures. It uses the recorded gas direction and assumes zero turbulent kinetic energy in the temperature conversion. The source fixture occupies 2,861 bytes in addition to the two histories already supplied here.

Use `--cap 0.15` to estimate that same update for a different fractional cap. Use `--json` for the exact values. The extra estimate holds the entering state and linear solution fixed. Predictions at later updates require their own equations. [Reader](first_update.py) · [Original operands](first-gas-update.json)

## Check local mass flow on the same update

Run the four blade points together with every neighbor that contributes to their mass equations. The input adds 21,226 bytes to the temperature replay. It includes the original gas states, solved increments, grid velocities and face areas. Five launches on the development machine had a median wall time of 0.030 seconds including Python startup.

```sh
python3 -IB opengrid/bench/reproductions/stage35_startup/gas_stencil.py
```

At the first tip, halving the cap reduced the magnitude of the reconstructed flow imbalance by 60%. At the second tip the imbalance still exceeded three times its starting value. Both comparison points improved from their own starting values under both settings. The entering mass flows reproduce the four native equations. The two post-update calculations use the original turbulence energy. The full analysis bounded the resulting error below 8.4 × 10⁻¹⁸ kg/s across all eight readings. SU2 exited before recording the next native residual.

Use `--json` to read the values in kg/s, including the independent error bounds. Use `--cap 0.15` to test another cap along these same gas directions. The error bounds apply to the two checked settings. [Portable inputs](gas-stencil.json) · [Calculation](gas_stencil.py)

## Compare the refined tip mesh at the same restart phase

The refined-input observer compares the five original locations on the 1/16 two-ring mesh with the measured #229 run at each of 21 steady-solver updates. Its separate reference pins the 2,580,081,790-byte emitted mesh, the complete #278 rotor, the original stator and every entering probe row. It uses the original 368-rank stock solver, leakage and speed/CFL program. The file-only preparation has passed; the refined mesh has no measured U202–U222 temperatures yet. [Approved refined reference](refined-u201.json)

Run these commands with the project Python. `stock_window` is the verified #229 issued `window/` directory, and `refined_restarts` is the #278 directory containing `initial_0.dat` and `initial_1.dat`. Use one filesystem for the prepared directory and the files being hard-linked. The second command measures and verifies the entire stream. On an execution host with space for the native mesh, add `--keep` to also put its checked bytes in `staged/package/mesh.su2`.

```sh
python -IB opengrid/bench/reproductions/stage35_startup/refined_window.py prepare \
  --stock-window "$stock_window" --refined-restarts "$refined_restarts" --out staged
python -IB opengrid/bench/reproductions/stage35_startup/refined_window.py stream-mesh \
  --out staged --source "$original_mesh" --recipe "$mesh_recipe" --receiver "$mesh_receiver"
```

For an actual native return, supply the independently issued case digest, boot identity and child token to the comparison. The reader checks advancing ranks, all three raw histories, exact probe IDs and terminal gas records before comparing the traces. It reports odd/even temperature swings and like-parity drift for both meshes. The no-argument original `wall_oscillation.py` continues to replay its exact historical inputs. [Refined observer and input preparation](refined_window.py)

```sh
python -IB opengrid/bench/reproductions/stage35_startup/refined_window.py compare \
  --captured "$native_return" --issue "$issued_case" --issue-sha256 "$issued_sha" \
  --boot-id "$boot" --child "$child_token"
```
