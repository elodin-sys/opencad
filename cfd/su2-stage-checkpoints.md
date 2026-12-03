# Retaining a two-row SU2 checkpoint

The ordinary solver also saves the first failed native attempt for each case and configuration phase, including a failed run followed by a successful retry. Look in `<case>/failed-attempt-<run-id>-<config>/`. The manifest identifies the exit code, actual deck digest and which native CSV files were freshly written. These text diagnostics are automatic for local and Azure studies.

Logs up to 256 KiB are kept whole. Larger logs retain their original 64 KiB head and 192 KiB tail. The manifest includes a native error excerpt when one is recognized within the first or last 2 MiB. Each history retains up to 64 KiB from its beginning (512 KiB shared maximum). A prior history with the same file stamp is marked `unchanged`. If only its metadata changed and its sampled bytes still match, the packet marks those bytes as indistinguishable. When a history grows with its prior boundaries intact, the packet keeps its header and the suffix after the previous end, starting at a complete row. Byte counts, offsets and newline-terminated row counts describe each excerpt. Earlier packets stay in place and are excluded from subsequent uploads.


An enrolled Stage 35 run can retain both native SST volumes needed to reproduce a pressure failure. Pass a JSON request file through the ordinary `sim study` option `--set stage_checkpoints=/absolute/path/to/request.json`. The simulation setting also accepts this path. It is read on the submitting host. The case and level must match the study actually submitted. For a near-stall study the request file contains the following JSON.

```json
[{"case":"nearstall","level":"1","failed_final_from_step":12,"max_bytes":450000000}]
```

An independently issued fixed-pressure healthy comparison can preserve the two exact states entering its first successful warm final. Use this option with a fixed outlet-pressure case and a previously identified warm start.

```json
[{"case":"peak","level":"1","completed_fixed_final":true,"max_bytes":450000000}]
```

For a separate fine peak study, use this request.

```json
[{"case":"peak","level":"0.64","final_outer":8338,"max_bytes":1700000000}]
```

* **Near stall.** The driver records the nominated successful pressure-search step and verifies that its two fresh outputs are exactly what the first warm final loads. If that first final exits unsuccessfully, it retains the entering states, the original failure log, the actual decks and profiles, and any newly written histories before the ordinary retry. A successful first final or selection of another donor yields an explicit status. An exhausted search can end before any final runs. A capture from a new occurrence is independently identified. Its pressure, step, starting state and error should be compared with the historical failure before claiming a reproduction.
* **Healthy control.** A successful first fixed-pressure final retains the entering pair, decks, inlet data and native logs. A first-final failure records `first_final_failed`. The paired scientific reader additionally requires the registered 100,000 Pa entering pair, independent all-rank telemetry, at least 20 complete positive-flow native updates and a 100 K SST field screen. Both healthy 20-update replay arms must subsequently return their own two full temperature-qualified fields.
* **Fine peak.** The first warm final enables SU2's numbered binary output on its original image. Native outer 8,338 means 8,339 completed sweeps. The reader requires the two zone files and log write records, original SST field shapes, and a complete consecutive master and both zone history prefixes through one additional sweep. Only rows through 8,338 go into the saved prefixes. The charged case can still finish early, choose another final on correction or fail before reaching the checkpoint. The receipt identifies the actual first invocation and its native exit. Capturing the fields alone cannot demonstrate that resetting SU2 will reproduce its next row.

The setting is observational. It retains the default physical solve key, respects existing completed cases and does not spend compute to fill missing evidence. With no setting the generated guest is byte-identical to the normal driver. A fresh configured case gets an occurrence ID, its actual mesh digest, image and the normal solve key in `started.json`. The native receipt adds the observed executable digest, rank command, guest boot identifier when exposed, actual deck and profile identities and both full binary hashes. Existing campaign qualification and provider authorization still apply.

After native exit and remote transfer, the host validates each requested packet and moves it outside the replaceable mesh level. Look under the simulation result's `stage-checkpoints/stage-checkpoint-<occurrence>/`. The case's `stage_checkpoint` result reports the status, relative path and manifest SHA-256. Verify a transferred packet independently using the digest supplied by its owner.

```shell
python -m opencad.sim.su2_checkpoints "$PACKET" --sha256 "$EXPECTED_MANIFEST_SHA256"
```

The coarse pair is about 421 MB and the fine pair is 1,589,029,351 bytes. The configured limit covers the two returned fields and their evidence. The fine native writer temporarily also needs space for its rolling pair and its numbered terminal pair, and incurs approximately 4.77 GB of additional native writes at the historical grid size. The host must have room for the transferred packet. Once preserved, the unique target files leave the solver namespace. Redundant numbered terminal copies are removed only after byte equality to the rolling final. Existing numbered files in the case directory cause preflight refusal. No original archive is repaired or relabelled by this option.


For the 20-update Stage 35 repair comparison, the independently issued operating point, actual worker processes and separate guest witness are also required. [Paired source admission](../opengrid/bench/reproductions/stage35_nearstall/README.md#ordinary-driver-sources)

## Keep selected native rows at the end of a cold first-order start

Use `cold_first_order_rows` to keep original point records from the first `start.cfg` invocation, before the ordinary second-order run replaces the rolling restart pair. Supply the SHA-256 of the exact native `mesh.su2` and zero-based point IDs **within each requested zone**. For example, this request selects two rotor points and one stator point. Replace the example digest, case, level and IDs with those of the mesh you intend to observe.

```json
[{"case":"choke","level":"1","cold_first_order_rows":{"mesh_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","zones":{"0":[17,21],"1":[9]}},"max_bytes":131072}]
```

The normal rotor-first, stationary-stator SST writer stores 104 bytes per rotor point and 80 per stator point. The packet preserves those bytes in request order, along with the actual decks, zone point counts, column names, native write records, and header and last row of the three histories. The receipt records the full history hashes and contiguous update counts. The normal verification command above decodes the original coordinates, conservative gas and SST state, and rotor grid velocity under `samples[zone][gid]`. The byte budget covers this metadata too. Reading the packet does not require either full volume.

A captured endpoint requires an original steady cold first-order configuration, a first-attempt zero exit, final-only ordinary restart cadence, a full master and both zone histories through the configured update count, and fresh, complete binary volumes from both zones. An unsuccessful first attempt records its exit and available counts even if a retry later succeeds. A skipped cold phase reports `cold_start_not_run` when the subsequent phase starts; an incomplete or unverifiable endpoint has no captured rows. Existing cached cases remain eligible for reuse under their original solve key. This option records the requested points on a future fresh solve.


## Retain the successful step at a numerical pressure boundary

For a fresh target-flow search, select the zero-based pressure step on each mesh. For example, these requests select the last usable steps in the historical coarse and middle near-stall searches.

```json
[
  {"case":"nearstall","level":"1","completed_search_step":12,"max_bytes":16777216},
  {"case":"nearstall","level":"0.8","completed_search_step":6,"max_bytes":16777216}
]
```

The recorder publishes the last successful native invocation at the selected step as soon as the controller accepts its restart. It preserves the exact short-run log, master and two zone histories, applied master and zone decks, controller measurement, and the sizes and hashes of the two newly written SST volumes. The full three histories must contain every scheduled update. The manifest records the MPI command, actual launcher PID and launch/return clock readings, executable digest and, where Linux provides them, the guest boot ID and launcher birth tick. A separate live process observation is needed to establish that each MPI rank advanced.

The example gives each text packet a 16 MiB ceiling including its manifest. Larger output, a missing history or an unreached step yields an unverified packet or a missing-witness report. The driver continues its ordinary search. It may return the full SST pair separately through `pressure-search-recovery` on an unresolved search. Supply the producer manifest SHA from `stage_checkpoint` and the recovery manifest SHA from `search.json` to check both original fields and their common decks, history, step index and measurement.

```sh
python -m opencad.sim.su2_checkpoints "$PACKET" --sha256 "$PRODUCER_SHA" --recovery "$RECOVERY_MANIFEST" "$RECOVERY_SHA"
```

The optional handback transfers no duplicate full volumes. When the ordinary search chooses another recovery step or finishes without a recovery pair, the text packet can still be read on its own. A completed short step provides a starting state for a separately registered experiment. A long-run outcome requires its own native observation.

## Keep the input to the first unsuccessful warm final

To diagnose a fresh two-row SST case whose failing search step or correction is unknown, enroll its case, mesh level and transfer allowance. For example, the historical fine pair alone occupied 1,589,029,351 bytes.

```json
[{"case":"peak","level":"0.64","failed_warm_final":true,"max_bytes":1700000000}]
```

The recorder watches each warm `run.cfg` launch, including a later pressure correction. On the first native nonzero exit it saves the two actual entering fields, the master and zone decks and the available inlet files before the driver retries or restores an earlier pressure. The receipt identifies the executable, launch and return, exit code and field hashes. When that failure also produced the automatic text diagnostic, the receipt includes its relative name and manifest hash. A healthy case returns a small `no_failed_warm_final` receipt. Healthy launches do not copy or hash the full entering fields. A configured settle stop is excluded. A case stopped by the pressure-search controller before any final still uses its ordinary `pressure-search-recovery` handback.

Read the returned `stage_checkpoint` with the same verification command above. This requires the guest driver to observe the native return and the transfer to finish. The handback identifies the inputs and the failure on this occurrence. Field health and equivalence to a historical near-stall or final-entrance experiment need their own checks.
