# Turbomachinery Validation Campaign — Design and Verification Summary

This document summarizes the engineering design, numerical fixes, cloud infrastructure, and benchmark verification outcomes of OpenCAD's turbomachinery CFD validation campaign (completed December 2026). It replaces the earlier root `TODO.md` work log and serves as the baseline reference for downstream turbomachinery design campaigns.

For live, auto-generated per-case verdicts see [docs/validation-envelope.md](validation-envelope.md); for the architectural contract and ongoing campaign roadmap see [ARCHITECTURE.md § Future CFD campaign](../ARCHITECTURE.md#future-cfd-campaign).

---

## 1. Campaign Scope and Status

OpenCAD's turbomachinery CFD stack connects contract-first CAD geometry (`build123d`) to structured multi-block meshing ([OpenGrid](../opengrid/ARCHITECTURE.md)), compressible RANS ([SU2 `8.5.0-oc1`](../docker/su2/patches/8.5.0-oc1/README.md)), incompressible RANS ([OpenFOAM](../src/opencad/sim/openfoam.py)), independent GPU cross-checks (Ventus), managed Azure HPC execution ([azure-cfd.md](../cfd/azure-cfd.md)), and sequestered uncertainty-bounded scoring ([calibration log](../truth/calibration-log.yaml)).

The validation campaign spanned seven rotating and cascade turbomachinery benchmarks across subsonic, transonic, low-Reynolds, single-row, and two-row mixing-plane regimes:

| Benchmark | Physics / Regime | Solver & Profile | Status (Dec 2026) | Record |
|---|---|---|---|---|
| **NASA Stage 35** | Transonic 2-row axial compressor stage (36 rotor / 46 stator, mixing plane) | SU2 `8.5.0-oc1` + patch `0010` | **8/8 geometry PASS; 3/3 scored development CFD PASS** (`massFlowChoke`, `temperatureRatioPeak`, `efficiencyPeak`); `pressureRatioPeak` slightly oscillatory; steady-RANS `nearstall` limit quantified across all 3 grids | [Scorecard](../truth/cases/stage-35/scorecards/supplied-cad@build123d-latest.json) |
| **NASA Rotor 37** | Isolated transonic axial compressor rotor | SU2 `8.5.0-oc1` | **6/6 geometry PASS**; `massFlowChoke`, `temperatureRatioPeak`, `efficiencyStall` PASS; zero-regression confirmed on rebuilt `8.5.0-oc1` | [Scorecard](../truth/cases/rotor-37/scorecards/supplied-cad@build123d-latest.json) |
| **VKI LS-89** | High-pressure transonic turbine nozzle cascade (`MUR43/47/129/235`) | SU2 `8.5.0-oc1` (+ Ventus cross-check) | **2/2 geometry PASS**; `VAN_ALBADA_EDGE` 3-level heat ladder resolves (`GCI = 1.49%`); bit-for-bit patch `0010` parity; Ventus matches to `0.0006` Mach | [Scorecard](../truth/cases/ls-89/scorecards/supplied-cad@build123d-latest.json) |
| **VKI SPLEEN C1** | Low-Re high-speed LPT cascade (`Re = 70k–120k`, `M = 0.70–0.95`) | SU2 `8.5.0-oc1` | **2/2 geometry PASS; 3/4 total pressure ratio PASS** (`z = 0.98–1.75`); subsonic exit angle PASS (`z = 0.06`); LE datum offset (`+0.66 mm`) & AVDR bias isolated | [Scorecard](../truth/cases/spleen-c1/scorecards/supplied-cad@build123d-latest.json) |
| **BabyJet-T1** | Cold-air axial turbine stage (CAD + motion + sealed air volume + CFD) | OpenFOAM + OpenGrid | **14/14 assembly gates PASS**; torque, power, and mass flow resolved across 3 OpenGrid meshes | [Validation basis](../results/build123d/babyjet-t1/handoff/validation.json) |
| **FDA Blood Pump** | Centrifugal rotor-volute pump (6 operating points) | OpenFOAM + cfMesh | **2/2 geometry PASS; 5/5 scored operating points PASS** (`C1, C2, C3, C4, C6` within uncertainty; `C5` ladder GCI 8.2 %, unresolved) | [Scorecard](../truth/cases/fda-pump/scorecards/supplied-cad@build123d-latest.json) |
| **FAN-01** | Ducted axial fan (3 flow rates) | OpenFOAM + cfMesh (rig domain; OpenGrid limit: uncovered rows, κ < 1) | **2/2 geometry PASS**; cfMesh rig-domain ladder **unresolved** at the development point q1403 in both attempts (Dec 2026: Δp_ts GCI 3.2 % resolved / torque divergent; then torque GCI 4.3 % resolved / Δp_ts divergent), so the held-out flows were not run; latest scorecard is still the 4 Dec snappyHexMesh one (FAIL) | [Scorecard](../truth/cases/fan-01/scorecards/supplied-cad@build123d-latest.json) |

All blocking meshing, solver-stability, and cloud-scaling issues for rotating turbomachinery rows are closed. Every benchmark carries explicit uncertainty bounds and documented physical or model-form limitations rather than hidden tuning.

---

## 2. System Design and Key Engineering Decisions

### 2.1 Structured O-H Meshing and Quality Gates (`OpenGrid`)

OpenGrid generates block-structured O-H blade-passage and butterfly tip-clearance meshes directly from design-contract geometry and audits every exported mesh against its target solver's own acceptance checks (literal OpenFOAM `checkMesh`, SU2 element checks, and solver dry run; [OpenGrid §5.3](../opengrid/ARCHITECTURE.md#53-quality-gates)).

**Replacing the unmeasured 150° corner-angle gate.** Earlier in the campaign, a `MOVING_WALL_CORNER_ANGLE_LIMIT_DEG = 150°` hard gate ([wall.rs](../opengrid/crates/opengrid-quality/src/wall.rs), [profile.rs](../opengrid/crates/opengrid-quality/src/profile.rs)) blocked every rotating machine that already solved cleanly:

| Machine (solver) | Largest corner on a moving wall (factor 1) | `moving_wall_short_edge` | Prior solve status |
|---|---:|---:|---|
| Rotor 37 (SU2) | tip cap `161.5°`, hub `157.1°` | `0.309` | Scored 3-level study solved cleanly |
| BabyJet (OpenFOAM) | tip cap `165.4°` | `0.281` | Solved cleanly |
| BabyJet-T1 (OpenFOAM) | tip cap `156.4°` | `0.459` | Torque, power, mass flow resolved |
| Stage 35 rotor, 2 µm (SU2) | tip cap `173.1°`, hub `174.9°` | `0.0340` | Cold tip on unpatched SU2 & Ventus |
| Stage 35 rotor, 3 µm (SU2) | tip cap `172°–173°` | `0.0402` | Passes hard gate; clean solve with patch `0010` |

Controlled GPU (Ventus) and OpenFOAM A/B runs on 4 December 2026 proved that face corner angle did not drive the cold-tip failure: Rotor 37 variants with `173°` faces ran cleanly, whereas Stage 35's sharp 2 µm tip leading-edge cell (`0.52 µm` shortest edge vs `2.1 µm` first-cell height, near-edge ratio `ρ = 0.044`) diverged in both node-centred solvers (SU2 and Ventus) while staying above `250 K` in cell-centred OpenFOAM.

Accordingly (4–5 December 2026):
- Moving-wall interior corner angle is now **reported only** in both `su2` and `openfoam` profiles.
- The `su2` hard gate is **`moving_wall_short_edge >= 0.037`** (`MOVING_WALL_SHORT_EDGE_RATIO_MIN`, minimum over moving-wall first cells of shortest edge / as-built wall-normal height; reported only under `openfoam`).
- A follow-up flow check (5 December) showed that at a `2 µm` first layer, pushing `near_edge_first_factor` to `4.0` (`0.0397`) still went cold at `20%` speed in unpatched Ventus while the `3 µm` mesh (`0.0402`) stayed warm — confirming that `moving_wall_short_edge >= 0.037` acts as a practical screen tied to first-cell sizing rather than a standalone stability threshold.
- Every Rotor 37 (`1.0 / 0.8 / 0.64`), Stage 35 (`1.0 / 0.8 / 0.64` at `wall_um: 3.0`), BabyJet, and BabyJet-T1 mesh now passes all OpenGrid hard gates with zero failed checks.

### 2.2 Patched SU2 `8.5.0-oc1` and Patch `0010` (Moving-Wall Rothalpy Energy Consistency)

OpenCAD pins a 10-patch suite on SU2 v8.5.0 ([docker/su2/patches/8.5.0-oc1/README.md](../docker/su2/patches/8.5.0-oc1/README.md)), built for both local arm64 (`opencad/su2:8.5.0-oc1`) and Azure amd64 (`opencadhpc65eca3.azurecr.io/su2:8.5.0-oc1-amd64-v3@sha256:031787984d6ce5ac6726c3a422755271637961a2246b3a2eabebdde6b4ea890f`, pinned in [su2.py](../src/opencad/sim/su2.py) and [remote.py](../src/opencad/sim/remote.py)). Every opt-in feature is inert by default unless enabled in configuration.

**Root cause of the Stage 35 second-order cold tip.** Even after Stage 35's `3 µm` mesh passed the first-order rotation ramp above `155 K`, switching to second-order reconstruction at step 0 (`100 kPa`) immediately produced a steady **`84.3 K / 753.7 K` spatial dipole** across three cells at the rotating adiabatic tip leading edge (`21` nodes `< 100 K`). Ventus reproduced the failure in 10 steps (`1,988` blade nodes `< 100 K`), confirming a shared node-centred moving-wall formulation defect.

Exact residual diagnostics isolated two interacting defects in SU2's `CNSSolver::BC_HeatFlux_Wall_Generic`:
1. **Spurious discarded wall work in the absolute energy equation:** SU2 strongly zeros the wall momentum residual (`LinSysRes(1..3) = 0`) to enforce `u = u_grid`, discarding the nonzero half-cell momentum balance `R_mom`, while retaining the unadjusted absolute total-energy residual `R_E = R_roth + u_grid · R_mom = 0`. At `|u_grid| = 451 m/s` on a `1.5 µm` wall half-cell, the discarded `u_grid · R_mom` injects **`±5–9 mW`** of unphysical work directly into the node, driving adjacent nodes to `84 K` and `754 K`.
2. **Uncoupled implicit no-slip row:** Stock `DeleteValsRowi` fixes `Δ(ρu) = 0` rather than the coupled no-slip relation `Δ(ρu) - u_grid Δρ = 0`, introducing transient slip whenever wall density changes. A follow-up fine-mesh KDTree warm-start pilot also caught and removed a 4-line double-correction in `LinSysRes(1..3)` (SU2's `CVariable::AddSolution` already bases updates on `Solution_Old = ρ u_grid`, so keeping `LinSysRes(1..3) = 0` with the coupled Jacobian row gives exact `V_rel = 0.000e+00 m/s` in one iteration).

**Fix and verification ([0010-moving-wall-rothalpy-energy.patch](../docker/su2/patches/8.5.0-oc1/0010-moving-wall-rothalpy-energy.patch)).** In SU2 C++, `MOVING_WALL_ROTHALPY_ENERGY` remains opt-in (default `NO`) to preserve stock-SU2 reproducibility and avoid non-rigid moving walls; in OpenCAD's `su2` adapter ([su2.py](../src/opencad/sim/su2.py)), `moving_wall_rothalpy_energy` **defaults to `true` on rotating passages (`rotor`, `stage`)** and `false` on stationary cascades (set `moving_wall_rothalpy_energy: false` to reproduce stock SU2 8.5.0 or use an unpatched image; Stage 35 also records it explicitly in [designs/stage-35/assembly.yaml](../designs/stage-35/assembly.yaml), attempt 308):
- Eliminates `u_grid · R_mom` from row `E` of both `LinSysRes` and `Jacobian` on rotating adiabatic walls, reducing the wall energy equation to true rothalpy conservation.
- Couples the implicit moving-wall no-slip Jacobian row `Δ(ρu) = u_grid Δρ` with `LinSysRes(1..3) = 0`.
- **Verified at unmodified `CFL = 100`, second order, across all three Stage 35 levels:**
  - `level-1` (`3.58M` cells): rotor `202.7–441.1 K` (`0 < 150 K`, `0 > 450 K`), mass flow and PR within `0.016%` of baseline.
  - `level-0.8` (`6.84M` cells): rotor `196.0–423.2 K`, `blade1 max V_rel = 0.000e+00 m/s`, `0 < 150 K`, `0 > 450 K`, peak RAM `64.5 GB` (96 ranks) / `79.7 GB` (192 ranks).
  - `level-0.64` (`13.55M` cells): rotor `194.7–440.4 K`, `0 < 150 K`, `0 > 450 K`, peak RAM `117.3 GB` (96 ranks) / `140.0 GB` (192 ranks).
- **Stationary-wall zero-impact check:** LS-89 `MUR43` `level-1` is bit-for-bit identical (`0.000e+00` Mach RMS) with the flag both off and on.

### 2.3 Parallel Multi-Region Cloud Orchestration (`azure:auto`)

Large multi-row, multi-level studies run on Azure `Standard_HB368rs_v5` VMs (368 EPYC cores each) orchestrated by [src/opencad/sim/azure_cfd.py](../src/opencad/sim/azure_cfd.py), [src/opencad/sim/remote.py](../src/opencad/sim/remote.py), and [src/opencad/sim/su2.py](../src/opencad/sim/su2.py) (see [cfd/azure-cfd.md](../cfd/azure-cfd.md)):

- **`/dev/shm` MPI backing fix (77× speedup):** Restricted disk-backed `LOCAL_SHM` to Apple's local `container` runtime rather than all non-remote specs, restoring RAM-backed `/dev/shm` shared memory inside `azure-guest` plus `OMP_NUM_THREADS=1`. At 368 MPI ranks on `HB368rs_v5`, Stage 35 iteration time dropped from `50 s/iter` to **`0.54–0.56 s/iter`**.
- **Multi-region VM fan-out (`OPENCAD_REMOTE=azure:auto`):** Automatically distributes multi-level and multi-case sweeps (`azure_parallel="auto"|"cases"|"levels"`) across all four approved 368-core nodes in `eastus` and `southcentralus` (1,472 concurrent cores) and merges per-level receipts locally into exact three-level GCI results (`merge_su2_results()`).
- **Choked-target guard & positive pressure floor:** `drive.py` detects `target_above_choke` when a requested mass flow cannot be reached as back pressure drops, and clamps back pressure at `p_floor = max(1000 Pa, 0.25 * p_start)` — eliminating multi-hour vacuum marches into negative outlet pressure.
- **Fail-fast abort & safe teardown:** Sweep-wide `abort_on_failure`, an external `OPENCAD_ABORT_FILE` kill-switch, and idempotent `SIGTERM` cleanup prevent orphaned VMs or wasted run hours.

### 2.4 Uncertainty-Aware Scoring and Resolution Policy

Owner decisions on 3–4 December 2026 formalized an engineering-grade verification policy recorded in [ARCHITECTURE.md](../ARCHITECTURE.md) and [truth/calibration-log.yaml](../truth/calibration-log.yaml):
- **Explicit input & measurement uncertainty:** Every scored observable combines experimental measurement uncertainty (`u_meas_model`), operating-point input uncertainty (`u_input_model` propagated via measured speedline slopes `dY/dm` from stated mass-flow tolerances such as NASA TP-1338 `±0.3 kg/s`), and numerical discretization uncertainty (3-level GCI).
- **Stagnation-safe series resolution ([series_resolution.py](../src/opencad/sim/series_resolution.py)):** Blade-profile stations and adjacent intervals pass resolution when the two finest mesh levels agree within `max(refinement_tolerance * |fine|, floor)` (with `floor = 0.005` for `isentropic_mach` so zero-Mach stagnation points are not rejected by relative-percentage singularities), while still reporting strict per-station Richardson GCI diagnostics.

---

## 3. Benchmark Verification Results

### 3.1 NASA Stage 35 (Transonic Two-Row Compressor Stage)

Assembly revision 6 ([designs/stage-35/assembly.yaml](../designs/stage-35/assembly.yaml), calibration-log attempts 307–310): `wall_um: 3.0`, NASA rounded LE (`edge_elements_csv` retained because removing it fails `moving_wall_short_edge` at `level-0.8`), `moving_wall_rothalpy_energy: true`, `mixing_plane_relax: 1.0 / 1.0` (chosen over `0.6 / 0.25` to keep mixing-plane mass/momentum conservation tight), `settle_stop: '{"drop": 2.5}'`, and `peak.massFlowKgs: 20.44` (`98.5%` of computed choke `20.75 kg/s`, matching [ARCHITECTURE.md](../ARCHITECTURE.md)'s stage design-flow convention).

**Wave A — Official 3-Level Development Split (`choke` + `peak` × `1.0 / 0.8 / 0.64`, 6/6 `ok`, 0 retries):**
Scored in [truth/cases/stage-35/scorecards/supplied-cad@build123d-latest.json](../truth/cases/stage-35/scorecards/supplied-cad@build123d-latest.json) and published in [docs/validation-envelope.md](validation-envelope.md).

- **Geometry:** **8/8 PASS** (`rotor`, `stator`, `hub_front`, `hub_mid`, `hub_rear`, `casing`, and flow-path checks).
- **Scored development CFD observables (`3 PASS, 0 FAIL, 1 unresolved`):**

| Observable | Level 1 (`3.58M`) | Level 0.8 (`6.84M`) | Level 0.64 (`13.55M`) | 3-Level GCI | NASA Reference | `z`-score | Verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| `massFlowChoke` (kg/s) | `20.732` | `20.748` | **`20.738`** | `0.42%` | `20.95 ± 0.15` | `1.22` | **PASS** |
| `temperatureRatioPeak` | `1.2193` | `1.2211` | **`1.2200`** | `0.74%` | `1.225` | `0.28` | **PASS** |
| `efficiencyPeak` | `83.77%` | `83.95%` | **`84.13%`** | `1.12%` | `84.50%` | `0.27` | **PASS** |
| `pressureRatioPeak` | `1.8047` | `1.8145` | **`1.8119`** | `2.83%` | `1.842` | `0.38` | `unresolved` (oscillatory) |

- **Near-wall `y+` verification across the 3 µm ladder** (step-0 `100 kPa`, `CFL = 100`, 2nd order with patch `0010`):
  - `level-1` (`3.0 µm`): rotor median `1.97` (p95 `3.66`, tip median `2.44`, max `7.24`); stator median `2.01`.
  - `level-0.8` (`2.4 µm`): rotor median `1.50` (p95 `3.02`, max `6.32`); stator median `1.64`.
  - `level-0.64` (`1.92 µm`): rotor median `1.18` (p95 `2.48`, max `5.48`); stator median `1.30`.
  All three grids sit cleanly in the low-Re `k-ω` SST viscous-sublayer regime, and `efficiencyPeak` tracks NASA within `0.37` percentage points (`84.13%` vs `84.50%`).

**Wave B — Held-Out `nearstall` Steady-RANS Stall Limit Characterization (`3` levels on Azure `HB368rs_v5`):**
Independent 3-level near-stall marches consistently quantified the steady mixing-plane RANS stall boundary across all three grids (attempt 310):

| Grid Level | Cells | Last Stable Back Pressure | Last Stable Mass Flow | Stall Collapse `p_back` | Stable Stage `PR` | Stable Stage `Eff` |
|---|---:|---:|---:|---:|---:|---:|
| `level-1` | `3.58M` | `150.67 kPa` | `18.97 kg/s` | `150.77 kPa` | `1.845` | `79.80%` |
| `level-0.8` | `6.84M` | `151.92 kPa` | `19.00 kg/s` | `152.11 kPa` (collapsed to `1.11 kg/s` on 10k settle) | — | — |
| `level-0.64` | `13.55M` | `152.73 kPa` | `18.88 kg/s` | `153.73 kPa` | `1.852` | `81.84%` |

All three meshes stall cleanly at **`18.88–19.00 kg/s`**, approximately `+0.68 kg/s` (`+3.7%`) above NASA rig reading 3976 (`18.20 kg/s`). This matches published steady mixing-plane RANS stall-margin limits (unsteady full-annulus rotating-stall inception is outside steady single-passage mixing-plane physics) while gaining `+10–12 kPa` of stable back-pressure range over unpatched SU2 (`140–143 kPa`). Because `nearstall` does not reach the rig flow rate without stalling, the held-out `nearstall` rows remain `no-prediction` rather than tuned, leaving Stage 35's overall scorecard status `INCOMPLETE` with `3/3` scored development observables passing.

### 3.2 NASA Rotor 37 (Isolated Transonic Compressor Rotor)

- **Official 3-level scorecard** ([truth/cases/rotor-37/scorecards/supplied-cad@build123d-latest.json](../truth/cases/rotor-37/scorecards/supplied-cad@build123d-latest.json)): **6/6 geometry PASS**; **`massFlowChoke`** `20.775 kg/s` vs `20.880 kg/s` (`GCI = 0.05%`, `z = 0.70`, **PASS**); **`temperatureRatioPeak`** `1.2667` vs `1.2656` (`GCI = 1.14%`, `z = 0.07`, **PASS**); **`efficiencyStall`** `83.46%` vs `85.0%` (`GCI = 1.47%`, `z = 1.08`, **PASS**). Known RANS/adiabatic-wall gaps remain `efficiencyPeak` (`86.11%` vs `87.9%`, `z = 2.65`, mesh-resolved SST bias), oscillatory `pressureRatioPeak` (`2.062` vs `2.084`, `z = 0.28`, `unresolved`), and near-casing total temperature under adiabatic walls ([cfd/rotor37-casing-envelope.md](../cfd/rotor37-casing-envelope.md)).
- **Post-patch zero-regression recheck (5 December 2026, local `$0`):** Re-gated all three Rotor 37 OpenGrid v8 levels against `moving_wall_short_edge` (all pass) and re-ran `level-1` (`1.96M` cells) `choke` cold start on the rebuilt `opencad/su2:8.5.0-oc1` image (patch `0010` off by default). Settled cleanly via `settle_stop` at iteration `4,800` (`rms[Rho] = -10.97`, mass balance `0.0001%`, `min T = 174.54 K`, `0` retries) at **`20.7726 kg/s`** (`-0.066%` vs Nov 27 `level-1` `20.7863 kg/s`, `-0.012%` vs scored fine `20.7750 kg/s`).

### 3.3 VKI LS-89 (High-Pressure Transonic Turbine Cascade)

- **Official 3-level scorecard** ([truth/cases/ls-89/scorecards/supplied-cad@build123d-latest.json](../truth/cases/ls-89/scorecards/supplied-cad@build123d-latest.json)): **2/2 geometry PASS**. Using `VAN_ALBADA_EDGE` and the stagnation-safe series resolution rule (attempts 160–162), `MUR43` and `MUR47` blade isentropic Mach resolve (`GCI = 0.03%`) and `MUR235`/`MUR129` heat-transfer ladders reach `1.49%–1.56%` overall GCI (unresolved only on isolated stagnation/shock knots under fully turbulent SST).
- **Three-way solver agreement:** Ventus GPU reproduced SU2 on LS-89 `MUR43` to **`0.0006` Mach**, confirming that remaining discrepancies against the VKI taps reflect source/model-form limits (unpublished outlet-tap channel map and laminar-to-turbulent leading-edge transition) rather than OpenGrid or SU2 discretization error.
- **Patch `0010` parity:** Stationary-wall `MUR43` `level-1` matches baseline to `0.000e+00` Mach RMS.

### 3.4 VKI SPLEEN C1 (Low-Reynolds High-Speed LPT Cascade)

Completed locally across all 12 runs (`Re70M090`, `Re70M070`, `Re120M090`, `Re70M095` × `1.0 / 0.8 / 0.64`, `$0` cloud cost) and scored in [truth/cases/spleen-c1/scorecards/supplied-cad@build123d-latest.json](../truth/cases/spleen-c1/scorecards/supplied-cad@build123d-latest.json):
- **Geometry:** **2/2 PASS**.
- **Total pressure ratio (`3/4` PASS):** `Re70M070` `0.9867` vs `0.9887` (`z = 0.98`, **PASS**), `Re120M090` `0.9834` vs `0.9860` (`z = 1.23`, **PASS**), `Re70M090` `0.9809` vs `0.9846` (`z = 1.75`, **PASS**), and `Re70M095` `0.9790` vs `0.9844` (`z = 2.50`, `FAIL` — strongest shock/bubble interaction).
- **Exit flow angle:** Subsonic `Re70M070` **`53.10°` vs `53.08°` (`z = 0.06`, PASS)**; transonic cases read `+0.68°–0.91°` higher (`53.57°–53.82°` vs `52.89°–52.91°`), attributable to comparing endwall vs midspan `Ps6` and a 2D `AVDR = 1` passage against a finite-aspect-ratio wind tunnel.
- **Blade Mach datum finding:** Surface Mach profiles resolve to `GCI = 0.04%–0.38%` overall, with an identified **`+0.66 mm` leading-edge tap datum offset** relative to VKI's arc-length origin (aligning the origin drops blade Mach RMS error from `0.061` to `0.015`).

### 3.5 Incompressible Turbomachinery and Cross-Solver Checks

- **BabyJet-T1 ([designs/babyjet-t1/assembly.yaml](../designs/babyjet-t1/assembly.yaml)):** End-to-end CAD, motion, sealed air volume, and OpenFOAM RANS study passing **14/14 assembly gates** with torque, power, and mass flow numerically resolved across three OpenGrid meshes ([validation.json](../results/build123d/babyjet-t1/handoff/validation.json)).
- **FDA Blood Pump ([scorecard](../truth/cases/fda-pump/scorecards/supplied-cad@build123d-latest.json)):** **2/2 geometry PASS**; on cfMesh (Dec 2026) all 5 scored operating points (`C1, C2, C3, C4, C6`) pass within experimental uncertainty (`z = 0.12–0.76`); the development point `C5` is inside its band (`z = 0.12`) but its ladder `[0.7, 0.5, 0.35]` is unresolved (monotone, GCI 8.2 %, limited by 2–3 % iteration unsteadiness). The snappyHexMesh scorecard of 27 Sep passed 4 of 5 (`C3` failed at `z = 2.37`; C5 GCI 22 %).
- **Ventus GPU cross-verification:** Independent GPU solver reproduced SU2 to `0.0006` Mach on LS-89 and `0.2%` choke mass flow on Rotor 37 (matching the exact `171–172 K` Rotor 37 tip-LE temperature), and replicated Stage 35's pre-patch cold tip at both first and second order — proving the bug lay in shared node-centred moving-wall energy treatment rather than an isolated SU2 quirk.

---

## 4. Investigation Ledger — Closed Dead Ends (Do Not Repeat)

The Stage 35 moving-wall campaign tested and ruled out several hypotheses before isolating patch `0010`. Future campaigns should not repeat these trials:

| Approach Tried | Calibration Log / Evidence | Outcome & Reason Rejected |
|---|---|---|
| `moving_wall_corner_angle <= 150°` hard gate | Stage 35 attempt 298; Ventus A/B (4 Dec) | Blocked working Rotor 37 / BabyJet / BabyJet-T1 meshes; `173°` meshes solved cleanly once first-cell sizing and patch `0010` were fixed. Replaced by `moving_wall_short_edge` screen. |
| Local tip remeshing (`refine_tip_mesh`, nose fan, closed cap strip, edge swaps, point inset) | Stage 35 attempts 126–130, 210–293 | Delayed cold tip by only 2–15 updates or cooled faster (`61 K`) because face corner at the cold node remained unchanged and `u_grid · R_mom` wall work was untouched. |
| Leading/trailing-edge rounding alone (without patch `0010`) | Stage 35 attempts 298–303 | Rounded LE alone left cold-tip dipole unfixed; rounding TE folded root cells. Rounded LE (`edge_elements_csv`) is retained only to satisfy OpenGrid's `level-0.8` `moving_wall_short_edge` gate alongside `wall_um: 3.0` + patch `0010`. |
| Unpatched second-order solver tweaks (low rising CFL, 2,000 extra 1st-order updates, `LIMITER_ITER`, wall-work/backtracking tweaks) | Stage 35 attempts 37, 72–73, 178–195, 235–236, 252; 5 Dec step 1 | Only delayed dipole onset (`86 K` by update 200); `LIMITER_ITER` has no effect on `VAN_ALBADA_EDGE`. |
| Lowering `mixing_plane_relax` from `1.0 / 1.0` to `0.6 / 0.25` | Stage 35 attempt 309 | Raised standing mixing-plane interface defects to `0.32%` without preventing steady-RANS stall collapse on `nearstall`. Keep `1.0 / 1.0`. |
| Compressible multi-row OpenFOAM adapter | Deferred by owner (5 Dec 2026) | Deferred once SU2 patch `0010` cleared all three Stage 35 levels; Ventus GPU already provides independent compressible cross-verification. |

---

## 5. Qualified Operating Envelope and Playbook for Downstream Design

The turbomachinery stack is ready for automated single-row and multi-row aerodynamic design within the following verified envelope:

- **Validated & directly trustworthy:**
  - Structured O-H passage and tip-clearance meshing for cascades, isolated rotors, and multi-row axial stages across 3-level refinement ladders (`1.0 / 0.8 / 0.64`) with automated solver-level mesh auditing.
  - Choke mass flow (`≤ 0.5–1.0%` vs rig), stage/rotor total temperature ratio (`< 0.5%`), peak adiabatic efficiency (`~0.4` pts on Stage 35, `~1.8` pts SST bias on Rotor 37), low-Re cascade total pressure loss (`Re ≥ 70k`), and subsonic cascade turning (`< 0.1°`).
  - Rotating adiabatic wall energy stability at `CFL = 100` second order using SU2 `8.5.0-oc1` with `moving_wall_rothalpy_energy` enabled by default on `rotor` and `stage` passages (`y+ ~ 1–2` at `wall_um: 3.0`).
  - Parallel Azure `Standard_HB368rs_v5` dispatch (`OPENCAD_REMOTE=azure:auto`) with RAM-backed `/dev/shm`, choked-target early abort, and sweep-wide fail-fast protection.
- **Known limits to account for in design margins:**
  - **Steady mixing-plane stall margin:** Steady single-passage mixing-plane RANS stalls roughly `3–4%` higher in mass flow than physical surge on transonic stages (e.g., `18.88–19.00` vs `18.20 kg/s` on Stage 35). Treat steady-RANS stall margin as conservative and use unsteady/full-annulus methods if stall-inception margin is critical.
  - **Transonic peak pressure ratio oscillation:** Stage 35 and Rotor 37 peak pressure ratios show mild (`1–3%`) non-monotonic oscillation across `1.0 / 0.8 / 0.64` shock/tip-clearance meshes; track 3-level spread rather than a single coarse grid.
  - **Fully turbulent SST & adiabatic walls:** Leading-edge laminar heat transfer (LS-89), low-Re suction-side separation bubbles (SPLEEN C1), and near-casing heat soak (Rotor 37) require transition modeling or conjugate wall heat flux when those quantities drive the design.
  - **SU2 8.6:** Not yet qualified for multizone stages; remain on pinned `8.5.0-oc1`.

### Reusable Pinned Artifacts and Operational Guardrails

- **Local arm64 container:** `opencad/su2:8.5.0-oc1` (rebuilt with patches `0001..0010`, `SHA256SUMS` digest `83c9844c...`). Use `OPENCAD_LOCAL_CFD=1` for local cascade or coarse rotor runs.
- **Azure amd64 container (pinned in `su2.py` & `remote.py`):** `opencadhpc65eca3.azurecr.io/su2:8.5.0-oc1-amd64-v3@sha256:031787984d6ce5ac6726c3a422755271637961a2246b3a2eabebdde6b4ea890f`.
- **Cloud workspace archives (for fast recovery or diagnostics without recompiling):**
  - Prebuilt x86-64 `SU2_CFD` binary (`8.5.0-oc1`, `-march=x86-64-v3`): `workspace://team/opencad/stage35-su2-patch/bin/SU2_CFD`
  - Stage 35 patch `0010` level-1 & fine-pilot restarts: `workspace://team/opencad/stage35-su2-patch/` and `workspace://team/opencad/stage35-fine-pilots/`
  - Ventus GPU cross-check setups (LS-89, Rotor 37, Stage 35): `workspace://team/opencad/ventus-crosscheck/`
- **Operational checks on every new rotating-row bring-up:**
  - Inspect `min T`, `max T`, and `blade1 max V_rel` in both zones alongside residual drops and mixing-plane mass/enthalpy/momentum balance.
  - Never poll remote or background jobs with `pgrep -f` or shell `sleep` loops; use built-in job monitors and confirm VM teardown after every cloud sweep.
