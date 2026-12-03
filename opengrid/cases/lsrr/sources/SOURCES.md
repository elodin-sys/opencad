# LSRR Volume-I authority files

Byte-identical copies of the NASA/UTRC Large Scale Rotating Rig authority files
that `python/opengrid/cad.py` reads, so OpenGrid does not depend on the BabyJet
campaign tree. Copied in Phase 0 of the recovery plan (2026-11-13); every hash
was compared against the original.

| File | SHA-256 | Original location (repository-relative) |
|---|---|---|
| `master-S1.step` | `eca78cc6d191ed5232f5cb019ab0a4a111e98f05dd767ed27d7bbf3f63f319c5` | `results/_spikes/babyjet-turbine-plan/lsrr-benchmark/cad-order/baseline-volume-i/` |
| `master-R1.step` | `f1b21237809bd75c80e427d9b2ec9d54bac03e1fd61c2f308b988e284768b485` | same |
| `master-S2.step` | `4ad5f1850b7aa3d9dd4c754c6ab4ad6654500a0dcd5c030a5f5d9b0b3567b847` | same |
| `geometry_baseline_volume_i.csv` | `075ad9700e233ba5f956c551f878c2331410049dbeb91825455c1b25d9ff4681` | `results/_spikes/babyjet-turbine-plan/lsrr-benchmark/canonical/` |
| `airfoil_sections.csv` | `3741d3ead7ceaa53dfcdb205ec2607324c38e932d802262dada354217776851f` | `results/_spikes/babyjet-turbine-plan/lsrr-benchmark/entry-a/data/` |
| `meridional_geometry.csv` | `0c631f8dc7d3d636c333d84d1306c45a20f1ddd0c03df83801bf2d0371d44b2b` | same |
| `operating_case.json` | `ad28159dd9797326eccc8940aadf3e3a625e185bac29edb5859832b5a76ced2e` | same |

The Volume-I branch identity (`baseline-volume-i`) and the two-transcription
history are recorded in the original campaign's `lsrr-benchmark/canonical/release.json`.
