# BabyJet-T1 turbine power balance

From the OpenCAD root, run the following command to compare the original cold-air turbine with the four-update midpoint interpolation trial. Python 3.10 or later suffices. It takes about 0.03 seconds and uses the two included native OpenFOAM histories.

```sh
python3 -IB opengrid/bench/reproductions/babyjet_turbine_energy/check.py
```

The last measured interval has **1.655 W** unaccounted for in the original and **0.707 W** in the trial. Both solvers completed every requested update. At each pair of times the reader averages the incoming and outgoing power, stress work, blade and casing work, and dissipation. It computes the storage rate from the change in kinetic energy divided by elapsed time. It also reports terminal mass-flow and torque differences. The original development run’s worst complete revolution missed by 1.91 W. A short comparison can measure progress while that release result stays open. [Native runs and scope](../../../../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/babyjet-convection-schemes-20261201/RESULT.md)

Add `--phase developed` to replay four updates from the original turbine after 1,500 time steps. Its three intervals with both endpoints recomputed give 1.890–1.894 W for stock and 0.743–0.802 W with midpoint. At the same time the candidate added 1.06–1.18 W more to stored kinetic energy. The reported change in net mechanical power before storage was only −0.026 to +0.038 W. A full revolution is required to determine how long the effect lasts. [Restart and operating measurements](../../../../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-restart-validation/babyjet-convection-schemes-20261201/mature-four-update/RESULT.md)

Use `--stock PATH --candidate PATH` to compare other matched native CSV or gzipped CSV histories from the same machine, operating condition, initial field and rank layout. The candidate’s times must match a contiguous window in the stock history. For new data, the caller is responsible for verifying the two issued cases and solver outputs. The script checks the time series and computes the physical quantities. Exit 0 means it calculated the comparison. Incomplete or invalid inputs give exit 2. The ordinary sliding-mesh postprocessor owns the complete-revolution verdict.
