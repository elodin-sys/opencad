# Stage 35 mass and energy after one update

Under the [November 30 Stage 35 decision](../../../GUIDE.md#d136-stage35-station), the original and repaired meshes in attempt 166 both pass the one-update station checks. Their energy mismatches were **0.10102%** and **0.10083%**, within the **0.20%** limit. Their mass mismatches were **0.09274%** and **0.09205%**, within **0.20%**.

## Check the mixing-plane flux on one face

Replay eight manufactured face states using Python’s standard library. The 1,466-byte CSV came from the compiled SU2 8.5.0 Roe flow and SST turbulence routines. The command verifies its SHA-256 and independently recomputes the flow and turbulence terms. It takes about **0.03 s** on the test host. The original native compile and single-process test took **3.85 s**.

```sh
python3 -IB opengrid/bench/reproductions/stage35_mature_interface/one_face.py
```

One square metre of stationary gas at equal pressure and density should carry zero mass and energy, even when the two sides have different specific turbulent kinetic energy (*k*). Supplying both full enthalpies, including their respective *k* values, to the original Roe routine produced **−0.168563 kg/s and −61,508.05 W**. The candidate passed gas enthalpies to Roe and added the signed SST transport to energy. It returned **0 kg/s and 0 W**. With forward and reverse flow the native SST transport was **+4,800 W** and **−19,200 W**, respectively.

There is a remaining discrepancy when gas pressure and density change across the face. At constant *k* of 200 J/kg, the SST routine transported **7,200 W**, while the gas mass flux multiplied by *k* gave **7,613.68 W**. The candidate retained that **−413.68 W** difference. Exit 0 means the archived component results were reproduced. Both columns are native one-face observations with the specified inputs. Testing a complete coupled Stage 35 update requires the separate station and whole-field measurements below. [Native flux CSV](one-face/flux.csv) · [Source and executable identities](one-face/provenance.json)

## A target that passed the mature stations and failed at startup

Attempts 108 and 109 applied the same rule to two independent starting states. On each of 266 shared interface bands, both sides used the midpoint between that state's original flux target and its predictor, with opposite signs for the two zones. The command reads the six signed full-annulus quantities at rotor discharge and stator inlet. It takes about **0.037 s** using only the files in this directory. [Station vectors, source hashes and matched original controls](frozen-half-target.json)

```sh
python3 -IB opengrid/bench/reproductions/stage35_mature_interface/frozen_half.py
```

| Frozen start | Turbulent kinetic energy used to read stations | Rotor minus stator mass | Rotor minus stator enthalpy rate | Station result |
|---|---|---:|---:|---|
| Mature, #108 | Incoming | +0.003752 kg/s (+0.01800%) | +1,764.63 W (+0.02490%) | Pass |
| Mature, #108 | Predictor | +0.003752 kg/s (+0.01800%) | +1,765.72 W (+0.02491%) | Pass |
| Startup, #109 | Incoming | −0.028824 kg/s (−0.13945%) | −11,162.05 W (−0.15739%) | Fail |
| Startup, #109 | Predictor | −0.028824 kg/s (−0.13945%) | −11,162.69 W (−0.15740%) | Fail |

The absolute mass and enthalpy gaps must be within 0.20% of the larger side for each quantity. The paired check uses the larger of each start’s original absolute momentum gap and the Stage 35 limit for that direction, plus a 1e−10 allowance on the fraction. The limits are 0.10% axial and 0.12% tangential. The startup mass and energy gaps pass both absolute limits, but the two momentum checks fail. The startup energy gap also has to shrink by at least 1 W against its own original. It grew by **4,000.95 W** using predictor turbulence. Radial force and shaft moment are reported without a separate threshold. Exit **1** reproduces the failed pair, **0** requires both starts to pass with both turbulence readings, and **2** indicates an unreadable or changed fixture.

These are frozen gas station vectors. For mature, two independent file readers checked a trial vector against the stored native matrices in 6.60 s and 6.30 s. For startup, the original native rotor and stator matrix replays took 60.16 s and 43.79 s. Neither experiment advanced a coupled flow or SST time history. The matched whole-field controls are separate evidence. Two mature rotor sites were already below 100 K, the mature stator wall cooled beyond its allowance, and the complete mature volume was unavailable. At startup no new point fell below 100 K, but the rotor minimum fell by 0.00169 K against its matched control, beyond the 1e−8 K allowance. The station replay alone cannot qualify a long run.

## Original coarse peak

The eight-core local solver resumed the mature coarse peak for one update in 58.92 seconds. The rotor discharged 0.02144 kg/s and 9.761 kW more than the stator received. The respective differences were 0.10282% and 0.13767%. Both measurements pass their current 0.20% limits. An independent integration from the full returned fields agreed with the station record to 2e−9 kg/s and 0.001 W.

From the OpenCAD root, run either command. The first uses the original 2,628-byte native station record. The second reads a candidate’s one-update history from the same coarse peak restart.

```sh
python3 -IB opengrid/bench/reproductions/stage35_mature_interface/check.py
python3 -IB opengrid/bench/reproductions/stage35_mature_interface/check.py --history /path/to/case/run.csv
```

Exit 1 reproduces a failed measurement, 0 means both quantities are within their one-update limits, and 2 means the input could not be evaluated. Run the matching healthy control and verify the candidate’s source deck, donor, whole-field temperatures and signed flow integrals separately. Long-run mesh and accuracy qualification requires all applicable short checks to pass.

The 64.20-second candidate protected the one point where the first correction reversed energy flow. Both one-update station checks then passed. The mass gap fell from 0.10282% to 0.06787% and the energy gap from 0.13767% to 0.06524%. The two cold rotor points stayed cold. The stator minimum moved from 244.383949873 K to 244.383949849 K, which missed the pilot’s separate ten-nanokelvin no-cooling guard. An earlier healthy-start test of this correction also worsened its energy gap. The candidate remains an engineering result. Repeat its green station check with the actual returned row.

```sh
python3 -IB opengrid/bench/reproductions/stage35_mature_interface/check.py --history opengrid/bench/reproductions/stage35_mature_interface/candidate.csv
```

## Paired early and mature starts

Attempt 55 applied the same change from two different saved states. The original early run had a negative rotor-minus-stator energy gap. The original mature run had a positive gap. Each candidate row is compared with the verified original from its own start. The early original, mature original and both candidate station CSVs are each 2,628 bytes. [Registered one-update method](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/interface-transfer/ordinary-d133/station-response-operator/native-area-increment/native-pair/METHOD.md) · [Original row digests](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/interface-transfer/ordinary-d133/station-response-operator/native-area-increment/native-pair/runner-baselines.json)

To replay attempt 55, run the following from the OpenCAD root. To test another candidate, replace the two histories in a copy of the manifest with its early and mature one-update `run.csv` files.

```sh
python3 -IB opengrid/bench/reproductions/run.py \
  --candidate opengrid/bench/reproductions/stage35_mature_interface/attempt55.json \
  --case stage-35 --control paired-interface
```

The mass and energy targets are each 0.20% of the larger magnitude on either side. The early energy gap must shrink by at least 1 W and both targets must pass. In the mature state the absolute mass and energy gaps must shrink by at least 0.000001 kg/s and 1 W. Its two absolute targets are reported separately. The paired comparison uses the absolute station limits of 0.10% axial and 0.12% tangential momentum when the original state meets them. If the original gap already exceeds its limit, the comparison rounds that gap up to the next 0.01 percentage point. For example, an original axial gap of 0.15687% allows up to 0.16% on that comparison. The machine’s absolute station limits still apply to its terminal validation.

| Starting state | Signed energy gap in stock | Signed energy gap after the change | Mass gap after the change | Energy gap after the change | Station verdict |
| --- | ---: | ---: | ---: | ---: | --- |
| Early | −7,161.74 W | −9,188.33 W | 0.11963% | 0.12958% | Passed both absolute limits. Failed the required direction of change and the axial momentum guard |
| Mature | +9,760.54 W | +6,553.62 W | 0.07313% | 0.09243% | Passed all station checks |

Exit 0 means both station checks passed. Exit 1 means at least one assessed state failed. Exit 2 means the pair is incomplete or unreadable. Any assessed companion remains in the JSON. The caller labels the starting states. Station CSVs alone cannot authenticate the donor or executable. Temperature, physical flux and wall equations require separate evidence. For this actual candidate, the full-field audit measured extra cooling in both starts. Two mature rotor points remained below 100 K at 37.294917 K and 79.569742 K. [Matched native receipts and whole-field results](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/interface-transfer/ordinary-d133/station-response-operator/native-area-increment/native-pair/RESULT.md)

## Reproduce the early pass and mature failure on the same change

Attempt 70 changed how SU2 calculates the rotor-side response at the mixing plane between the two blade rows. The two runs used the same change and different saved starting fields. Replaying their four original and candidate station records requires only Python. From the OpenCAD root run

```sh
python3 -IB opengrid/bench/reproductions/run.py \
  --candidate opengrid/bench/reproductions/stage35_mature_interface/attempt70.json \
  --case stage-35 --control paired-interface
```

| One solver update | Early start | Mature start |
| --- | ---: | ---: |
| Absolute power mismatch before → after | 7,161.74 → 5,705.79 W | 9,760.54 → 11,256.75 W |
| Limiting momentum comparison | 0.15812% axial, within 0.16% | 0.13087% tangential, above 0.12% |
| Station result | Pass | Fail |

The early axial allowance comes from the original 0.15687% mismatch. Both mass and energy fractions pass their 0.20% absolute limits at both starts. At the mature start both absolute gaps grow and the sideways momentum exceeds its limit. Exit 1 reproduces that failed pair. The two candidate files contain one native update each, 2,628 bytes per file. The full-field temperatures and steady machine accuracy require separate checks. [Original solver returns and documented method](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/interface-transfer/ordinary-d133/station-response-operator/native-area-increment/native-pair/implicit-face-tangent/compiled/case-relevance/reduced-periodic/correct-receiver/mature-rotor-power/local-ghost/full-flux-direction/physical-native/RESULT.md) · [Early native row](attempt70-early.csv) · [Mature native row](attempt70-mature.csv)
