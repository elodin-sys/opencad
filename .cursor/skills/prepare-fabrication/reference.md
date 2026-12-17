# Prepare-Fabrication Reference

Detailed vendor DFM rules, material pairing standards, and fast CAD drawing / IKEA PDF
rendering patterns for `/prepare-fabrication`.

---

## 1. Vendor Routing & DFM Limits

### SendCutSend (Rapid Sheet, Waterjet & 6061-T6 Billet CNC)

| Process | Hard Limits & Rules | CAD Modeling Requirements |
|---|---|---|
| **Laser Cut Sheet** (6061-T6 Al, steel, SS) | Min part `1" × 1"`; standard stock thicknesses (e.g., `0.063"` = `1.60 mm`, `0.080"` = `2.03 mm`, `0.100"` = `2.54 mm`); tolerance `±0.005"` (`±0.127 mm`). | Export 1:1 flat `.dxf` in mm on the true planar face; closed outer + inner loops only; min hole `>= 0.5×` thickness (safely `>= 1.6 mm`). Split stepped plates into 2 aligned laser-cut layers when pockets only clear fastener heads. |
| **Waterjet Elastomer** (Buna-N / Viton / Silicone) | Min web/wall width **`0.060"` (`1.524 mm`)**; tolerance `±0.009"` (`±0.229 mm`). | Keep uniform gasket wall `>= 1.55 mm`; model a matching depth rabbet in the mating cover so gasket compression is controlled with `0.000 mm³` nominal overlap. |
| **CNC Machining** (6061-T6 Billet, 3+2 / 5-axis) | Envelope **`0.500" × 0.500" × 0.500"` (`12.7 mm`) to `7" × 7" × 12"`**; smallest cutter **`1/8"` (`Ø3.175 mm`)** -> internal corner radius `>= 1.59 mm`; min drilled hole **`Ø1.597 mm` (`0.0629"`)**; tolerance `±0.005"` (`±0.127 mm`, no custom H7/g6); **no turning, no external threads, no internal snap-ring grooves, no steel billet**. | Model internal tapped holes **unthreaded at exact major diameter** (`Ø3.000 mm` for M3×0.5, `Ø4.000 mm` for M4×0.7, `Ø5.000 mm` for M5×0.8) so SendCutSend's checkout configurator recognizes and taps them. Always generate a visual tapping guide PNG for multi-face billet parts. |

### General CNC Turning, 5-Axis Micro-CNC & Wire-EDM (`general-cnc/`)

Route parts here whenever they require any of:
- Any bounding-box axis `< 12.7 mm` (`0.500"`).
- CNC turning / external threads (`6g`) / radial live-tooling taps.
- Conjugate gears, worms, or valleys narrower than `3.175 mm` (requires `<= Ø0.5–1.0 mm` ball/tapered finish tools).
- Internal retaining-ring undercuts (DIN 472 grooves) or sharp internal D-bores / keyways (Wire-EDM, `<= R0.15 mm` corners).
- Precision bearing/seal/dowel fits (`H7`, `h6`, `g6`, `h8`), `TIR <= 0.015 mm`, or `Ra <= 0.8 µm`.
- Alloy steel, stainless steel, or bronze materials.

**Recommended Online Portals (STEP + paired 1-page PDF drawing):**
- **Xometry:** Fastest US domestic + Economy tiers, clean STEP+PDF uploader, handles turning + 5-axis + Wire-EDM in one cart (micro gears/EDM trigger a ~1-day engineering review).
- **Protolabs Network** *(formerly Hubs — not in-house rapid CNC)*: Multi-process partner shops with strong `H7`/`g6` QC and DFM feedback.
- **PCBWay CNC:** Best prototype value for small steel/bronze 5-axis + Wire-EDM parts; engineer-reviewed before payment (~8–14 days).

### STEP / Parasolid Portal-Readiness Limits (All CNC Upload Files)

Online instant-quote portals (Xometry `150 MB` upload cap, Protolabs Network, PCBWay) parse
STEPs through Parasolid/Spatial feature recognizers. Dense ruled polyline strips or
high-degree pole explosions stall `Analyzing Geometry...` indefinitely even below the file
size cap:

| Metric (`brep.step_complexity`) | Target | Triage Threshold | Root Cause & Fix |
|---|---:|---:|---|
| **STEP file size (`step_mb`)** | `<= 10 MB` | `> 25 MB` warn / `> 100 MB` block | Dense BSpline control grids; refactor via `opencad correct` into smooth cubic NURBS patches. |
| **Total BSpline poles (`bspline_total_poles`)** | `<= 40,000` | `> 50,000` | Replace multi-row polyline grids (`N × 2` strips) with smooth `degree <= 3` NURBS patches (`Shell.make_loft` / cubic splines). |
| **Dense degree-1 ruled strips (`degree1_strip_faces`)** | `0` | `> 50` | Never stitch swept/conjugate surfaces from dozens of degree-1 polylines; fit smooth cubic section wires instead. |
| **High-degree dense faces (`high_degree_dense_faces`)** | `0` | `> 0` (`deg > 5` & `> 1,000` poles) | Lofting a dense polyline directly onto a circular arc elevates OpenCascade to degree 9 (`10k–50k+` poles/face); pair matching low-pole cubic splines on both boundaries. |

---

## 2. Recommended Material Pairings & Finishes

| Component Role | Primary Recommendation | Strong Alternative | Finish / Shop Note |
|---|---|---|---|
| **Housing, covers, end/motor plates** | **6061-T6 Aluminum** | 7075-T6 (higher yield) | As-machined (or Type II anodize only if bores are masked). |
| **Turned drive shafts** | **303 Stainless Steel** | **17-4PH (H900)** for higher torque | As-machined, `Ra <= 0.8 µm` on bearing seats. Free-machining 303SS yields clean external threads and D-flats. |
| **Worms & pinions (high sliding contact)** | **4140 Alloy Steel (Pre-Hardened 28–32 HRC)** | **17-4PH Stainless (H900, ~40 HRC)** for corrosion resistance | **As-machined only — DO NOT bead-blast** gear flanks or Wire-EDM bores. |
| **Mating worm wheels / face-gear sectors** | **C95400 Aluminum Bronze** *(gold-standard vs. 4140/17-4PH steel worm: ~585 MPa UTS, low friction, zero galling)* | **17-4PH (H900)** or **4140 Pre-Hard** *(max static strength; requires EP/MoS₂ grease)* | **As-machined only — DO NOT bead-blast** gear teeth, `H7` bearing bores, or `h8` rotary-seal ODs. |
| **Static cover gaskets / housing O-rings** | **Buna-N (Nitrile)** 50A–70A | Viton (FKM) for high temp / fuels | Light film of rubber-safe grease on install. |

---

## 3. Worst-Case Tolerance Stack-Up Checks

Always compute and document worst-case fits under vendor tolerances (especially `±0.127 mm`
on SendCutSend CNC aluminum):

1. **Bearing bores & pivot posts:** Nominal line-to-line `ØD` becomes `D - 0.127` (interference)
   to `D + 0.127` (loose slip). Specify exact bench mitigation: **H7 hand reamer** for undersized
   bores, **400-grit bench polish** for oversized aluminum posts, and **Loctite 609 / 680**
   retaining compound for oversized bores (`> +0.03 mm`).
2. **Gear / worm center distance:** For pressure angle \(\alpha\) (typically `20°`), a negative
   center-distance stack \(\Delta C\) reduces tangential backlash by
   \(\Delta j_t \approx 2\,\Delta C\,\tan(\alpha)\). Check whether worst-case \(-\Delta C\)
   exceeds nominal reversal play; if so, identify an easy non-machining adjustment (such as a
   `0.05–0.10 mm` shim washer under a face-gear bearing).
3. **Thread engagement:** Verify minimum `>= 1.5D` engagement in 6061-T6 aluminum after stack-up
   of sheet tolerances (`±0.005"` per plate) and confirm blind-hole bottom clearance `>= 0.5 mm`.

---

## 4. Fast, Crisp CAD Drawing & IKEA PDF Rendering Rules

When generating engineering drawing PDFs, tapping maps, and multi-page IKEA assembly guides
with Python (`OCP` + `numpy` + `PIL` + `matplotlib`):

1. **Never stride or drop triangles** (`t_arr[::step]` creates Swiss-cheese holes in rendered
   parts!). Instead, call `OCP.BRepTools.BRepTools.Clean_s(shape)` before
   `BRepMesh_IncrementalMesh` with appropriate deflection (`0.02–0.06` for small parts,
   `0.15–0.30` for dense B-spline gears/housings) so 100% of surfaces remain watertight.
2. **Never write raw `PolyCollection` triangles as PDF vectors:**
   - For lightweight meshes (`< 30k` tris), pass `rasterized=True` to `PolyCollection` and
     save PDF at `dpi=300`.
   - For dense multi-body scenes or B-spline gears (`> 30k` tris), rasterize triangles in C via
     `PIL.ImageDraw.Draw.polygon` sorted back-to-front by camera depth and embed via
     `ax.imshow(..., interpolation="bilinear")`. All text, callout boxes, motion arrows, borders,
     and tables remain **100% crisp vector graphics** in the PDF while keeping files compact
     (`~100–500 KB` per drawing; `< 4 MB` for an 8-page guide) and rendering in seconds.
3. **IKEA visual hierarchy:**
   - Keep already-assembled structure in muted cool gray (`(0.76, 0.80, 0.85)`), active parts
     in signature highlight blue (`(0.24, 0.54, 0.92)`), gears in bronze/dark steel, bearings in
     teal, elastomers in charcoal, and active fasteners + insertion arrows in bold red
     (`#DC2626`).
   - Explode newly added parts strictly along their true physical insertion vector (`±X`, `±Y`,
     `±Z`, or joint axis `v`).
   - Stack multi-column sidebars cleanly (bold label on line 1, wrapped description indented
     below on line 2) to guarantee zero horizontal text collision.
4. **Visual QA is mandatory:** Save PNG previews of **every** page/diagram and inspect **every**
   image with `Read` before presenting deliverables.
