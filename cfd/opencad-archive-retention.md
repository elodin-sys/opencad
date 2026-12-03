# OpenCAD historical archive retention

The December 1, 2026 cleanup applies to results/_archive in the main checkout and its CAD-worker worktree. Older checkpoints contained repeated mesh grids, solver restarts, and decomposed OpenFOAM cases. The [failure evidence guide](opengrid-failure-evidence.md) records the current findings and the quickest saved comparisons.

## What the archive keeps

| Record | What remains useful |
|---|---|
| Rotor 37 official November score and LS-89 original and corrected scores | Complete original editions at their signed paths. Preserve the scorecards, source freeze, native manifests and outputs they bind. The [official score reader](../opengrid/bench/reproductions/scored_cases.py) reproduces the archived arithmetic. The [Rotor 37 decision reader](../opengrid/bench/reproductions/rotor37_decision_replay.py) can also reconstruct the nine-case probe measurement from the signed surfaces. |
| Stage 35 interrupted November run | The interruption report and original manifest identify an unscored campaign. Retain the original two-zone grids, coordinate arrays, decks, histories and completed case outputs under its native simulation directory. Keep the separate coarse near-stall and successful peak sources for the [archived native-log comparison](../opengrid/bench/reproductions/stage35_nearstall/README.md). Later tip, flow and missing-input checks are covered by the failure evidence guide. |
| Earlier Stage 35 and Rotor 37 snapshots | Keep the named mesh, survey surfaces and signed input files used by the remaining controls, plus compact result records, histories and source. The keep list records the exact original paths. |
| BabyJet T1 amendment | Preserve the case recipes, geometry inputs, observer source, native logs, integrated histories and report. Some individual native processes finished, while the archived design report recorded FAIL. The current shaft-power and sliding-mesh comparisons use different retained histories documented in the failure evidence guide. |
| Companion worktree | Keep its four existing LS-89 archive inputs. Both checkouts use the main checkout’s shared candidate and archive when replaying the 24-check suite. |

The interrupted, inflight, and pre-run collections retain selected evidence. Their original indexes record the files present at capture time and may list discarded payloads. One optional Rotor 37 historical near-stall reader was already missing its separately saved summary in the prior scratch tree. The standalone #278 Stage 35 reader also already lacked one scratch marker receipt. The native Stage 35 files and their original signed identities are preserved. The official scores and the current short qualification have working replays.

## Future retention

Put the result, case recipe, source identity, timing, and the measurements required for the next decision in the project record. Leave working meshes, volumes, and decomposed cases on Azure. When a named mesh or restart must survive teardown, retain one checksum-verified private Azure copy and its location receipt. Record which open failure needs it so it can expire when the evidence is superseded. [Managed Azure CFD workflow](azure-cfd.md)

## Cleanup result

Purged **7,973 files** with **88.45 GiB** of logical contents. Both archives together went from **105.05 GiB** to **16.60 GiB**. The shared APFS volume recovered **38.73 GiB** of measured free space. Some deleted archive paths shared APFS blocks with files elsewhere on the volume.

| Archive family | Logical size kept | Logical size purged |
|---|---:|---:|
| babyjet-t1-amend2-20261125T121421Z | 0.11 GiB | 34.95 GiB |
| m9-as-scored | 7.05 GiB | 0.00 GiB |
| m9-inflight | 0.58 GiB | 7.81 GiB |
| m9-interrupted | 5.34 GiB | 6.72 GiB |
| m9-pre | 3.34 GiB | 38.97 GiB |
| m9-reevaluated | 0.17 GiB | 0.00 GiB |
| Worktree m9-reevaluated | 0.01 GiB | 0.00 GiB |

The first staged view exposed a Stage 35 symlink into the older archive. The originals were restored and the exact 2.40 GiB mesh was kept. [Cleanup totals](../results/_cleanup/archive/RESULT.json) · [Exact keep list](../results/_cleanup/archive/keep-files.json)

## Verification

In both checkouts, every short-check outcome matched the baseline before and after deletion. The suite reported **10 passed, 11 failed and 3 missing**. The eight secondary comparisons matched. The archived Rotor 37 and LS-89 score arithmetic, the nine-case Rotor 37 rake reduction, and both Stage 35 native-log controls matched. All 1,405 files listed by the three complete signed editions and the selected Stage 35 native index verified against their original hashes. All verification used saved files. [Short and secondary replays](../results/_cleanup/current/verify-post-purge-r92/result.json) · [Official and native replays](../results/_cleanup/archive/archive-verification.after.json)
