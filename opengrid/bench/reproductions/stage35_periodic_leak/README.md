# Stage 35 periodic leak wall

The control checks whether rotor nodes 2331/2441 become stationary after one native update on the mature coarse state when one original leak face is reassigned to the stationary hub. It verifies the healthy 2442/2552 pair, all 109 periodic hub pairs and the eight native worker processes. The original and corrected inlets each prescribe 0.0505 kg/s over the full wheel. The report separately integrates the returned nodal advective mass flux. Passing this control does not qualify the interface balance or the rotor temperature.

Supply a candidate mapping containing the following entry. Paths in the mapping are relative to the mapping file. Paths in the pair are relative to the pair file.

```json
{"controls":{"stage-35":{"periodic-leak-wall":{"pair":"pair.json","pair_sha256":"<SHA-256 of pair.json>"}}}}
```

The pair has three entries. `initial` names the original mature zone-zero `initial_0.dat`. Each of `old` and `new` supplies `mesh`, `profile`, `master`, `receipt`, and `receipt_sha256`. Use the original-face or corrected-face mesh, the corresponding serialized `inlet_leak.dat`, and the real `run.cfg` supplied to that arm. The native return directory associated with each receipt must contain `entry.json`, `exit.json`, `guest.json`, `case/run.csv` and `case/restart_0.dat`. The registered original arm, input hashes, rotor motion and public failure are fixed. A candidate terminal field is checked against that candidate’s pinned native receipt. The verifier independently reads the actual rotor mesh and binary field and computes each velocity from momentum and density. Sparse summary files alone cannot supply these checks.

```sh
python opengrid/bench/reproductions/run.py --candidate candidate.json --case stage-35 --control periodic-leak-wall
```
