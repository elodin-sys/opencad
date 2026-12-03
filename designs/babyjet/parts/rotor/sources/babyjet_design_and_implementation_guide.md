# BabyJet: design and implementation guide

Revision BJ-0, 2026-11-03. **Source design for an assembly; no hardware has been qualified or tested.**

BabyJet is a cold-flow, electrically driven, enclosed benchtop axial-flow demonstrator. Its purpose is to **model, assemble, spin and measure one credible rotor/stator flowpath in opencad**. It is not a flight engine, a combustion-ready turbine, or a pressure vessel. No fuel, heater, combustor, turbine wheel, thrust nozzle or flight installation belongs to this design.

This document, [the editable meridional schematic](babyjet_meridional.svg), [the initialization intent](babyjet_initialize_intent.md) and [the decision record](design-decisions.md) form a standalone source package. Dimensions in this guide govern over schematic proportions. Nothing here asserts a CAD, CFD, structural or bench result.

**Provenance key, used throughout:** **R** = requirement stated in the BabyJet task; **I** = new inferred BabyJet design choice, with rationale; **D** = arithmetic derived from identified inputs; **E** = illustrative assumption, not a prediction; **U** = unverified hardware input. Unless otherwise marked, numerical dimensions, tolerances, durations and stop limits below are **I**, not inherited facts or measured values. Units are mm, degrees, kg, s, Pa and rpm unless written otherwise. Temperatures are °C.

The organizational source is the **original committed** `designs/axjet-c2/sources/axjet_design_and_implementation_guide.md`, obtained with `git show HEAD:designs/axjet-c2/sources/axjet_design_and_implementation_guide.md`. Its SHA-256 is `c40b531fa23522311faeef914583f07ccabf09f123bd24fbb9fe16b467501490`, verified during this source-design task. Only its organization, station discipline, provenance, analysis ladder and test planning are reused. Its numbers, performance claims, materials, hot section and manufacturing assumptions are not BabyJet inputs.

## 1. BabyJet in one page

| Item | Baseline and reason | Provenance |
|---|---|---|
| Architecture | One axial rotor followed by one stationary vane row; electric motor behind the stator, using the motor's own bearings | R; I arrangement avoids a separate shaft/bearing stack |
| Custom parts | Three one-solid designs: `rotor`, `inlet-duct`, `stator-duct`; the last includes motor support | I: cylinders, plates, holes and patterns |
| Rotor | Ø100 tip, Ø40 hub; six untwisted flat blades, chord 24, true thickness 4, signed pitch −45° from +z toward +θ | I: hand-sized rotor, thick roots, one repeated primitive |
| Stator | Six straight axial vanes, axial chord 20, tangential thickness 4; fused to inner carrier and outer duct | I: visible, robust support and qualitative straightening |
| Duct | ID106, OD114, z −60…120; Ø130 mating flanges at z30…40 | I: 180-long constant-bore flowpath with removable front |
| Running interfaces | Tip gap 3 nominal; rotor hub to stator carrier 10 nominal; no labyrinths | I; D from dimensions |
| Speed | 1,500 nominal; command ceiling 1,500; independent trip 1,800; **absolute maximum 2,000** | I: low-thousands operation, with margin for shutdown overshoot |
| Tip speed | 7.854 m/s nominal; 10.472 m/s at maximum for nominal Ø100 | D; maximum as-built Ø100.5 gives 10.524 m/s |
| Energy | Complete rotating-train inertia **≤2.0×10⁻⁴ kg m²**; energy ≤2.468 J at nominal, ≤4.387 J at maximum | I inertia cap; D energy ceilings rounded upward; actual train U |
| Materials | Stationary parts may be FDM; proposed spinning rotor is one-piece machined virgin POM with documented material and process | I selection; hardware qualification U |
| Guard | Separate metal containment band plus closed, ventilated, bolted enclosure, offset end baffles and access protection | R physical guarding; I concept, U containment adequacy |
| Useful result | Stable +z flow and repeated positive signed static pressure difference above its uncertainty; log RPM, vibration and temperature | R intent; I measurement procedure |
| Simulation | At most two inexpensive cold-flow mesh levels; unavailable or unresolved is an honest, non-blocking CAD outcome | R; no FEA/modal prerequisite for CAD |
| Exclusions | No OPR, efficiency, stall margin, thrust, mass optimization, exact airfoil, precision blend or edit-response gate | R |

The rig stays open to ambient through guarded air paths. The numerical inlet/outlet caps are boundary surfaces, never physical closures. Low energy reduces the hazard; it does not establish fragment containment. **A CAD pass does not authorize a spin.**

## 2. Requirements and success gates

Modelability comes first, followed by generous placement, guarding, a connected fluid volume, flow direction and measurable pressure sign. Performance optimization waits.

| Gate | Evidence required | What may remain unavailable |
|---|---|---|
| M1-CAD | Three valid single solids; repeatable exports and geometric properties; six fused blades and six fused vanes; correct handedness; one revolute joint; clearance and interference checks over one rotor pitch; one connected air region with inlet/outlet | Simulation and all bench results |
| M1-flow diagnostic | A physically driven cold-flow case with +z net flow and finite positive pressure difference, **or** an explicit unavailable/unresolved result | Solver access, mesh resolution and validation coverage; no numerical result is invented |
| Release to spin | Material/process and retention review; actual rotating inertia and speed bound; guard/fragment-path review; measured cold clearances; working protections and calibrated stop sensors | A structural or modal solver is not mandatory; hand checks and hardware evidence are mandatory |
| M1-bench | Guarded stepped runs through nominal speed; RPM, vibration and temperature within limits; +z flow; three repeat pressure measurements whose lower uncertainty bounds are positive | Efficiency, stall margin, calibrated flowrate and full aerodynamic map |

Report these separately. “M1-CAD passed; bench pending” is legitimate. “Complete milestone 1” requires the bench evidence too. If pressure is indistinguishable from zero, retain the CAD result and mark the pressure demonstration unachieved; do not raise the speed limit or relabel noise as success.

## 3. Architecture, coordinates and stations

The origin is on the axis at the nominal front of the rotor blade-row envelope. **+z is downstream**, +x is up, and y completes a right-handed system. Radius is `sqrt(x²+y²)`. Positive θ is rotation from +x toward +y about +z. Describe rotation by this vector convention, not an ambiguous “clockwise” view. All custom-part source frames may use this same assembly frame to avoid placement offsets.

![BabyJet architecture schematic](babyjet_meridional.svg)

The section is an architecture drawing, with projected blade-row envelopes and conceptual guarding; it is not a manufacturing section or containment design. All dimensions are new BabyJet choices (**I**) or their arithmetic (**D**); the AXJET source provides organization only.

| Station / feature | z | Outer air radius | Central obstruction radius | Meaning |
|---|---:|---:|---:|---|
| 0 | outside rig | ambient | — | Record ambient pressure and temperature; no prescribed flight state |
| 1 | −60 | 53 | 0 | Full-disc inlet boundary, open through enclosure air path |
| 2 / upstream taps | −30 | 53 | 0 | Two opposed flush static taps; pressure `p2` |
| Rotor hub front | −5 | 53 | 20 | Blunt hub is acceptable; no nose cone needed |
| R1 row envelope | 0…20 | 53; blade tip 50 | 20 | Actual plate axial extent 0.1005…19.8995, D |
| Rotor hub rear | 25 | 53 | 20 ending here | Adapter ends at the same rear plane |
| Exposed shaft | 25…35 | 53 | 3 | Ten-long gap to stationary carrier |
| S1 / carrier front | 35 | 53 | 22 | Six axial vanes begin; duct mating plane |
| Motor front face | 39 | 53 | carrier 22 | Motor attaches behind four-thick front web |
| 2.5 / stator exit | 55 | 53 | 22 ending here | Carrier and vane row end |
| Motor body | 39…89 | 53 | motor 18, behind carrier | Assumed purchased envelope; not a catalog assertion |
| 3 / downstream taps | 100 | 53 | 0 | Two opposed flush static taps; pressure `p3` |
| 9 | 120 | 53 | 0 | Full-disc outlet boundary, open to ambient through guarding |

Stations 2 and 3 have the same full circular duct area. Their differential is a **local wall-static pressure rise across the installed rotor, stator and motor obstruction**, not a stage total-pressure ratio. The short downstream settling length and residual swirl are potential measurement biases; they belong in the uncertainty assessment. No station pressure or flow is prescribed as an expected result.

## 4. Dimensions, interfaces and tolerances

### 4.1 Nominal custom geometry

| Part / feature | Definition | Simplicity rationale |
|---|---|---|
| `rotor` hub | Solid Ø40 cylinder z−5…25 before mounting pockets | Broad, thirty-long central support |
| Rotor blades | Six plates, chord 24 × true normal thickness 4; centered at z10; radial seed coordinate 16…51; trim complete rotor to radius 50 | One extrusion, one circular pattern and a cylinder trim |
| Rotor rear sleeve pocket | Ø20.5, z5…22 | Loose envelope for adapter sleeve; no interference fit |
| Rotor rear flange pocket | Ø34.5, z22…25 | Open rear counterbore for positive adapter attachment |
| Rotor attachment holes | Three Ø3.5 axial through-holes on PCD28, θ0/120/240°, z−5…22 | M3 clearance, no modeled threads; actual adapter must match |
| `inlet-duct` | Tube ID106 / OD114, z−60…35; integral flange OD130, z30…35 | Single bore and one accessible butt joint |
| `stator-duct` outer body | Tube ID106 / OD114, z35…120; integral flange OD130, z35…40 | Stator carrier and outlet tube are one solid |
| Stator vanes | Six radial plates at θ0/60/120/180/240/300°, z35…55; tangential thickness 4; seed radial coordinate 20…55 | Overlap with both central carrier and duct, not face-only contact |
| Stator inner carrier | OD44, z35…55; front web z35…39 with Ø12 shaft hole; rear sleeve ID37, z39…55 | Wide support; generous shaft clearance; motor body fit is loose |
| Motor mounting holes | Two Ø3.5 through web on PCD25, θ90/270° | Provisional two-M3 face-mount envelope, U catalog compatibility |
| Duct flange holes | Four Ø4.5 through each flange on PCD122, θ45/135/225/315° | Purchased M4 bolts, washers and locknuts; no threaded plastic joint |
| Static taps | Two Ø2 radial holes at z−30 and two at z100, at θ0/180° | Opposed ports averaged with matched tubing; omit tube interiors from CAD |

The flange holes have 1.75 radial material beyond their outer edges: `(130−122)/2−4.5/2`. Use washers and modest clamp loads appropriate to the actual stationary material. Catalog hardware and its head/washer clearance must be checked before fabrication; a coarse cylindrical envelope is sufficient for initial CAD.

### 4.2 Purchased interface envelopes

| Item | Inferred envelope | Hardware release requirement |
|---|---|---|
| Motor housing | Ø36 ×50, z39…89; front face at z39 | Two compatible face screws; motor own bearings rated for actual overhung rotor and axial/radial loads |
| Motor shaft | Ø6; exposed upstream to z14, front bearing location supplied by manufacturer | Actual shaft fit, runout, direction, endplay, material and projection documented |
| Clamping adapter | Sleeve Ø20, z10…22; flange Ø34, z22…25; Ø6 shaft interface; three M3 attachment positions PCD28 | Matched clamp/flange product or separately documented adapter; torque transfer and positive axial retention, not glue or friction in printed plastic |
| Engagement | Shaft overlaps adapter over z14…25: 11 nominal | U: supplier minimum engagement and clamp tool access must be satisfied |
| Base / tube supports | Rigid purchased base and two tube clamps, near z−45 and z105 | Secure to bench; react motor torque without distorting bore; verify balance/access |

These are **unselected catalog envelopes** that make a reviewable CAD architecture, not fabricated catalog specifications. The rotor/adapter holes and pockets are provisional interfaces. Assemble and tighten the adapter with the front duct removed. If a chosen clamp needs a radial access hole or different bolt pattern, resolve that simple interface before manufacture through an explicit source revision; do not hide an inaccessible screw in the release model. Purchased internal bearings need not become separate modeled parts. A single logical purchased `drive-train` represents shaft, adapter and motor rotor for motion/inertia; the stationary motor envelope represents its housing.

### 4.3 Tolerance and clearance budget

Default fabrication tolerance is **±0.5** on general lengths and diameters, and **±2°** on flat-blade pitch. This permits stationary FDM prototypes and simple polymer manufacture. **Catalog mating interfaces are exceptions:** the Ø20.5 and Ø34.5 pockets are provisional nominal envelopes, not ±0.5 fits to an assumed adapter. Before manufacture, size them against the actual adapter to retain at least **0.3 diametral free clearance**, confirm free seating and check centered assembly/runout against the overall gap budget. The motor/adapter supplier's shaft fit, screw engagement and retention requirements govern their real interfaces. Blade true thickness must be **at least 3.5** after manufacture; a missing, cracked or visibly warped blade is rejected. Deburr without making sharp thin edges; no exact edge radius or root fillet is required by CAD.

| Interface | Nominal | Worst-case / physical acceptance |
|---|---:|---|
| Rotor tip to duct | `(106−100)/2 = 3` radial | Diameter tolerances leave 2.5 centered; allow 0.5 total eccentricity/setup error → **cold measured gap ≥2.0**, through a full turn |
| Rotor hub / adapter rear to carrier front | `35−25 = 10` axial | Face errors total 1 plus axial setup/endplay allowance 1 → **cold gap ≥8.0** |
| Rotor plate rear to vane front | `35−19.8995 = 15.1005` axial | Remains above 13 with the same two-mm allowance; not a precision aerodynamic spacing |
| Shaft to web hole | `(12−6)/2 = 3` radial | **Cold measured clearance ≥2.0**; exclude intended internal bearing/adapter contacts |
| Running reserve | 0.5 radial and 1.0 axial from accepted cold gaps | Gives a design allowance of **≥1.5 radial / ≥7 axial**; this is a reserved budget, not a predicted deformation |

Measure actual cold gaps; dimensional bookkeeping alone cannot establish alignment. A rub, loosening, excessive endplay or vibration invalidates the running reserve. Verify the manufactured maximum tip radius when recomputing tip speed and inertia. CAD should reproduce nominal tip gap 3 within a practical digital measurement tolerance of 0.1; it need not mimic manufacturing worst cases. Final hardware acceptance uses the measured floors above.

## 5. Rotor and stator definition

For the seed rotor blade, let `e_r` point along +x, `e_theta` along +y and `e_z` along +z. Use a rectangular 24 ×4 section with chord direction `(e_z−e_theta)/√2` and thickness direction `(e_z+e_theta)/√2`, centered at z10. Extrude radially from local coordinate 16 to 51, pattern at 60° intervals, fuse to the hub and trim at radius 50. The maximum axial projection is `(24+4)/√2 = 19.79899`; hence the small margin inside z0…20. At the inner seed end, even the largest tangential corner is at radius `sqrt(16²+[(24+4)/(2√2)]²) = 18.8149 <20`, ensuring a positive-volume root overlap. No spline, loft, airfoil file, root-radius family or tangent-only union is required.

Positive rotation is +θ. With this pitch, the blade normal has positive θ and +z components; advancing the plate in +θ is intended to drive air toward +z. This establishes the design handedness, **not** a pumping performance guarantee. Check the sign in CAD orientation and confirm the air direction on the guarded rig. Blades occupy most of the row height; they must not be simplified away into a solid disc.

Stator vanes are straight, uncambered axial plates, not a claimed complete deswirler. Their 20-long, four-thick sections fuse into both the OD44 inner carrier and the ID106 / OD114 outer tube. The radial seed extends two into each support. Six vanes deliberately reuse a simple 60° pattern; prime blade/vane counts and acoustic optimization are not required. Sharp modeled corners are acceptable. Hand deburring and optional large simple edge breaks may improve handling, but precision blends must not become a success gate.

## 6. Parts, drive and instrumentation

| Body / equipment | Kind and quantity | Baseline scope |
|---|---|---|
| `rotor` | Modelled, 1 | One fused solid, six blades plus hub and simple attachment voids |
| `inlet-duct` | Modelled, 1 | Front tube, flange, bolt holes and upstream taps |
| `stator-duct` | Modelled, 1 | Rear tube, flange, six vanes, carrier, motor holes and downstream taps |
| `motor-fixed` | Purchased envelope, 1 | Stationary housing; internal bearing details omitted |
| `drive-train` | Purchased logical moving envelope, 1 | Motor rotor/shaft/adapter and rotating fastener inertia counted once |
| Fastener set | Purchased | Four M4 flange bolts with washers/locknuts, two motor M3 screws, three rotor M3 screws plus supplier retention hardware; lengths from actual engagement |
| Base and clamps | Purchased envelopes | Two tube supports and secured base; no custom precision bearing housings |
| Guard assembly | Purchased/fabricated test-fixture envelope | Metal band, closed outer housing, offset ventilating baffles, fixed access screens, fastenings and interlock |
| DC motor supply and controller | Purchased | 12 V nominal isolated supply; input current limited to 2 A, ≤24 W electrical; adjustable low-speed drive with independent shutdown |
| RPM / vibration / temperature | Purchased | RPM sensor plus independent overspeed channel; accelerometer at stationary motor support; motor/front-support contact temperature sensor |
| Pressure instruments | Purchased | Bidirectional differential sensor, nominal ±125 Pa range, 0.1 Pa display resolution or better; calibration must support actual uncertainty |
| `air` | Derived, 1 fluid body | One connected wetted region; no physical solid part |

The 24 W input ceiling is an **I electrical availability limit**, not the fan's power demand. Prefer an inner-rotor direct-drive motor with no external spinning can and no high-speed gearing. Nominal shaft torque demand is unknown. Use a torque/current limit corresponding to no more than **0.05 N m** at the shaft where the chosen motor's torque constant permits this; at 1,500 rpm that is 7.85 W mechanical. If the selected drive cannot start and hold nominal speed within these limits, investigate friction, alignment and motor choice. Do not raise the ceiling as an unrecorded tuning step.

The complete drive must satisfy the 2,000 rpm bound even under a controller fault. A 1,800 rpm trip alone is not proof: determine sensor delay, cutoff delay, available acceleration and coast behavior, and show the worst speed stays below 2,000. Prefer a motor/supply combination whose verified maximum no-load speed also stays below that ceiling. Loss of speed feedback cuts power. No active braking or automatic restart is needed; retain guarding throughout coast-down.

## 7. Material and manufacturing plan

Stationary ducts and stator may be printed in a documented ambient-service polymer with enough perimeters/material to make the four-thick walls and vanes substantially solid. No sparse infill may be mistaken for the intended load-carrying vane or motor mounting web. Inspect print fusion, flange crushing and fastener seating. The guard band and primary fragment barriers are metal test-fixture components, not printed containment.

The initial rotating article is proposed as **one-piece machined virgin POM**; use density 1,420 kg/m³ only for preliminary arithmetic (**E**, confirm the actual grade). Its thick planar blades can be made without airfoil tooling; the shop must confirm the process and access. A printed rotor may demonstrate fit and CAD but is **not released to spin by this guide**. An FDM spinning rotor requires a separate material/process and layer-direction assessment, representative evidence and explicit release within the same speed/energy limits. Generic bulk polymer strength is not evidence for a printed root.

Before spin, record stock/grade, process, part identity, dimensions, inspection and actual mass. Reject damaged, cracked, delaminated, repaired or unknown-material rotors. Balance the assembled rotor/adapter using a suitable shop procedure, then verify vibration at the low-speed steps. Do not add casually glued balance weights or drill blade roots. No tight balance grade, surface finish number, CMM airfoil audit or operating-life claim is inherited from AXJET. Catalog bearing fits and fastener retention remain real engineering interfaces even when their CAD envelopes are coarse.

## 8. Sizing, energy and containment checks

All calculations here are arithmetic checks, not simulation or hardware validation. Appendix A reproduces them without CAD libraries.

### 8.1 Flow area, speed and plausible measurement scale

| Quantity | Value | Interpretation |
|---|---:|---|
| Full bore area `π53²` | 8,824.734 mm² | D, inlet and outlet discs |
| Annulus beside Ø40 rotor hub `π(53²−20²)` | 7,568.097 mm² =75.681 cm² | D, includes tip-clearance annulus; excludes blade blockage |
| Swept blade annulus `π(50²−20²)` | 6,597.345 mm² | D, not the duct's complete flow area |
| Stator annulus before vanes `π(53²−22²)` | 7,304.203 mm² | D |
| Stator area after approximate blockage `−6×4×31` | about 6,560.203 mm² | D approximation, not a precisely audited throat |
| Bare motor-plane annulus `π(53²−18²)` | 7,806.858 mm² | D |
| Nominal tip speed `2π×1500/60×0.05` | 7.854 m/s | D |
| Maximum nominal tip speed | 10.472 m/s | D at 2,000 rpm; 10.524 for maximum as-built radius 50.25 |
| Nominal tip dynamic pressure `½ρU²`, ρ=1.20 | 37.011 Pa | E density; D scale, **not pressure rise** |
| Maximum tip dynamic pressure | 65.797 Pa | Same nominal geometry; not a pressure limit proof |

For instrument sizing only, suppose annulus velocity were **1…3 m/s** (**E**, not an imposed design flow). Then `Q=A V` gives **0.00757…0.02270 m³/s**, **454…1,362 L/min**, and **0.00908…0.02725 kg/s** at assumed density 1.20. If the pressure rise were **2…10 Pa** (**E**, not an acceptance band), fluid power `Q Δp` would be **0.015…0.227 W**. At the middle illustrative velocity 2 m/s and 5 Pa, it is 0.0757 W. Shaft/electrical power will be higher by unknown aerodynamic, bearing, controller and motor losses; no assumed efficiency converts this illustration into a motor performance promise.

Flat thick plates, large leakage and a short straight stator may give weak pressure rise. The +2…+10 Pa illustration merely motivates a sensitive bidirectional sensor. Only measured `Δp−U95>0` establishes success. Do not prescribe the illustrative flow and then claim it proves the rotor's pumping direction.

### 8.2 Rotating inertia and hand load checks

The controlling quantity is **J_total**, including the custom rotor, motor internal rotor, shaft, adapter, screws and every other rotating item about the actual spin axis. Static motor-housing mass is excluded. Use CAD inertia with confirmed densities and supplier data, measured inertia, or conservative mass/radius bounds for hidden purchased parts. Do not count the same shaft twice. Missing purchased inertia blocks spin release.

For a conservative nominal custom-rotor bound, count a full Ø40×30 hub plus six **untrimmed** 35×24×4 plates, without subtracting overlap, mounting pockets or holes. At assumed POM density 1,420:

- Gross volume bound = **57,859.112 mm³**, mass bound = **0.082160 kg**. This is not a tightly tuned CAD expected volume.
- Use exact solid-cylinder hub inertia plus each gross plate's entire mass at the trimmed radius 0.05: **J_rotor ≤8.2275×10⁻⁵ kg m²** for nominal dimensions and that density. This intentionally overcounts root overlap and blade mass.
- The complete-train cap **2.0×10⁻⁴ kg m²** leaves about **1.1773×10⁻⁴ kg m²** for purchased moving items at those nominal inputs. Recompute with actual dimensions, mass/density and hardware; do not assume that remainder is measured.
- `E=½Jω²`: at the inertia cap, the calculated energies are **2.467401 J at 1,500**, **3.553058 J at 1,800**, and **4.386491 J at 2,000 rpm**. Round conservative ceilings upward: complete train **≤2.468 J**, **≤3.554 J**, and **≤4.387 J**, respectively. The inertia budget and speed limits are unchanged; the energy budget is not a claim that energy below five joules is intrinsically safe.

An untrimmed plate has mass 4.7712 g. Placing all of it at radius 50 gives a conservative nominal centrifugal-force estimate of approximately **10.464 N** at 2,000 rpm; divided by the gross 24×4 section, this is **0.109 MPa**. A uniform radial-strip calculation `ρ ω²(rt²−rh²)/2` gives **0.0654 MPa**. These small membrane numbers exclude root stress concentration, bending, defects, creep, fatigue, mounting holes, imbalance and retention failure. They motivate a low-speed thick polymer rotor; they do not certify it. Review material data and load paths, including drive torque, overhang and axial pullout, before spin. No modal/FEA result is required merely to finish CAD.

### 8.3 Guard concept and release check

Reserve a metal band with **ID150, nominal wall 2, z−30…75** around the rotor and stator flanges, inside a closed ventilated enclosure with internal planning envelope **360 axial ×260 wide ×260 high**. These are **I packaging allowances**, not qualified containment dimensions. The Ø130 flanges fit with 10 radial clearance inside the nominal band. The primary band covers the rotor row; the enclosure, end panels and offset baffles must also intercept oblique/axial fragments. Screens prevent access but are not automatically fragment barriers. Avoid a direct path from the rotor to an operator through inlet, outlet, seams, cable holes or windows. Use fixed metal panels for initial tests; observation may use remote sensors/camera behind protected geometry. The upstream tap plane coincides with the band's front edge at z−30: route tubing upstream around that edge and through protected enclosure routing; do not assume an unreviewed hole through the containment band.

Before release, a competent test-fixture reviewer must document the **4.387 J initial stored rotational-energy ceiling plus actual fragment mass, speed, shape and impact direction**, and check band material, seams, end barriers, fasteners, mounting and vent paths against documented containment capability or suitable independent qualification evidence. Include energy and torque the motor can deliver before power is removed, potential jams and repeated impacts; the stored-energy number alone is not the complete event budget. A conservative supply-energy screen is `E_event ≤ E_rotating + P_input,max × t_cutoff + E_other`, using a verified worst-case cutoff time and any independently stored electrical energy; it is not an impact-containment proof. Loss of the speed signal for 0.2 s is a detection threshold, not an assumed bound on the complete cutoff response. A per-blade nominal kinetic-energy bound is about **0.262 J** under the plate approximation, but release of adapter/rotor pieces must also be considered. A thin-metal energy-absorption calculation or a statement that “2 mm is enough” is not accepted as proof. Do not perform a destructive rotor burst experiment as an informal substitute.

Retain enclosure interlock and remote power cut; keep everyone out of potential release paths. The guard must remain ventilated; never blank the inlet or outlet to build pressure. This source package leaves containment adequacy **U** and therefore grants no spin authorization.

## 9. Assembly sequence

1. Inspect the three custom solids/parts, remove debris, and verify the actual motor/adapter match the documented interfaces. Check blade/vane count and handedness. Perform hardware qualification items before any powered assembly test.
2. Mount the motor on the rear of the carrier web using its specified screws and engagement; support the housing without distorting it. Route wires through a secured path away from the rotor and airflow openings. No separate custom bearings are added.
3. Secure the matched adapter to the motor shaft and attach the rotor with its three retained axial screws. Confirm shaft engagement and tool access, torque transfer and positive axial retention. Follow supplier tightening requirements; do not invent torque values for unselected hardware.
4. With power disconnected and front duct off, turn the rotor by hand; inspect carrier/shaft gaps and the ten-mm nominal axial gap. Measure shaft endplay and rotor runout. No rotor balance weight or protruding fastener may compromise clearance.
5. Bring inlet-duct and stator-duct butt flanges together; install four M4 through-bolts with washers/locknuts. Use the loose bolt clearance to align the bore, then measure minimum tip gap over a full turn. Hold the duct in the two base clamps and recheck after tightening. Flange contact is an intended interface, not interference.
6. Connect the four static taps with matched tubing, sensors and protected wiring. Confirm pressure sign by applying a known small pressure to the downstream sensor connection. Remove any loose tracer/test material.
7. Install and inspect the qualified band, outer enclosure, baffles, access screens and interlock. Check that airflow paths stay open. Verify the E-stop, overspeed logic and sensor-loss shutdown without deliberately overspeeding the rotor.
8. Record build identity, actual clearances, rotating inertia bound, source revision, motor/adapter identification, guard release and calibration IDs. Only then follow the staged operating cases.

## 10. Operating cases and stop conditions

All temperatures and vibration limits are conservative **I project stop limits**, not claims of compliance with a machine standard. Use the lower limit if the selected motor, polymer or sensor requires it. Ambient test range is **15…30°C**, chosen to exclude hot/cold material behavior from the first experiment; record actual ambient density inputs if reporting mass flow.

| Case | Speed rpm | Maximum initial dwell | Purpose |
|---|---:|---:|---|
| `fit` | 0 | unpowered | Assembly, hand rotation, clearance and electrical checks |
| `first-spin` | 300 | 10 s | Verify rotation, gross vibration and shutdown |
| `low` | 600 | 30 s | Confirm +z air motion and instrument response |
| `intermediate` | 1,000 | 30 s | Check trend, retention and temperature before nominal |
| `nominal` | 1,500 | 60 s per run, three runs | Pressure-sign evidence and repeatability |
| `trip-check` | simulated sensor signal corresponding to 1,800 | no live overspeed trial | Demonstrate independent cutoff and failure handling |
| `maximum-bound` | 2,000 | **not an operating run** | Hand energy/speed/guard bound only |

Increase speed gradually under observation; never command above nominal during M1. Inspect after each initial step at zero speed with power isolated. For nominal repeats, allow the housing to return within **5°C of starting ambient** so slow heat accumulation is not hidden. Do not claim endurance or unattended operation from these short runs.

**Cut motor power immediately** on any of the following:

- RPM at or above **1,800**, overspeed-channel fault, or loss of a valid speed signal for **0.2 s**. The independently demonstrated transient bound must still remain below **2,000**.
- Motor/support vibration above **2.5 mm/s RMS** in a measured **5…500 Hz** band, or above **twice the established stable same-speed baseline** (above the instrument noise floor). At the first run use the absolute limit; record a baseline only after stability is established. Loss or invalidity of vibration data also cuts power. Obvious rattling, rubbing or visible motion requires a stop even below the numerical limit.
- Motor/front-support temperature **≥45°C** or **≥15°C above the measured starting ambient**, whichever occurs first; a failed temperature channel also stops the test. This deliberately low ceiling limits uncertainty in polymer stiffness and small-motor cooling.
- Guard opened/loose, interlock failure, mount movement, smoke, electrical smell, damage, loose hardware, debris ingestion or rotor contact. Unexpected current rise/current-limit saturation, inability to hold speed, blocked ventilation or a pressure reading outside sensor range also stops the run.

Use at least **2 ksample/s** vibration sampling with appropriate anti-aliasing, log RPM at **≥20 Hz**, differential pressure at **≥20 Hz**, and temperature at **≥1 Hz**. The independent speed trip is a protection function, not the 20 Hz logger. Sensor bandwidth/calibration and RMS integration must actually resolve the low shaft frequencies (5 Hz at 300 rpm, 25 Hz at nominal). If they do not, the vibration gate is unavailable and spin release is pending. Keep the guard closed through power-off coast-down; confirm zero speed before isolating power and opening. No automatic restart.

## 11. Pressure and flow test

Use matched upstream/downstream tubing and average the two opposed taps at each station. Flush holes must have no burrs or protruding tubes facing the flow. In the same assembled/guarded configuration, establish zero before and after each run, verify sensor sign, and record ambient and raw data. No outlet throttle, blocked inlet, external blower or blowing tracer feed may supply the pressure rise under test.

Report `Δp = p3−p2` in Pa. Estimate an expanded **U95** in Pa including calibration, resolution, zero drift, repeatability, tube leaks and port bias. Opposed-port disagreement and short-duct/swirl sensitivity require investigation; do not simply divide temporal noise by √samples and ignore systematic bias. An uncertainty target of **U95≤1 Pa** is an **I instrument-selection goal**, not a guaranteed specification. A larger, honestly assessed uncertainty can still pass if the lower bound is positive.

At nominal speed, wait for a steady interval, then use the final **20 s** of each of three at-most-60-second runs. For **each run**, require finite mean Δp and **`mean(Δp)−U95>0`**, with stable speed within **±5%** of nominal and no stop event. Retain all three raw logs and zero checks. Example only: +3.0 Pa ±0.8 Pa passes sign; +0.5 Pa ±0.8 Pa does not. If the rig never settles, the result is unresolved rather than a selected favorable sample.

Establish +z flow independently using a secured velocity probe or external, noncontact flow indication that introduces no ingestion hazard. Optional room-temperature tracer visualization must not add a heat source or imposed jet, and needs fixture-specific approval; simulation “smoke” can simply mean passive streamlines. Calibrated airflow is useful later but not an M1 acceptance target. A tiny positive sign is useful evidence; neither thrust nor efficiency is inferred from it.

## 12. Simple analysis and test ladder

| Level | Work | Evidence / stopping rule |
|---|---|---|
| A, mandatory source arithmetic | Appendix A; review dimensions, handedness, flow area, inertia and energy | Correct units, explicit assumptions; no solver |
| B, mandatory future CAD | Build/export three parts; assemble one joint; check clearances and connected fluid region | Independent STEP measurements and exported-solid validity; not stage self-report alone |
| C, optional coarse cold flow | One incompressible ambient-air rotating-region case; if useful, one globally finer mesh | At most two levels; +z net flux, finite pressures/torque, conservation; quantitative status honestly unresolved unless evidence supports resolution |
| D, mandatory before powered hardware | Hand energy/load/retention checks and guard review; actual interfaces and protections | Hardware release evidence; no mandatory modal or structural solver |
| E, guarded bench | Cases in section 10, pressure protocol in section 11 | Observed RPM/vibration/temperature and signed pressure, not simulation promises |

For C, use assumed ρ=**1.20 kg/m³** and dynamic viscosity **1.8×10⁻⁵ Pa s**, nominal **1,500 rpm**, stationary casing/stator/motor surfaces and the correctly rotating rotor/shaft surfaces. Prefer equal ambient external reservoir conditions with boundaries that permit inflow/outflow naturally (e.g. ambient inlet total pressure and ambient outlet static pressure in an appropriate open-boundary formulation). Do not enforce equal static pressure at both internal comparison planes. Extract `p2` and `p3` at their internal wall-tap locations; external boundary pressures are not the observable. The rotor must supply the work and determine net flow.

Start with roughly **4 mm** background cells and **1 mm** near blade/stator surfaces and the tip gap; a second level, if justified, uses **3 mm /0.75 mm** globally and locally. These are **I cost choices**, not sufficient-resolution claims. The nominal three-mm gap has only about three or four local cells: pressure accuracy can remain poor. Budget **15 minutes per mesh level**, one case, up to **1,000 iterations**; stop and record unavailable/unresolved if the backend or mesh fails, resource cost exceeds the budget, or fields do not settle. No extra solver installation, large mesh campaign or optimization is a CAD prerequisite.

Record signed inlet/outlet flux, continuity error, pressure difference, torque sign, residual history and final window stability. A continuity mismatch below **5%** of the larger absolute throughflow is an **I coarse diagnostic**, meaningless as throughflow tends to zero; check the absolute residual and classify ambiguous flow unresolved. Opposite flow, nonfinite pressure or negative work transfer calls for boundary/handedness review. A solver that supports only prescribed positive flow may exercise meshing, but it **cannot establish rotor-driven direction** and must be labeled accordingly. An actuator-disc or prescribed pressure jump is not proof of the actual blades.

One mesh gives no convergence estimate. Two meshes may provide a useful sensitivity comparison but do not automatically resolve a prediction. Quantitative evidence additionally requires the project's mesh-ladder policy and solver/quantity coverage in `docs/validation-envelope.json`; absence of either means **unresolved**, without blocking CAD. Do not manufacture coverage or edit truth cases. No structural, modal, thermal, acoustics or stall-map job is required at this milestone.

## 13. opencad implementation contract intent

**Goal: assembly** — one rotating train moves inside stationary ducts, has an operating speed and a derived fluid region. Future default backend: **build123d**. This package is a source brief, not an executable assembly contract; exact schema/support must be checked when initialization is authorized.

Custom designs are `babyjet-rotor`, `babyjet-inlet-duct` and `babyjet-stator-duct`, housed respectively under `designs/babyjet/parts/<leaf>`, `parts/build123d/babyjet/parts/<leaf>` and `results/build123d/babyjet/parts/<leaf>`. Do not create them during this source-design task. A future worker should use named scalar parameters for diameters, row counts, chord, thickness, pitch, stations and gaps. Basic edits may remain straightforward without introducing a formal edit-response test or blade-section audit.

Use `stator-duct` as the assembly datum. One revolute joint **`rotorSpin`** has axis +z through (0,0,0), parent `stator-duct`, child logical `drive-train`, driven by `speedRpm`; `rotor` attaches rigidly to that train. `motor-fixed`, `inlet-duct`, guards and base are fixed/rigid. Motor internal bearing contact is abstracted by the one revolute joint. If purchased geometry uses one housing envelope, explicitly separate its moving shaft for collision/motion checks; do not accidentally spin the whole housing or count enveloped internals as collisions. Intended flange contacts and purchased internal fits are documented exclusions, never a blanket ignore list for rotor/stator interference.

Derive `air` from a cylinder **r53, z−60…120**, subtracting the actual wetted rotor blades/hub, shaft, stator vanes/carrier and motor exterior. For a simple external flow domain, close hidden mounting pockets, bolt/tap holes, motor-bearing internals and sleeve fit slits with explicit **fluid-only closures**: use the full external Ø40 hub over z−5…25, full external Ø44 carrier over z35…55, exposed Ø6 shaft over z25…35, and motor Ø36 over z55…89. Keep real tip and inter-row gaps and the external flow around the exposed shaft over z25…35; do not delete blades or close the main annulus. This abstraction omits blind cavities **and a connected internal motor-mount leakage path** through the Ø12 web hole around the Ø6 shaft into the ID37 / OD36 sleeve clearance. Those passages remain in mechanical CAD and its clearance checks. The first CFD model does not predict their leakage; assess that omission in a later flow study if needed. These closures are not new physical parts or pressure seals.

Name inlet cap at z−60 and outlet cap at z120; both are full discs before subtraction. A seed **(35,0,−50)** lies in the open air. The bare cylinder has volume `π×0.053²×0.180 m³` (approximately **1.58845 L**); its exact volume is an upper bound, not a tight expected final air volume. Require positive volume, exactly one connected region spanning both caps and no trapped detached pockets. Six stator passages connect through the open spaces ahead/behind the row; the three-mm rotor tip gap also stays open. Inspect actual topology independently. Fluid does not extend into the guard enclosure in the first model; therefore CFD omits vent/baffle losses and cannot predict the whole guarded rig's flowrate. Bench guarding remains installed for every run.

Future geometry acceptance:

- Each custom part is one valid solid; rotor contains six nonzero-thickness fused blades and stator contains six vanes fused to both supports. Do not accept an empty hub-only rotor based on a bounding box or total volume.
- Export twice from identical parameters. Require the same body count, validity, dimensions and geometric mass properties within measurement tolerance; normalize timestamps/metadata if checking file hashes. Byte differences alone are not a shape change. Record source and export hashes for traceability.
- Verify blade orientation and the radius-50 swept envelope. Check one complete 60° blade pitch including endpoints; 12 equal pose intervals are sufficient as a diagnostic, supplemented by swept-envelope clearance reasoning. The blade row repeats at 60°, but the three attachment holes/fasteners repeat at 120°: do not claim 60° symmetry for the complete train. Check the actual fastener heads and adapter against an axisymmetric swept envelope that includes their axial protrusions; inspect a full 360° for any item not covered by that clearance bound.
- Nominal CAD tip/shaft-to-web gaps are 3 and hub-to-carrier gap is 10. Record minimum distances and absence of unintended overlap at sampled poses. Hardware uses section 4.3's larger uncertainty budget and measured floors.
- Confirm the connected fluid body and explicitly labeled caps. No tight volume band, exact airfoil fidelity, root fillet family, endpoint continuation or aerodynamic map is required.

Observables should include clearance minima, solid/component counts, air connectivity, `speedRpm`, complete rotating inertia (external record if schema cannot evaluate it), `p3−p2`, signed throughflow, motor-support RMS vibration and temperature. CFD pressure/torque observables are **optional diagnostics**, not mandatory solver-backed CAD gates. Bench measurements are external evidence records, not invented simulator observables. Unsupported schema fields or unavailable solvers must be reported honestly; do not add artificial success constraints merely to fill a template.

During future work, orchestrators write briefs and review independently; CAD workers construct geometry on the dispatched model. Geometry corrections use the normal correction/amendment workflow. Backend analysis and independent OpenCascade measurements on exported STEP determine geometry status; a stage's `ok: true` is not sufficient. Animations, if produced later, are an animated GLB plus HTML viewer, not GIF/MP4. No pipeline, CAD or solver has been run to prepare this source package.

## 14. Growth path and scope protection

| Stage | Permitted next work | Evidence before advancing |
|---|---|---|
| M1-CAD | Complete this three-part assembly and external air domain | Valid exported geometry, clearances, joint and connected air |
| M1-bench | Qualify hardware/guard and demonstrate safe nominal spin and pressure sign | Section 10/11 logs and release records |
| M2, repeatability | Better pressure taps/probes, calibrated airflow, longer cold runs after thermal review | Demonstrated measurement uncertainty and repeatability |
| M3, one change at a time | Modest blade pitch/chord, simple stator camber, improved inlet or motor fairing | Recheck geometry, inertia, clearance and prior measurement protocol |
| Separate future design | Any higher energy/speed, multistage machine, metal high-speed rotor or powered aerodynamic performance target | New source brief and new hardware/containment assessment |

Combustion, fuel, hot gas, turbine wheels, reheat, nozzle thrust and flight remain **outside BabyJet**. They are not a bolt-on milestone or a compatibility requirement. Do not reserve hot-section mounting patterns or recreate AXJET's precision and simulation workload before the first cold-flow milestone passes.

## Appendix A. Reproducible arithmetic

Run this block with ordinary Python 3; it imports only `math`, writes no files, and does not call opencad, CAD or a solver. Values are nominal unless specifically noted. The inertia cap must be independently satisfied by the eventual hardware.

```python
import math
pi = math.pi
rt, rh, rc, rs, rm = 0.050, 0.020, 0.053, 0.022, 0.018
rho_air, rho_rotor = 1.20, 1420.0  # illustrative air / unconfirmed POM grade
J_cap = 2.0e-4
area = pi * (rc**2 - rh**2)
print('bore_area_mm2', pi * rc**2 * 1e6)
print('hub_annulus_mm2', area * 1e6)
print('swept_annulus_mm2', pi * (rt**2 - rh**2) * 1e6)
print('stator_gross_mm2', pi * (rc**2 - rs**2) * 1e6)
print('stator_open_approx_mm2', pi * (rc**2 - rs**2) * 1e6 - 6*4*31)
print('motor_annulus_mm2', pi * (rc**2 - rm**2) * 1e6)
axial_extent = (24.0 + 4.0) / math.sqrt(2)
print('blade_z_mm', 10 - axial_extent/2, 10 + axial_extent/2)
print('root_corner_radius_mm', math.hypot(16, axial_extent/2))
print('blade_to_stator_mm', 35 - (10 + axial_extent/2))
print('tip_gap_mm', (106 - 100)/2)
print('cold_tip_floor_mm', (105.5 - 100.5)/2 - 0.5)
print('gross_air_cylinder_L', pi * rc**2 * 0.180 * 1e3)
V_hub = pi * rh**2 * 0.030
V_plate = 0.035 * 0.024 * 0.004  # gross untrimmed seed
m_hub, m_plate = rho_rotor*V_hub, rho_rotor*V_plate
J_rotor_bound = 0.5*m_hub*rh**2 + 6*m_plate*rt**2
print('gross_rotor_volume_bound_mm3', (V_hub+6*V_plate)*1e9)
print('gross_rotor_mass_bound_kg', m_hub+6*m_plate)
print('rotor_inertia_bound_kgm2', J_rotor_bound)
print('purchased_inertia_remaining_kgm2', J_cap-J_rotor_bound)
for rpm in (300, 600, 1000, 1500, 1800, 2000):
    omega = 2*pi*rpm/60
    print('rpm,tip_mps,qtip_Pa,Ecap_J', rpm, omega*rt,
          0.5*rho_air*(omega*rt)**2, 0.5*J_cap*omega**2)
omega_max = 2*pi*2000/60
print('asbuilt_max_tip_mps', omega_max*0.05025)
F_plate = m_plate * omega_max**2 * rt
print('plate_force_bound_N', F_plate)
print('gross_section_stress_MPa', F_plate/(0.024*0.004)/1e6)
print('strip_stress_MPa', rho_rotor*omega_max**2*(rt**2-rh**2)/2/1e6)
print('plate_energy_bound_J', 0.5*m_plate*(omega_max*rt)**2)
for velocity in (1.0, 2.0, 3.0):  # examples, not solved operating points
    flow = area*velocity
    print('V,Q_m3s,Q_Lmin,mdot_kgps,Pfluid_2to10Pa_W',
          velocity, flow, flow*60000, rho_air*flow, (2*flow, 10*flow))
print('illustration_mid_fluid_power_W', area*2*5)
print('shaft_power_at_torque_limit_W', 0.05 * 2*pi*1500/60)
```

## Appendix B. Provenance and unresolved inputs

| Choice group | Why these values were selected | What must be confirmed |
|---|---|---|
| Ø100 rotor / Ø40 hub | Small hand-sized part with thirty-mm span and a broad hub for attachment | Actual material/process, mass and inertia |
| Six blades / six vanes, 24×4 /20×4 | Small pattern count and thick primitive sections; matching counts simplify review | Real flow direction and pressure sign; no guaranteed deswirl |
| 106 bore /180 length, 3 radial and 10 axial gaps | Fits rotor with loose tolerances and separates rows without precision sealing | As-built gaps under secured mounting |
| 1,500 nominal /1,800 trip /2,000 hard maximum | Low tip speed and manageable inertia budget; distinct protection margin | Motor no-load capability and measured/justified trip overshoot |
| Motor/adapter envelopes and mounting holes | Avoid custom bearing alignment and make a simple direct-drive assembly | Catalog selection, load ratings, shaft fit, engagement, access and positive retention |
| 2×10⁻⁴ inertia cap, 24 W input cap | Constrain energy and drive availability independently of aerodynamic output | All moving inertia, controller fault behavior and torque/current relationship |
| POM density, air properties, 1…3 m/s /2…10 Pa illustration | Preliminary bounds and sensor sizing only | Actual density/material; environment; bench measurements |
| Guard band/enclosure dimensions | Reserve generous packaging clearance around flanges and airflow | Containment evidence for complete fixture, end openings and fastenings |
| General ±0.5, minimum gaps, 45°C/15°C rise and 2.5 mm/s RMS stops | Loose manufacturing and conservative first-test limits | Measurement capability and any lower supplier limits |
| Two simulation levels and short dwell tests | Bound time/cost while making basic faults observable | Solver availability/resolution and real test evidence |

At initialization, frozen dimensions may become **“stated by BabyJet BJ-0”** contract inputs, with this guide as their source. Preserve the underlying **I/D/E/U** provenance; never relabel an inferred envelope as a measured catalog part or an illustrative pressure as a verified target. Material/guard/drive questions block powered hardware, not the three-part CAD checkpoint. This package contains no observed performance, no manufactured part and no released spinning assembly.
