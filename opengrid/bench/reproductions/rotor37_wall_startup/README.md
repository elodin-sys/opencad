# Rotor 37 changed-grid wall startup

A restart supplies the solver's first guess. When OpenCAD transferred the stock Rotor 37 restart to a mesh with 0.400 mm clearance, the original interpolation gave moving fluid to the stationary casing. This check reads the saved initial field before the first solver update. The separate matched-flow thermal check requires a completed flow and stations measured at the rig condition. [Thermal check](../rotor37_matched_thermal/README.md)

## Check a new restart

Use the repository's Python environment. Supply the target level directory containing `mesh.su2`, `points.npy` and `markers.json`, the SU2 binary restart, and its SHA-256 from an independent record of the proposed candidate. The enrolled target has 1,865,388 points. The reader checks the three target files against their fixed hashes, verifies native vertex IDs and marker memberships, and matches every candidate coordinate to its target row. [Reference data](reference.json)

```json
{
  "controls": {
    "rotor-37": {
      "wall-startup": {
        "level": "changed-grid/rotorRans/level-1",
        "restart": "changed-grid/rotorRans/level-1/peak/initial.dat",
        "restart_sha256": "<64 lowercase hex digits from the candidate receipt>"
      }
    }
  }
}
```

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py \
  --candidate candidate.json --case rotor-37 --control wall-startup
```

The reader scans every field for finite values, requires positive density, and reconstructs static temperature at every point against the registered health window of 100 K inclusive to 1,000 K exclusive. Each wall requires exactly zero smooth-wall turbulence variable. All 21,583 stationary hub and casing points also require exactly zero fluid and grid velocity, including 429 shared inlet, outlet and leak points. On moving walls, both fluid and grid velocities are compared with the local rigid-body motion. Each exact blade, hub or periodic marker combination uses its stock donor's maximum residual with the registered 10⁻⁸ m/s allowance. These bounds belong to this donor, mesh and rotation rate. The report gives the point count, failed points and maximum velocity errors for each wall class.

| Whole native initial field | Failed wall points (of 51,218) | Failed stationary/open intersections (of 429) | Exit | Reader time |
| --- | ---: | ---: | ---: | ---: |
| Original transfer, attempt 45 | 51,205 | 429 | 1 | 2.06 s |
| First wall repair, attempt 46 | 429 | 429 | 1 | 2.34 s |
| Corrected ordinary transfer, same bytes as attempt 47 | 0 | 0 | 0 | 2.06 s |

The corrected maximum fluid-speed error on the blade-only points was 0.11604 m/s against the stock maximum of 0.11632 m/s. On the casing every fluid and grid velocity was exactly zero. The wrong restart hash, an independently hashed truncated field and an absent restart each returned exit 2. These checks establish the saved startup condition. Scalar interpolation across a thin blade, the subsequent flow and its measured temperature response require separate evidence. [Whole-field readbacks](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/restart-compatibility/wall-transfer/public-control/RESULT.md) · [Registered stationary-wall result](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/restart-compatibility/wall-transfer/stationary-corners/RESULT.md)

## Replay a portable sample

```sh
.venv/bin/python -IB opengrid/bench/reproductions/rotor37_wall_startup/check.py --sample original
.venv/bin/python -IB opengrid/bench/reproductions/rotor37_wall_startup/check.py --sample repaired
```

The 7,652-byte compressed fixture holds exact binary rows from both native initial fields. Within each of 29 complete wall-marker combinations it retains the smallest and largest global point IDs, counting a singleton once. It also contains the first interior point. The resulting 51 rows include 50 wall points and 22 stationary/open intersections. The original sample fails at all 50 wall points and the repaired sample passes. This replay covers only these rows. The candidate command always requires the full native files.

## Check the fields after one native update

The separate `moving-wall-step` control evaluates both the original-clearance rotor and the 0.400 mm clearance rotor before and after one genuine update. Supply a `pair` JSON file and its independent `pair_sha256`. The pair file has `stock` and `variant` objects. Each names the native mesh `level`, the actual `initial` restart, the one-update `receipt`, and its independent `receipt_sha256`. Paths are relative to the pair file. The receiver opens the native history, deck, log and terminal restart from the receipt’s adjacent `peak` directory. The source and target geometry, input fields, physical settings and one-update rank and exit evidence must match. [Working pair](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/rotor37-step-48.json) · [Working candidate manifest](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/stage59-rotor48-inputs.json)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/run.py --candidate candidate.json --control moving-wall-step
```

For attempt 48, both initial fields and the returned stock field passed. The returned clearance field exceeded its moving-wall limits at 9,195 of 51,218 wall vertices. Peak slip was 80.24 m/s. The full four-field read took 4.34 s. Exit 1 reproduces a wall failure and exit 2 identifies missing or incompatible evidence. [Four-field replay](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/moving-wall-step-48-final.json) · [Physical measurements](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/one-step/RESULT.md)

The coupled-row solver from attempt 52 passed on both meshes with zero failed wall points after one update. The public four-field replay took 4.27 s. Its receipt identifies each arm through its original starting-field hash, the issued and observed executable, and eight native rank files. Keep the original `issue.json` beside the receipt and the `moving-wall-row-r0.json` through `moving-wall-row-r7.json` files in `peak`. The reader rotates the registered mesh coordinates and locates each moving periodic counterpart. It checks the sender's MPI rank and which assembled row was eliminated at each endpoint. A stock and variant from different occurrences, or swapped arms, return exit 2. The pressure, energy, throughflow and temperature comparison is separate. On the clearance grid some point temperatures shifted by up to 57.25 K relative to the original one-update solver. The radial temperature response remains unresolved. A later geometry-only read found a +0.01723 N·m per-blade change in the clearance rotor’s signed pressure moment. The original returns omitted enough viscous stress to leave its full shaft torque unknown. [Paired physical readback](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/one-step/moving-wall-density/native-v2/public-replay/RESULT.md) · [Working candidate manifest](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/one-step/moving-wall-density/native-v2/public-replay/candidate-52.json) · [Pressure and shear readback](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/rig-clearance/mesh-pair/one-step/moving-wall-density/native-v2/native-torque/RESULT.md)
