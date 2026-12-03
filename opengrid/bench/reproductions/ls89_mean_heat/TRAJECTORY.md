# LS-89 whole-blade heat through 50 updates

The guarded heat calculation passed the 5.6% mesh-uncertainty check for updates 21–25 and 26–30. At updates 31–35 it missed, and the miss grew through update 50. It gave a smaller uncertainty than stock in every window. All six runs passed the native field-health and station flow-balance checks. This comparison tests how consistently the three meshes predict the mean heat transfer over a short interval. Steady heating and the experimental profile have separate checks.

| Native updates | Stock uncertainty | Guarded uncertainty |
| --- | ---: | ---: |
| 21–25 | 9.7152% | 5.5480% |
| 26–30 | 8.9576% | 5.5579% |
| 31–35 | 9.3842% | 5.8814% |
| 36–40 | 8.9086% | 6.2471% |
| 41–45 | 9.9321% | 6.4894% |
| 46–50 | 8.3571% | 6.8575% |

The last guarded means were **628.49, 615.20 and 605.00 W/(m² K)** on coarse, middle and fine. From the first to last window they fell by 5.07, 1.82 and 0.43 W/(m² K). At update 50 the largest absolute blade-pressure changes against matched stock were 151.8, 120.5 and 98.4 Pa. Across the six cases, maximum inlet/outlet imbalance over the 50 updates was 0.014484% against the existing 0.5% limit. Each terminal volume had stationary wall velocity and physical density, gas temperature and SST turbulence variables.

## Replay the historical result

From a checkout with OpenCAD and its simulation dependencies installed, run

```sh
python opengrid/bench/reproductions/ls89_mean_heat/trajectory.py
```

The 3,804-byte extract contains the 180 integrated native surface observations, field-health measurements and receipt identities. The reader checks the first 30 observations against the original signed-flux fixture, averages each five-update window per grid, and calls the ordinary OpenCAD spatial mesh study for all 12 comparisons. It reports both arms. Exit 0 means all six windows and health passed for the selected arm. Exit 1 gives a usable study that missed a criterion. Exit 2 means incomplete, incompatible or damaged evidence. The original short study still runs through [window.py](window.py).

Add `--native-root /path/to/opencad-with-archive` to verify the extract against the original #106 files. This checks mesh and seed identity, the issued binary and rank, the full original 25-update history/contact prefix and 24 numbered surface hashes, then reads the 180 surfaces, six 50-row histories and six full terminal volumes. The observation binary differs from the preceding binary because its 25-update recording ceiling was extended. All six history prefixes matched. The six measured native executions took 58.65 seconds in total on one local CPU, plus 1.25 seconds for the three-update fixture. The portable replay took 0.09 seconds wall time and the full original-file replay took 0.81 seconds on the development machine.

## Check a new candidate on the same three meshes

Provide a manifest with the independent issue and return digests for each of three comparable 50-update roles. Record the digest of that manifest separately. The supplied [#106 example manifest](candidate-106.json) uses the genuinely measured guarded runs and produces exit 1 with the same four failed windows. From the repository root, the example command is

```sh
python opengrid/bench/reproductions/ls89_mean_heat/trajectory.py \
  --native-root /path/to/opencad-with-archive \
  --candidate opengrid/bench/reproductions/ls89_mean_heat/candidate-106.json \
  --candidate-sha256 b181657bfa4fdd294c3e0f64a51a42cee804f6db2d6a1651e6725b59359929bd
```

For a successor, change the manifest path and digest. Each grid entry names the expected numerical face roster by its SHA-256. If the proposed repair uses exactly the old roster, binary, settings and seed on a given grid, that entry may use `"reuse_106": "guarded"` or `"reuse_106": "stock"` with the corresponding original issue and return digests. This allows a previously observed, identical role to supply that grid. A different selected roster, executable or return fails verification. Each directory is relative to the native data root and contains the same single-rank SU2 issue/return layout as the example. Supply the original three chart and mesh directories and the three archived stock issue/return files, decks and terminal wall surfaces at their original relative paths, alongside the new candidate directories. The reader authenticates the new mesh and seed against the original, the executable and rank against the issue, the physical and output settings against stock, and the native outputs against the return. The three candidate roles may share a new executable and change numerical settings or mesh-specific numerical face rosters. The comparison measures the candidate's own per-update heat, full terminal state and 50-row flow history. The retained stock runs provide all six stock windows and the native terminal blade-pressure comparison. The return JSON identifies the candidate registration, executable, receipts and terminal restarts. The #106 example took 0.58 seconds wall time to remeasure.

File-only replay uses the [primary native reader](trajectory_native.py), the [candidate reader](trajectory_candidate.py) and the [ordinary heat integrator](history.py). The checks address the original three MUR235 grids and the registered six windows. They supply a decision on a short repair trial. Machine validation evaluates its own mesh convergence, steady state and experimental agreement.

For a new native candidate, the exit status also includes the matched blade static-pressure check. It compares each blade vertex with the original stock pressure on the same grid and update, from updates 2 through 50. The limit for this thermal trial is 0.20% of the local stock pressure. All 47,138 comparisons passed for the original guarded run, with a maximum difference of 0.14462%. The heat result still failed. [Pressure reader](trajectory_pressure.py)

## Replay the common-depth repair (#107)

Extending the numerical guard to the same physical depth on all three meshes made the short heat comparison worse. The 4.3248 µm depth selected the same 504 coarse and 632 middle edges as #106. It added 394 edges to the fine mesh's guard, bringing its total to 1,182. Only the fine role needed a new physical calculation, which took 12.88 seconds on one local CPU.

| Native updates | Common-depth mesh uncertainty | 5.6% limit |
| --- | ---: | --- |
| 21–25 | 22.5092% | Fail |
| 26–30 | 21.4054% | Fail |
| 31–35 | 20.6085% | Fail |
| 36–40 | 19.9395% | Fail |
| 41–45 | 19.3810% | Fail |
| 46–50 | 19.0103% | Fail |

All six windows showed divergent mesh convergence. For example, the final coarse, middle and fine means were 628.49, 615.20 and 594.14 W/(m² K). Changing from middle to fine moved the answer farther than changing from coarse to middle. All three terminal fields passed the health checks. All 47,138 paired wall pressures remained within 0.20% of local stock pressure, with a worst change of 0.14462%.

From the repository root, the compact replay takes about 0.07 seconds and exits 1 for the measured heat failure. Exit 2 indicates missing or damaged evidence.

```sh
python opengrid/bench/reproductions/ls89_mean_heat/common_depth.py
```

The [4,703-byte fine-grid extract](common-depth-107.json) contains the 30 new heat observations, native field-health measurements, terminal blade-pressure comparison and pressure-source digests. It identifies the mesh, starting field, binary, issued run and returned files. The reader obtains all coarse, middle and stock values from their existing #106 records, then runs the same mesh-study function used to evaluate a new candidate. Add `--native-root /path/to/opencad-with-archive` to remeasure the original outputs and check both independent native reductions. The full native and compact results matched exactly in this replay.

To use the ordinary candidate interface on the original #107 sources, run

```sh
python opengrid/bench/reproductions/ls89_mean_heat/trajectory.py \
  --native-root /path/to/opencad-with-archive \
  --candidate opengrid/bench/reproductions/ls89_mean_heat/candidate-107.json \
  --candidate-sha256 f16a4761cbbf27f0f8edea00fe6b40bbf674d9f2c89b84e06580ad4ff6405f07
```

## Heat carried through the passage

On a native replay or candidate, `terminal_passage_heat` gives the signed blade heat and the gas energy carried between the inlet and outlet per metre of span. It reports both the raw energy difference and the loss calculated with equal inlet and outlet flow. On the coarse mesh at update 50 the two-layer treatment reduced blade heat by 515.54 W/m. The equal-throughflow gas energy loss changed by just 3.66 W/m. The original coarse-to-fine trend appeared in both measurements at the production endpoints. All three native runs reported that they reached their iteration cap. These are descriptive quantities; the six heat windows and matched pressure comparison determine the trial verdict. [Thirteen native comparisons](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/whole-passage-heat/RESULT.md)

For a new public MUR235 run, include `TOTAL_HEATFLUX` alongside `ITER, RMS_RES, TURBO_PERF` in the SU2 `HISTORY_OUTPUT` list and monitor the blade alone. Read all recorded updates with the following command.

```sh
python opengrid/bench/reproductions/ls89_mean_heat/trajectory_energy.py --deck run.cfg --history history.csv
```

The reader accepts a plain or gzip-compressed native CSV. During cold startup the outlet can carry gas back into the passage. The trace preserves both signed flows, blade heat and signed energy transport at every recorded update. The equal-throughflow comparison is available only when both stations have forward flow. Native terminal candidate comparisons still require forward flow.

The extra history column cost 494 bytes over 25 updates on each of the two tested meshes. Its terminal blade heat agreed with the integrated native surface to within 0.002 W/m in both runs. This supplies a per-update signed heat trace without writing per-update surfaces. OpenCAD’s scored absolute heat-transfer coefficient still uses the blade surface. [Native history and surface checks](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/whole-passage-heat/cold-history-verification.json)

The original SU2 8.5 build writes zero to the station static-temperature columns even in a healthy MUR43 or MUR235 run. For the ideal-gas mixed state, static pressure and density give temperature through `p/(rho R)`. The native total-temperature columns are populated. [Stock reporting defect and manufactured controls](../rotor37_restart_history/README.md)
