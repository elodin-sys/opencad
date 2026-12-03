# How long a BabyJet design iteration took

BabyJet‑T1 has two unusually detailed timing records. On November 5–6, 2026, the team went from approval to its first inspected CAD and 3D flow result in **about 16 h 59 m**. Once CAD authoring started, that same result took **3 h 39 m**. On November 24–25, using the existing parts, the team spent **26 h 29 m 58 s** getting a more demanding three-grid simulation through all 14 internal checks. Those runs answer different engineering questions. The repository still lacks a repeatable time for changing one dimension under fixed requirements and obtaining fresh, comparable flow results. [Original campaign](babyjet-turbine-retrospective.md) · [November contract changes](../designs/babyjet-t1/assembly.yaml) · [14-check verdict](../results/build123d/babyjet-t1/gate_feedback.json)

![Two timelines on the same elapsed-hour scale, from approval to the first inspected result in November and from a later analysis amendment to all 14 checks passing.](babyjet-wall-time.svg)

[Open the timing chart](babyjet-wall-time.svg) · [Download the timing data as CSV](babyjet-iteration-timings.csv)

The chart and CSV include the measured intervals in a fresh checkout. Links under `results/` open the original evidence in a workspace that retains the run.

## From approval to the first inspected result

These intervals count time an engineer would wait, including failed attempts and stalls. Times are Pacific. The original campaign reconstruction rounds milestones to minutes. The CAD telemetry and the viewer server provide more precise endpoints inside that timeline. [Campaign timeline and timestamp limitations](babyjet-turbine-retrospective.md#3-timeline-at-a-glance) · [Viewer server log](../results/_logs/babyjet-t1-flow-viewer-server.log)

| Step | Pacific, Nov 5–6 | Wall time | Work and technology |
| --- | --- | ---: | --- |
| Prepare the design and analysis | 10:01–10:49 | 48 m | Prepare the design inputs and OpenFOAM tooling. |
| Wait on a screenshot | 10:49–17:56 | 7 h 07 m | A hung browser call held up the orchestrator. |
| Screen the blade sections | 17:56–20:03 | 2 h 07 m | SU2 ran two-dimensional flow checks before the team built the assembly. The results were inconclusive. |
| Try an unsteady screen | 20:03–23:20 | 3 h 17 m | The team worked on the SU2 run and its launch scripts. The machine proceeded with this question open. |
| Draft, build and check the machine | 23:20–00:48 | 1 h 28 m | CAD workers, build123d, OpenCascade, STEP, assembly and motion checks. |
| Compute and inspect the first 3D flow result | 00:48–03:00 | 2 h 12 m | Local OpenFOAM, troubleshooting, report generation and a VTK-based 3D viewer. |
| **Approval to first inspected result** | **10:01–03:00** | **16 h 59 m** | **An engineer could inspect both the model and the computed flow.** |

The first mesh-sensitivity package, which checks how the answer changes with smaller mesh cells, took **another 2 h 43 m**, or **19 h 42 m from approval**. The estimated uncertainty in power still exceeded the study's threshold. The broader campaign ran to about **81 h 47 m** before the first worker was stopped. That included **36.1 h** developing a structured mesher without producing an accepted mesh during that effort. The recorded planning session began **4 h 24 m before approval**. [Initial mesh study](babyjet-turbine-retrospective.md#e8-mesh-quality-repair-and-gci-ladders-fri-03000543-partial) · [Full campaign accounting](babyjet-turbine-retrospective.md#6-where-the-82-hours-went)

### Inside the 1 h 28 m CAD build

The first draft began at **23:21:17** and the CAD report finished at **00:48:57**, exactly **1 h 27 m 40 s** between the recorded endpoints. The table follows elapsed time through parallel work. An assembly can continue only after the last required part is ready. [Original draft log](../results/_logs/babyjet-t1-initialize-draft.log) · [Blockout log](../results/_logs/babyjet-t1-initialize-blockout.log) · [Detailed build log](../results/_logs/babyjet-t1-create-cad.log) · [Campaign telemetry, records 6819–6887](../results/build123d/_campaign/telemetry.jsonl)

| Step | Elapsed | What was happening |
| --- | ---: | --- |
| Draft the assembly contract | 11 m 57 s | A CAD worker turned the requirements into an assembly specification. |
| Draft the three part contracts | 21 m 23 s | Inlet **7 m 34 s**, rotor **7 m 52 s**, exit support **5 m 57 s**. These drafts ran in sequence. |
| Hand off to rough modeling | 44 s | Time between stages. |
| Build, measure and view the rough models | 7 m 28 s | Three build123d part jobs ran in parallel. |
| Hand off to detailed modeling | 35 s | Time between stages. |
| Author, export and check the detailed parts | 39 m 29 s | Parallel jobs. Exit support finished in **7 m 44 s**, rotor in **15 m 04 s**, inlet in **39 m 29 s**. |
| Place the parts | 3 m 42 s | Assembly worker and build123d. |
| Verify the exported assembly | 30 s | OpenCascade checked the assembled solids. |
| Check motion | 1 m 14 s | The assembly evaluator exercised the moving parts. |
| Extract the fluid domain | 23 s | Compute the volume occupied by the air. |
| Evaluate motion outputs and gates | 1 s | External CFD had yet to be added to this build. |
| Write the CAD report and finish | 14 s | Handoff, reporting and remaining overhead. |
| **Total** | **1 h 27 m 40 s** | **Draft through the first CAD report.** |

The inlet explains where detailed CAD time went. Its worker spent **6 m 02 s** dividing the model into pieces, **4 m 10 s** revising that division, **13 m 21 s** authoring a module and **9 m 28 s** integrating it. Its other measured steps were a **31 s** module check, **34 s** verification, **0.25 s** export stage, **1 m 11 s** inspection, **2 m 22 s** editability check and **14 s** finalization, with gates below timer precision. Roughly **1 m 36 s** of the inlet's elapsed time falls between those timers. This is where faster authoring or a more targeted part correction would have mattered. [Worker and stage events](../results/build123d/_campaign/telemetry.jsonl) · [Original inlet work orders and retries](../results/_logs/babyjet-t1-create-cad.log)

### Inside the first 2 h 12 m of assembled CFD

This was local, three-dimensional flow simulation. OpenFOAM v2412 used `blockMesh`, parallel `snappyHexMesh` and `checkMesh` to build and check the grid. Eight MPI processes ran the steady `simpleFoam` solver in an Apple container. VTK traced the flow lines and an HTML viewer displayed the GLB. SU2 belonged to the earlier section screens. [Original CFD settings](../results/_spikes/babyjet-turbine-plan/phase6-cfd-contract-amendment.md) · [Campaign action log](../results/_spikes/babyjet-retrospective/evidence/main-compact.txt)

| Milestone reached | Pacific, Nov 6 | Time since previous milestone |
| --- | ---: | ---: |
| CAD report ready | 00:48:57 | Start |
| Review CAD, add CFD to the contract, refresh the air domain and dry-run the case | 01:01:24 | 12 m 27 s |
| Admit the exploratory mesh after fixing the adapter's boundary check and recording five flagged faces | 01:06:50 | 5 m 26 s |
| Get a usable short diagnostic run after failed starts, fixes and diagnostic cases | 02:21:07 | **1 h 14 m 17 s** |
| Finish the first 2.98-million-cell flow field | 02:32:59 | 11 m 52 s |
| Extend the solution from its checkpoint | 02:41:24 | 8 m 25 s |
| Adopt the fields, check gates and package the report | 02:47:55 | 6 m 31 s |
| Inspect the corrected viewer after fixing missing and incorrectly traced streamlines | 03:00:39 | 12 m 44 s |
| **CAD report to corrected viewer** | | **2 h 11 m 42 s** |

The middle timestamps use the original command logs' final writes as milestone proxies. They include investigation, launches and gaps. The first full-field command itself occupied about **11 m 08 s**, and its checkpoint extension about **7 m 57 s**. The viewer server logged the first version at **02:49:05** and the corrected version at **03:00:39**. [Mesh admission record](../results/_logs/babyjet-t1-cfd-mesh-only-3.log) · [Diagnostic record](babyjet-turbine-retrospective.md#e7-cfd-smoke-3d-solve-and-flow-viewer-fri-00480300-pass-after-diagnosis) · [First field](../results/_logs/babyjet-t1-cfd-nominal-level1.log) · [Checkpoint extension](../results/_logs/babyjet-t1-cfd-nominal-level1-1200.log) · [Viewer requests](../results/_logs/babyjet-t1-flow-viewer-server.log)

## From existing CAD to the 14/14 result

On November 24 the team requested a steady simulation around the **whole circumference** on three successively finer grids. The amendment preserved every part and its design intent. The second amendment changed the number of parallel solver processes. The complete window ran from **01:52:39 Pacific on November 24 to 04:22:37 on November 25**. [Assembly amendment history](../designs/babyjet-t1/assembly.yaml) · [T1 attempt and stage telemetry](../results/build123d/babyjet-t1/telemetry.jsonl)

| Consecutive interval | Wall time | What happened |
| --- | ---: | --- |
| First amendment issued through interruption | 16 h 55 m 10 s | Includes **16 h 49 m 50 s** in simulation. The coarse grid finished. Two finer grids were still running with eight parallel processes each. |
| Between attempts | 2 m 30 s | Restart with a change to the number of solver processes. |
| Second attempt through its report | 9 h 05 m 38 s | Includes **9 h 00 m 25 s** in simulation. The solver completed the finest case, but the remote watchdog marked the run as timed out. Reported **13/14**. |
| Between the report and recovery | 19 m 21 s | Elapsed time before the recovery command. |
| Recover, recheck and write the passing report | 7 m 19 s | Re-read completed fields, evaluate the grid study and package **14/14**. |
| **First amendment to passing report** | **26 h 29 m 58 s** | **Includes the interrupted work, both gaps and recovery.** |

The three `simulate` calls together occupied **25 h 55 m**, or **97.8% of the elapsed campaign**. That includes launching jobs, waiting on them and recovering results. A dash below means that the command started further downstream or ended before that stage. The last row includes dispatch, transitions, packaging and rounding. The two completed commands' own timers read **9 h 05 m 38.7 s** and **7 m 18.5 s**. The timeline above uses whole-second event boundaries so it adds to the observed calendar total. [Attempt events](../results/build123d/babyjet-t1/telemetry.jsonl) · [Recovery verdict](../results/_logs/babyjet-t1-ds4-amend-2-recover.log)

| Stage | First attempt | Second attempt | Recovery |
| --- | ---: | ---: | ---: |
| Amend assembly contract, worker turn | 1 m 53 s | 1 m 10 s | — |
| Reassemble existing parts, worker turn | 1 m 48 s | 1 m 29 s | — |
| Verify assembly | 32.45 s | 28.14 s | 29.67 s |
| Check motion | 32.77 s | 27.54 s | 27.74 s |
| Extract fluid domain | 24.37 s | 21.61 s | 21.46 s |
| Simulate / read solver results | 16 h 49 m 50 s | 9 h 00 m 25 s | 4 m 47.74 s |
| Evaluate gates | — | <0.01 s | <0.01 s |
| Other elapsed time | ~9 s | ~1 m 18 s | ~1 m 12 s |

The final report displays **4.03 s** for the local diagnostic and **283.69 s** for the full-annulus study. OpenCAD times each call to the solver adapter. During recovery, that call found results that had already been computed. The short recovery time is available to someone re-evaluating matching fields. A changed shape needs a new mesh and flow solution wherever it changes the solver inputs. The final grid study resolved torque, power and mass flow numerically. The handoff still lacks a matching scored OpenFOAM reference for the physical accuracy of those quantities. [Report](../results/build123d/babyjet-t1/report.md) · [Adapter timer](../src/opencad/assembly/simulate.py) · [Mesh and solve reuse](../src/opencad/sim/openfoam.py) · [Validation handoff](../results/build123d/babyjet-t1/handoff/validation.json)

### What the cloud computers spent time doing

The Rust OpenGrid engine generated meshes locally on an Apple M2 Ultra. OpenCAD sent the cases to the November Azure runner over SSH/rsync. Docker ran OpenFOAM v2412, with MPI distributing work across the requested processes. The **solver** timer is OpenFOAM's elapsed `ClockTime`. The **container** includes the solver and case preparation inside Docker. The **cloud job** includes the container, VM setup, transfers and cleanup. Local mesher time covers the OpenGrid engine only. [OpenGrid milestone](../opengrid/MILESTONES.md#m8--benchtop-geometry-sliding-meshes-ds-4) · [Remote runner](../src/opencad/sim/remote.py)

| Retained run | Cells | MPI processes | Local mesher | Solver | Container | Cloud job |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Short smoke run | 9.71 M | 8 | 38 s | 13 m 57 s | 17 m 37 s | 47 m 09 s |
| Coarse grid | 9.71 M | 8 | 39 s | 11 h 09 m 51 s | 11 h 13 m 44 s | 11 h 22 m 23 s |
| Medium grid, restarted | 18.66 M | 176 | 1 m 01 s | 2 h 15 m 18 s | 2 h 23 m 30 s | 2 h 53 m 30 s |
| Fine grid, restarted | 36.28 M | 176 | 2 m 04 s | 5 h 16 m 30 s | 5 h 31 m 25 s | 6 h 00 m 31 s |

Read **across** a row to see how the clocks fit inside one another. The first attempt also ran the medium and fine grids concurrently before stopping them. Their partial work is already on the 26½-hour timeline and is absent from these four final-job rows. In the smoke row alone, VM provisioning occupied **23 m 47 s**. For the fine grid, the outer watchdog recorded exit 124 while the container recorded successful completion. Recovering the archived fields avoided another solve. [First attempt log](../results/_logs/babyjet-t1-ds4-amend-1.log) · [Per-grid evidence directories](../results/build123d/babyjet-t1/sim/annulus-mrf/) · [Fine-grid cloud record](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/remote.json) · [Fine-grid completion marker](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/remote-done.json)

### The same fine solver job on 368 cores

On November 27, OpenFOAM repeated **8,000 solver steps on the identical 36,282,556-cell mesh**, on a different Azure runner using all 368 cores. Geometry and mesh were already prepared. This measures the fine solver job within a design iteration. It excludes changing a part, rebuilding the assembly, regenerating the mesh and repeating the three-grid checks. [Original fine-grid result](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/result.json) · [New run assessment](../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-fine-validation/attempts/steady-window-b30qsqob/assessment.json)

| What was timed | November 25 original, 176 processes | November 27 repeat, 368 processes |
| --- | ---: | ---: |
| OpenFOAM solver | 5 h 16 m 30 s | **1 h 44 m 52 s** |
| Cloud job including setup, transfers and cleanup | 6 h 00 m 31 s | **2 h 25 m 47.8 s** |
| Estimated compute at the recorded regional rates | $51.91 | **$57.74** |

The cloud job saved **3 h 34 m 43 s** at an estimated **$6** more in compute. The original watchdog reported exit 124 and the team recovered its completed fields in a separate command. The repeat returned **code 0** through the normal workflow, and Azure confirmed cleanup. [Original watchdog record](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/remote.json) · [New controller return](../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-fine-validation/attempts/steady-window-b30qsqob/return-Allrun.json) · [Azure cleanup verification](../results/_spikes/opengrid/_recovery-review/hb368-rollout/operator/report-pair-final/full-foam-cleanup.json) · [Original regional rate](../results/_spikes/opengrid/_recovery-review/m9-takeover/retail-rates.json)

Peak container memory was **77.08 GiB**. An independent check found that the final five readings averaged within **0.04%** of the original for inlet flow, outlet flow and shaft torque. All 368 solver processes were active. [Independent timing, memory and flow comparison](../results/_spikes/opengrid/_recovery-review/hb368-rollout/foam-pilot-review/fine-8000-independent.json)

## What other machines tell us

| Recorded work | End-to-end wall | What the result buys |
| --- | ---: | --- |
| Planetary gear set, from draft to packaged handoff | **51 m 05 s** | Detailed CAD and motion, **10/10 internal gates**. Independent scoring passed about **21 s later**. No fluid solver was needed. [Attempt](../results/build123d/planetary-set/telemetry.jsonl) · [Independent score](../results/build123d/planetary-set/scorecard.json) |
| Water mixer, from new draft to first report | **1 h 36 m 54 s** | ~12 m assembly draft, ~11 m part drafts, ~35 m parallel part builds and checks, ~7 m assembly placement, ~16 s verification/motion/domains, **32 m 10 s** simulation. **12/14 gates**. [Attempts](../results/build123d/mixer-01/telemetry.jsonl) |
| Same mixer, add one genuinely new grid | **24 m 21 s** | ~4 m 10 s amendment, ~1 m 17 s placement and handoffs, ~9 s verification/motion/domains, **18 m 45 s** simulation, ~1 s gates/report. The run reused three grids and computed a fourth. The solver itself took **15 m 51 s**. **13/14 gates**. Pressure rise and torque remained unresolved. [Amendment](../designs/mixer-01/assembly.yaml) · [Fourth-grid solver log](../results/build123d/mixer-01/sim/cfd/design-level-0.421875/log.simpleFoam) · [Report](../results/build123d/mixer-01/report.md) |
| Original BabyJet ducted fan, existing CAD and extended flow study | **17 h 48 m 26 s** | **17 h 43 m 44 s (99.6%)** in OpenFOAM simulation. The study continued earlier solver work. It finished at **13/14**, with the finest-grid flow convergence check still open. [Attempt](../results/build123d/babyjet/telemetry.jsonl) · [Fan simulation milestone](../opengrid/MILESTONES.md#m8--benchtop-geometry-sliding-meshes-ds-4) |

I also checked machines with repeated simulations, including the FDA pump, fan-01, disc brake, Nottingham bearing, LS89, Rotor 37 and Stage 35. Their saved assembly and part telemetry showed no intervening component-authoring turn that could connect a physical redesign to a fresh performance result. Two close examples were a change to the fan's simulated test chamber and a peristaltic pump tube rebuilt for a CAD-backend comparison. This is the limit of the available timing evidence for a closed design loop. [Fan change history](../designs/fan-01/assembly.yaml) · [Pump comparison](../docs/bake-off-experiments.md)

A November 27 amendment to the existing **NASA Rotor 37** compressor took **35 m 42 s** from launch to the first observed SU2 iterations. Of that time, the motion check took **10 m 28 s**, the three OpenGrid meshes together took **1 m 05 s**, and **4 m 57 s** passed between the start of Azure provisioning and the first positive solver history. The draft order took **6 m 59 s** from issue to handback, including about **6 m 08 s** before the CAD worker started its CLI. This amendment changed simulation settings and reused the existing placement. The measurement ends on the first mesh, with the flow solution and checks still pending. [17-step timing breakdown and original clocks](../results/_spikes/opengrid/_recovery-review/m9-takeover/campaign-clocks/rotor37-amendment-through-first-iterations.md)

## What to improve first

1. **Catch an expensive misconfiguration in the first few minutes.** Two T1 grids started with 8 MPI processes on the November Azure runner. The partial runs averaged **11.8 s** and **28.1 s** per solver step. On the same grids the completed 176-process runs averaged about **1.0 s** and **2.4 s** per step. Check the launched process count and report an early projected finish time. The roughly twelvefold difference describes these observed solver rates. A controlled repeat would measure the effect on total turnaround. [Rank-change record](../designs/babyjet-t1/assembly.yaml) · [Medium solve](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.8/log.simpleFoam) · [Fine solve](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/log.simpleFoam)
2. **Give the designer an early answer and a separate time to confidence.** A retained T1 local diagnostic took **2 m 41 s** for its smoke and **10 m 28 s** for its one-level run inside the container. These are compute times for existing cases. An interface could show a directional result as soon as it is ready and then show whether it holds on finer grids. Keep the full grid study for decisions that depend on numerical uncertainty. [Smoke run](../results/build123d/babyjet-t1/sim/turbine-smoke-laminar/nominal-smoke/result.json) · [Single-level run](../results/build123d/babyjet-t1/sim/turbine-smoke-laminar/nominal-level-1-nozzlePassage1-rotorPassage1/result.json)
3. **Bound stalled work and recognize finished work.** The browser stall consumed **42%** of the time to the first demo. The final cloud result survived a watchdog timeout. Put timeouts on nonessential viewer calls, allow independent work to continue, and check solver completion markers and saved fields before relaunching an expensive job. [Campaign stall](babyjet-turbine-retrospective.md#3-timeline-at-a-glance) · [Fine-grid completion marker](../results/build123d/babyjet-t1/sim/annulus-mrf/nominal-level-0.64/remote-done.json)
4. **Measure a real change under fixed requirements.** Pick one existing part dimension, keep the requirements, solver settings and hardware fixed, and time a baseline build, an identical-input replay and the changed design. Give the change one ID from the written request through the part correction, fresh STEP, mesh, solve, handoff and review. Record which artifacts were reused, which jobs overlapped, queue and transfer time, time to the first directional answer, and time to the final uncertainty check. Repeat enough times to report a median and a range. This would establish the turnaround a designer can actually plan around. [Part correction](../src/opencad/stages/correct.py) · [Parallel part builds](../src/opencad/assembly/parts.py) · [Telemetry implementation](../src/opencad/telemetry.py)

## Reading the measurements

An **attempt** includes workers, stages and handoff. Worker and solver timers sit inside that attempt. In the [CSV](babyjet-iteration-timings.csv), select one `series` and add only its `additive interval` rows. Timestamps are UTC, and `wall_s` is elapsed seconds. Rows marked as nested measurements sit inside other clocks. A blank timestamp means the record supplied no such boundary. The chart and CSV cover the original November campaigns. The separate November 27 fine-grid comparison links to its measured results above. The export preserves selected timings because many raw logs and fields live only in the generated `results/` directories of this checkout. The retrospective, design amendments and OpenGrid milestones are durable references.

For the latest attempt on a machine, `python -m opencad telemetry timeline <machine> --backend build123d` shows stage and worker activity. For a multi-command iteration like T1, use the first request and final handoff timestamps across all attempts, including gaps and retries. These historical runs used different workloads and hardware. A typical elapsed time will require repeated measurements of the same design change. [Telemetry commands](../src/opencad/cli.py) · [Elapsed-time accounting](../src/opencad/telemetry.py)
