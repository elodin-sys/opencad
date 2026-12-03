# OpenGrid

Open-source structured meshing for turbomachinery blade rows: deterministic, CAD-faithful,
exactly periodic, solver-audited, scriptable from Python, built in Rust (PyO3). The open
counterpart to TurboGrid/AutoGrid for OpenFOAM and SU2 users.

Status: incubating inside opencad (`opengrid/`). M0 and M1 passed: exact OpenFOAM metrics, the
native `checkMesh` oracle, fresh-process telemetry and the pinned abi3 PyO3 wheel. M2 passed:
canonical blade geometry for eight rows. Stage 35's supplied blade surfaces fold near the trailing
edge, so its sections carry a declared, bounded regularization (D36). M3, under the v0.4
re-baseline ([`GUIDE.md`](GUIDE.md) §11, D28–D45), passed its exit tests. There is one
conventional O-H template, with a solved periodic line, an elliptic solver kernel and two
solver-specific quality profiles (`openfoam`, `su2`). A feasibility check refuses
aspect-ratio-infeasible specs before generation. On the 16-section development set, `su2` passes
16/16 and `openfoam` 16/16 (literal `checkMesh`). LS-89 meshes in about 0.8 s. That is 8–13×
slower than the legacy H-grid measured at equal counts (the earlier "legacy 36 s" figure was wrong) but
0.3–1.2 % of each level's solve, which is the 2-D speed gate the owner set (D44). M4 passed. It delivered the OpenFOAM, SU2 and CGNS writers and the
solver round trips. With the first default switch (DS-1) done, opencad's 2-D cascades mesh
through OpenGrid (parity accepted, D45), and the legacy H-grid builder is deleted. M5 passed: a 3-D single row without clearance, stacked from per-stream-surface `OH` sections
under one span-consistent layout (D46).
- LSRR S1 gets literal `Mesh OK` at 0.73 / 1.40 / 2.78 M cells, and Rotor 37's SU2 meshes are
  accepted up to 6.9 M cells.
- Generation runs 3.2× faster than the legacy 3-D mesher.
- The pipeline stays within 3.6 GiB.

M6 added tip and hub clearances, M7 added multirow machines, and M8 covered benchtop geometry and
the full annulus. All three passed. OpenCAD now uses OpenGrid for its supported SU2 and OpenFOAM
blade-row meshes. The M9 validation campaign and M10 productization are in progress. OpenGrid stays in this repository while the team evaluates it in regular OpenCAD use. [Milestones and exit evidence](MILESTONES.md)

**Stage 35 blade-tip temperatures remain unqualified.** In a public development case, two rotor-blade surface points became implausibly cold on each OpenGrid mesh. The lowest temperature fell from 40.7 K on the coarse mesh to 1.47 K on the finest, despite agreement on overall stage performance. The three legacy-mesh runs had minima of 148–190 K. The OpenGrid points were within 3.15 µm of the supplied CAD blade. The legacy blade surface lay about 64 µm from those locations. An alternative solver limiter removed the two extreme values after 201 steps, but it shifted inlet and outlet flow by about 0.3%, outside the comparison limit. An older legacy mesh also produced implausible temperatures at a different location near the hub. [Temperature and surface comparison](../results/_spikes/opengrid/_recovery-review/hb368-rollout/operator/report-pair-final/terminal-outlet-fields/order082-peak/REPORT.md) · [CAD distance](../results/_spikes/opengrid/_recovery-review/hb368-rollout/operator/report-pair-final/terminal-outlet-fields/order082-peak/cad-surface-review/result.md) · [Matched 201-step solver test](../results/_spikes/opengrid/_recovery-review/m9-takeover/operating-point-check/choke-pressure/stage35/README.md#the-201-step-limiter-comparison) · [Earlier hub measurements](../results/_spikes/opengrid/_recovery-review/m9-takeover/stage35-terminal-routing/giles-flow-control-mguauq2v/inlet-pressure-prototype/compressor-feasibility/REPORT.md)

On the mature Stage 35 coarse peak, changing one SU2 setting recovered the two cold blade points in eight updates. The stock minimum was 37.30 K and the candidate minimum was 104.79 K. All 4,493,957 candidate points cleared the 100 K floor at the endpoint. Both runs missed the pressure band on the first update. On the fine peak, eight more stock updates retained three cold points (minimum 0.836 K). The changed limiter stopped after four updates. Its temperature outcome remains open. [Fine-grid comparison](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/comparator/coordinator-issue-20261130T2033Z/RESULT.md) [Measured temperatures, pressure and wall clock](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/tip-local-flux/mature-limiter-audit/peak-prevention/mature-cloud/either-tip/platform-json/native-refusal/coordinator-issue-20261130T1951Z/RESULT.md) · [File-only replay](bench/reproductions/stage35_five_update/README.md#replay-recovery-from-the-mature-coarse-peak)

- [`GUIDE.md`](GUIDE.md): product vision, the full record of the axjet → babyjet → babyjet-t1 →
  LSRR → structured-mesher attempts and what they taught us, requirements, quality gates,
  Rust/PyO3 architecture, validation tiers, and the milestone roadmap.
- [`MILESTONES.md`](MILESTONES.md): progress tracker with per-milestone exit-test checklists.

Ultimate success: OpenGrid meshes carry the synthetic cascade, the three CFD truth cases
(`ls-89`, `rotor-37`, `stage-35`), `babyjet` and `babyjet-t1` through opencad's simulation ladders
to resolved predictions with `independent_native_mesh: true`, without quality exceptions.

## Install

From the OpenCAD root, `uv sync --locked` installs the local editable OpenGrid dependency. After changing Rust sources in an existing checkout, rebuild the native extension and reconcile its editable installation from the OpenCAD root.

```sh
(cd opengrid && just develop)
uv sync --locked
```

A repeated sync alone can report that all packages are current while newly generated meshes still use the previous native code. OpenCAD includes the extension checksum in its mesh cache key, so the next mesh request detects the rebuild. [OpenCAD dependency](../pyproject.toml) · [Native build recipe](Justfile)

The primary project’s release build normalizes local compiler paths so that different checkouts can produce identical native bytes. The default Python build after automatic cache invalidation produced a different extension checksum on the same sources. [Reversible native build comparison](../results/_spikes/opengrid/_recovery-review/m10-release-candidate/default-hub-editable-20261130/sync-cache-key-20261130/RESULT.md)

The wheel installs both the Python package and the `opengrid` command for CPython 3.10 or newer on its target platform. Install this project's wheel by file path. The public PyPI name `opengrid` belongs to a building-analysis project. [PyPI listing](https://pypi.org/project/opengrid/)

To build and install from a clean source checkout, use its OpenGrid directory (the directory containing this README). You need uv, Git LFS, `just`, the Rust toolchain pinned in `rust-toolchain.toml`, CMake and a native compiler.

```sh
uv sync --locked --no-install-project
. .venv/bin/activate
export OPENGRID_VENV="$VIRTUAL_ENV"
uv pip install --python "$OPENGRID_VENV/bin/python" maturin==1.12.6
just wheel
uv pip install --python "$OPENGRID_VENV/bin/python" ./dist/opengrid-*.whl
opengrid --version
```

The macOS arm64 wheel bundles the command-line tool and the Python extension. See the local distribution record for the current download in this checkout, its checksum, and the tests that were run against the installed package. [Local wheel and verification](docs/local-distribution.md)

NumPy is the runtime dependency. CAD extraction with `opengrid.cad` also requires OCP (OpenCascade). The native checks use pinned OpenFOAM and SU2 containers.

### Standalone development and test inputs

For an editable Python extension and the test dependencies, run these commands in the OpenGrid source directory.

```sh
uv sync --locked --extra tests --no-install-project
export OPENGRID_VENV="$PWD/.venv"
uv pip install --python "$OPENGRID_VENV/bin/python" maturin==1.12.6
just develop
just test
```

`just develop` builds the extension in place. Use `cargo run --release -p opengrid-cli -- <verb>` to try CLI changes from this checkout, or install the wheel as above for the `opengrid` command. Both `just develop` and `just wheel` set the build flags that make the extension reproducible across checkout paths.

The fast suite checks the hashes of all bundled development sources. Inside OpenCAD,
`just test` also checks the original source files. In a standalone checkout, set
`OPENGRID_AUTHORITY_ROOT` to the directory holding the original `designs/` and
`results/` inputs recorded in case provenance to include that check. To run it on its own,
use `just authorities`. It requires every referenced external file and verifies its SHA-256. The sealed case files
and the benchmark inputs live in this checkout. The LSRR source STEP files use Git LFS.
For `just native`, provision the platform and both image digests listed in
`tests/fixtures/solver-images.json` using a supported container runtime.

## Reproduce a failed simulation

The fine Stage 35 compressor case reproduced a four-update solver failure in 110.83 seconds on 368 cores. Replaying the saved native evidence takes 0.055 seconds on a laptop. [Command and measured tip temperatures](bench/reproductions/stage35_five_update/README.md) · [Cloud time by phase](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/candidate-failure-capture-v2/coordinator-20261130T2123Z/RESULT.md)

From the OpenCAD root, run `python3 -IB opengrid/bench/reproductions/public_cases.py`. It needs only Python and replays one known failure on each of the three machines in about 0.05 seconds. An exit code of 1 means a measured quantity missed its original limit. Before a long run, check the proposed fix on the smallest case that reproduces the fault and one that already passes. Full validation requires all 24 short checks and their healthy comparisons to pass on the same release. [Commands, current failures and missing inputs](docs/failure-reproductions.md) · [Full-campaign qualification](bench/reproductions/CAMPAIGN-QUALIFICATION.md)

The fine Stage 35 failure at a smaller step size can be replayed from five saved native updates in 0.078 s. The same input set exercises all 24 short checks in 23.29 s. The solver reached 7.75 K at one blade point before it stopped. Full validation remains open. [Replay the five-update failure](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/release-control-readback/README.md) · [All 24 short checks](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/fixed-cfl10/coordinator-20261130T2205Z/check-all.json)

Stage 35 reproduced the previous five complete updates. At the sixth update, the fine-grid solver recorded a nonfinite turbulent kinetic energy residual at one rotor fluid point, 1.33 µm from a cold blade tip. Its stored turbulence value and time step were finite. The solver ran 117.70 s on 368 cores. The complete allocation took 11 min 56 s and an estimated $3.94. [Native diagnosis and timing](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/rhs-location/target-time-recovery/coordinator-20261130T2306Z/RESULT.md) The 47 closed allocations leave 41.643 Stage 35 and 78.926 Rotor 37 VM-hours under separate 100-hour ceilings. [Independent expense review](../results/_spikes/opengrid/_recovery-review/m9-takeover/campaign-ledger-refresh/per-machine/closed-stage-target-time-recovery-20261130/review.json) The short release inventory still has 8 passes, 13 failures and 3 missing inputs. The full public validation remains on hold.

The preceding Stage 35 hardware preflight stopped before the 4.2 GB case upload. The original solver completed the small healthy check in 46.26 s on 368 cores. The instrumented solver timed out after 41.16 s and the fault check never ran. Azure cleanup and the allocation took 7 min 10 s and an estimated $2.37. The five-update failure was the last compressor result at that point. [Measured outcome and times](../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery/rhs-location/coordinator-20261130T2245Z/RESULT.md)

## Quick start

Run both examples from the OpenGrid source directory (`opengrid/` inside OpenCAD). The wheel
provides the `opengrid` command below. With OpenCAD’s editable installation, use
`cargo run --release -p opengrid-cli --` before each verb. For example, the mesh check becomes
`cargo run --release -p opengrid-cli -- check out/s1 --profile su2`.

This example meshes one LSRR blade row, writes the solver files, checks the mesh under the
SU2 profile named in its specification, and builds an offline viewer.

```sh
opengrid predict --case cases/lsrr/s1.json --spec cases/lsrr/s1-su2-3d.json --factor 0.5
opengrid mesh --case cases/lsrr/s1.json --spec cases/lsrr/s1-su2-3d.json --factor 0.5 \
    --output out/s1 --write-formats
opengrid check out/s1 --profile su2
opengrid view out/s1 --output out/s1/view --quality    # open out/s1/view/view.html
```

Read `quality.verdict` in the JSON printed by `check`. For this 214,272-cell mesh the SU2
verdict is `PASS`. To see how the solver requirements differ, run
`opengrid check out/s1 --profile openfoam`. It reports `FAIL` on cell determinants and face
tetrahedra. Both completed audits exit 0. [Mesh check output](docs/api.md#opengrid-check)

To generate the same 214,272-cell mesh from Python, set the refinement factor to 0.5 in the mesh specification.

```python
import json
from pathlib import Path

import opengrid

case = Path("cases/lsrr/s1.json").read_text()
spec = json.loads(Path("cases/lsrr/s1-su2-3d.json").read_text())
spec["refinement_factor"] = 0.5
row = opengrid.mesh_row(case, json.dumps(spec))   # RowMesh; refusals raise
print(row.cell_count, row.verdict, row.semantic_sha256)
row.write_record("out/s1-py")                     # row-mesh.json, points.npy, cells.npy, case.json
row.write_su2("out/s1-py/mesh.su2", "out/s1-py/config.cfg")
```

Machines (`MachineSpec`: rows, stations, passages per row) mesh with `opengrid mesh-machine` or
`opengrid.mesh_machine`; `just devset-machine` and `just devset-benchtop` compose the development
machines, Stage 35, the LSRR sector and the BabyJet full annuli.

## Verbs

`predict`, `mesh`, `check`, `write`, `diff`, `repeat`, `replicate`, `mesh-machine`, `view`,
`schema`, `spec`, `case`, `loop`, the development sets (`devset`, `devset-3d`, `devset-gap`,
`devset-machine`, `devset-benchtop`) and `bench` (`run`, `compare`, `report`, `ledger`,
`milestone-entry`). [`docs/api.md`](docs/api.md) documents each verb and the whole Python API,
and tests keep it in step with the code.

## Profiles

A quality profile is a solver's acceptance contract (GUIDE §2.4): `openfoam` gates on literal
`checkMesh` (`Mesh OK`, its non-orthogonality, skewness and determinant rows, computed exactly by
OpenGrid and confirmed by the stock binary); `su2` gates on SU2 8.5's element checks (no
nonpositive, nonconvex or distorted elements) and its dry run. A spec names its profile; `--profile`
or `profile=` re-audits under the other. A spec the profile cannot meet is refused before
generation (`InfeasibleSpecError`, a `refusal.json`), never silently relaxed.

## Where results go

Every run writes to the `--output` directory it is given and nowhere else: `manifest.json` (the
sealed run record: inputs and their hashes, versions, counts, the quality verdict, per-stage
`perf`), the mesh record (`row-mesh.json` with `points.npy` and `cells.npy`, or the section's
record; `machine.json` for a machine), `quality.json`, the native formats when asked
(`constant/polyMesh`, `mesh.su2` with `config.cfg`, `mesh.cgns`), the native transcripts, and
`set-<name>.npy` bulk evidence with `--bulk-evidence`. The records' schemas are in `schemas/`.
`view` writes `view.glb`, `view.html` and `view.json`. `just bench` writes runs under
`OPENGRID_BENCH_OUTPUT_ROOT`; accepted rates live in `bench/baseline.json`, and `just ledger`
renders them into [`docs/performance.md`](docs/performance.md).

## Layout and docs

`crates/opengrid-{geom,topo,grid,quality,io,py,cli}` hold everything (meshing, quality,
OpenFOAM/SU2/CGNS I/O, the native oracle runner, manifest, CLI, the review viewer);
`python/opengrid/` is the PyO3 binding, the OCP CAD extractor (`cad`) and the opencad row intake
(`intake`) only; plus `schemas/` (generated from the Rust types), `cases/`, `bench/`, `tests/` and
`docs/`. Algorithms: [`docs/algorithm.md`](docs/algorithm.md). API and CLI:
[`docs/api.md`](docs/api.md). Cost ledger: [`docs/performance.md`](docs/performance.md).

Adoption is aggressive by decision (GUIDE §11): OpenGrid becomes opencad's default mesher class by
class as soon as parity, quality and speed pass (cascades at M4, rotors at M6, stages at M7,
OpenFOAM blade-row domains at M8), and each switch deletes the legacy path it replaces.

Speed is measured, not assumed (GUIDE §6.10): every run writes per-stage telemetry into its
manifest, `just bench` compares every order against the accepted baseline and a per-milestone
drift budget, and a generated cost ledger (`docs/performance.md`) prices the complexity each
milestone adds.

Licence: Apache-2.0, the Elodin licence text ([`LICENSE`](LICENSE); the same file sits at the
opencad root). Rules of the host repository (`../AGENTS.md`) apply: no commits or pushes by
agents, `truth/` is scorer-only, no edits to `src/opencad` while a pipeline segment runs.
