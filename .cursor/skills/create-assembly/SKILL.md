---
name: create-assembly
description: Builds a whole machine with opencad, from sources to an animated, simulated, gated engineering package. It drafts an AssemblyContract and one part contract per design, runs every part through the part pipeline in parallel lanes, has a worker place the parts on their joints, then runs kinematics, fluid domains, simulations, gates and the report. Also drives machine truth cases (`truth run` on a machine manifest). Use when invoked as /create-assembly, or when a machine case or `python -m opencad assembly drive` needs driving.
---

# Create an assembly

`python -m opencad assembly drive <asm>` is one foreground process for the whole machine:
draft -> parts -> assemble -> verify -> kinematics -> domains -> simulate -> gates -> report.
It waits on every worker turn's `done` file and prints one numbered `EVENT#k {...}` line per hand-back
(its own turns and every part lane's), exactly like `/regress`. Your job is to dispatch the workers.

A new machine normally comes in through the two user-facing skills: `/initialize-cad` states `Goal: assembly`, stages the
sources and runs the checkpoint below (drafts plus every part's blockout), and `/create-cad designs/<asm>` runs the build from
the parts stage. This skill is the detailed reference for both, and the entry for machine truth cases (`--case`).

Each part design `<asm>-<leaf>` lives under its assembly: `designs/<asm>/parts/<leaf>/` (contract), `parts/<backend>/<asm>/parts/<leaf>/`
(source) and `results/<backend>/<asm>/parts/<leaf>/` (stage JSONs, handoff, work orders), beside the assembly's own files. Commands
(`drive`, `correct`, `next --part`, `check-bundle --name`) take the design name.

## Checkpoint and changes

- `assembly drive <asm> --stop-after draft` stops once the assembly and part contracts are published; `--stop-after blockout`
  then runs each part's blockout (`assembly part <design> --blockout-only`, in parallel lanes) and stops. Both clear the
  state, so a plain `assembly drive <asm>` later starts at `parts`, and a part whose blockout passed goes straight to its
  pipeline.
- Before anything is built, reviewer notes go back as `assembly drive <asm> --amend <notes.md> --stop-after draft`: one
  `asm-draft` turn on the drafter's thread edits staged copies of the assembly and every part contract, the frames are
  cross-checked again, and each changed bundle is republished (its previous version kept as
  `designs/<asm>/.amended/<leaf>-N`, the assembly's as `.amended/assembly-N`) with that part's blockout and build results removed. Re-run `--stop-after blockout` to redo those blockouts.
- After the build, evaluator evidence goes back as `--amend <evidence.md>` without `--stop-after`: one drafter turn on the
  published assembly contract, re-publish, re-place from `assemble` (see section 5 and `.cursor/skills/cad-drive`).

For a design invoked with `--private`, use the [private workspace procedure](../initialize-cad/SKILL.md#private-workspace) for the machine and every member, including logs, pending orders, reviews, simulations and amendments. Pass the flag to each design command. Truth cases use their own public workflow.

## Arguments

`/create-assembly <asm> "<intent>" @sources... [--backend build123d|cadquery|freecad]`, or a machine case:
`/create-assembly --case <case> [--arm <arm>]`. On `--backend zoo` the assembly source is `main.kcl`, which imports the staged
`inputs/*.step` and places them, plus a `placements.json` sidecar; the zoo CLI exports it. Derived (boolean-built) bodies are not supported on zoo.

## 1. Preflight

```bash
.venv/bin/python -m opencad preflight --backend <be>
.venv/bin/python -m opencad next            # must be empty for this machine's parts
container system status && container image list   # Apple container + opencfd/openfoam-default:2412 for CFD
ls /Applications/FreeCAD.app/Contents/Resources/bin/ccx
```

A missing solver is not fatal: its simulations come back `unavailable` (never zero) and the report says so.

### Cloud cores and short diagnostics

- **From Prism, the account's compute credit is an approved budget.** Prism machines are acceptable for CFD diagnostics
  and validation runs: a local container for 2-D cases and single coarse rows, a Prism cloud CPU machine for larger
  ones, and a Prism GPU machine (Ventus, the `ventus` skill) wherever its solver covers the physics, which is usually the
  cheapest way to a 3-D answer. Spend within the account's remaining credit and ask the owner before going beyond it.
  Every other rule in this section applies unchanged on a Prism machine. Run a simulate stage or `sim study` there with
  `OPENCAD_LOCAL_CFD=1`, which sends managed CFD through the adapter's local container path instead of Azure.
- **Build solver meshes, solve, and reduce native data on Azure.** This workstation exports CAD, prepares recipes, and reads small receipts. Use the managed worker described in [Azure CFD](../../../cfd/azure-cfd.md) for new CFD diagnostics. If the worker is unavailable, keep the job on hold. Keep native bulk on the VM. Archive only the named native restart or mesh needed for an open failure, directly to private Azure storage. Return bounded measurements and logs, including on refusal or cancellation. Verify VM and disk cleanup.

- **Reproduce a known failure before scheduling another long run on that path.** Use the smallest public case, saved checkpoint or scorer replay that shows the same symptom. Record a failing original, apply one targeted change, rerun that test and a previously passing control, then check the repaired path on the production setup with a short time limit. If the first solver error or restart was lost, collect it in a bounded diagnostic. Keep the affected run on hold until these checks pass. Bounded diagnostics may collect missing evidence under their own short limits.
- **The LS-89, Rotor 37 and Stage 35 validation arms are ordinary machine runs.** A `truth run` on their supplied-CAD arms submits new SU2 work like any other machine case; nothing admits or refuses it beforehand, so every rule in this section applies to it. Their predictions are not all resolved or passing, and the open items are listed in [Future CFD campaign](../../../ARCHITECTURE.md#future-cfd-campaign) (see also [turbomachinery-validation-summary.md](../../../docs/turbomachinery-validation-summary.md) for the validated SU2 `8.5.0-oc1` defaults, including `moving_wall_rothalpy_energy: true` by default on rotating rows, and the known RANS/mixing-plane bounds). Use a separately time-limited `sim study` or a registered diagnostic to collect missing evidence, and read the open items before funding a full ladder. A cached readback or `truth score` costs nothing.
- **Check whether completed cases already exclude the goal.** When success depends on the worst result across required cases, calculate that bound before funding another case. Use a separately bounded diagnostic to investigate a failed observable.
- **Check that a repair can pass the proposed test.** Use the failing original to reproduce the error, a healthy control to test parity, and the physical acceptance limit to assess the corrected quantity. Verify that the tolerances can be met together before spending on a solver run. If the symptom emerges after startup, retain a checkpoint before its first observable failure and compare the original and repair at the same solver update or physical time. Check the next saved interval to catch an apparent improvement that reverses.
- **Check a warm start before renting the machine.** Check the actual incoming checkpoint against the file digests from its originating solve, and check that its fields are physical (for a Stage 35 start, every point of both zones above the 100 K floor) before and after the short pilot. Verify a returned checkpoint packet with `python -m opencad.sim.su2_checkpoints`. Record the result alongside the separate station-flow and solver checks.
- **Use all available cores on every cloud node, including during diagnostics.** Before uploading large inputs, check the [VM allocation](../../../cfd/azure-capacity.yaml) inside the pinned solver image using its normal entrypoint. Verify the usable CPU count, process affinity and cgroup CPU quota with the same settings used to launch the solver. Resolve an unexpected difference before starting the full job. For MPI-only solvers, use one rank (solver process) per usable core. For threaded solvers, set ranks × threads per rank equal to the usable core count. If several builds, tests or cases share a node, divide its cores among their workers. Use the approved 368-core VM and verify the job's peak working memory against its actual capacity. Run inherently serial work locally when possible.
- **Check that the solver actually uses the allocation.** Remote SU2, steady OpenFOAM and sliding OpenFOAM use the 368 usable cores. Check the actual rank count and the OpenFOAM decomposition on the running node. Local studies retain their own process settings. Preserve a separate `mesh_processes` setting when needed to reproduce a mesh. `OPENCAD_REMOTE_MAX_VMS` limits VMs per host specification.
  For MPI jobs, use the production launcher in the pilot. If the pilot calls MPI directly, also exercise the production launcher up to its first MPI call and check its actual rank count before starting the solve. GNU `nproc` can return 1 when `OMP_NUM_THREADS=1` or `OMP_THREAD_LIMIT=1`. Read the usable CPU count before applying per-rank thread limits.
  In both the diagnostic and the first advancing iterations of the full job, check the worker count and sample CPU use on every node. Read `nProcs` in the OpenFOAM solver log or count active SU2 ranks. If the SU2 monitor reports zero while rows advance, use `sudo docker top <container> -eo pid,comm` on the VM to count `SU2_CFD` processes. Compare with in-container `nproc`. For an MPI pilot, check each rank's CPU affinity (the CPUs it can run on) so that all ranks can occupy distinct CPUs. In Docker's CPU reading, 100% represents one busy logical CPU.
- **Before an expensive long job, local or cloud, run a short diagnostic.** Use the production image, method and worker count on each materially different runner or process layout. Keep the diagnostic short by limiting the work per worker. Set its wall-time budget before allocating the runner. For simulations, choose one case and mesh, cap both solver steps and execution time (`timeout_s`), advance real steps, and read back the output. With existing geometry, `opencad sim study` accepts `--case`, `--levels`, `--set` and `--hosts`. It writes to the normal results tree. Use a separate workspace for active or archived cases. A recorded successful diagnostic can cover a later run if the workload, image, runner and worker layout are still representative. Repeat it when the setup changes. When comparing solver builds, use distinct immutable image references or fresh results directories, and record the actual executable or image digest. A local image can be rebuilt under the same tag.
  When changing a launcher or its output, send a healthy result, a deliberately failed solver and an oversized return through the actual command wrapper and receiver locally. On solver refusal, retrieve the failed step, native exit or timeout, completed rows, observed ranks and a short native log excerpt before teardown. Verify that the failure report fits the transfer limit and the large input stays on the host.
  If a reader needs complete numerical records from individual MPI ranks, preserve the original bytes by rank. Test the reader locally with two ranks writing at the same time, including an unrelated console message between writes. Check that it reproduces the healthy numerical values and detects a clipped record.
  When a preflight starts several MPI solves in sequence, budget startup and measured run time for each at the planned rank count. Reserve time for the remaining required checks before starting an optional comparison. If a compatible healthy result already exists, reuse it when the inputs, executable, rank layout and output checks match.
  For each solver launch, use a healthy run on the same setup to size the deadline to the first native reading and the allowed gap between later readings. If startup times out, save the native log and sample rank activity before termination. Record how many processes launched and how many cores advanced the solver.
  When a new cloud launcher records the host or MPI layout, exercise its detection code and first status-file write locally. If the launcher and a monitor write that file concurrently, overlap both calls and verify both records and their byte reservations survive. On the allocated node, read that file back with the live hardware values before transferring large solver inputs.
  When local storage is shared with active runs, include concurrent result downloads, temporary image imports or copies, and observed swap growth in the free-space check. Mount identical diagnostic inputs read-only when possible. Record the first solver error and its input checkpoint while they are still available. For a new launcher, exercise an early preflight refusal and a solver failure through its actual bounded return path. Verify the failed stage, exit code or timeout, and a short diagnostic from the failing process survive the outer transport. For solver failures, also retain completed updates and observed worker counts.
- **Start the full job only when the diagnostic passes.** For each cloud node, record its usable cores and the active ranks, threads or concurrent workers while real work advances. An undersized parallel launch fails the pilot. Record startup time, processing rate and a checked output. For multi-case SU2, time advancing iterations in the active case and phase. Project the full wall time, including expected retries, result transfer and cleanup, and check that the foreground command will live that long. Revise the projection if retries exceed the estimate. If the pilot fails, correct the setup and repeat. After a timeout, confirm the pilot processes and its VM have stopped before retrying.
  When a result depends on comparing grids or operating points, run the final comparison's input checks on the full set of planned solver files before the first cloud allocation. Replay a previously successful output through the full collector when available, including its actual filenames, fields, units and solver exit. Otherwise use a labeled small fixture and check the first genuine return before advancing.
  In a batched SU2 diagnostic, check each selected case's `done.json` for exit code 0. The enclosing VM command can succeed when a case fails. Read the returned files with the production postprocessor and check that it produces finite values for the requested measurements. Record which convergence checks require a longer run. If the production driver automatically starts the next mesh level, run the bounded diagnostic separately before launching that driver.
  If the time or cost estimate assumes a job can resume, use the pilot's normal result transfer and resume a few steps from the returned files. For a multi-zone solve, the restart needs the volume state for every zone. If that state is missing, budget for repeating the work since the last verified checkpoint.
  For an OpenGrid row audit, read `quality.verdict` for the intended solver. A completed `opengrid check` can exit 0 and report `FAIL`.
  Include VM provisioning, image pull, result transfer and deletion in the pilot's wall-time budget. Azure's solver timeout starts after provisioning and image pull. Each job's `remote.json` records `provision_s` and end-to-end `wall_s`. Sliding OpenFOAM runs setup and solving on successive VMs. Add `preflight.host.wall_s` and `host.wall_s` from `execution.json` for their combined cloud time.

## 2. Stage (new machines only)

```bash
.venv/bin/python -m opencad assembly stage <asm> --intent "<intent>" --source <file> ... --image <drawing> ...
```

`/initialize-cad` does this for a new machine. Machine truth cases stage themselves from the arm's inputs; skip this step.

## 3. Launch

Run in a foreground terminal that can stay open for the projected duration. In Cursor Shell, `block_until_ms: 20000` returns control to the chat after 20 seconds. The shell executor still enforces its own command deadline. If the projection exceeds that deadline, launch in a regular visible terminal, keep it open and record the driver PID. Redirect all output to the log file.

```bash
mkdir -p results/_logs && caffeinate -i -s .venv/bin/python -m opencad assembly drive <asm> --backend <be> > results/_logs/<asm>.log 2>&1
# or, for a machine truth case (truth stays vaulted for the whole run):
caffeinate -i -s .venv/bin/python -m opencad.truth run <case> --arm <arm> --backend <be> > results/_logs/<case>.log 2>&1
```

After an interruption, confirm the previous driver has exited and `pipeline-state.json` still names the expected assembly, backend and stage. The assembly driver uses that checkpoint to resume. A machine truth case re-enters with `--continue`. A missing checkpoint can restart a published assembly at parts and rotate its simulation results.

`--jobs` (default 4) is capped by memory: no more lanes run than engine budgets fit beside the headroom (six on a 64 GB Mac), a
lane starts only while `OPENCAD_LANE_MEM_GB` is free, and every engine call is admitted and watched against its budget
(ARCHITECTURE.md, Configuration, Memory). A lane killed for memory exits with `reason: memory` and continues on the next drive.

## 4. Event loop

Same loop as `.cursor/skills/regress/SKILL.md` section 3: `opencad next --watch --pid <pid> --backend <be> --timeout 1800`
returns the `NEXT` lines of every undispatched order (launch one worker Task per line using the regress dispatch rules and
`run_in_background: true`, all of a pass's lines in one message, and record each with `opencad dispatch <order> --agent-id
<id> --model <slug>` before watching again), `STALE` for a worker to resume once or relaunch, `EXITED` when the command ends,
or `TIMEOUT` (read the log tail and watch again). Use the regress worker prompt template, and the `generalPurpose` fallback
when the host offers no `cad-worker` type. The `asm-draft` worker drafts the assembly contract. Each part lane has draft, model, plan,
correction and blockout roles. The `assemble` and assembly correction workers edit the placement source
`parts/<be>/<asm>/main.py`. All new roles inherit the coordinator's settings by default. Simulations can run for hours; while they do, the
log's `== simulate <id>` lines and `results/<be>/<asm>/sim/<id>/` show progress.

Use the `/regress` worker prompt template verbatim. Do not model, place or draft anything yourself, and never edit
`designs/`, `parts/` or `truth/` from the loop.

## 5. Review

The assembly viewer opens with hardware visible. Fluid regions are review layers. For a solid that represents a packaging or clearance envelope, set `display: envelope` on its assembly part. Both kinds of volume start hidden and appear translucent when enabled. A derived physical part uses the normal hardware style. Confirm the hardware stays visible when each volume is shown, hidden and shown again.

For an assembly whose scored CAD is an envelope, an authored static reference scene can show the supplied hardware first. Store a self-contained `scene.glb` and a `scene.json` manifest in the design's `reference/review/` directory. The manifest defines a `description` and a list of `layers`. Each layer names a GLB `material`, a user-facing `label`, and a `role` of `reference`, `volume`, or `envelope`. Auxiliary materials use `BLEND` and an initial alpha of zero. Their optional `opacity` sets the translucent appearance on enable, with 0.18 as the default. Check the reference layers and the **Scored CAD** view in the delivered HTML. Gate results and STEP measurements apply to the scored CAD.

On exit the command prints the verdict and writes:

- `results/<be>/<asm>/report.md` and `report.html` (BOM, joints, motion, fluid, simulations, gates);
- `handoff/assembly.glb` (the `operate` clip only, so viewers that play every clip at once show the machine running), `handoff/assembly-clips.glb` (clips `drive:<motion>`, `operate`, `explode`; the page's clip selector), `handoff/assembly.html`;
- `package/{source,assembly,geometry,boundaries,case,results,evaluation,provenance}`;
- for machine cases, `scorecard.json` (geometry checks on the assembled STEP, performance z-scores).

Before reporting a PASS: open `handoff/assembly.html` and look at two or three moments of `operate` (pause the model-viewer
and set its `currentTime`); read every failed or n/a gate's evidence; for each simulation, quote status and the conservation
residual, and for each prediction its value, u_numerical (u_discretisation from the mesh ladder's GCI, u_iteration from the
last 20 % of iterations), whether its ladder resolves it (and why not), and its validation basis (report.md, from
`docs/validation-envelope.json`). An unresolved prediction, or one whose basis reads `unvalidated`, is not evidence of
performance, whatever its value. A ladder needs three levels for a GCI and its finest steps must refine everywhere; to try a
ladder before the contract states it, run `python -m opencad sim study <asm> <sim> --case <id> --levels ... [--dry-run]`
(an amendment that states the same levels reuses those runs). An `INCOMPLETE` verdict means a required prediction's solver was
unavailable or its ladder did not resolve it: say which.
For a linkage (a contract with `closure: true` joints or `carrier` meshes), quote `kinematics.json motions.<m>.loop`
(`closure_mm_max`, `open_at`, `free`): a loop that opens or a joint the drive leaves free is a contract error (link lengths, rest
angles or a missing mesh), so it goes back as `--amend`, not as a placement correction. Kinematic observables (`joint_value`,
`joint_range`, `point_*`) are evaluator measurements with the measured tooth/rack ratios substituted; `simulate.json` names the source.
Individual stages re-run without workers: `python -m opencad assembly stage-run <asm> <stage> --backend <be>`.

After a private build, correction or amendment, review the local scored report, animated handoff and printable files in the selected Elodin workspace. Return those links directly. After a public build, correction or amendment produces its handoff, [refresh the design gallery](../create-cad/SKILL.md#refresh-the-design-gallery)
once for the machine. Verify the backend page's motion viewer, gate results and printable-part downloads. Return the gallery
page alongside the assembly report and handoff.
