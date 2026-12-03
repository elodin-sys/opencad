# OpenGrid

Open-source structured meshing for turbomachinery blade rows: deterministic, CAD-faithful,
exactly periodic, solver-audited, scriptable from Python, built in Rust (PyO3). OpenGrid is the
production mesher for opencad's supported SU2 and OpenFOAM blade-row meshes:

- 2-D cascades (`opencad.sim.su2`, through `opengrid.mesh_cascade`);
- single rotors and stage rows, with tip and hub clearances and SU2 multizone mixing planes
  (`opencad.sim.su2`, through `opengrid.intake` and `opengrid.mesh_row`);
- OpenFOAM fluid domains that declare `blade_rows`, as sectors or full annuli with disconnected
  `cyclicAMI` row interfaces (`opencad.sim.openfoam`, through `opengrid.mesh_machine`).

Every mesh is generated from a sealed geometry authority, audited against the consuming solver's
own quality rules, written natively for that solver and recorded in a hash-sealed manifest.
[`ARCHITECTURE.md`](ARCHITECTURE.md) is the single reference: guarantees and quality gates, the
architecture, every algorithm stage, the Python API ([§11](ARCHITECTURE.md#11-python-api)) and the
CLI ([§12](ARCHITECTURE.md#12-cli)).

OpenGrid meshes are a prerequisite for CFD evidence, not evidence of prediction accuracy. Which
solver and quantity predictions are validated is recorded in opencad's
[validation envelope](../docs/validation-envelope.md).

## Install

From the opencad root, `uv sync --locked` installs OpenGrid as an editable path dependency
(`opengrid = { path = "opengrid", editable = true }` in [`pyproject.toml`](../pyproject.toml)).
After changing Rust sources, rebuild the native extension and reconcile the editable install, in
this order:

```sh
(cd opengrid && just develop)
uv sync --locked
```

A repeated sync alone can report every package current while the extension still holds the
previous native code. opencad includes the extension's checksum in its mesh cache key, so the next
mesh request after a rebuild regenerates its mesh. `just develop` and `just wheel` set the
path-remapping build flags (see [`Justfile`](Justfile)), so the extension's bytes do not depend on
the checkout path; a bare `maturin develop` embeds local paths.

The wheel installs the Python package and the `opengrid` command for CPython 3.10 or newer (abi3).
Install it by file path: the public PyPI name `opengrid` belongs to an unrelated
building-analysis project. Building, verifying and installing the wheel:
[ARCHITECTURE §6.7](ARCHITECTURE.md#67-build-install-and-editable-sync).

To build from a clean checkout of this directory you need uv, Git LFS (the LSRR source STEP files),
`just`, the Rust toolchain pinned in [`rust-toolchain.toml`](rust-toolchain.toml), CMake and a
native compiler:

```sh
uv sync --locked --no-install-project
. .venv/bin/activate
export OPENGRID_VENV="$VIRTUAL_ENV"
uv pip install --python "$OPENGRID_VENV/bin/python" maturin==1.12.6
just wheel
uv pip install --python "$OPENGRID_VENV/bin/python" ./dist/opengrid-*.whl
opengrid --version
```

NumPy is the runtime dependency. CAD extraction with `opengrid.cad` also needs OCP
(OpenCascade). The native checks run the pinned OpenFOAM v2412 and SU2 8.5 images recorded in
[`tests/fixtures/solver-images.json`](tests/fixtures/solver-images.json) in a container runtime.

### Development and tests

For an editable extension with the test dependencies, from this directory:

```sh
uv sync --locked --extra tests --no-install-project
export OPENGRID_VENV="$PWD/.venv"
uv pip install --python "$OPENGRID_VENV/bin/python" maturin==1.12.6
just develop
just test
```

Inside opencad, `OPENGRID_VENV` defaults to the parent's `.venv`. Use
`cargo run --release -p opengrid-cli -- <verb>` to try CLI changes without installing the wheel.

| Recipe | What it runs |
|---|---|
| `just test` | Rust workspace tests and the fast pytest suite (`not native and not perf and not authority`); inside opencad, or with `OPENGRID_AUTHORITY_ROOT` set, also `just authorities` |
| `just authorities` | Verifies every external source file named in case provenance by SHA-256 (needs the original `designs/` and `results/` inputs; set `OPENGRID_AUTHORITY_ROOT` in a standalone checkout) |
| `just native` | The native-oracle suite: stock `checkMesh` and the SU2 dry run in the pinned images |
| `just lint` | `cargo fmt --check`, `clippy -D warnings`, `cargo machete` |
| `just bench [suite]` | The timed bench suite and its comparison against the accepted baselines |
| `just devset`, `devset-gap`, `devset-machine`, `devset-benchtop` | The development sets with their native oracles (`opengrid devset-3d` for the 3-D rows) |
| `just view <mesh> <output>` | The review viewer |
| `just develop`, `just wheel` | The editable extension; the abi3 wheel in `dist/` |

The bundled development sources (cases, fixtures, LSRR authority files) live in this directory;
the fast suite checks their hashes.

## Quick start

Run from this directory. With opencad's editable install, prefix each verb with
`cargo run --release -p opengrid-cli --`.

This meshes one LSRR blade row, writes the solver files, checks the mesh under the SU2 profile its
specification names, and builds an offline viewer:

```sh
opengrid predict --case cases/lsrr/s1.json --spec cases/lsrr/s1-su2-3d.json --factor 0.5
opengrid mesh --case cases/lsrr/s1.json --spec cases/lsrr/s1-su2-3d.json --factor 0.5 \
    --output out/s1 --write-formats
opengrid check out/s1 --profile su2
opengrid view out/s1 --output out/s1/view --quality    # open out/s1/view/view.html
```

Read `quality.verdict` in the JSON that `check` prints. This 214,272-cell mesh passes the `su2`
profile. Under `opengrid check out/s1 --profile openfoam` the same mesh reports `FAIL` on cell
determinants and face tetrahedra: a wall-resolved boundary layer is an SU2 mesh (see
[Profiles](#profiles)). A completed audit exits 0 whatever its verdict.
[`opengrid check`](ARCHITECTURE.md#opengrid-check)

The same mesh from Python:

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
`opengrid.mesh_machine`; `just devset-machine` and `just devset-benchtop` build Stage 35, the LSRR
sector and the BabyJet and BabyJet-T1 full annuli.

## Verbs

`predict`, `mesh`, `check`, `write`, `diff`, `repeat`, `replicate`, `mesh-machine`, `view`,
`schema`, `spec`, `case`, `loop`, the development sets (`devset`, `devset-3d`, `devset-gap`,
`devset-machine`, `devset-benchtop`) and `bench` (`run`, `compare`, `report`, `set-entry`).
[`ARCHITECTURE.md`](ARCHITECTURE.md) §11 and §12 document the whole Python API and each verb;
tests keep them in step with the code.

## Profiles

A quality profile is the consuming solver's acceptance contract ([ARCHITECTURE §5.3](ARCHITECTURE.md#53-quality-gates)):

- `openfoam` gates on literal `Mesh OK` from stock `checkMesh -allGeometry -allTopology` (v2412):
  non-orthogonality errors, skewness, cell determinant, interpolation weight, face pyramids, face
  tetrahedra, concave cells and volume ratio, computed exactly by OpenGrid and confirmed by the
  stock binary.
- `su2` gates on SU2 8.5's element checks (no nonpositive, nonconvex or distorted elements) and its
  dry run; the OpenFOAM rows are reported, not gated.

Both profiles also gate boundary fidelity to the CAD (QT-6), exact periodicity, closure,
determinism and the cell budget. A spec names its profile; `--profile` or `profile=` re-audits
under the other. A spec the profile cannot meet is refused before generation
(`InfeasibleSpecError`, a `refusal.json`), never relaxed. There is no quality override flag.

## Outputs

Every run writes to the `--output` directory it is given and nowhere else:

- `manifest.json`: the sealed run record (inputs and their hashes, versions, counts, the quality
  verdict with metric extrema and failed-set hashes, per-stage `perf`);
- the mesh record: `row-mesh.json` with `points.npy` and `cells.npy` for a row, the section record
  for a 2-D section, `machine.json` for a machine;
- `quality.json`, and `refusal.json` when the spec is refused;
- with `--write-formats`, the native formats: `constant/polyMesh`, `mesh.su2` with `config.cfg`,
  `mesh.cgns`;
- with `--native`, the solver transcripts; with `--bulk-evidence`, every failed or noted set as
  `set-<name>.npy`.

The record schemas are in [`schemas/`](schemas). `view` writes `view.glb`, `view.html` and
`view.json`. `just bench` writes its runs under `OPENGRID_BENCH_OUTPUT_ROOT` (default:
`bench-runs/` in the Cargo target directory); accepted rates live in
[`bench/baseline.json`](bench/baseline.json) ([ARCHITECTURE §6.10](ARCHITECTURE.md#610-performance-telemetry)).

## Limits

- OpenGrid meshes annular and cascade blade rows only: one topology (`OH`: an O-ring around each
  blade in a pitch-periodic passage), tip and hub clearance gaps, multirow machines joined by
  interface patch pairs. It does not mesh arbitrary bodies, cavities, volutes or fillet surfaces
  (a declared fillet radius is a clearance the wall layers must hold, not meshed geometry).
- Wall-resolved boundary layers cannot pass the OpenFOAM cell-determinant check; under `openfoam`
  `predict` refuses such a spec and reports the smallest feasible first layer.
- Pitch-changing machines (one passage per row with unequal pitches) are SU2 mixing-plane meshes
  only; the pinned OpenFOAM image has no mixing plane. Rows are joined by patch pairs, never a
  conformal common lattice.
- Native checks of the largest meshes need a large container: about 1.8 GiB per million cells for
  the SU2 dry run and 1.2 GiB for `checkMesh` (the runner sizes the container from the cell count).
- Stage 35 blade-tip temperatures computed on OpenGrid meshes are not qualified. That and the other
  open solver-side items are listed in opencad's
  [Future CFD campaign](../ARCHITECTURE.md#future-cfd-campaign).

## Layout

| Path | Contents |
|---|---|
| `crates/opengrid-geom` | Curves, blade surfaces, stream surfaces, the sealed authorities (`BladeRowSpec`, `SyntheticCascade`, `PlanarLoop`) |
| `crates/opengrid-topo` | `MachineSpec` and machine kinds |
| `crates/opengrid-grid` | Spacing laws, TFI, the elliptic solver, the `OH` template, row stacking, clearance gaps, machines |
| `crates/opengrid-quality` | Solver-exact OpenFOAM rows, SU2 element checks, QT-6 fidelity, AMI coverage, profiles |
| `crates/opengrid-io` | OpenFOAM, SU2 and CGNS writers and readers, manifest, semantic hashing, `perf` telemetry |
| `crates/opengrid-py` | The PyO3 extension |
| `crates/opengrid-cli` | The `opengrid` command, native oracle runner, development sets, bench, viewer |
| `python/opengrid/` | The binding, the OCP CAD extractor (`cad`), opencad's row intake (`intake`) and the opt-in SU2 tip refinement |
| `schemas/` | JSON schemas generated from the Rust types |
| `cases/` | Public geometry authorities, mesh specs and development-set definitions |
| `bench/` | Bench fixture suites, accepted baselines, the synthetic-cascade flow preflight |
| `tests/` | pytest suites and golden fixtures ([provenance](tests/fixtures/SOURCES.md)) |
| `ARCHITECTURE.md` | Design, algorithms, Python API and CLI reference |

Licence: Apache-2.0 ([`LICENSE`](LICENSE); the same file sits at the opencad root). The host
repository's rules ([`../AGENTS.md`](../AGENTS.md)) apply: agents make no commits or pushes,
`truth/` is scorer-only, and `src/opencad` is not edited while a pipeline segment runs.
