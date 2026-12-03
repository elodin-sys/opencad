# Rotor 37 casing temperature at matched flow

Three matched updates on the public coarse rotor separately test the short response to a quadratic turbulence-stress model. Run `python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/reproduce.py --short-stress` from the repository root. The portable reader uses the measured inlet, outlet, gas health and casing and midspan strips from both arms. At update three the nominal casing cooled by 0.02454 K, all 84 casing definitions remained at least 2.373 K hot, and all 74 midspan definitions stayed inside the experimental band. Exit 1 reproduces that short-window mismatch. Signed hub-leak measurements exist for three candidate and two stock updates. The stock update-two input records inlet and outlet flows. The ordinary command below applies its separate steady-window requirement. [Public three-update study](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/flow-match-search/matched-flow-thermal-readiness/pressure-adjusted-stock/independent-return/sa-qcr-casing-171/RESULT.md)

On the public coarse Rotor 37 mesh, OpenCAD predicts higher total temperature near the casing than the bare-rotor experiment at matched flow. Midspan overlaps the experiment. Run the original failure from a fresh checkout with standard Python. Exit 1 reproduces the temperature mismatch.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/reproduce.py
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/test_rotor37_matched_thermal.py
```

| Observation | Result |
| --- | --- |
| Corrected inlet condition for this replay | 20.299–20.321 kg/s inclusive, corrected to 288.2 K and 101325 Pa. The original run used 20.310 ± 0.010 kg/s. [Current engineering limit](../../../GUIDE.md#rotor37-peak-flow-centering) |
| Peak mass imbalance | At most 0.21% of inlet mass flow, inclusive. Both the measured and prescribed hub-leak balances must pass when both are available. The original matched-flow fixture records the prescribed balance. |
| Original pressure and return | 138805.228 Pa, eight ranks, 243 updates, 384.36 seconds |
| First accepted window | Indices 160, 200 and 240, independently confirmed at the actual terminal index 242 |
| Corrected flow at final | 20.302174 kg/s |
| Outer temperature ratio at final, 94.09% span | 1.300837–1.309003 predicted, 1.274979–1.292539 measured |
| Midspan temperature ratio at final, 50.90% span | 1.273388–1.274749 predicted, 1.259865–1.277361 measured |

The smallest gap at the outer station across all four accepted snapshots is 0.008048 in total-temperature ratio, about 2.32 K at the simulated inlet. The independently digitized NASA measurement is the bare-rotor station-4 to station-1 total-temperature ratio at 100% speed and nominal 20.31 kg/s. The experimental bounds combine graph-reading allowance and the published ±0.6 K probe uncertainties. The pressure profile and near-stall scorer cases supply no data to this check. [NASA TM-106958, Figure 7a](https://ntrs.nasa.gov/api/citations/19950024103/downloads/19950024103.pdf#page=9)

## One update with a different outlet pressure distribution

Run the saved stock and radial-equilibrium comparison with the Python standard library. The command exits **1** because the casing temperature still exceeds the experimental range.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/radial_outlet.py
```

Both runs used the same public coarse U242 restart, mesh, eight-rank solver and 0.050500 kg/s prescribed hub leak. The original outlet commanded 138,805.228 Pa for the whole section. The alternative set 142,098.632742 Pa at radial index 64 to recover the same whole-section pressure on the entering field. After one update, actual outlet pressures were 138,842.839 and 138,855.710 Pa. Both corrected inlet flows were 20.302155 kg/s. The candidate cooled all 84 near-casing measurements by 0.083–0.115 K. Even its coolest estimate was **2.276 K above** the experimental upper bound. All 74 supported midspan measurements warmed by 0.073–0.108 K and stayed inside the measured range.

Add `--pairs` to print every selector, its native face count, both temperature ratios, the temperature change in kelvin and all ten empty midspan selections. Each ratio uses the absolute total temperature of an exit strip at station 4 (+106.7 mm) divided by the mass-weighted inlet total temperature at station 1 (−41.9 mm). The four-read resolution is ±0.000004 in ratio. A change at either boundary counts as unresolved. The recorded experimental bands, whole-annulus inlet-flow correction and sampling positions are shared with the matched-flow replay above.

The 3,284-byte packet contains the original per-selector readings and station inputs. It also identifies the source assessment, enrollment, original donor, mesh, profile, solver, issued decks and both native volume/surface returns by SHA-256. This is a replay of one update. The full matched-flow comparison still requires three time-separated surfaces, 81 intervening flow readings and terminal confirmation. The optional command contributes no campaign score. Exit 0 denotes overlap at this one reading and exit 2 denotes invalid evidence or unresolved operating controls. [Portable packet](public-radial-outlet.json.gz) · [Replay code](radial_outlet.py) · [Archive result](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/radial-outlet-u242/RESULT.md)

## Follow the same outlet change through 16 updates

```sh
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/radial_outlet.py --trajectory
```

The stock and radial runs started from the same U242 field. At every matched observation, **0 of 84** casing readings and **74 of 74** supported midspan readings fell inside their respective experimental intervals in both runs. Ten midspan choices had no mesh faces. The ratio resolution for paired changes is ±0.000004. Add `--pairs` for the individual readings.

| Completed update | Radial corrected inlet (kg/s) | Measured hub leak (kg/s) | Mass imbalance with measured leak | Closest casing reading above experiment | Original physical controls |
|---:|---:|---:|---:|---:|---|
| 6 | 20.301818 | 0.047375 | 0.05136% | 2.049 K | Passed |
| 11 | 20.301339 | 0.047334 | 0.18907% | 2.175 K | Passed |
| 16 | 20.300198 | 0.047301 | 0.23511% | 2.058 K | Failed mass balance |

The radial run finished all 16 updates. Its last field exceeded both the original 0.20% limit and the current 0.21% limit with the measured leak (0.23511%) and with the prescribed leak (0.21935%). Exit 1 reproduces that physical stop. Exit 0 denotes two consecutive eligible casing contacts, and exit 2 denotes invalid or incomplete evidence. The short trajectory supplies no steady score. [Portable measurements](public-outlet-trajectory.json.gz) · [Original paired results](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/radial-outlet-u242/three-update-window/bounded-u20/eligible-u16/RESULT.md)

The separate stock U20 field measured **20.2993465 kg/s**. It missed the original 20.310 ± 0.010 kg/s operating band and meets the current inclusive ±0.011 kg/s inlet allowance. No radial U20 field was acquired. [Original stock stop](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/radial-outlet-u242/three-update-window/bounded-u20/RESULT.md)

## Replay the continuously matched outlet

```sh
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/continuous_outlet.py
```

This run updated the radial pressure setting from the gas at each evaluation of the outlet. Its U16 measured pressure was **15.82 Pa above** the 138,805.228 Pa command. The fixed radial outlet was 419.68 Pa below it. At U16 the measured leak-inclusive mass imbalance fell from 0.23511% to **0.00244%**; the new run also passed using the prescribed leak (0.01333%).

Exit **1** reproduces the remaining casing failure. The closest casing estimate was 2.091, 2.227 and 2.113 K above the rig at U6, U11 and U16. All 74 supported middle estimates stayed in range. The JSON compares every sampled phase with both original baselines, distinguishes modeled and achieved pressure, and preserves the ten empty middle definitions. The 6,622-byte packet adds one 16-update trajectory to the existing two controls. This diagnostic uses the existing consecutive-contact rule and supplies no steady score. [Candidate packet](public-continuous-outlet.json.gz) · [Native results and timing](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/radial-outlet-u242/continuous-bulk-u16/RESULT.md)

## Try a new native result

Point the reader at a comparable **completed** native return and pass an independently known SHA-256 of its solver executable. Run this command from the repository root in the project's Python environment with OpenCAD and NumPy installed. Use the path to the occurrence containing `issue.json` and `peak/`. The reader verifies the source inputs and execution receipts before calculating a new result. The portable original needs only the standard library.

The native run's `issue.json` gives the read-only source mounts. On another host, supply byte-identical mesh and marker files at the occurrence root, the templates and inlet profile in `peak/`, the warm donor in `previous/restart.dat` the executable in `bin/SU2_CFD` and the original rank observer in `audit/guest.py`. Retain the genuine numbered fields, initial field, pressure history and owned guest/stop receipts. A lone final profile cannot establish the operating point.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_matched_thermal/reproduce.py \
  --candidate-run /path/to/returned/occurrence --elf-sha256 "$CANDIDATE_ELF_SHA256"
```

Exit 0 means both radial intervals overlap the rig bounds at every matched snapshot. Exit 1 means one or both stations consistently fall outside. Exit 2 covers an unresolved operating point, inconsistent thermal observations or invalid inputs. The JSON identifies the specific outcome and reports the earlier rejected windows. A candidate that fixes the casing but moves midspan consistently outside the experimental bounds still fails this test.

The comparison fixes the same public coarse mesh, warm start, single-pressure route and station definitions. It accepts a changed solver identified by its own hash. Every one of the five outlet readings at indices 20–24 must exceed 138441.8858 Pa. Three native surfaces spaced 40 updates apart must reach the corrected-flow band. Their corrected flows and all 81 intervening full-annulus native inlet readings must each span at most 0.010 kg/s. Each surface must meet the inclusive 0.21% mass-balance limit, and the change in each of the four nominal strip ratios must stay within 0.001. The actual terminal full field must confirm the window. The underlying bounded run records surfaces every 40 updates and full fields every 160 updates and on exit.

## What is in the fixture

The **14,070-byte** compressed fixture retains the station sums needed to reconstruct the flow and thermal ranges, together with their original field and history hashes. Each surface contributes both whole-plane mass flows, the inlet mass-weighted total-temperature sum, the inlet pressure moment and the face counts, areas, mass and weighted total-temperature sums in the two radial regions. Two strip widths and 21 center offsets give 84 near-casing observations across area and mass weighting. Five empty coarse-grid strips yield 74 valid midspan observations. The reader also checks the 25-row pressure response, the full inlet history, all scheduled checkpoints, terminal health and the native stop. The original stock ELF SHA-256 was `4d3dbc4a78e780eb3896a7060417b637d8555d3286b1382f2f5fd0777f87d367`, and its original owner decision SHA-256 was `483348ce8348446483b16687c712682dc41056ce5a63fffe952a9893ca7890f5`. [Bundled native data and provenance](public-native.json.gz) · [Full-return extractor](extract.py)

The matched run distinguishes a casing discrepancy from a flow mismatch. A separate read of its terminal field gave a +23.204 K casing-minus-midspan static temperature difference. Lower axial, swirl and radial kinetic energy offset 14.241 K. The matched public rig provides total temperature alone at those radii, so the individual experimental terms and the cause remain unknown. This regression is independent of mesh convergence and the machine’s official score.

At the separate 20.52 kg/s design peak, a file-only station-4 check found that perfect pressure recovery confined to the outermost 1% of span could raise fine-grid efficiency only from 86.1053% to 86.3581% at fixed temperature and flow. The outer 20% had enough pressure recovery to cover the integrated discrepancy. Its experimental radial cause remains open. [Original peak fields and pressure-recovery bounds](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/station-pressure-headroom/RESULT.md)
