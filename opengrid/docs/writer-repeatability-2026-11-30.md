# Writer repeatability reassessment, November 30, 2026

**OpenFOAM and SU2 pass the 6% repeatability limit. CGNS still fails on the Rotor 37 mesh without tip clearance.** Applying the current native comparator to the original 17-fixture run leaves one timing failure in 24 measured writer streams. All 17 wall-time and memory budgets passed. The overall verdict remains `INVALID_NOISE` (exit 3). [Native comparison](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/writer-six-percent-policy-20261130/comparison.json) · [All 24 streams](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/writer-six-percent-policy-20261130/readback.json)

| File format on Rotor 37 without tip clearance | Throughput variation | Wall-time MAD | Previous 5% rule | Current 6% rule |
| --- | ---: | ---: | --- | --- |
| OpenFOAM | 5.051% | 10.371 ms | Fail | Pass |
| SU2 | 5.162% | 7.400 ms | Fail | Pass |
| CGNS | 14.794% | 4.214 ms | Fail | Fail |

The benchmark measured each stream in five attached child processes. Throughput variation is its median absolute deviation (MAD) divided by its median. A mesh writer fails when throughput variation **exceeds 6%** and stage wall-time MAD **exceeds 50 µs**. Exactly 6% or exactly 50 µs passes this check. Total runtime, memory, other rate checks and performance budgets retain their own rules. [Benchmark policy](../GUIDE.md#610-performance-telemetry) · [Native comparison code](../crates/opengrid-cli/src/bench.rs)

The original run used 231 attached and 231 detached processes. Replaying those same records with their original baseline changed only the list of noisy writers in the comparison. The collector-overhead, scaling, rate-regression and baseline checks kept their original outcomes. [Original result](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/blade-coordinate-bench-readback-20261130/localbuild/WRITER-NOISE.md) · [File-only replay](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/writer-six-percent-policy-20261130/read.py)
