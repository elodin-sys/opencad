# babyjet-t1-exit-support-duct — design brief

## 1. Intent and configuration

Own frame equals the assembly frame (origin on axis at rotor-front z=0, +z downstream, +x zero-clock radial datum, +y right hand). One connected fixed custom solid. Bore 106, OD 114, duct z=46..126; downstream half of paired OD 130/bore 106 flange z=46..50, mating upstream face z=46. Together the two parts give duct z=-64..126 (190 long), paired flange z=42..50 (8 total) split 46. OUT at z=126 is an open ambient interface, never a physical end plate. Exactly four structural radial supports at 0,90,180,270 deg, z=50..70 (20 axial chord), 2 mm tangential thickness, nominal radial span r=20..53. They are structural only, with no credited aerodynamic work or swirl recovery. Use provisional 0.5 mm overlaps into the outer wall and central carrier (r=53.5 and 19.5) for one valid solid. Integrate a simple open carrier ring OD 40/ID 36, z=50..70, as a declared provisional choice to connect the support roots and locate the purchased load_machine envelope, OD 36 x50, front z=54 and rear 104. The nominal cylindrical seat contacts the load_machine from z=54..70; its fit, axial retention and fastener pattern are unqualified. Keep the bore open around the diameter 6 shaft, with no invented center plug, generator housing fusion, bearing internals or flow seal. The source's diameter 20 sleeve and diameter 34 rotating adapter flange remain separate rotating-interface reservations, not part of this fixed carrier. No separate custom generator-carrier is needed for the current simple envelope. Preserve inspection access to support roots, row gap, shaft and load_machine interface; guard/vent/cable details require later review. Plane S3 at 40 is upstream of this part and S9 at 116 downstream of the generator envelope.

This is body `exit_support_duct` of assembly `babyjet-t1`, Candidate A, T1-PRE-1. The task intent above controls the part split and explicit provisional carrier choices. The frozen dimensions come from the supplied source drawing, `system-definition.md` and `trade-calculations.json.geometry.A`. “Stated” means explicitly specified for this digital design; the inherited B1/U1 scale and purchased envelopes remain unmeasured and unqualified.

Authorization is limited to contract drafting and dimensional blockouts under `phase3-qualification-decision.md`. Aerodynamic qualification remains HOLD; the assembly keeps `simulations: []`. PartContract has no simulations field. `prototype` identifies a provisional CAD design, not a fabrication or operating release. No backend source, hardware internals or other assembly body is part of this task.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| sources/babyjet-t1-impulse-meridional.svg | drawing | authoritative | `e77bf9a89c5728e52392ba8bd197e3415de8344a00f75f1acbeb9b122d162a26` | T1-PRE-1; mm, deg. Dimensioned projection and callouts; envelopes, not manufactured solids. User intent explicitly adds provisional carrier and overlap choices. |
| sources/babyjet-t1-impulse-velocity-triangles.svg | drawing | illustrative | `388bafbb6633a83e523221f449da4c169553c3c679c3cd31a582f2b556bf45dd` | T1-PRE-1; m/s; mm radial labels; deg. Velocity-vector context only; no fixed-support camber or aerodynamic work is derived from these rotor triangles. |
| sources/babyjet-t1-system-and-test-requirements.md | text | authoritative | `968cc7ab31668c70e4e8d65de358e277da72cc482ea6f5d96e5e4977c1986621` | T1-PRE-1; mm, deg; SI operating quantities. Open outlet, fixed/purchased body separation and later guarding/inspection requirements. |
| sources/babyjet_t1_evolution_plan.md | text | authoritative | `666332a3e758526073630655cedb469ede28e0e1b2b9b9a687c76af9d2f2e914` | Review draft 2026-11-05; mm, deg; SI operating quantities. Phase gates and simple assembly scope; the supplied Phase 3 decision authorizes only contracts/blockouts now. |
| sources/common-fidelity-trade.md | text | authoritative | `9d5f160ffc0ff409146f0dbfae288b298e27314e23c140b11b17ec7438009f43` | T1-PRE-1; mm, deg; SI operating quantities. Candidate A selected; supports are structural and earn no work/recovery credit. |
| sources/operators-v1.json | table | authoritative | `eb93f12affa654f2e112015fdf61f16081f6aa2e90399c6f58d7799a03ef7367` | T1-PRE-1 / 1.0.0; m, rad; SI. Exact assembly axes and S3=0.040 m, S9=0.116 m, OUT=0.126 m; multiply length by 1000. |
| sources/phase3-qualification-decision.md | text | authoritative | `8b80b5902a7e3694ef297b31ea038670ce603f89e993b0c939492ab67b16c002` | Supplied Phase 3 decision, 2026-11-05; SI. Conditional GO for contract drafting and dimensional blockouts; aerodynamic HOLD; assembly simulations: []. |
| sources/system-definition.md | text | authoritative | `4a5e52dbbfa7a28554dcccb0709040cea58bf2d1d896872c889c09e6206b8c7e` | T1-PRE-1; mm, deg; SI operating quantities. Frozen part-scale dimensions, placements, provisional purchased interfaces and source provenance limits. |
| sources/tooling-qualification.md | text | authoritative | `c67de911a1fccc39ae6bf9d1893c76624a14070d968454c90bf309fc11c1d837` | Development status 2026-11-05; SI. Software evidence only; no production T1 simulation enabled and no aerodynamic/hardware qualification. |
| sources/trade-calculations.json | table | authoritative | `906848250935e11593f1fa2f641aa64a3f298b77718f7012c36f9061d47ee956` | T1-PRE-1 / 1.0.0; m, rad; SI. geometry.A numeric source, metadata and provisional-interface provenance; analytical values are not measurements. |

All ten source files are inventoried; there is no reference mesh or reference-model ingest. No deviation gate is justified. The task intent is an additional direct requirement, reproduced verbatim in section 1 and the contract. Historical source claims about no CFD are superseded only by the supplied Phase 3 decision: that run established software/runtime evidence, not accepted turbine metrics.

## 3. Requirement record

| requirement | value | unit | source | tolerance | status |
|---|---|---|---|---|---|
| Own frame and rigid body | Origin rotor front z0; +z downstream, +x zero clock, +y right hand; exactly one connected fixed solid | mm / deg | Task intent; operators-v1.json | 0.05 mm bbox; exact body count | stated; frame, fixedBody, solid_count and mirrorX/mirrorY |
| Open duct | Bore 106; OD114; z46..126 | mm | Task intent; geometry.A | 0.01 parameter; 0.02 radius/axis; 0.05 positions | stated; ductBore, ductOutside, bodyLength, sections |
| Downstream split flange | OD130/bore106; z46..50; upstream face at46 | mm | Task intent; meridional text y908 | 0.01 parameter; 0.05 faces | stated; splitMating, flangeBack, splitFlangeOutside, flangeHalfThickness |
| Paired assembly extents | Whole duct z-64..126 =190; paired flange42..50 =8, split46 | mm | Task intent; system-definition.md | Nominal exact; upstream half is another body | stated assembly context; this part min46/max126 and half thickness4 |
| Structural members | 4 at0/90/180/270; z50..70; axial chord20; tangential thickness2; nominal r20..53 | count / deg / mm | Task intent; geometry.A support fields | Exact count; 0.01 parameter | stated; supportMid five holes, four longitudinal cuts and four thickness dimensions |
| Positive union overlap | 0.5 into each interface; raw radial endpoints19.5 and53.5 | mm | Task intent explicit provisional choice | 0.01 digital parameter | stated provisional; supportRootConnections and solid_count |
| Open carrier | OD40/ID36 z50..70; no separate custom generator-carrier | mm | Task intent explicit provisional choice | 0.01 parameter; 0.02 cylinder radius/axis | stated provisional; carrierSeat, carrierOutside, supportAxialChord, carrierMaterial |
| Purchased load machine | OD36 x50; front54 rear104; loadMount=[0,0,54] axis+z | mm | Task intent; source drawing | 0 nominal fit, max digital gap0.05 | stated envelope; hardware loadMachine and nominalLoadSeatContact |
| Seat engagement | z54..70 =16; fit, retention and fasteners unqualified | mm | Task intent; intersection of axial intervals | Derived nominal contact; no fit claim | carrierSeat t_range[-4,16] and loadMachine envelope |
| Separate rotating interfaces | Shaft6; sleeve20; flange34; no fixed plug, housing fusion, bearings or seal | mm diameters | Task intent; system-definition.md | Derived radial floors15/8/1 | hardware reservations, clearances and noCenterPlugOrMachineFusion |
| Open ambient interface | OUT z126 remains open; only annular rim is material | mm | Task intent; SYS-06; operators-v1.json | 0.05 face position; void probes at124/128 | outletRim, outletInterior, s9AndOpenOutlet and passages |
| Reporting planes | S3=40 upstream; S9=116 downstream of load rear104 | mm | Task intent; operators-v1.json | 0.01 parameter | upstreamS3Clear; stationS9 section and probes |
| Inspectability | Support roots, row gap, shaft and load interface remain inspectable | qualitative | Task intent; system/test requirements | Later physical access/guard review | rootInspectionSpace, centralInspection and four open quadrants; remaining access is open |
| No support performance credit | Structural only; no aerodynamic work or swirl recovery | scope | Task intent; common-fidelity-trade.md | No performance claim | straight rectangular supports; no simulation/performance acceptance |
| Qualification boundary | Contracts and dimensional blockouts only; aerodynamic HOLD; simulations: [] | scope | Phase 3 decision; tooling-qualification.md | No accepted CFD metric | stated; brief/open questions; assembly responsibility |

## 4. Coordinate frame, scale, and measurement method

Use the assembly frame unchanged. The common axis is x=y=0, the rotor envelope front is z=0, and positive z points downstream. Positive theta rotates from +x toward +y about +z. The first support is centered on +x, followed by +y, -x and -y. Reflection planes x=0 and y=0 are exact nominal consequences of this layout. `ductSplit` is [0,0,46] with joint axis +z and physical face normal -z. `loadMount` is [0,0,54] with axis +z; z54 is a virtual datum inside the open seat, not a shoulder. OUT is z126. S3=40 and S9=116 are virtual report planes, not caps.

Both attached SVGs were rendered in memory and visually inspected at their native 1400 x1400 and 1516 x1516 viewports. CSS class attributes were expanded in memory for the rasterizer; no source was modified and no raster file was created. Coordinates below are native SVG units, with one native unit per raster pixel. The meridional viewBox begins at y=-8, so raster y=SVG y+8; the triangle viewBox starts at (-8,-8), so both raster coordinates add 8.

For the meridional drawing, CL is y470 and rotor-front z0 is x556. The labeled projection scale is 4 SVG units/mm in both axial and radial directions: z=(x-556)/4 and signed r=(470-y)/4. No perspective rectification is needed. Dimension lines and text, not shaded areas alone, establish the scale. Pixel/line-width checks below have an approximate +/-0.5 mm reading uncertainty and are corroboration only; every geometry parameter is taken from stated task/text/JSON values or arithmetic, so none is promoted to measured hardware data.

| inspected feature | native SVG / raster evidence | dimensional cross-check |
|---|---|---|
| Duct bore | Dimension endpoints y258 and682 (raster266/690) at x120; CL y470 | (682-258)/4=106 mm |
| Duct OD/wall | Outer wall boundaries y242 and698; inner y258/682 | 456/4=114 mm OD; 16/4=4 mm wall |
| Full duct and this part | Drawing x300..1060; split follows text z46, thus x740 | 760/4=190 mm overall; x740..1060 corresponds to this part z46..126,80 mm |
| Support chord and span | Grey envelopes x756..836 and y258..390 /550..682; dimension text 20 support | 80/4=20 mm chord;132/4=33 mm nominal radial span r20..53 |
| Support count | Callout at (1110,553), raster(1110,561), says 4 structural supports; two envelopes are meridional projections | Four total comes from callout/JSON/task, not a count of two projected bands; task fixes cardinal clocks |
| Purchased machine | Box x772..972, y398..542; diameter 36 x50 callout | 200/4=50 axial;144/4=36 diameter; z54..104 |
| Shaft / flange | Diameter6 shaft text near(636,496); OD114/diameter 130 flange/split text at y908 | Shaft diameter and flange dimensions are text values; flange profile/bolt pattern is not drawn |
| Stations | Vertical lines x716,1020,1060; station table at y850 | S3=(716-556)/4=40; S9=116; OUT=126 mm |
| Carrier/overlaps | Dashed centerbody y390..550 spans diameter 40, explicitly labeled analytical exclusion | This is not evidence for a solid seal, carrier ID, or overlap; OD40/ID36 and0.5 overlaps come only from task intent |
| Velocity-triangle context | Three radius panels 20/35/50 mm, each inlet/exit; 18 vector segments, five table rows | Vector scale 10 SVG units per m/s, not a physical length scale; no support geometry inferred |
| Triangle sign cross-check | Hub inlet C from(95,385) to(224.365,334.788), raster endpoints add 8 | C_z=129.365/10=12.9365 m/s; C_theta=50.212/10=5.0212 m/s; +z right, +theta up; illustrative only |

JSON coordinates are metres; convert by 1000 to mm. JSON angles are radians; geometric clock angles here are the user-stated degrees. The velocity triangles describe rotor flow, not support aerodynamics. No depth, fastener, fillet, seal or bearing dimension is inferred from imagery.

## 5. Measurement and inference record

Parameter values are nominal digital controls. All names must become depth-0 backend constants. Derived constants must recompute from their formulas when an independent parameter changes. The stated provisional choices retain that status even though their numeric drafting tolerance is 0.01 mm. No unstated geometric default is introduced.

| parameter | value | tolerance | provenance | source / formula / rationale |
|---|---|---|---|---|
| `ductBoreDiameter` | 106 mm | 0.01 mm | stated | Task intent; system-definition.md, frozen bore; trade-calculations.json geometry.A.bore_diameter_m * 1000. |
| `ductOuterDiameter` | 114 mm | 0.01 mm | stated | Task intent; system-definition.md, frozen duct OD; meridional drawing OD114 callout. |
| `ductFrontZ` | 46 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Assembly-frame split face; do not rebase the part to its upstream end. |
| `ductRearZ` | 126 mm | 0.01 mm | stated | Task intent; operators-v1.json station OUT z_m * 1000. Open ambient interface, not a closure plate. |
| `flangeOuterDiameter` | 130 mm | 0.01 mm | stated | Task intent; system-definition.md paired flange dimensions. |
| `flangeRearZ` | 50 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Downstream flange face; upstream half z42..46 belongs to another part. |
| `supportCount` | 4 dimensionless | 0.001  | stated | Task intent; trade-calculations.json geometry.A.support_count; meridional callout 4 structural supports. |
| `supportClockDeg` | 0 deg | 0.01 deg | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. First support lies along +x; subsequent supports rotate toward +y. |
| `supportFrontZ` | 50 mm | 0.01 mm | stated | Task intent; trade-calculations.json geometry.A.support_axial_envelope_m[0] * 1000. |
| `supportRearZ` | 70 mm | 0.01 mm | stated | Task intent; trade-calculations.json geometry.A.support_axial_envelope_m[1] * 1000. |
| `supportTangentialThickness` | 2 mm | 0.01 mm | stated | Task intent; trade-calculations.json geometry.A.support_thickness_m * 1000. Uniform straight rectangular structural plate; no camber or aerodynamic recovery credit. |
| `wallOverlap` | 0.5 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Explicitly provisional positive attachment overlap into the outer annular wall; not a qualified joint allowance. |
| `carrierOverlap` | 0.5 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Explicitly provisional positive attachment overlap into the outer surface of the carrier. |
| `carrierOuterDiameter` | 40 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Explicitly provisional open carrier ring; source analytical centerbody is not a physical plug. |
| `carrierInnerDiameter` | 36 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Nominal cylindrical contact seat; manufacturing fit and retention unqualified. |
| `loadMachineDiameter` | 36 mm | 0.01 mm | stated | Task intent; system-definition.md purchased envelope; meridional drawing diameter 36 callout. Evaluator hardware envelope only; never fuse this purchased body to the custom solid. |
| `loadMachineLength` | 50 mm | 0.01 mm | stated | Task intent; meridional drawing diameter 36 x50 envelope; system-definition.md. |
| `loadMachineFrontZ` | 54 mm | 0.01 mm | stated | Task intent, verbatim in contract.intent; provisional where explicitly identified. Own-frame loadMount joint origin [0,0,54], axis +z; no physical shoulder is implied. |
| `shaftDiameter` | 6 mm | 0.01 mm | stated | Task intent; system-definition.md shaft interface; meridional diameter 6 shaft callout. Separate rotating interface; only a part-spanning clearance corridor is reserved here. |
| `sleeveReservationDiameter` | 20 mm | 0.01 mm | stated | Task intent; system-definition.md provisional adapter sleeve envelope. Separate rotating sleeve reservation; its axial installation is unresolved. |
| `adapterFlangeReservationDiameter` | 34 mm | 0.01 mm | stated | Task intent; system-definition.md rotating adapter flange envelope. Separate rotating flange reservation, not a fixed carrier boss. |
| `stationS3Z` | 40 mm | 0.01 mm | stated | Task intent; operators-v1.json station S3 z_m * 1000. Virtual reporting plane upstream of this part; no modeled face. |
| `stationS9Z` | 116 mm | 0.01 mm | stated | Task intent; operators-v1.json station S9 z_m * 1000. Virtual reporting plane downstream of the load envelope; no modeled plate. |
| `ductLength` | 80 mm | 0.01 mm | derived | ductRearZ - ductFrontZ |
| `flangeThickness` | 4 mm | 0.01 mm | derived | flangeRearZ - ductFrontZ |
| `ductWallThickness` | 4 mm | 0.01 mm | derived | (ductOuterDiameter - ductBoreDiameter) / 2 |
| `supportChord` | 20 mm | 0.01 mm | derived | supportRearZ - supportFrontZ |
| `supportClockStep` | 90 deg | 0.01 deg | derived | 360 / supportCount |
| `supportNominalInnerRadius` | 20 mm | 0.01 mm | derived | carrierOuterDiameter / 2 Nominal exposed radial root at the carrier OD; nominal user requirement r20. |
| `supportNominalOuterRadius` | 53 mm | 0.01 mm | derived | ductBoreDiameter / 2 Nominal radial wall interface; nominal user requirement r53. |
| `supportInnerExtent` | 19.5 mm | 0.01 mm | derived | supportNominalInnerRadius - carrierOverlap Raw rectangular plate radial coordinate; ring union hides this edge. |
| `supportOuterExtent` | 53.5 mm | 0.01 mm | derived | supportNominalOuterRadius + wallOverlap Raw rectangular plate radial coordinate; wall union hides this edge. |
| `carrierWallThickness` | 2 mm | 0.01 mm | derived | (carrierOuterDiameter - carrierInnerDiameter) / 2 |
| `loadMachineRearZ` | 104 mm | 0.01 mm | derived | loadMachineFrontZ + loadMachineLength |
| `loadSeatLength` | 16 mm | 0.01 mm | derived | min(supportRearZ, loadMachineRearZ) - max(supportFrontZ, loadMachineFrontZ) Nominal contact over z54..70; no axial retention feature. |

Parameter inventory: 35 total; 23 stated, 12 derived. There are no measured, measured (reference model), inferred or defaulted parameters.

For the analytic finished shape, use R=ductOuterDiameter/2=57, r=ductBoreDiameter/2=53, F=flangeOuterDiameter/2=65, c=carrierOuterDiameter/2=20, a=carrierInnerDiameter/2=18, t=supportTangentialThickness=2, N=supportCount=4, L=ductLength=80, h=flangeThickness=4, H=supportChord=20 and u=t/2. All lengths are mm; trigonometric inverse functions below use radians. Define:

- W=pi*(R²-r²)=1382.30076758 mm² (duct annulus).
- E=pi*(F²-R²)=3066.19442990 mm² (extra flange annulus).
- J(q,t)=u*sqrt(q²-u²)+q²*asin(u/q), the exact integral of sqrt(q²-y²) over y=-u..u.
- B=J(r,t)-J(c,t)=66.01038328 mm², exposed cross-section of one rectangular support between circular interfaces.
- A=pi*(c²-a²)+N*B=502.80257479 mm², carrier plus four exposed supports. Raw overlaps are inside the annuli and are not counted twice.
- d=sqrt(r²-u²)-sqrt(c²-u²)=33.01558084 mm; m=(sqrt(r²-u²)+sqrt(c²-u²))/2=36.48277478 mm, side-face radial center.
- V=L*W+h*E+H*A=132904.89062169 mm³.
- Center of mass for uniform density: x=y=0; z=[L*W*(ductFrontZ+ductRearZ)/2+h*E*(ductFrontZ+flangeRearZ)/2+H*A*(supportFrontZ+supportRearZ)/2]/V=80.52601865 mm. This is a geometric centroid; no mass is claimed.
- S_base=2*pi*[F*h+R*(L-h)+r*L]+(W+E)+W+E. S=S_base+2*A+H*[2*pi*(a+c)-N*(2*c*asin(u/c)+2*r*asin(u/r))+2*N*d]=75133.32570921 mm². This subtracts the bore/ring arcs hidden by attachments and includes only exposed plate sides and end faces.
- Longitudinal section at x=+/-35 or y=+/-35: Q=2*h*[sqrt(F²-35²)-sqrt(r²-35²)]+2*(L-h)*[sqrt(R²-35²)-sqrt(r²-35²)]+t*H=948.56935108 mm², three outer loops and zero holes.
- Part-only connected air cavity with both mouth plugs: V_air=pi*r²*L-H*A=695922.64961899 mm³. All four outer windows and the central opening communicate through the open regions before z50 and after z70, so every passage measures this same component. The +/-5% voxel-check band is 661126.517..730718.782 mm³; it excludes purchased hardware, as required for this fixed-part check.
- Envelope-only primary blank: solid cylinder R over z46..126 plus the annular radial extension R..F over46..50. V_blank=pi*R²*L+E*h=828827.54024067 mm³. Its bbox is exactly[-65,-65,46]..[65,65,126]; the 787000..871000 band is approximately +/-5%. This temporary blockout is not a permitted finished end plate or plug.

Acceptance-value ledger (values are calculated targets, never claimed exported-solid measurements). Numeric thresholds without a source tolerance are explicit digital verification policy.

| acceptance item | value / tolerance | formula or requirement evidence |
|---|---|---|
| envelope / bbox_tolerance | min [-65,-65,46], max [65,65,126]; +/-0.05 mm | +/-flangeOuterDiameter/2 in x/y; ductFrontZ/ductRearZ in z |
| volume | 132904.89062169 mm³; 0.2% | V above; exact union accounting |
| surface_area | 75133.32570921 mm²; 0.5% | Exposed-boundary formula S above |
| center_of_mass | [0,0,80.52601865] mm; +/-0.05 per axis | Symmetric x/y; volume -weighted axial centroids above |
| solid_count / fixedBody | 1; witness[55,0,90] | Task requires one connected fixed custom solid; point is midway through downstream wall |
| blockout | 787000..871000 mm³ | V_blank above with a few-percent band and same finished bbox on every axis |
| export_volume_tolerance_rel |0.002 | Digital STEP/STL/backend agreement policy; no reference mesh tolerance exists |
| section `splitInterior` | z=48; area 4448.49519748 mm² +/-0.2%; loops 1; holes 1 | W+E; Only the downstream split flange: one annulus, bore diameter 106. |
| section `supportFrontInterior` | z=52; area 1885.10334237 mm² +/-0.2%; loops 1; holes 5 | W+A; One connected wall/ring/four-spoke section: four flow windows plus the central diameter 36 opening; five holes, not four solid islands. |
| section `supportMid` | z=60; area 1885.10334237 mm² +/-0.2%; loops 1; holes 5 | W+A; One connected wall/ring/four-spoke section: four flow windows plus the central diameter 36 opening; five holes, not four solid islands. |
| section `supportRearInterior` | z=68; area 1885.10334237 mm² +/-0.2%; loops 1; holes 5 | W+A; One connected wall/ring/four-spoke section: four flow windows plus the central diameter 36 opening; five holes, not four solid islands. |
| section `afterSupport` | z=72; area 1382.30076758 mm² +/-0.2%; loops 1; holes 1 | W; Wall-only annulus; no fixed generator housing, continuation of the carrier, internal seal or outlet cap. |
| section `loadRearClear` | z=102; area 1382.30076758 mm² +/-0.2%; loops 1; holes 1 | W; Wall-only annulus; no fixed generator housing, continuation of the carrier, internal seal or outlet cap. |
| section `stationS9` | z=116; area 1382.30076758 mm² +/-0.2%; loops 1; holes 1 | W; Wall-only annulus; no fixed generator housing, continuation of the carrier, internal seal or outlet cap. |
| section `outletInterior` | z=124; area 1382.30076758 mm² +/-0.2%; loops 1; holes 1 | W; Wall-only annulus; no fixed generator housing, continuation of the carrier, internal seal or outlet cap. |
| section `supportPlusX` | x=35; area 948.56935108 mm² +/-0.2%; loops 3; holes 0 | Q; Two longitudinal duct-wall strips plus exactly one separate support rectangle in this cut; the carrier lies outside the plane. |
| section `supportMinusX` | x=-35; area 948.56935108 mm² +/-0.2%; loops 3; holes 0 | Q; Two longitudinal duct-wall strips plus exactly one separate support rectangle in this cut; the carrier lies outside the plane. |
| section `supportPlusY` | y=35; area 948.56935108 mm² +/-0.2%; loops 3; holes 0 | Q; Two longitudinal duct-wall strips plus exactly one separate support rectangle in this cut; the carrier lies outside the plane. |
| section `supportMinusY` | y=-35; area 948.56935108 mm² +/-0.2%; loops 3; holes 0 | Q; Two longitudinal duct-wall strips plus exactly one separate support rectangle in this cut; the carrier lies outside the plane. |
| face `splitMating` | z=46, normal -; area 4448.49519748 mm² +/-0.2%; center [0, 0]; mode one; position +/-0.05 mm | W+E; the specified center distinguishes repeated coplanar rib sides |
| face `flangeBack` | z=50, normal +; area 3066.1944299 mm² +/-0.2%; center [0, 0]; mode one; position +/-0.05 mm | E; the specified center distinguishes repeated coplanar rib sides |
| face `supportLeadingFaces` | z=50, normal -; area 502.80257479 mm² +/-0.2%; center [0, 0]; mode sum; position +/-0.05 mm | A; the specified center distinguishes repeated coplanar rib sides |
| face `supportTrailingFaces` | z=70, normal +; area 502.80257479 mm² +/-0.2%; center [0, 0]; mode sum; position +/-0.05 mm | A; the specified center distinguishes repeated coplanar rib sides |
| face `outletRim` | z=126, normal +; area 1382.30076758 mm² +/-0.2%; center [0, 0]; mode one; position +/-0.05 mm | W; the specified center distinguishes repeated coplanar rib sides |
| face `plusXSideMinus` | y=-1, normal -; area 660.31161685 mm² +/-0.2%; center [36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `plusXSidePlus` | y=1, normal +; area 660.31161685 mm² +/-0.2%; center [36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `minusXSideMinus` | y=-1, normal -; area 660.31161685 mm² +/-0.2%; center [-36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `minusXSidePlus` | y=1, normal +; area 660.31161685 mm² +/-0.2%; center [-36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `plusYSideMinus` | x=-1, normal -; area 660.31161685 mm² +/-0.2%; center [36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `plusYSidePlus` | x=1, normal +; area 660.31161685 mm² +/-0.2%; center [36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `minusYSideMinus` | x=-1, normal -; area 660.31161685 mm² +/-0.2%; center [-36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| face `minusYSidePlus` | x=1, normal +; area 660.31161685 mm² +/-0.2%; center [-36.48277478, 60]; mode one; position +/-0.05 mm | H*d; radial center +/-m, axial center 60; the specified center distinguishes repeated coplanar rib sides |
| cylinder `ductBore` | axis point [0, 0, 46], direction [0, 0, 1]; diameter 106; length 80; t_range[0, 80]; radius/axis +/-0.02, length +/-0.05 mm | Diameter106 casing boundary over z46..126, interrupted by four support contacts. kind:any locates the surface without asserting an entirely empty cylindrical interior; annular/five-hole sections, solid/void witnesses and passages preserve the intended bore and supports. |
| cylinder `ductOutside` | axis point [0, 0, 50], direction [0, 0, 1]; diameter 114; length 76; t_range[0, 76]; radius/axis +/-0.02, length +/-0.05 mm | Exposed outside wall downstream of the larger flange; z50..126. |
| cylinder `splitFlangeOutside` | axis point [0, 0, 46], direction [0, 0, 1]; diameter 130; length 4; t_range[0, 4]; radius/axis +/-0.02, length +/-0.05 mm | Outside of the downstream flange half only. |
| cylinder `carrierSeat` | axis point [0, 0, 54], direction [0, 0, 1]; diameter 36; length 20; t_range[-4, 16]; radius/axis +/-0.02, length +/-0.05 mm | Open carrier ID, z50..70. Axis reference at loadMount z54; the purchased envelope contacts only z54..70. This is not a fabricated diameter 6 bearing bore. |
| cylinder `carrierOutside` | axis point [0, 0, 50], direction [0, 0, 1]; diameter 40; length 20; t_range[0, 20]; radius/axis +/-0.02, length +/-0.05 mm | Four interrupted coaxial outer ring arcs between supports. This entry locates the common nominal cylinder; it does not require a full 360-degree face. |
| dimension `overallX` | x=130 +/-0.05 mm; betweenbbox extremes | Flange controls the x span. |
| dimension `overallY` | y=130 +/-0.05 mm; betweenbbox extremes | Flange controls the y span. |
| dimension `bodyLength` | z=80 +/-0.05 mm; between['splitMating', 'outletRim'] | Own-frame z46..126; no upstream rebasing. |
| dimension `flangeHalfThickness` | z=4 +/-0.05 mm; between['splitMating', 'flangeBack'] | Assembly paired flange is 8 mm; this body supplies the downstream 4 mm. |
| dimension `supportAxialChord` | z=20 +/-0.05 mm; between['supportLeadingFaces', 'supportTrailingFaces'] | Both carrier and the four structural supports occupy z50..70. |
| dimension `plusXThickness` | y=2 +/-0.02 mm; between['plusXSideMinus', 'plusXSidePlus'] | Uniform tangential support thickness; repeated coplanar sides are selected by their centroids. |
| dimension `minusXThickness` | y=2 +/-0.02 mm; between['minusXSideMinus', 'minusXSidePlus'] | Uniform tangential support thickness; repeated coplanar sides are selected by their centroids. |
| dimension `plusYThickness` | x=2 +/-0.02 mm; between['plusYSideMinus', 'plusYSidePlus'] | Uniform tangential support thickness; repeated coplanar sides are selected by their centroids. |
| dimension `minusYThickness` | x=2 +/-0.02 mm; between['minusYSideMinus', 'minusYSidePlus'] | Uniform tangential support thickness; repeated coplanar sides are selected by their centroids. |
| hardware `loadMachine` | cylinder start[0, 0, 54]; axis[0, 0, 1]; radius 18; length 50 mm | Purchased load_machine envelope exactly diameter 36 x50, z54..104. Hardware is an evaluator keep-out, not custom material; zero nominal radial seat clearance over z54..70 does not qualify the fit. |
| hardware `shaftReservation` | cylinder start[0, 0, 46]; axis[0, 0, 1]; radius 3; length 80 mm | Separate diameter 6 shaft. Diameter-only corridor swept through this part z46..126 to prohibit invented fixed plugs or bosses. This 80 mm checking extent is the part envelope, not an invented physical shaft/adapter length or installed axial position. |
| hardware `sleeveReservation` | cylinder start[0, 0, 46]; axis[0, 0, 1]; radius 10; length 80 mm | Separate diameter 20 rotating sleeve. Diameter-only corridor swept through this part z46..126 to prohibit invented fixed plugs or bosses. This 80 mm checking extent is the part envelope, not an invented physical shaft/adapter length or installed axial position. |
| hardware `adapterFlangeReservation` | cylinder start[0, 0, 46]; axis[0, 0, 1]; radius 17; length 80 mm | Separate diameter 34 rotating adapter flange. Diameter-only corridor swept through this part z46..126 to prohibit invented fixed plugs or bosses. This 80 mm checking extent is the part envelope, not an invented physical shaft/adapter length or installed axial position. |
| clearance `nominalLoadSeatContact` | fixedBody to loadMachine; min 0 mm; max 0.05 mm; interference tolerance 0.001 | Nominal tangency of diameter 36 hardware and carrier bore; diameter and axial ranges give 16 mm seat engagement. No press fit or retaining feature is assumed. |
| clearance `shaftFreedom` | fixedBody to shaftReservation; min 15 mm; interference tolerance 0.001 | Derived minimum radial separation at the diameter 36 carrier bore. Nominal digital reservation only; running tolerances and actual adapter axial placement remain open. |
| clearance `sleeveFreedom` | fixedBody to sleeveReservation; min 8 mm; interference tolerance 0.001 | Derived minimum radial separation at the diameter 36 carrier bore. Nominal digital reservation only; running tolerances and actual adapter axial placement remain open. |
| clearance `adapterFlangeFreedom` | fixedBody to adapterFlangeReservation; min 1 mm; interference tolerance 0.001 | Derived minimum radial separation at the diameter 36 carrier bore. Nominal digital reservation only; running tolerances and actual adapter axial placement remain open. |
| passage `quadrantOne` | [30, 30, 48] -> [30, 30, 124]; connected=true; air volume 661126.517..730718.782 mm³; pitch 1 mm; plugs[[[-66, -66, 44], [66, 66, 46]], [[-66, -66, 126], [66, 66, 128]]] | Part-only void connectivity with evaluator-only closure boxes over both open mouths; the boxes are never physical caps. Open support quadrant connects the split-face cavity to OUT; hardware radius 18 does not intersect these endpoints. Volume is V_air +/-5%, the same shared cavity for all five paths. |
| passage `quadrantTwo` | [-30, 30, 48] -> [-30, 30, 124]; connected=true; air volume 661126.517..730718.782 mm³; pitch 1 mm; plugs[[[-66, -66, 44], [66, 66, 46]], [[-66, -66, 126], [66, 66, 128]]] | Part-only void connectivity with evaluator-only closure boxes over both open mouths; the boxes are never physical caps. Open support quadrant connects the split-face cavity to OUT; hardware radius 18 does not intersect these endpoints. Volume is V_air +/-5%, the same shared cavity for all five paths. |
| passage `quadrantThree` | [-30, -30, 48] -> [-30, -30, 124]; connected=true; air volume 661126.517..730718.782 mm³; pitch 1 mm; plugs[[[-66, -66, 44], [66, 66, 46]], [[-66, -66, 126], [66, 66, 128]]] | Part-only void connectivity with evaluator-only closure boxes over both open mouths; the boxes are never physical caps. Open support quadrant connects the split-face cavity to OUT; hardware radius 18 does not intersect these endpoints. Volume is V_air +/-5%, the same shared cavity for all five paths. |
| passage `quadrantFour` | [30, -30, 48] -> [30, -30, 124]; connected=true; air volume 661126.517..730718.782 mm³; pitch 1 mm; plugs[[[-66, -66, 44], [66, 66, 46]], [[-66, -66, 126], [66, 66, 128]]] | Part-only void connectivity with evaluator-only closure boxes over both open mouths; the boxes are never physical caps. Open support quadrant connects the split-face cavity to OUT; hardware radius 18 does not intersect these endpoints. Volume is V_air +/-5%, the same shared cavity for all five paths. |
| passage `centralInspection` | [0, 0, 48] -> [0, 0, 124]; connected=true; air volume 661126.517..730718.782 mm³; pitch 1 mm; plugs[[[-66, -66, 44], [66, 66, 46]], [[-66, -66, 126], [66, 66, 128]]] | Part-only void connectivity with evaluator-only closure boxes over both open mouths; the boxes are never physical caps. Central shaft/inspection corridor; purchased load hardware is absent in this part-only check, so this is not an installed central airflow claim. Volume is V_air +/-5%, the same shared cavity for all five paths. |
| thickness `ductWallFloor` | min 3.95 mm; stat p05; samples 512; region [[-58, -58, 76], [58, 58, 122]] | Nominal 4 mm wall minus 0.05 mm digital allowance, sampled downstream of all supports. |
| thickness `supportAndCarrierFloor` | min 1.95 mm; stat p05; samples 1024; region [[-52, -52, 52], [52, 52, 68]] | Nominal 2 mm supports and carrier wall minus 0.05 mm digital allowance; strength/manufacturing capability is unqualified. |
| probes `wallAndFlangeMaterial` | solid: [[55, 0, 90], [0, 55, 90], [-55, 0, 90], [0, -55, 90], [61, 0, 48], [0, 61, 48]] | Wall and flange material, away from all boundary surfaces. |
| probes `fourCardinalSupports` | solid: [[35, 0, 60], [0, 35, 60], [-35, 0, 60], [0, -35, 60]] | One solid witness in each of exactly four cardinal members; section topology excludes extra members. |
| probes `supportRootConnections` | solid: [[19.75, 0, 60], [0, 19.75, 60], [-19.75, 0, 60], [0, -19.75, 60], [53.25, 0, 60], [0, 53.25, 60], [-53.25, 0, 60], [0, -53.25, 60]] | Interior witnesses in each prescribed 0.5 mm union overlap. Solid-count and union sections establish connectedness; these are not void probes. |
| probes `carrierMaterial` | solid: [[13.43502884, 13.43502884, 60], [-13.43502884, 13.43502884, 60], [-13.43502884, -13.43502884, 60], [13.43502884, -13.43502884, 60]] | Carrier witnesses at radius 19, halfway through the nominal 2 mm wall and away from supports. |
| probes `fourOpenWindows` | void: [[30, 30, 52], [-30, 30, 52], [-30, -30, 52], [30, -30, 52], [30, 30, 60], [-30, 30, 60], [-30, -30, 60], [30, -30, 60], [30, 30, 68], [-30, 30, 68], [-30, -30, 68], [30, -30, 68]] | All four support quadrants remain open, including near both axial ends; each point is at least 1 mm from any declared surface. |
| probes `noCenterPlugOrMachineFusion` | void: [[0, 0, 48], [0, 0, 52], [0, 0, 60], [15, 0, 60], [0, 15, 60], [0, 0, 80], [15, 0, 80], [0, 0, 102]] | The central bore is empty in this custom part, including the purchased load-machine envelope. No bearing internals, fused generator housing, center plug or flow seal. |
| probes `rootInspectionSpace` | void: [[24, 5, 60], [48, 5, 60], [-24, 5, 60], [-48, 5, 60], [5, 24, 60], [5, 48, 60], [5, -24, 60], [5, -48, 60]] | Accessible void beside carrier and wall attachments; this does not qualify tool/guard access. |
| probes `upstreamS3Clear` | void: [[0, 0, 40], [35, 0, 40], [0, 35, 40], [-35, 0, 40], [0, -35, 40]] | S3 z40 is upstream of the part and remains unobstructed by it. Rotor row gap belongs to assembly review. |
| probes `s9AndOpenOutlet` | void: [[0, 0, 116], [35, 0, 116], [0, 35, 116], [0, 0, 124], [35, 0, 124], [0, 35, 124], [-35, 0, 124], [0, -35, 124], [0, 0, 128], [35, 0, 128], [0, 35, 128]] | No fixed centerbody at S9; OUT is open on both sides, with witnesses 2 mm inside/outside the rim plane, never on a skin. |
| cylinder_counts.singleCarrierBore | diameter 36; hole; direction [0,0,1]; radius tolerance0.02; expected 1 | One simple open carrier seat, no bearing/internal bore invented |
| symmetry `mirrorX` | plane x=0; maximum 0.1 mm, p95 0.05 mm | Task intent: concentric cylindrical bodies and exactly four identical supports at 0,90,180,270 deg; reflection across x=0. |
| symmetry `mirrorY` | plane y=0; maximum 0.1 mm, p95 0.05 mm | Task intent: concentric cylindrical bodies and exactly four identical supports at 0,90,180,270 deg; reflection across y=0. |

The bundle checker treats kind:hole as a fully void cylindrical interior. That would contradict the required carrier/support solids within the diameter 106 casing. Therefore ductBore uses kind:any for its interrupted cylindrical boundary, while carrierSeat remains kind:hole. The exact bore radius/axis/extent, wall topology, four supports and central opening remain constrained by cylinder, sections, solid/void witnesses and passages; no physical requirement is relaxed.

No acceptance plane is invented at S3, S9 or loadMount. No inclined faces exist in this untapered construction, so acceptance.planes is omitted. Nominal cylinder parameters for separate shaft/sleeve/adapter are represented by hardware keep-outs, not by demanded material cylinders. The root overlap endpoints are pre-union construction extents: on the finished solid, the buried 0.5 mm distances cannot be measured as exposed faces. Their evidence is parameters, source review, positive overlap construction, section topology and the single-solid check.

Every void probe and passage endpoint is at least 1 mm from actual declared geometry; inlet/outlet axial witnesses use 48/124, 2 mm from their mouth planes. The 1 mm nominal adapter reservation gap is checked by clearance, not by placing a void witness in that narrow gap. Solid support witnesses may be at the mid-thickness of the 2 mm plates. There are no inferred walls. Passage closure uses two virtual boxes covering the full mouths; no closing/seal radius is used for the through bore. Hardware envelopes are excluded from the custom-solid topology; centralInspection verifies the empty fixed part, not throughflow through the installed generator.

Editability tests keep the duct split, bore, outlet, load-seat ID/axis/axial extent and mirror datums fixed. The side faces and support-network cross-sectional areas intentionally change and are not pinned by interfaces. Both edits change only internal material, so bbox_delta=[0,0,0].

| independent edit | feasible interval / sweep | expected effect and formula | required explicit rejection |
|---|---|---|---|
| `supportTangentialThickness` 2 -> 2.2 mm | Declared conservative interval 1.5..2.5 mm; sweep [2,2.2,2.4] | DeltaV=N*H*[(J(r,2.2)-J(c,2.2))-(J(r,2)-J(c,2))]=528.27508173 mm³; increase; bbox unchanged ; 2% relative allowance | delta -2 produces zero thickness; assert must fail |
| `carrierOuterDiameter` 40 -> 40.5 mm | Declared conservative interval 39..42 mm; sweep [40,40.5,41] | c changes 20 ->20.25; DeltaV=H*[pi*(20.25²-20²)+N*(J(20,2)-J(20.25,2))]=592.22904231 mm³; increase; bbox unchanged ; 2% relative allowance | delta -4 makes OD=ID=36, a zero-wall ring; assert must fail |

Assert positive wall/chord/length, carrier OD>ID, positive overlaps, plate inner extent>carrier inner radius, plate outer extent<duct outside radius, and positive-area circle/rectangle intersections at both roots. The stated sweeps retain all these conditions. Counts/clocks are frozen at four cardinal members. Edit ranges are digital regeneration exercises, not approved hardware redesign ranges. No source loft/sweep or arbitrary volumetric estimate is used.

## 6. Defaults retained

Only schema_version1, mm/deg units, and conventional numeric verification settings are retained. Envelope/face/position/centroid tolerances are 0.05 mm; dimension controls use 0.01 mm or 0.01 deg; count tolerance 0.001 remains nonzero while feature count is exact. Cylinder radius/axis thresholds 0.02 mm, area tolerance 0.2%, volume tolerance 0.2%, surface-area tolerance 0.5%, export agreement 0.2%, symmetry 0.1/0.05 mm and mesh passage pitch 1 mm are digital checking policies. Thickness floors subtract 0.05 mm from stated nominal thickness. These do not assert manufactured fit, material capability or containment. The blockout band is intentionally broad around a filled primary envelope.

Material, density and process are omitted because the sources do not select them; mass is not reported. No fillet, chamfer, bolt pattern, endplate, cable opening, guard, bearing internal, gasket or flow seal is added. The specified provisional ring and overlaps are stated user choices, not defaults invented by this worker. No simulation is enabled in this part bundle.

## 7. Unrepresentable or low-confidence features

Draft verification: `cd /Users/stdio/dev/opencad && .venv/bin/python -m opencad check-bundle /Users/stdio/dev/opencad/designs/.staging-babyjet-t1-exit-support-duct --name babyjet-t1-exit-support-duct` returned `ok:` for 35 parameters and 5 features after correcting interrupted-bore semantics and adding analytic air-volume bands. The final run has no warnings. A Python/YAML audit verified all ten source hashes, all derived formulas, the eight headings, the empty checkpoint log and the absence of placeholders. Independent midpoint integration gave 132904.89062169 mm³ against the same analytic target (absolute residual below 0.000001 mm³); this is arithmetic verification, not a STEP measurement.

The PartContract can check nominal dimensions, topology, void corridors and interface geometry. It cannot qualify structural strength, manufactured fit, retention, guarding, tool access, flow recovery or turbine performance. Full assembled row-gap inspection and rotating clearance require the separate assembly and purchased-body review. The source dashed diameter 40 analytical centerbody must not be turned into a full-length physical hub or seal. The flange is dimensioned by text only; its unprovided bolt pattern remains absent. Root overlaps are buried after union, and cylindrical/planar face decomposition must be checked against the eventual exported STEP.

- Which material, density, manufacturing process and physical tolerances will qualify the 4 mm duct wall and 2 mm supports/carrier? Digital acceptance tolerances are not fabrication or strength allowables.
- Which purchased load_machine is selected, and what diameter 36 seat fit, axial retention and fastener pattern qualify the nominal 16 mm contact over z54..70?
- What fastening and sealing, if any, is required at the diameter 130 split flange? No bolt pattern, holes or gasket has been invented.
- What are the actual axial placement, engagement, runout and running-clearance budgets of the separate diameter 6 shaft, diameter 20 sleeve and diameter 34 rotating adapter flange? The part-spanning cylinders are checking reservations only.
- How will guards, vent/cable/sensor routes and access preserve inspection of support roots, row gap, shaft and load_machine interface while satisfying the later fixture review?
- Are the provisional diameter 40/36 carrier and 0.5 mm wall/carrier overlaps acceptable after structural, thermal and manufacturing review? No separate custom generator-carrier is included.
- When will reviewed CAD-derived qualification replace the failed Phase 3N screen? Aerodynamic qualification remains HOLD and the assembly must retain simulations: [].
- No solid or STEP exists in this drafting task. Analytic volume/area/centroid, cylindrical face topology, connected passages and edit-test behavior remain to be verified independently by the backend and OpenCascade at the authorized CAD stages.

## 8. Blockout checkpoint log

| iteration | bbox measured | volume measured | verdict | adjustment |
|---|---|---|---|---|
