# XYZCube — design brief

## 1. Intent and configuration

Reconstruct the classic 20 mm XYZ calibration cube from `sources/XYZCube.md`. It is one part: three recessed letters identify the positive axes, while the surrounding lands and opposite blank faces give calipers flat surfaces to contact. The blockout is the **unlettered cube**. The pockets are mandatory on the finished part, not cosmetic options. This is a reconstruction from a written description, not a measured replica.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| `sources/XYZCube.md` | text | authoritative | `8e54aef1954dc6fedc71588f8a792119dfe3eed5c03115cf400997b0facef107` | Undated; no revision stated. Supplies the six-face layout, font family and approximate physical ranges in mm. No drawing, outline or mesh. |

## 3. Requirement record

| requirement | value | unit | source | tolerance | status |
|---|---|---|---|---|---|
| Cube edge | 20 on X, Y and Z | mm | `sources/XYZCube.md`, title | CAD span ±0.05; no print tolerance stated | Stated; check three spans. |
| Recessed letters | Front +X: X; right +Y: Y; top +Z: Z | one per face | same, six-side layout | No substitutions, embossing or extra marks | Stated; check pocket floor, section and exterior reading on each face. |
| Blank faces | Back −X, left −Y, bottom −Z | three planes | same, six-side layout | Full 400 mm² face on each | Stated; check areas and inspect all three for markings. |
| Letter family | DejaVu Sans, uppercase | — | same, font paragraph | Weight and revision unspecified | Family stated; record actual face/weight and inspect outlines. |
| Physical capital height | 12–14 | mm | same, Letter Height | Approximate; target 13 | Measure the visible cut outline, not the nominal typesetting point size. |
| Flat caliper land | 3–4 around each lettered face | mm | same, Letter Height | Approximate; interpret as ≥3 on every side and 3–4 at cap and baseline | Source range stated; side-land interpretation inferred. Measure all four edge clearances. |
| Recess depth | 0.8–1.0 | mm | same, Recess Depth | Approximate; target 0.9 | Check each mouth-to-floor distance. |
| Stroke width | 2.0–2.5 | mm | same, Stroke Thickness | Approximate; target 2.25 on representative strokes | Measure perpendicular to the stroke, away from joins and terminals. The 0.4 mm nozzle is the source's rationale, not an added feature or a print test. |

## 4. Coordinate frame, scale, and measurement method

Set the origin at the back-left-bottom corner shared by the three smooth faces. Datum A is the bottom (z = 0); B is the back (x = 0); C is the left (y = 0). Positive X points toward the front, positive Y toward the right, and positive Z upward. Use the source's signs rather than assigning “front” to the conventional front view of a particular CAD application. The cube occupies [0, 20] mm on each axis.

View each face from outside. On the front, screen-right/up are +Y/+Z; on the right, −X/+Z; on the top, +Y/−X. Thus the side letters stand upright and Z reads from the front edge of the top. Center the **visible outline's bounding box**, not the text advance box or glyph centroid, at local (10, 10) mm. Centering and reading directions are reconstruction choices. Scale by the actual cap outline height in millimetres; the source's approximate point sizes are not dimensions to drive the cut. No pixel or mesh measurements, original-model lookup or other scale calibration were used.

## 5. Measurement and inference record

| parameter | value | tolerance | provenance | source / formula / rationale |
|---|---:|---:|---|---|
| `cubeSize` | 20 mm | ±0.01 mm | stated | `sources/XYZCube.md`, 20 mm cube; one constant drives all spans. |
| `glyphHeight` | 13 mm | ±1 mm | inferred | Midpoint of the stated 12–14 mm physical range. |
| `recessDepth` | 0.9 mm | ±0.1 mm | inferred | Midpoint of the stated 0.8–1.0 mm range; shared by the three pockets. |
| `strokeWidth` | 2.25 mm | ±0.25 mm | inferred | Midpoint of the stated 2.0–2.5 mm range; use as the stroke target when sizing/selecting the outline. |

**Acceptance record.** Let L = cube size, d = depth, and Aᵢ and Pᵢ be the area and perimeter of the actual inner section wire for glyph i. The three pockets are disjoint straight cuts. Numerical bounds involving unknown outlines below are sanity checks, not substitutes for identifying the letters.

| acceptance item | nominal value / band | formula or evidence |
|---|---|---|
| Envelope, `spanX`, `spanY`, `spanZ` | min (0,0,0), max (20,20,20) mm; each span 20 ±0.05 mm | Datum convention and stated L. No relief extends past a face. |
| Solid count, core | 1; (10,10,10) mm solid | Single cube; blind superficial recesses never reach the center. |
| `back`, `left`, `bottom` | x, y, z = 0 respectively; outward negative; each 400 mm² ±0.01% | One full plane of area L² per unmarked face. Plane locations use ±0.05 mm unless otherwise noted. |
| `datumA`, `datumB`, `datumC` | through (0,0,0); normals −Z, −X, −Y respectively | Pin plane positions and directions, not areas, across the cube-size edit. |
| `frontLand`, `rightLand`, `topLand` | x, y, z = 20 mm; outward positive | Uncut portion of each face, area L² − Aᵢ. At 13 mm cap height the centered top and bottom lands are each (20−13)/2 = 3.5 mm. |
| `xFloor`, `yFloor`, `zFloor` | x, y, z = 19.1 mm; outward positive | L − d; allow ±0.101 mm for face identification, then check the actual depth. |
| `xDepth`, `yDepth`, `zDepth` | each 0.9 ±0.1 mm | Distance along the corresponding axis between the named land and floor. |
| `xInk`, `yInk`, `zInk` | x, y, z = 19.55 mm respectively; one outer loop and one inner hole each | Station L − d_nom/2 intersects even the shallowest cut and no neighboring glyph. Expected material area is 400 − Aᵢ; compare to the measured floor area rather than assigning an unknown outline a numeric target. Each Aᵢ fits in a 14 × 14 mm box and includes at least one representative straight stroke admitting a 1 mm radius disk. |
| `xLowRim`, `xHighRim`, `yLowRim`, `yHighRim`, `zLowRim`, `zHighRim` | two stations per axis: 2.95 and 17.05 mm; each 400 mm² ±0.01%, one outer loop, no holes | Slice through the land 0.05 mm outside the allowed inscription window on both sides. These six full-square sections detect cuts crossing a rim; measure the whole outline for the final ≥3 mm clearance. |
| Finished volume | 7412–7993 mm³ | V = L³ − d ΣAᵢ. Bound each Aᵢ between π and 196 mm² as above and d between 0.8 and 1.0. Midpoint 7702.5 ±290.5 mm³ is an interval encoding, not a reference measurement. |
| Center of mass | (10,10,10) ±0.80 mm per axis | For homogeneous material, removed volume ≤588 mm³; maximum displacement from the original center along any axis ≤588 × 10 / (8000 − 588) = 0.794 mm, rounded up. Actual center need not be symmetric. |
| Finished surface area | No independent numeric target | For vertical pocket walls, the floor replaces the opening area, so S = 6L² + d ΣPᵢ. Record perimeters from the selected outlines before comparing this formula to the STEP. |
| Blockout volume | 8000 mm³ nominal; band 7760–8240 mm³ | L³, ±3% checkpoint band; the same min/max envelope applies. Do not cut any lettering at blockout. |

**Edit checks.** Increasing L from 20 to 21 mm moves the positive faces and re-centers each unchanged glyph; ΔV = 21³ − 20³ = +1261 mm³ and each span grows 1 mm. Increasing d from 0.9 to 1.0 mm leaves all spans unchanged and gives ΔV = −0.1 ΣAᵢ mm³ (areas in mm²). Use the decrease test until the outlines are known, then compare this exact delta using the three baseline floor areas. The declared feasible depth sweep is 0.8–1.0 mm inclusive; it changes no datum plane.

## 6. Defaults retained

Use millimetres and degrees. The ±0.05 mm envelope gate and other digital comparison tolerances are not manufacturing tolerances. Treat the nominal cube edges as sharp, the pocket floors as flat, and the pocket walls as perpendicular to the land: no edge break, draft or fillet is specified. Material, density, print settings and surface finish are unspecified. Do not claim a mass or print accuracy.

## 7. Unrepresentable or low-confidence features

**Required final review:** Capture six labeled, face-on views of the exported part. Identify X on +X, the Y fork over its stem on +Y, and a non-mirrored Z on +Z; verify the three opposite faces have no marks. For each positive face, compare the inner section wire to the chosen DejaVu Sans capital and record the actual font weight, physical cap height, four edge lands, and representative stroke widths (X diagonal; Y stem and arm; Z bar and diagonal). Measure width normal to two opposed stroke edges, away from joins and tips. An outline may pass the loop and depth tests while spelling the wrong letter. The 0.8–1.0 mm pockets are too shallow for a void probe 1 mm clear of both mouth and floor; use sections and floor distances instead.

- Which DejaVu Sans weight, version and exact outlines did the original use? Try an unmodified family outline at physical height first; do not assume Regular or Bold is historical fact. Disclose any contour adjustment needed to meet the stroke range.
- Did 3–4 mm mean every side land, or the cap-height margins with wider side lands allowed? Preserve natural proportions rather than stretching a narrow glyph just to reduce its side lands. Keep all four lands continuous and at least 3 mm; report wider side lands.
- Were the visible outlines centered, and which edge of the top face was the base of Z? Use the reproducible placement in section 4 pending comparison.
- Which exact cap height, representative stroke width and recess depth within the stated ranges match the original? Use the midpoint targets, not a claim of an exact match.

## 8. Blockout checkpoint log

| iteration | bbox measured | volume measured | verdict | adjustment |
|---|---|---|---|---|
| 1 | (0, 0, 0) to (20, 20, 20) mm | 8,000 mm³ | Pass. The exported STEP has one valid solid with six planar faces and 0 mm maximum envelope error. | None |
