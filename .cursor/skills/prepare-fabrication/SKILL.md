---
name: prepare-fabrication
description: >-
  Prepares a complete order-ready and assembly-ready fabrication package for a verified
  opencad part or assembly. Audits COTS and custom components into a bulk shopping list,
  upgrades faceted or non-DFM custom parts through the opencad worker pipeline, exports
  vendor-bucketed DXFs and STEPs (SendCutSend and general CNC), generates 1-page
  manufacturing drawing PDFs and visual tapping guides, runs a worst-case tolerance
  stack-up DFM audit, and renders a physically proofed IKEA-style step-by-step assembly
  guide PDF directly from the placed CAD solids. Use when invoked as /prepare-fabrication
  or when asked to prepare an assembly or part for ordering, fabrication, and bench assembly.
disable-model-invocation: true
---

# Prepare Fabrication & Assembly Package

Interpret the invocation as:

```text
/prepare-fabrication <design> [--backend <id>] [--private] [--worker codex] [--units <N>]
```

Read [reference.md](reference.md) for vendor DFM limits (SendCutSend vs. general CNC),
anti-galling material pairings, and the fast OpenCascade + PIL + matplotlib CAD drawing
and IKEA PDF rendering rules.

## Progress Checklist

Copy and track every phase:

```text
Fabrication Package Progress:
- [ ] Phase 0: Resolve workspace & verify design preconditions
- [ ] Phase 1: Audit BOM & write handoff/shopping-list.md
- [ ] Phase 2: Triage custom parts for DFM & reconstruct any faceted/non-DFM parts via opencad pipeline
- [ ] Phase 3: Export vendor upload packs (sendcutsend/, general-cnc/) + dfm-audit.{md,json}
- [ ] Phase 4: Generate visual tapping guide(s) & 1-page manufacturing drawing PDFs
- [ ] Phase 5: Physically proof assembly sequence & render IKEA-style assembly-guide.pdf
- [ ] Phase 6: Visually inspect every rendered image/page & cross-link all handoff artifacts
```

---

## Phase 0 — Resolve Workspace & Preconditions

1. Parse `<design>`, `--backend` (default `build123d`), and `--private`. With `--private`,
   resolve the workspace root first via `.venv/bin/python -m opencad workspace --private`
   and carry `--private` on every `opencad` CLI command. Reject `..` in `<design>`.
2. Confirm the design's `gate_feedback.json` exists and passes (`0 fail`), and for an
   assembly confirm `results/<backend>/<design>/export/bodies/*.step` and `report.md` exist.
3. Confirm no pipeline segment or pending work order is active (`python -m opencad next`).
   Never edit `parts/<backend>/.../main.*` by hand; all geometry changes go through
   OpenCAD worker turns (`cad-drive`, or `--worker codex` only when requested).

---

## Phase 1 — Full BOM & COTS Procurement Audit

Write `<results>/handoff/shopping-list.md`:

1. **Deduplicate multi-shell CAD models** (bearings with separate ball/shield shells,
   two-shell lip seals, nylon-insert locknuts) into **distinct SKUs** and **physical part
   counts** per unit (`1` active unit/bay vs. full machine count).
2. **Bucket every physical component into three tables:**
   - **Standard COTS (e.g., McMaster-Carr):** Verified part numbers cross-checked against
     STEP dimensions, a copy-paste bulk order block in **order units** (Each vs. Pkg, never
     raw piece count on pack items), scaling rule for `N` units, and optional specialty bench
     tools (e.g., snap-ring pliers, hand reamers).
   - **Configured / Specialty COTS** (motors, drives, sensors): Configurator/vendor IDs,
     direct lookup links, and a measured CAD mechanical-interface fallback (OD, length, pilot,
     bolt circle, shaft diameter & flat) in case the configuration ID is unavailable.
   - **Custom Fabricated Parts:** Linked directly to the vendor upload folders created in
     Phase 3.
3. **Check for omitted fasteners:** Inspect tapped/dowel holes on mating housings and plates
   for hardware omitted from the source CAD scene (e.g., plate mounting screws or alignment
   dowel pins) and note whether spares from existing McMaster packs cover them.

---

## Phase 2 — Custom-Part DFM Triage, STEP Portal-Readiness & Analytic Reconstruction

Inspect every custom part STEP with OpenCascade (`solids == 1`, `BRepCheck_Analyzer`,
surface-type histogram, bounding box, hole diameters, minimum internal corner radii, wall
thicknesses, mating clearances, and **STEP/NURBS portal-readiness metrics**: `step_mb`,
`bspline_faces`, `bspline_total_poles`, `bspline_max_degree`, `degree1_strip_faces`, and
`high_degree_dense_faces`).

1. **Route each custom part to the right vendor bucket** (see [reference.md](reference.md)):
   - `handoff/fabrication/sendcutsend/`: Flat laser-cut aluminum/steel sheets (`>= 1" × 1"`),
     waterjet elastomer gaskets (web `>= 0.060"` / `1.524 mm`), and 6061-T6 CNC billet parts
     (`0.5" × 0.5" × 0.5"` to `7" × 7" × 12"`, min hole `>= 1.597 mm`, internal corner
     radii `>= 1.59 mm` for `1/8"` cutter, tapped holes modeled unthreaded at exact major
     diameter).
   - `handoff/fabrication/general-cnc/`: Turned shafts, parts `< 0.5"` on any axis, external
     threads, micro-tooth gears/worms (`< 3.175 mm` tooth valley), internal snap-ring grooves,
     tight `H7`/`h6`/`g6`/`h8` fits, steel/bronze billets, and Wire-EDM internal D-bores or
     keyways.
2. **STEP / Parasolid portal-readiness triage (catch upload & analyzer stalls early):**
   - Flag any custom STEP exceeding **`25 MB`** (hard block `> 100 MB`; Xometry rejects at
     `150 MB` and its Parasolid `Analyzing Geometry...` engine hangs indefinitely on
     pole-bloated models well under `150 MB`), **`> 50,000` total BSpline surface poles**,
     **`> 50` dense degree-1 ruled polyline strips**, or **any BSpline face with `degree > 5`
     and `> 1,000` poles** (e.g. lofting a dense polyline directly onto a circular arc).
   - Do **not** rely on text-level STEP deduplication alone when pole counts exceed `50,000`
     (Parasolid still has to analyze every surface pole). Refactor the part through
     `python -m opencad correct <part>` (`cad-worker`) into smooth `degree <= 3` NURBS
     patches targeting **`<= 10 MB`** STEP and **`<= 40,000` total BSpline poles** (keeping
     all mating analytic interfaces untouched and tooth/working-surface error well below CNC
     tolerance), then re-verify full assembly kinematics (`0.0 mm³` interference) before
     copying into `sendcutsend/` or `general-cnc/`.
3. **If any custom part is a faceted mesh or violates DFM** (e.g., stepped plate better split
   into a 2-layer laser-cut stack, overlapping elastomer gasket needing a cover rabbet,
   asymmetric O-ring groove, or friction-only shaft/gear needing a matching D-flat):
   - Reconstruct through the OpenCAD part pipeline (`cad-worker`, or `--worker codex` only if
     explicitly requested). Isolate part contracts so leaf workers receive clean single-part
     specs without leaked assembly context.
   - Verify every reconstructed part passes all 12 part gates (`0 fail`).
   - Back up `assembly.yaml` to `.amended/` before updating it, then re-run full assembly
     verification (`verify`, `kinematics`, `domains`, `simulate`, `gates`, `report`) and
     confirm **`0 fail`**, all static clearances PASS, and **`0.0 mm³` interference** across
     the full motion sweep.

---

## Phase 3 — Export Vendor Upload Packs & DFM Audit

Create `<results>/handoff/fabrication/` with clean, numbered, self-documenting filenames:

```text
handoff/fabrication/
├── sendcutsend/
│   ├── 01-<part>_<material>_<thickness>.dxf      # 1:1 flat mm DXF (upload file)
│   ├── 01-<part>_<material>_<thickness>.step     # reference solid
│   └── NN-<part>_6061-T6_CNC-billet.step         # analytic single-solid billet
├── general-cnc/
│   ├── NN-<part>_<material>_<process>.step       # analytic single-solid STEP
│   └── NN-<part>_<material>_<process>.pdf        # paired 1-page manufacturing drawing
├── <billet-part>-tapping-guide.png               # visual checkout tapping map (when tapped)
├── dfm-audit.md                                  # upload tables + tolerance stack-up
├── dfm-audit.json                                # machine-checked B-rep & DXF metrics
└── assembly-guide.pdf                            # proofed IKEA-style bench manual
```

1. **Flat sheet/gasket DXFs:** Export 1:1 in millimetres on the true flat face; verify exact
   outer span, loop count, closed wires, and area against the 3D solid.
2. **Machine-check every exported STEP** into `dfm-audit.json` (`solids`, `valid`, `size_mm`,
   `size_in`, `volume_mm3`, `face_count`, `face_types`, `hole_diameters_mm`, `step_mb`,
   `bspline_faces`, `bspline_total_poles`, `bspline_max_degree`, `portal_ready`, and `dxf`
   metrics — using `opencad.geomcheck.brep.step_complexity`).
3. **Write `dfm-audit.md`** with vendor upload tables (including file size and BSpline/portal
   readiness), automated DFM pass/fail notes, and a
   **Worst-Case Tolerance Stack-Up & Assembly Fit Risk Audit** evaluating every bearing seat,
   seal bore, dowel pin, gear center distance, and fastener thread engagement under vendor
   tolerances (e.g., SendCutSend `±0.005"` / `±0.127 mm`) with concrete bench mitigations
   (hand reamer, Loctite 609, light polishing, shim washers).

---

## Phase 4 — Visual Tapping Guides & 1-Page Manufacturing Drawing PDFs

1. **Checkout Tapping Guides (`<part>-tapping-guide.png`):**
   - Required for any multi-face CNC billet part ordered from SendCutSend (or similar portal)
     with checkout tapping.
   - Render orthographic views directly from the exported `.step` mesh with color-coded hole
     circles: **TAP** (distinct color per thread size, showing exact major diameter, depth, and
     mating part) vs. **DO NOT TAP** (blue dashed — bearing pockets, dowel holes, counterbores,
     clearance bores), plus a landmark orientation note and checkout cheat-sheet panel.
2. **1-Page Manufacturing Drawing PDFs (`general-cnc/*.pdf`):**
   - Generate one landscape US-Letter (`11" × 8.5"`) PDF per `general-cnc/` STEP with the
     matching base filename so the user uploads exact `.step` + `.pdf` pairs to Xometry,
     Protolabs Network, or PCBWay.
   - Extract **every** axial station, diameter, hole coordinate, groove depth, and flat offset
     programmatically from the STEP before drawing — never transcribe numbers from memory.
   - Include: shaded orthographic + end/section + isometric views, internal/external thread
     classes (`6H`/`6g`), ISO fit tolerances (`H7`/`h6`/`g6`/`h8`), concentricity (`TIR`),
     surface roughness (`Ra`), Wire-EDM or micro-endmill profile notes, and optimal
     anti-galling material pairing recommendations in the title block (see [reference.md](reference.md)).

---

## Phase 5 — Spatial Proofing & IKEA-Style Assembly Guide PDF

Produce `<results>/handoff/fabrication/assembly-guide.pdf` (landscape `11" × 8.5"`):

1. **Mandatory 3D Spatial Proofing (run before writing any step):**
   Query all placed `export/bodies/*.step` solids to verify:
   - **Fastener entry side:** Compare head diameter vs. thread diameter along each screw axis
     to catch trapped-head subassemblies (e.g., screws driven from the back of a plate before
     stacking a second plate or bolting to a housing).
   - **Hidden access & wrench clearance:** Check whether set screws or locknuts sit inside
     bores or behind cover plates whose clearance holes block a socket wrench.
   - **Exact axial gaps & spacers:** Measure shaft-to-plate clearances so builders know when
     NOT to bottom a coupler (provide a bench feeler-gauge tip, e.g., laying a hex key flat).
   - **Passage & drop-in clearances:** Compare moving subassembly ODs against housing bores
     and verify radial/axial drop-in engagement order for gears and bearings.
   - **Orientation-sensitive parts:** Verify lip-seal open-face direction, retaining-ring side
     of bearing bores, and exact axial seat of every O-ring.
2. **IKEA-Style Multi-Page Structure:**
   - **Page 1 — Cover:** Full 3D exploded CAD render of the active module + Build Overview +
     Required Bench Tools (exact hex keys, sockets, specialty pliers) + Consumables & Fit-Up
     Contingency Kit.
   - **Page 2 — Before You Start:** Shaded 3D thumbnail grid of all custom parts (`P01`–`PNN`,
     showing qty for 1 unit / full machine) + COTS Hardware Table + **Step 0 Dry-Fit Check**
     for tolerance-sensitive vendor bores.
   - **Middle Pages — Progressive Exploded Steps (2 steps per page):** Color-code already-seated
     parts in muted gray and newly installed parts in bright highlight blue/bronze/red with
     bold directional insertion arrows, numbered callout bubbles, 3 crisp numbered bullets per
     step, and `WATCH OUT` / `BENCH TIP` cards.
   - **Open-Bay Checkpoint Page (for geared/moving assemblies):** Dedicated step BEFORE closing
     covers/seals showing how to test full stop-to-stop motion, what good backlash feels like,
     and the exact bench fix (e.g., shim location) if tolerances stack tight.
   - **Final Page — Scaling & Fastener Reference:** Completed beauty render, repeatable build
     order for additional bays/modules, and a complete **Fastener, Tool, Threadlocker &
     Suggested Torque Table**.

---

## Phase 6 — Mandatory Visual QA & Handoff Cross-Linking

1. **Inspect every single generated image and PDF page** by rendering temporary PNG previews
   outside `handoff/` and reading every PNG with the `Read` tool.
2. **Fix and re-render until spotless:** Zero overlapping callout boxes, zero header collisions,
   zero text overflowing box borders, zero clipped axis labels, and 100% solid watertight 3D
   renders (never stride/drop triangles — see [reference.md](reference.md)).
3. **Cross-link deliverables:** Link all `.dxf`, `.step`, `.pdf`, tapping guides, and
   `assembly-guide.pdf` inside `dfm-audit.md` and `shopping-list.md`. Never reference scratch
   or `.gitignored` preview paths in documentation.
4. **Embed key visual previews inline** in the final summary to the user (`![alt](/abs/path.png)`)
   alongside the concise checkout and material summary.
