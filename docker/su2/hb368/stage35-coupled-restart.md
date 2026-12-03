# Optional Stage 35 checkpoint for SU2 8.5.0

A steady coupled restart can reload its flow and turbulence variables while losing two values that mattered to the previous gas calculation. The mixing planes retained a donor state and a Newton iteration seed. The gas primitive update used the turbulence kinetic energy, k, **before** that step advanced the SST turbulence model. This patch captures both at their original native call sites and lets a restarted solver restore them once. SU2 continues using its accepted U1 k and ω in the turbulence solver. [Native source patch](stage35-coupled-restart.patch)

## Source and scope

The measured Linux/ARM64 executable used SU2 **v8.5.0**, commit `12eb826f049ef7f67df974dfcb44cf36ee07c0f8`, with OpenCAD's compressor stage output patch. Its source retained the upstream mixing-plane buffer-index implementation. The checkpoint-only patch touches eight files and its SHA-256 is `bc602d642a5941ffa3e7606e1c1e8d1a9e19cab00c7b3cf33fc1b87e0041bea1`. It leaves the output-reporting and buffer-management implementation to the selected base image. [Existing reporting patch](compressor-stage-loss-output.patch) · [HB368 source targets](Dockerfile)

From a separate checkout of that SU2 revision, use an absolute path to OpenCAD's `docker/su2/hb368` directory. For the measured source parent apply the reporting patch first:

```sh
test "$(git rev-parse HEAD)" = 12eb826f049ef7f67df974dfcb44cf36ee07c0f8
git apply "$opencad_hb368/compressor-stage-loss-output.patch"
git apply --check "$opencad_hb368/stage35-coupled-restart.patch"
git apply "$opencad_hb368/stage35-coupled-restart.patch"
```

If your checkout already contains the reporting fix, apply only the checkpoint patch. The same file passed a clean source-application check against unmodified v8.5.0, HB368 `counter-reference`, `counter-memory` and that memory edition with the optional static-temperature and steady-outlet patches. The numerical comparison below used Linux/ARM64. AMD64, the alternative HB368 physical source parents and v8.6.0 each need an independent numerical check. Against the repository's default v8.6.0 source, this diff does not apply to the multigrid integrator and turbulence loader. Installing this patch is optional. The repository's default solver builds do not select it.

## Native controls

Use a new local study directory. Preserve the original master deck, both physical zone decks, nominal inlet tables, mesh and original pair of U0 volumes. The registered demonstration used two steady 3-D RANS/SST zones, eight MPI ranks, one OpenMP thread per rank, no multigrid, transition or species, and one inner iteration. The checkpoint writer covered a single outer update. Reuse the same solver, geometry, MPI partition and rank numbering for both readers. Each path below must be visible to every participating rank.

1. In the ordinary two-update reference, omit all `SU2_RING_*` and `OPENCAD_SST_K_*` variables. Save both history rows, both full final volumes and both surfaces.
2. For the writer, start again at the same U0 with `OUTER_ITER=1`, original CFL 10 and the original binary restart output. Give the two writers unique empty directories and the same fresh 64-character hexadecimal epoch. Preserve the resulting U1 volume pair. For this case the two directories contain 16 ring files and 16 k files. Record and verify the actual SHA-256 digests of all files, the solver executable, U1 pair, mesh and entering configurations before consumption. Make the two packet directories read-only to subsequent jobs.
3. For both restart trials, install that U1 pair as `initial_0.dat` and `initial_1.dat`. Use the original one-update resumed deck with carried CFL 100. Give each trial its own new empty ring acknowledgment and k acknowledgment directories. Run the neutral mode first. Change only the k mode for the treatment. Both runs must independently show 16 ring installs and 16 k-consumption acknowledgments on this partition.

The native environment for those three roles is:

| Role | Mixing-plane variables | Gas-primitive k variables |
| --- | --- | --- |
| Writer | `SU2_RING_WRITE=<ring-output>`, `SU2_RING_EPOCH=<epoch>` | `OPENCAD_SST_K_WRITE=<k-output>`, `OPENCAD_SST_K_EPOCH=<epoch>` |
| Neutral restart | `SU2_RING_READ=<ring-input>`, `SU2_RING_EPOCH=<epoch>`, `SU2_RING_RECEIPTS=<fresh-neutral-ring-acks>` | `OPENCAD_SST_K_READ=<k-input>`, `OPENCAD_SST_K_EPOCH=<epoch>`, `OPENCAD_SST_K_MODE=identity`, `OPENCAD_SST_K_ACK=<fresh-neutral-k-acks>` |
| Historical-k restart | Same input and epoch, with a fresh treatment ring acknowledgment directory | Same input and epoch, with a fresh treatment k acknowledgment directory and `OPENCAD_SST_K_MODE=prior_k` |

For example, from the prepared writer's case directory, start the local native writer with fresh directories set up by the study owner:

```sh
epoch=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
OMP_NUM_THREADS=1 SU2_RING_WRITE="$ring_output" SU2_RING_EPOCH="$epoch" \
  OPENCAD_SST_K_WRITE="$k_output" OPENCAD_SST_K_EPOCH="$epoch" \
  mpirun -np 8 "$solver" run.cfg
```

The writer verifies that the complete owned gas at the actual primitive refresh matches the subsequent saved state. Each k shard binds the prior k including halos, the ordered native global point IDs, owned U1 gas, and owned U1 k and ω. Each reader verifies these identities and reports which k it actually supplied to the gas. Mixing-plane state has its own native layout, checksum and installation proof. Completed original output files and per-occurrence receipts are necessary alongside packet checks. [Qualifying the native output and checkpoint evidence](../../../opengrid/bench/reproductions/stage35_restart_history/README.md)

## Short qualification before deployment

Start on SU2's small two-row `axial_stage_2D` turbine with two ranks and an accepted warm gas/SST pair. The public mesh is `turbomachinery/axial_stage_2D/mesh_axial_stage_2d_turb.su2` in su2code/TestCases revision `790c80ec5b543487b5f8ecf8bb0f0e4d2cc67f3f`, SHA-256 `b147b24e63151d022b7f151456359ec6ce6790bbd2a3d406f0cbdccf2ac9b0a6`. The measured U0 restart digests were `630c26101fd32788de42759340f7ea0fe83092835c15706589d45fadf2a2f225` and `5640ab903ac4469fc19cad7a9b521b680e42ba8f47e7727f3d89edb7d6744885`. A freshly generated warm pair can test the same feature using a fresh uninterrupted reference on that platform. Use the k options alone on this fixture. The 3-D ring option requires a three-dimensional two-row case. Compare an ordinary continuous two-update run, a one-update writer and the two one-update readers. Eight-rank assertions from the Stage 35 evidence do not apply to this small commissioning step. In the measured fixture the new writer and neutral each reproduced their own seven original files, and historical k reproduced both zones' volume/surface bytes and all 72 terminal physical values. These three roles took **1.76 s**, **1.48 s** and **2.24 s** on the reference host. Preserve changed and unchanged points in the independent comparison.

The 44,540-point fixture also passed on both reference and memory-cleanup AMD64 source builds under local x86-64-v3 emulation. Both first reproduced the ordinary restart failure in two full volumes and 24 of 72 physical values. The patched reader restored all four volume and surface files and all 72 values on both builds. The 14 two-rank solver runs took 29.28 seconds in total. [Paired AMD64 builds and native returns](../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/coarse-onset/stock-two-row/u1-continuity/stator-ring-screen/portable-checkpoint-source/amd64-pilot/RESULT.md)

Only after that passes, run the four Stage 35 roles on the target platform. On the measured original inputs the writer took **58.89 s**, neutral **62.00 s**, historical k **65.02 s** and ordinary uninterrupted **65.19 s**. The neutral reproduced the donor-only fault. Historical k matched every final field/surface byte and all **98** final physical values on the same executable. The original whole-stage mass error still measured **+0.579885%** against the **0.4%** limit. A new platform requires its own truly matched original U0/U1 controls and independently collected outputs. Source application and a successful build establish different facts from numerical equivalence. [Portable history example and qualifying checks](../../../opengrid/bench/reproductions/stage35_restart_history/README.md)

