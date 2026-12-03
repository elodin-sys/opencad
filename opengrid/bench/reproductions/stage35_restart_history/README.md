# Stage 35 two-zone restart history

Can a fresh SU2 process load the rotor and stator after their first coupled update and reproduce the next update? This check compares all 98 physical values printed by the master, rotor and stator against that second update of an uninterrupted stock run. The 2.8 KB compressed fixture contains the nine original native CSVs. Python’s standard library is sufficient.

```sh
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py --example original
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py --example carried
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py --example reference-self
```

| Source | Starting CFL | Master differences / 60 | Rotor / 31 | Stator / 7 | Native wall time | History replay |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary restart | 10 | 56 | 25 | 7 | 63.51 s | 0.044 s |
| Restart with carried step size | 100 | 24 | 13 | 6 | 68.34 s | 0.044 s |
| Uninterrupted reference checked against itself | 10 at the first update | 0 | 0 | 0 | 67.87 s for two updates | 0.047 s |

The two restarts loaded exactly the same full U1 fields and ran one outer update with the same eight-rank executable, mesh and hub injection. The master deck differed only in its starting CFL. Both real restart examples exit 1. Carrying the step size reduced the number of mismatches from 88 to 43. The third example exits 0 and is labeled as a reference self-check. Each CLI timing includes local Python startup. The independent full-state checks also found differences in both terminal volumes and both surface files. The uninterrupted second update itself missed the whole-stage 0.4% mass-balance limit. [Recorded sources, hashes and timings](provenance.json)

For another candidate at **this same U1→U2 transition**, supply the directory containing `run.csv`, `history_0.csv` and `history_1.csv`. The reference is included. These three files can establish printed history agreement. Establishing that a candidate actually used the original entering fields, deck and executable, or that its complete native solution continued, requires separate run evidence.

```sh
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py --candidate path/to/returned/case
```

The reference rows must have native time, outer and inner indices (0,0,0) and (0,1,0). The resumed process must contain its single local row (0,0,0). The reader maps that outer index to the original second update, checks the full column order, and compares every other printed measurement by exact decimal value. The JSON lists every differing column and both readings. Exit 0 means all three histories match, exit 1 reports measured differences, and exit 2 reports missing or unreadable evidence. `full_state_assessed` stays false for every history-only replay.

### Replay the donor-state restart

The candidate restored the saved mixing-plane donor on all eight ranks in both zones and reran one coupled update at the inherited CFL. It reproduced **95 of 98** printed values. The rotor history matched all 31. The master differed in `KELC_2[1]` and `TotStaticEff[1]`, and the stator differed in `rms[w]`. The command exits **1** under the original exact-continuation criterion.

```sh
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py \
  --candidate opengrid/bench/reproductions/stage35_restart_history/examples/donor-state
```

The U1 writer reproduced all seven original files in 58.88 seconds, and the independent uninterrupted U2 control reproduced all seven in 62.23 seconds. The resumed process took 59.80 seconds. Independent verification confirmed all 16 native restore reports and found differences in both complete U2 volumes and both surfaces. The example contains the 4,224 original resumed CSV bytes for the printed-history replay. [Source and receipt hashes](examples/donor-state/provenance.json)

## Campaign qualification

Declare this claim for a restart-only repair evaluated on the original Stage 35 mesh, nominal leak, native zone decks and U0/U1 inputs. A changed executable must produce its own distinct two-update uninterrupted and one-update resumed returns. Both uninterrupted rows must reproduce the original stock values. Both runs must also reproduce the original U2 rotor and stator volume **and** surface bytes. An exact replay retains the original U2 whole-stage mass-limit failure. This comparison exercises one restart on one trajectory. [Ordinary campaign command and independent enrollment](../CAMPAIGN-QUALIFICATION.md)

Set the top-level `repair_claims["stage-35/coupled-restart-continuity"]` to the following objects in the two campaign documents.

* **Prospective release** — `{"component":"solver","resumed_deck_sha256":"…"}`. The component names the deployed Stage 35 native ELF in the release. Choose the exact original or carried-CFL master deck digest from the provenance. The uninterrupted master, both zone decks, entering fields, mesh and both hub tables have fixed source identities. Other physical setups or checkpoint formats need their own qualified comparison. [Deck and source identities](provenance.json) · [Exact input names and pins](qualification.py)
* **Independent return** — supply `uninterrupted` and `resumed`. Each contains an `issue`, a `return` and an `outputs` object keyed by the original seven filenames. Every file reference has `path` (relative to the independent return) and `sha256`. The gate rehashes all seven files per arm, including the full output binaries. The portable CSV fixture alone can exercise only the history comparison.
* For a new acquisition the native issuer records `schema: opengrid.stage35-restart-issue/1`, `campaign_release_sha256`, a unique `occurrence_id`, the arm `role`, and `inputs_sha256` for the eight exact input names returned by `qualification.inputs`. Its native receiver records `schema: opengrid.stage35-restart-return/1`, the same occurrence and role, `issue_sha256`, `loaded_inputs_sha256`, `native_exit_code`, `rank_elf_sha256` (rank keys `"0"` through `"7"`) and `outputs_sha256` (all seven native files). Collect the actual observed execution and output hashes with the independent return. A reconstructed decision summary or a self-comparison supplies no native occurrence.
* For the original stock ELF, the archived formats remain usable. Supply `archive` set to `uninterrupted`, `original` (default restart), or `carried`, plus the `independent` reference to the historical independent native receipt/check. The gate recognizes only the exact issue, return and independent record digests for that arm. Both historical resumed arms fail the physical comparison. [Authenticated native records](provenance.json)

### Qualifying a native donor-state restart

Add `"donor_state":"S2RING01"` to the prospective claim when the carried-CFL restart restores the saved mixing-plane donor state. The independent return then needs a third occurrence named `donor_writer`. It runs the same candidate ELF from the original U0 pair at CFL 10 and returns the original U1 pair. Its rotor deck records the original two probes. The independent uninterrupted and resumed controls use the original three-probe rotor deck. The writer and reader share the same physical settings, mesh and hub injection. The uninterrupted control uses its ordinary inputs. An observed restore still has to pass the existing U2 history, volume and surface comparisons. [Verifier and input digests](qualification.py)

* The `donor_writer` arm supplies `issue`, `return`, `outputs` for the two U1 restart files, `capture` for the pre-issued `capture.json`, and `bundle` for the independently hashed `complete.json`. Its native issue records `ring_capture={epoch,capture_sha256}`. In the native return, that same `ring_capture` object also contains `complete_sha256` and `written_shards_sha256`. A native writer that records all seven standard products must reproduce the five original history and surface hashes as well as the two U1 fields. The capture and seal share a directory with exactly 16 native files, named `z0-r0.bin` through `z1-r7.bin`. A rank without local owners supplies a valid empty payload.
* The resumed native issue and return record the same `ring_bundle={epoch,complete_sha256,writer_issue_sha256,writer_return_sha256}`. Include the 16 exact shard names and SHA-256 values alongside the eight standard input files in both the issued and observed input maps. The complete manifest separately binds the host preflight to these inputs.
* Reserve a fresh proof directory whose name contains an occurrence-specific, canonical UUID4. Supply its path as `read_receipts` and the original `receipt-acquisition.json` as `acquisition` in the independent resumed arm. The issue pins that file as `acquisition_sha256`. The verifier checks the originally empty directory, issued time and UUID, and each recorded file’s distinct original inode and creation/change timestamp against the same occurrence. Both native records identify it with `read_receipt_uuid`. The issuer records `read_receipts_initially_empty: true` after reserving it. The receiver records `read_receipts_collected_fresh: true` and `read_receipts_sha256` when it collects the native files for this occurrence. The gate rehashes each `read-z{zone}-r{rank}.txt` and checks its epoch, zone, rank, communicator size, value count and post-install FNV-1a against the SHA-bound writer bytes. The native proof identifies the restored bytes. A distinct consumer of identical bytes can emit the same line, so freshness is also attested by the issue and independent collector. [Bundle and readback checks](donor_state.py)

### Reusing an enrolled short study

A separately registered diagnostic can precede enrollment of the complete three-machine campaign. Add `precursor={attempt,method_sha256,study_release_sha256,calibration_entry_sha256}` to the prospective campaign claim. The coordinator's earlier Stage 35 entry for that attempt must have the declared canonical row digest and bind the exact method and native study release. The native owner must verify that entry before launching. Record `study_release_sha256` and `calibration_entry_sha256` in **each** native issue and return, including the writer when applicable. Omit the future `campaign_release_sha256`. The campaign qualifier verifies the original registration order and both digests before accepting those independently collected returns. The scientific comparison is the same on either enrollment route.

### Replay the corrected turbulence checkpoint

The eight-rank Stage 35 restart now matches all 98 physical values and both complete volumes and surfaces at the next update. The writer captured the turbulence value used by the previous gas calculation. A neutral restart reproduced the earlier three history differences and four different state files. Restoring the captured value took 65.02 seconds and removed all those differences. The whole-stage mass discrepancy remained 0.579885% against a 0.4% limit.

```sh
python3 -IB opengrid/bench/reproductions/stage35_restart_history/check.py \
  --candidate opengrid/bench/reproductions/stage35_restart_history/examples/turbulence-checkpoint
```

This replay reads the three genuine one-update CSVs and compares their final physical columns with the uninterrupted reference. The accompanying receipt identifies the seven raw native outputs. The independent campaign readback also checks the large fields and checkpoint shards. The source patch documents the writer and reader settings for this SU2 edition. [Optional native checkpoint](../../../../docker/su2/hb368/stage35-coupled-restart.md) [Native field and surface comparison](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/coarse-onset/stock-two-row/u1-continuity/stator-ring-screen/sst-k-native-continuation/RESULT.md)

### Qualifying the saved turbulence state in a campaign

For a coupled restart that uses both native formats, set `donor_state` to `S2RING01`, `sst_checkpoint` to `SSTK0001`, and select the carried-CFL deck and native executable in the Stage 35 claim. Declare the two original Stage registrations under `precursors.checkpoint` and `precursors.uninterrupted`. Each contains the attempt, method SHA-256, study-release SHA-256 and calibration-row SHA-256. The later study's prospective release must already identify the earlier study and its three independently verified native occurrences.

Collect `writer`, `identity`, `prior_k` and `uninterrupted` as four separate original run directories. Give every arm the native issue, return, independent verification and its seven output files. The writer also supplies the ring capture and complete manifest, the k manifest and its packet directory. Both resumed arms supply their own ring and k acknowledgement directories. The neutral arm supplies the independently authenticated original donor-only return. The uninterrupted arm supplies its separate prospective study release. Preserve the original relative locations of the proof files when copying. The reader verifies both registered authorities, rehashes the actual packets and final native files, and tests the ordinary reference's two history rows and the repaired restart's 98 terminal physical values. The original stage mass failure stays visible. [Actual claim and collected sources](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/coarse-onset/stock-two-row/u1-continuity/stator-ring-screen/sst-k-native-continuation/maintained-qualification/claim.json) · [Maintained reader](sst_checkpoint.py)
