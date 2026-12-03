# A first tour of OpenCAD

OpenCAD turns a description of a physical part or machine into an editable 3D design and a record of how closely it meets the request. It can start from written requirements, a drawing, a table of measurements, or an existing 3D surface model. CAD means *computer-aided design*. Here, the editable design is a program. A dimension such as hole diameter has a name, so changing one number and running the program again produces a revised part. That is what *parametric* means.

Someone designing a case for a Raspberry Pi, for example, needs to know whether the board seats on its mounts, whether a plug fits through the wall, and whether those features still work after making the case taller. Someone developing the AI needs a way to tell whether a change helped or broke a design that used to work. This repository serves both people. The enclosure requirements and the recorded benchmark results show each side of that job. [Enclosure requirements](../designs/rpi5-enclosure/sources/rpi5-enclosure-requirements.md) · [Benchmark results](validation-envelope.md#cases)

## Follow one part from request to result

The training bracket is an 80 × 50 × 6 mm mounting plate with rounded corners and four holes. Follow the diameter of those holes through these files.

| Step | What happens | Where to look |
| --- | --- | --- |
| 1. Agree on the request | The brief explains the part in words. The **contract** records the 4.5 mm diameter, the hole locations, the allowed error, and the expected effect of an edit. During `/initialize-cad`, a rough first model called a **blockout** lets someone check overall size and orientation early. | [Bracket brief](../designs/bracket/brief.md) · [Contract](../designs/bracket/contract.yaml) |
| 2. Build an editable model | During `/create-cad`, an AI worker writes the modeling program using a chosen CAD tool, called a **backend**. The default is build123d. Look for `holeDiameter` in the saved Python source. | [Bracket source](../parts/build123d/bracket/main.py) |
| 3. Check what leaves the tool | The pipeline exports a **STEP** file, a standard way to exchange solid models between CAD tools. A separate inspection step opens it with OpenCascade and measures the actual solid. The handoff also includes a triangle mesh (STL), a model for 3D viewers (GLB), and a record of what produced the files. | [Inspection code](../src/opencad/stages/inspect_stage.py) · [Bracket handoff](../results/build123d/bracket/handoff/) |
| 4. Try a change | The pipeline increases the diameter from 4.5 to 5.5 mm and rebuilds the part. Bigger holes should remove about 188.496 mm³ while leaving the plate's outer dimensions unchanged. The recorded build123d run measured both effects. Search the verdict for `holeDiameter` to see expected and measured values side by side. | [Edit code](../src/opencad/stages/edit.py) · [Bracket verdict](../results/build123d/bracket/gate_feedback.json) |

A **gate** is a check that decides whether the result meets a requirement. When a gate identifies a modeling error, the pipeline can send the measurements back to the worker for a correction and rerun the checks. On this bracket, 11 of the 12 part gates passed. The twelfth compares against a reference shape, which this training case doesn't supply.

For any part, the three most useful folders are `designs/` for the request, `parts/<backend>/` for the worker's program, and `results/<backend>/` for the delivered files and the verdict.

## Where OpenCAD fits

| Alternative | When it makes sense |
| --- | --- |
| **A shared CAD application** | Onshape suits engineers who want to work on the same design together. They can model parts and assemblies, produce drawings, manage versions, and approve releases in one workspace. [Onshape platform](https://www.onshape.com/en/platform) |
| **Writing CAD in Python** | CadQuery and build123d let a developer describe shapes in code and export them. If you already know how to construct a part, you can write that program directly. Both libraries also work as backends inside OpenCAD, alongside FreeCAD and Zoo/KCL. [CadQuery](https://cadquery.readthedocs.io/en/latest/intro.html) · [build123d](https://build123d.readthedocs.io/en/latest/) · [OpenCAD backend registry](../src/opencad/backends/registry.py) |
| **An AI design assistant** | Zoo's Zookeeper lets you ask for geometry changes and measurements in conversation. Adam can create or revise a part in a connected CAD application and help check the export. These are direct alternatives for someone who wants to describe a design in words. OpenCAD can also use Zoo's modeling engine. [Zookeeper](https://zoo.dev/docs/zoo-design-studio/zookeeper) · [Adam](https://docs.adam.new/cad/modeling) |

**Our edge is that another person can retrace a result.** They can see what was requested, which dimensions were stated or inferred, what the exported solid measured, and which edits it survived. For benchmark designs, a separate scorer also checks the result against reference data withheld from the worker. The team can change the worker or backend and ask the same questions again. In one recorded experiment, the same AI built the bracket with four different backends. All four runs passed the same 11 applicable gates, and the report shows what each cost and how long it took. [Benchmark procedure](../truth/README.md) · [Backend comparison](bake-off-experiments.md)

## How far does a pass take us?

A **part gate verdict** tells you whether the output met its written contract. A **benchmark scorecard** tells you how it did on the checks defined for that particular reference. The distinction matters when the original requirements miss something. For example, the Raspberry Pi enclosure passed 28 of 28 required benchmark checks against dimensions and fit requirements. Physical fit with a manufactured case and an actual board is a further question. [Validation report](validation-envelope.md#cases)

For machines, **simulation** adds a third question about behavior, such as how much pressure a compressor produces. The team checks whether the answer settles as the calculation grid gets finer, and what evidence exists for that solver and quantity. In the recorded NASA Stage 35 case, all eight required geometry checks passed, while the overall result was **INCOMPLETE** because performance predictions remained unresolved or missing. [Stage 35 results](validation-envelope.md#stage-35--supplied-cad) · [Predictions against measurements](validation-envelope.md#machines-predictions-against-measurements)

## Where to spend your time next

The [technology map and build flow](technology-map.md) trace a completed gear set and a turbine simulation through the CAD tools, solver adapters, compute infrastructure and scoring code.

| When | Question to follow | Start here |
| --- | --- | --- |
| First day | **Who does what?** The command-line entry point routes requests. The pipeline orders the stages. When it needs design work, it can issue a work order and resume after the worker finishes. A `NEXT` message is that handoff. | [CLI](../src/opencad/cli.py) · [Part pipeline](../src/opencad/stages/pipeline.py) · [Worker orders](../src/opencad/worker/orders.py) |
| First week | **What would make a part fail?** Find `PartContract` in the schema, then read `evaluate` in the gates. The test named `test_worker_reported_incomplete_cannot_pass_feature_gate` shows how the feature gate records a failure when the worker flags its model as incomplete. | [Contract types](../src/opencad/schemas.py) · [Gates](../src/opencad/gates.py) · [Gate tests](../tests/test_gates.py) |
| Once a part makes sense | **What changes when parts move together?** In the crank-slider, a turning crank pushes a block back and forth. The assembly contract describes the four pieces and how they join. The evaluator checks that the mechanism stays connected as it moves and measures the slider's travel. Each component has its own design under `designs/crank-slider/parts/`. | [Assembly brief](../designs/crank-slider/brief.md) · [Assembly contract](../designs/crank-slider/assembly.yaml) · [Motion viewer](../results/build123d/crank-slider/handoff/assembly.html) · [Assembly pipeline](../src/opencad/assembly/pipeline.py) |
| When comparing runs | **Did our change improve the system?** The scorer measures benchmark outputs. The regression runner repeats cases and compares runs against a saved baseline. Case-specific tuning gets recorded so later readers can interpret the results. | [Scorer](../src/opencad/truth/scorer.py) · [Regression runner](../src/opencad/truth/regress.py) · [Validation report](validation-envelope.md) |
| When working on physics | **How did we get that prediction?** Start with the simulation code and the validation report for the quantity of interest. OpenGrid is the specialist Rust and Python project inside this repository that divides the space around turbine or compressor blades into cells for flow calculations. | [Simulation code](../src/opencad/sim/) · [Validation by solver and quantity](validation-envelope.md#validation-envelope-per-solver-and-quantity) · [OpenGrid](../opengrid/README.md) |

For a first hands-on exercise, run these two tests from the repository root after setup. The first follows a failed part check. The second compares the crank-slider's computed travel with a formula. Both use local test data. [Setup](../README.md#setup-no-sudo)

```sh
.venv/bin/python -m pytest -q tests/test_gates.py::test_worker_reported_incomplete_cannot_pass_feature_gate
.venv/bin/python -m pytest -q tests/test_assembly_kinematics.py::test_crank_slider_stroke_matches_the_offset_formula
```

For a failed simulation, start with the architecture guide and the OpenGrid readme. The architecture guide also lists what the turbomachinery CFD stack has and has not shown. [Architecture](../ARCHITECTURE.md) · [Open CFD items](../ARCHITECTURE.md#future-cfd-campaign) · [OpenGrid](../opengrid/README.md)

Before changing a design, read the working rules. Geometry corrections go through a worker with a written note, so the resulting model can be checked again. Benchmark answer files are reserved for the scorer. The architecture guide maps the rest of the system when you need to go deeper. [Working rules](../AGENTS.md) · [Architecture](../ARCHITECTURE.md)
