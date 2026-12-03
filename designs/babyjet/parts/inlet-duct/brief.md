# babyjet-inlet-duct — design brief

## 1. Intent and configuration

Own frame equals the assembly frame: origin on the axis at nominal rotor-row front z=0; +z downstream, +x up, +y completes a right-handed frame, positive theta from +x toward +y. Dimensions are mm and deg. One valid fused solid: tube ID106/OD114, z=-60..35, with integral annular flange OD130 z=30..35 and the same ID106 bore. Four diameter4.5 axial through-holes through the flange on PCD122 at theta=45,135,225,315 deg. Two diameter2 radial flush static-tap holes at z=-30, theta=0 and180 deg, through the4 mm wall only; tube interiors and threads omitted. Inlet is the full-disc flow opening at z=-60; flange mating plane z=35 seats against stator-duct without overlap. Shared bore must align with stator-duct. Purchased M4 bolts, washers and locknuts; flange outer hole-edge ligament1.75. Front tube support near z=-45. Rotor tip radius50 leaves3 nominal radial clearance inside radius53. General fabrication tolerance +/-0.5 mm; nominal digital tip-gap measurement tolerance0.1 mm, eventual measured cold gap at least2.0 mm after clamping and alignment. Stationary documented ambient-service polymer is allowed; load-carrying wall substantially solid. Upstream tap tubing routes around the guard-band front edge z=-30, with no assumed containment penetration. Frozen guide sections3-4 dimensions, originally inferred choices; selected hardware and washer/head clearances remain pending.

A single CAD-only regeneration check changes flangeOuterDiameter by +2 mm; nominal geometry, safety limits and hardware-release requirements are unchanged.

Draft only the inlet_duct body of the BabyJet assembly, future default backend build123d. Construct one valid fused tube/flange solid and six holes. No CAD source, geometry export, solver run or hardware operation is part of this drafting task. CAD may proceed; spin remains pending interface and hardware qualification. The guide controls dimensions; its frozen I choices become stated contract inputs while retaining their original rationale.

## 2. Sources

| file | kind | role | sha256 | notes |
|---|---|---|---|---|
| sources/babyjet_design_and_implementation_guide.md | text | authoritative | a229c5841857f3b974e79d22a49eae04a6de577138fa279711409eb775be1bbf | BJ-0, 2026-11-03; units mm, deg; Dimensional authority §§3–4; stationary material §7, routing §8.3, stage boundaries §13. Frozen choices were originally inferred, not measured. |
| sources/babyjet_meridional.svg | drawing | illustrative | 45ef3791c7bec3a9cc3d1a755ede8d241db4aeb55e35ecbd5f8d07c629c2a13f | BJ-0, 2026-11-03; units mm, deg; Architecture only, not a manufacturing drawing; 1600x1300 SVG,3 px/mm transform. Text dimensions govern over pixels. |
| sources/design-decisions.md | text | authoritative | 615193d4c4e7bf6d37d0097553cfd532f9f006d87558e8cf0a25ac8824bc3149 | BJ-0, 2026-11-03; units mm, deg; Preserves original inferred/derived provenance and excludes extra precision, edit-response and spin-release claims. |
| sources/babyjet_initialize_intent.md | text | authoritative | 7b4f02589137d4180147067b25bb025b6e4b145f80fd3fdc5ef9f0e721b3a81f | BJ-0, 2026-11-03; units mm, deg; Assembly context and separate CAD/hardware gates. Its historic future-invocation disclaimer is not authorization to run CAD now. |

No reference mesh, coordinate-table ingest or measured physical part was supplied. Every existing source file is listed; the unrelated upstream attachment path is not a second authority.

## 3. Requirement record

| requirement | value | unit | source | tolerance | status |
|---|---|---|---|---|---|
| Own frame | Assembly frame; axis origin at nominal rotor-row front; +x up,+z downstream, +theta from +x to+y | mm,deg | guide §3; task | No placement offset | frame; commonBore; matingFace |
| Tube and one fused solid | ID106/OD114,z=-60..35; one solid | mm | guide §4.1 | 0.1 digital bbox; radii0.05 | solid_count; inletDuct; commonBore; tubeOutside; tubeSection |
| Integral flange | OD130,z30..35,sameID106 | mm | guide §4.1 | 0.1 axial; radius0.05 | flangeOutside; flangeSection; flangeAxialThickness; matingFace |
| Flange holes | 4 x diameter 4.5,PCD122,theta 45/135/225/315; axial through | mm,deg | guide §4.1 | radius/axis0.05; angles0.1 | fourFlangeHoles; boltHole45/135/225/315; boltVoids |
| Static taps | 2 x diameter 2,z=-30,theta 0/180; through4-mm wall only | mm,deg | guide §4.1 | radius/axis0.05; length0.05 | tapPositiveX; tapNegativeX; tapSection; tapMeridian |
| Full-disc inlet | r53,z=-60; area8824.733764; no physical cap | mm,mm² | guide §§3,8.1 | bore radius0.05; no interference | inletFlowOpening; fullDiscInlet; inletRim; inletSection; boreVoid |
| Continuous bore | One connected through region; inlet to downstream mating opening | mm | guide §13 | passage grid 1; broad volume band | continuousBore with explicit evaluation-only port plugs |
| Stator mating and alignment | Seating z35; ID106 coaxial; zero overlap | mm | guide §4.1; task | position/axis0.05..0.1 | assemblyFrameAndFlange; commonBore; matingFace; flangeButtContact; actual assembly pending |
| Purchased fasteners and ligament | M4 bolts/washers/locknuts; outer edge ligament1.75 | mm | guide §§4.1,6 | ligament0.05 digital | flangeOutside + four bolt cylinders derive ligament; actual hardware clearance pending |
| Front support | Purchased support near z=-45; no clamp dimensions supplied | mm | guide §4.2 | station indicative, no invented clamp | supportSection; tubeOutside; frontTubeSupport; hardware question |
| Rotor-tip clearance | Reference tip radius 50; nominal gap3 | mm | guide §4.3 | 0.1 digital gap | rotorSweptEnvelope; nominalRotorGap=2.9..3.1 |
| Fabrication and cold gap | General fabrication +/-0.5; cold gap>=2.0 after clamping/alignment | mm | guide §4.3 | Physical measurements, not CAD tolerances | nominalRotorGap description carries hardware floor; external measured acceptance pending |
| Stationary material and wall | Documented ambient-service polymer permitted; load-carrying wall substantially solid | material/process | guide §7 | nominal 4 wall; digital floor3.9 | solid_count; wallMaterial; substantiallySolidWall; material/process evidence pending |
| Tap tubing and guard | Route upstream around guard-band front z=-30; no assumed penetration | mm | guide §8.3 | No fitting/guard dimensions invented | upstreamStaticPressure interface; radialStaticTaps; external route pending |
| Scope omissions | No threads, tube interiors, added nozzle, edge-radius family or physical end closures | scope | task; guide §§1,4,13; decisions | No inferred detail | Six explicit holes, one common bore and declared solid topology |
| Provenance and release | Frozen BJ-0 choices originally inferred; selected hardware remains pending | scope | decisions; guide appendixB | No measured/catalog claim | references; open_questions; prototype release status |
| Ordinary CAD regeneration | flangeOuterDiameter +2; one valid solid; volume increase 2057.743188101; bbox size delta [2,2,0] | mm,mm³ | Revision 1 reviewer reconciliation | 5% volume; existing 0.1 mm bbox | One edit_test only; preserve bore, mating plane, bolt/tap interfaces; no sweep or hardware requirement |

Requirements about material documentation, fastener qualification, support deformation, tubing routing and the eventual cold gap map to the named geometric acceptance items and their descriptions, but the PartContract has no external-document or physical-test predicate. Section7 records that limit; a part check cannot close those requirements.

## 4. Coordinate frame, scale, and measurement method

The reproducible origin is x=y=z=0 on the axis at the nominal front of the rotor row. +z points downstream, +x up, and +y completes a right-handed system. Positive theta runs from +x toward +y. Datum A is the annular z35 mating face, B the z-60 inlet rim, and C the theta-zero half-plane through the positive-x tap. The assembly joint inletFlange attaches own-frame point [0,0,0] to the assembly origin on axis [0,0,1]; that coordinate attachment does not move the physical mating face to z0. All coordinates and dimensions are mm and deg.

The supplied SVG was rendered and visually inspected on its original 1600x1300 canvas. Its metadata states horizontal pixel u=590+3z and vertical pixel v=550-3x, establishing 3 px/mm without perspective correction. The bore dimension line runs v391..709,318 px=106 mm; OD114 boundaries v379..721 span 342 px; each wall is 12 px=4 mm. Inlet u410 gives z-60; inlet-duct end u695 gives z35. Flange u680..695 is 15 px=5 mm, and v355..745 is 390 px=130 mm. These pixel checks corroborate text; they are not additional measured parameters. Stroke width1.5 px is roughly0.5 mm, so interpreting a pair of drawn edges alone would carry about 1 mm dimensional uncertainty.

Two upstream tap symbols at(500,391) and(500,709) confirm opposed ports at z-30. Their icon radius3 px is schematic; diameter 2 comes from guide §4.1. The right-side note at(1318,672) states four diameter 4.5 holes on PCD122; the meridional drawing does not display four hole circles and cannot determine their angles. Guide §4.1 supplies all four angles. The drawing explicitly instructs readers not to infer additional dimensions from pixels. No feature from another assembly body is copied into this part.

Probe placement: bore near-boundary voids are 2 mm from the bore or end plane; bolt-axis voids are 2.25 mm from the cylindrical surface and2.5 mm from either flange face. Diameter2 taps have only 1 mm axis-to-wall clearance, leaving no robust margin, so they use individual cylinder and section checks rather than void probes. Passage endpoints are at least2 mm inside the mouths and far from material. Uniform-bore mouths use explicit closing boxes; side-tap boxes also close only the numerical connectivity domain. No morphological seal_radius or physical caps are introduced.

## 5. Measurement and inference record

All 22 parameters are named scalar constants for the future backend: 15 stated frozen inputs and 7 derived values; no measured, reference-model, newly inferred or defaulted dimension. Counts have a small nonzero digital tolerance but are exact integer requirements. The guide originally marks geometric design choices I; the source and descriptions preserve that history.

| parameter | value | tolerance | provenance | source / formula / rationale |
|---|---|---|---|---|
| boreDiameter | 106 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Common cylindrical air bore; generous clearance around the hand-sized rotor. |
| tubeOuterDiameter | 114 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Outer tube diameter; 4 mm substantially solid stationary wall. |
| tubeFrontZ | -60 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §§3,4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Open inlet station in the unchanged assembly frame. |
| flangeFrontZ | 30 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Upstream shoulder of the integral annular flange. |
| matingZ | 35 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Downstream flange seating plane and tube end; accessible butt joint. |
| flangeOuterDiameter | 130 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Flange diameter provides material for the four purchased M4 fasteners. |
| boltHoleDiameter | 4.5 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Four unthreaded axial M4 clearance holes. |
| boltPitchDiameter | 122 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Flange bolt-circle diameter; hardware seating remains unqualified. |
| boltCount | 4  | 0.001  | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Small four-hole flange pattern. |
| boltStartAngle | 45 deg | 0.1 deg | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). First bolt from +x toward +y; the stated complete set is 45/135/225/315 deg. |
| boltStepAngle | 90 deg | 0.1 deg | derived | 360 / boltCount; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Equal spacing reproduces the four expressly stated angles. |
| tapDiameter | 2 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Flush pressure ports; no tube interiors, threads, fittings or projecting insert. |
| tapZ | -30 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §§3,4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Upstream static station p2; coincident with guard-band front edge. |
| tapCount | 2  | 0.001  | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). Opposed pressure taps for averaged wall-static measurement. |
| tapStartAngle | 0 deg | 0.1 deg | stated | sources/babyjet_design_and_implementation_guide.md §4.1; task intent; BJ-0 frozen input, originally I (inferred design choice). First tap on +x; second on -x. |
| tapStepAngle | 180 deg | 0.1 deg | derived | 360 / tapCount; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Opposed pair reproduces the stated 0/180 deg angles. |
| tubeLength | 95 mm | 0.05 mm | derived | matingZ - tubeFrontZ; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Full axial span of the bored tube including its flange region. |
| flangeThickness | 5 mm | 0.05 mm | derived | matingZ - flangeFrontZ; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Axial length of the flange and all four bolt-hole faces. |
| wallThickness | 4 mm | 0.05 mm | derived | (tubeOuterDiameter - boreDiameter) / 2; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Nominal radial wall; cuts only for the stated taps. |
| flangeOuterLigament | 1.75 mm | 0.05 mm | derived | (flangeOuterDiameter - boltPitchDiameter - boltHoleDiameter) / 2; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Radial material outside each bolt-hole edge; not a washer-clearance qualification. |
| rotorTipRadius | 50 mm | 0.05 mm | stated | sources/babyjet_design_and_implementation_guide.md §§4.3,5; task intent; BJ-0 frozen input, originally I (inferred design choice). External reference envelope only; the rotor is a separate design. |
| nominalTipGap | 3 mm | 0.1 mm | derived | boreDiameter / 2 - rotorTipRadius; sources/babyjet_design_and_implementation_guide.md §§3–4; arithmetic from frozen inputs. Digital radial clearance; measured cold hardware floor is separately at least 2.0 mm. |

Analytic definitions: R=57,r=53,F=65,b=2.25,a=1,L=95,h=5. Let D(y)=sqrt(R²-y²)-sqrt(r²-y²). Each tap removes Vt=integral(-a..a)[2sqrt(a²-y²)D(y)]dy=12.566890638 mm³. Tube volume Vtube=pi(R²-r²)L; extra flange volume Vf=pi(F²-R²)h; total bolt removal Vb=4pi*b²*h. Finished V=Vtube+Vf-Vb-2Vt=146306.325032 mm³.

The nominal center is x=y=0 by the balanced pattern. zCOM=[Vtube*(-12.5)+Vf*32.5-Vb*32.5-2Vt*(-30)]/V=-7.879422549 mm. No material density is needed for this uniform-density geometric centroid and no mass is claimed.

Surface area before holes is S0=2pi*r*95+2pi*R*90+2pi*F*5+2pi(F²-r²)=74807.604267 mm². Bolt correction is4(2pi*b*h-2pi*b²)=155.508836 mm². Each tap lateral area Ct=a*integral(0..2pi)D(a*cos(phi))dphi=25.134821453 mm². The removed curved mouth on radius s is A(s)=integral(-a..a)[2sqrt(a²-y²)*s/sqrt(s²-y²)]dy; A(57)=3.141713535 and A(53)=3.141732473 mm². Thus S=S0+boltCorrection+2[Ct-A(57)-A(53)]=75000.815855 mm². These are quadrature evaluations of analytic integrals, not measured CAD properties. One-percent volume/area bands are broad sanity checks, not tuned shape targets.

Cross-sections: tube area pi(R²-r²)=1382.300768; flange area pi(F²-r²)-4pi*b²=4384.877946; shoulder area pi(F²-R²)-4pi*b²=3002.577179 mm². Tap-plane area is tubeArea-2*integral(-1..1)D(y)dy=1366.299884738 mm². The y0 meridian area is 2*(4*95+8*5)-2*(4*2)=824 mm². Full-disc opening area pi*53²=8824.733764 mm² and nominal bore volume pi*53²*95=838349.707574 mm³. Bolt axes are (61cos(theta),61sin(theta)), coordinate magnitude43.133513652 mm.

The envelope-only blockout is an UNBORED OD114 cylinder z-60..35 union an OD130 cylinder z30..35, volume pi*57²*95+pi*(65²-57²)*5=984999.252643 mm³. The band935749.289..1034249.216 mm³ is approximately+/-5%. Both solids are required to reach all finished extrema[-65,-65,-60]..[65,65,35]. This blockout is intentionally different from the finished hollow volume.

Revision 1 adds one ordinary CAD regeneration check solely because the current evaluator rejects an empty edit list as 0/0. Set the existing flangeOuterDiameter scalar from 130 to 132 mm in the edit variant only. The exact source constructs the integral flange as a 5 mm axial annulus and the nominal bolt-hole outer extent is 61+2.25=63.25 mm, inside the original flange radius 65 mm. Thus only the outer annulus changes: signed volume delta = pi/4*(132²-130²)*5 = +2057.743188101 mm³, direction increase, with a broad 5% numerical band (1954.856028696..2160.630347506 mm³). Bbox size changes from [130,130,95] to [132,132,95], hence delta [2,2,0] within the existing 0.1 mm bbox tolerance. This is a geometric formula, not a measured result or a value fitted to the edited model.

The edit evaluator requires one valid solid and retains all existing interface declarations. Bore, inlet rim, overallLength, four bolt cylinders and both tap cylinders/sections are undriven and remain pinned. Although flangeOutside, flangeSection, matingFace area and flangeAxialThickness are classified as driven by the integralFlange feature, the unchanged inletRim z=-60 and pinned overallLength=95 mm independently preserve the mating plane at z=35. The nominal contract remains OD130 and every original feature check stays in place. This small check does not add formal aerodynamic edit-response, performance or hardware-release requirements to BJ-0. No sweep, infeasible delta or swept interval is added.

| acceptance item / value | nominal value | tolerance or band | evidence / formula |
|---|---|---|---|
| envelope.min / max | [-65,-65,-60] / [65,65,35] | 0.1 per axis | flangeOuterDiameter/2; tubeFrontZ; matingZ |
| bbox_tolerance | 0.1 | absolute digital | Declared inspection default; distinct from +/-0.5 fabrication. |
| volume | 146306.325032 mm³ | 1% | V formula above; 2 curved radial taps and4 bolts removed. |
| surface_area | 75000.815855 mm² | 1% | S formula above, all external/internal and hole surfaces. |
| center_of_mass | [0,0,-7.879422549] | 0.1 per axis | Signed first moments above; uniform-density geometric centroid. |
| solid_count | 1 | exact | Task and guide: tube and integral flange fused. |
| solid inletDuct / contains_point | [55,0,-45] | interior point | 2 mm from tube surfaces, away from holes. |
| inletSection.plane / at | z=-58 | fixed section | Single tube annulus just inside the full-disc inlet; hole area pi*53^2=8824.733764. |
| inletSection.area | 1382.300767579509 mm² | 1% | Single tube annulus just inside the full-disc inlet; hole area pi*53^2=8824.733764. |
| inletSection.loops / holes | 1 / 1 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| supportSection.plane / at | z=-45 | fixed section | Nominal front-support station. Actual clamp dimensions and clamping distortion are not specified. |
| supportSection.area | 1382.300767579509 mm² | 1% | Nominal front-support station. Actual clamp dimensions and clamping distortion are not specified. |
| supportSection.loops / holes | 1 / 1 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| tubeSection.plane / at | z=10 | fixed section | Tube wall and open bore through rotor row; rotor is not part of this solid. |
| tubeSection.area | 1382.300767579509 mm² | 1% | Tube wall and open bore through rotor row; rotor is not part of this solid. |
| tubeSection.loops / holes | 1 / 1 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| tapSection.plane / at | z=-30 | fixed section | Opposed radial taps split the annular section into two arcs. Area=annulus-2*integral[-1,1](sqrt(57^2-y^2)-sqrt(53^2-y^2))dy. |
| tapSection.area | 1366.299884738 mm² | 1% | Opposed radial taps split the annular section into two arcs. Area=annulus-2*integral[-1,1](sqrt(57^2-y^2)-sqrt(53^2-y^2))dy. |
| tapSection.loops / holes | 2 / 0 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| tapMeridian.plane / at | y=0 | fixed section | Two meridional wall/flange strips split by taps:2*(4*95+8*5)-2*(4*2)=824. |
| tapMeridian.area | 824 mm² | 1% | Two meridional wall/flange strips split by taps:2*(4*95+8*5)-2*(4*2)=824. |
| tapMeridian.loops / holes | 4 / 0 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| flangeSection.plane / at | z=32.5 | fixed section | One annular flange island with the common bore plus all four bolt holes. |
| flangeSection.area | 4384.877946247954 mm² | 1% | One annular flange island with the common bore plus all four bolt holes. |
| flangeSection.loops / holes | 1 / 5 | exact topology | Outer loops counted separately; holes excluded from loop count. |
| inletRim.plane / at / normal | z=-60, - | 0.1 position | Guide stations and outward normal of material. |
| inletRim.area | 1382.300767579509 mm² | 1% | Annulus or exposed annular shoulder minus applicable bolt mouths; formulas above. |
| inletRim.center / mode | [0,0] / one | named single face | Balanced four-hole pattern; no implicit coplanar sum. |
| flangeShoulder.plane / at / normal | z=30, - | 0.1 position | Guide stations and outward normal of material. |
| flangeShoulder.area | 3002.577178668445 mm² | 1% | Annulus or exposed annular shoulder minus applicable bolt mouths; formulas above. |
| flangeShoulder.center / mode | [0,0] / one | named single face | Balanced four-hole pattern; no implicit coplanar sum. |
| matingFace.plane / at / normal | z=35, + | 0.1 position | Guide stations and outward normal of material. |
| matingFace.area | 4384.877946247954 mm² | 1% | Annulus or exposed annular shoulder minus applicable bolt mouths; formulas above. |
| matingFace.center / mode | [0,0] / one | named single face | Balanced four-hole pattern; no implicit coplanar sum. |
| commonBore.axis | point [0, 0, 0]; direction [0, 0, 1] | perpendicular offset0.05 | Shared assembly-axis bore; mate to the stator ID106 without any placement offset. |
| commonBore.diameter / kind | 106 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| commonBore.length / t_range | 95 / [-60, 35] | 0.1 | Shared assembly-axis bore; mate to the stator ID106 without any placement offset. |
| tubeOutside.axis | point [0, 0, 0]; direction [0, 0, 1] | perpendicular offset0.05 | Exposed tube exterior ends at the flange shoulder; support near z=-45. |
| tubeOutside.diameter / kind | 114 / pin | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| tubeOutside.length / t_range | 90 / [-60, 30] | 0.1 | Exposed tube exterior ends at the flange shoulder; support near z=-45. |
| flangeOutside.axis | point [0, 0, 0]; direction [0, 0, 1] | perpendicular offset0.05 | Integral flange outer cylinder; together with bolt axes/radii fixes the 1.75 outer ligament. |
| flangeOutside.diameter / kind | 130 / pin | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| flangeOutside.length / t_range | 5 / [30, 35] | 0.1 | Integral flange outer cylinder; together with bolt axes/radii fixes the 1.75 outer ligament. |
| boltHole45.axis | point [43.1335136523794, 43.1335136523794, 30]; direction [0, 0, 1] | perpendicular offset0.05 | Flange through-hole at theta=45 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole45.diameter / kind | 4.5 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| boltHole45.length / t_range | 5 / [0, 5] | 0.1 | Flange through-hole at theta=45 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole135.axis | point [-43.1335136523794, 43.1335136523794, 30]; direction [0, 0, 1] | perpendicular offset0.05 | Flange through-hole at theta=135 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole135.diameter / kind | 4.5 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| boltHole135.length / t_range | 5 / [0, 5] | 0.1 | Flange through-hole at theta=135 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole225.axis | point [-43.1335136523794, -43.1335136523794, 30]; direction [0, 0, 1] | perpendicular offset0.05 | Flange through-hole at theta=225 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole225.diameter / kind | 4.5 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| boltHole225.length / t_range | 5 / [0, 5] | 0.1 | Flange through-hole at theta=225 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole315.axis | point [43.1335136523794, -43.1335136523794, 30]; direction [0, 0, 1] | perpendicular offset0.05 | Flange through-hole at theta=315 deg; axis=(61cos(theta),61sin(theta)). |
| boltHole315.diameter / kind | 4.5 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| boltHole315.length / t_range | 5 / [0, 5] | 0.1 | Flange through-hole at theta=315 deg; axis=(61cos(theta),61sin(theta)). |
| tapPositiveX.axis | point [0, 0, -30]; direction [1, 0, 0] | perpendicular offset0.05 | One radial wall-only tap. The opposed faces share an infinite axis but occupy disjoint signed ranges. Curved-wall intersection gives actual axial extent about 4.009435; tolerate 0.05. |
| tapPositiveX.diameter / kind | 2 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| tapPositiveX.length / t_range | 4 / [53, 57] | 0.05 | One radial wall-only tap. The opposed faces share an infinite axis but occupy disjoint signed ranges. Curved-wall intersection gives actual axial extent about 4.009435; tolerate 0.05. |
| tapNegativeX.axis | point [0, 0, -30]; direction [-1, 0, 0] | perpendicular offset0.05 | One radial wall-only tap. The opposed faces share an infinite axis but occupy disjoint signed ranges. Curved-wall intersection gives actual axial extent about 4.009435; tolerate 0.05. |
| tapNegativeX.diameter / kind | 2 / hole | radius0.05 | Guide §4.1; exact geometric cylinder, not hardware fit. |
| tapNegativeX.length / t_range | 4 / [53, 57] | 0.05 | One radial wall-only tap. The opposed faces share an infinite axis but occupy disjoint signed ranges. Curved-wall intersection gives actual axial extent about 4.009435; tolerate 0.05. |
| overallLength | 95 | 0.1 | matingZ-tubeFrontZ |
| flangeAxialThickness | 5 | 0.1 | matingZ-flangeFrontZ |
| flangeSpanX | 130 | 0.1 | Flange outside diameter is overall x extent. |
| flangeSpanY | 130 | 0.1 | Flange outside diameter is overall y extent. |
| rotorSweptEnvelope.envelope | point [0, 0, 0], direction [0, 0, 1], radius 50, length 20 | nominal evaluator-only | Evaluator-only radius 50 row envelope over z0..20 from guide §§3,5. No rotor body is built in this part. |
| inletFlowOpening.envelope | point [0, 0, -60], direction [0, 0, 1], radius 53, length 2 | nominal evaluator-only | Evaluator-only full-disc inlet extrusion, area pi*53^2. Requires an open mouth with no physical closing face. |
| statorFlangeContact.envelope | point [0, 0, 35], direction [0, 0, 1], radius 65, length 5 | nominal evaluator-only | Evaluator-only nominal stator annular flange z35..40; intentional face contact at 35, zero overlap. Does not certify actual assembly placement or hardware. |
| statorFlangeContact.bore exclusion | point[0,0,35], axis +z, radius 53, length 5 | nominal | Guide §4.1 stator flange sharesID106; annulus only. |
| nominalRotorGap | inletDuct to rotorSweptEnvelope: 2.9..3.1 | interference tolerance1e-6 (numerical only) | Nominal3 radial +/-0.1 digital measurement. Separate hardware requirement: measured cold gap at least 2.0 after clamping/alignment and through a full turn; cannot be certified from this part. |
| fullDiscInlet | inletDuct to inletFlowOpening: 0..0.1 | interference tolerance1e-6 (numerical only) | Nominal tangency at bore boundary; no material may obstruct the full r53 flow opening. |
| flangeButtContact | inletDuct to statorFlangeContact: 0..0.1 | interference tolerance1e-6 (numerical only) | Intentional fixed flange contact at 35 with no overlap. Actual stator alignment remains assembly verification. |
| continuousBore.endpoints | [0,0,-55] -> [0,0,33] | grid pitch1 | Well inside common bore, far from surfaces. |
| continuousBore.connected | true | one connected region | Through-bore with all external ports capped only in evaluator. |
| continuousBore.volume | nominal 838349.707574 mm³ | 790000..880000 | pi*53²*95; broad voxel band includes small tap volume and closure discretization. |
| continuousBore.plugs | mouth boxes[-66,-66,-62]..[66,66,-60] and[-66,-66,35]..[66,66,37]; tap boxes[56,-2,-32]..[59,2,-28] and[-59,-2,-32]..[-56,2,-28] | evaluation-only | Large mouths need boxes, not seal_radius; side plugs sit outside bore. |
| substantiallySolidWall.min | 3.9 | p05,200 samples | 4 nominal minus0.1 digital allowance. |
| substantiallySolidWall.region | [-57,-57,-50]..[57,57,-40] | fixed support-area window | Excludes tap and flange discontinuities; does not establish physical infill/fusion. |
| boreVoid | void: [[0, 0, -58], [51, 0, -58], [0, 51, -58], [-51, 0, -58], [0, -51, -58], [0, 0, 33]] | strict interior classification | Open bore at least2 mm from material/end stations at the near-boundary points. |
| boltVoids | void: [[43.1335136523794, 43.1335136523794, 32.5], [-43.1335136523794, 43.1335136523794, 32.5], [-43.1335136523794, -43.1335136523794, 32.5], [43.1335136523794, -43.1335136523794, 32.5]] | strict interior classification | Hole-axis probes:2.25 mm radial and2.5 mm axial clearance. |
| wallMaterial | solid: [[55, 0, -45], [0, 55, 0], [0, 55, -30], [60, 0, 32.5]] | strict interior classification | Tube, intact wall perpendicular to taps, and integral flange material. |
| fourFlangeHoles | diameter 4.5, hole, axis +z, expected4 | radius0.05; exact count | Guide four-hole pattern, each cylinder also located individually. |
| blockout.volume_min / max | 935749.289 /1034249.216 mm³ | approximately+/-5% | Envelope-only unbored union formula above; same full bbox. |
| export_volume_tolerance_rel | 0.01 | 1% | Digital exchange-agreement default; future exported solids are authoritative. |

## 6. Defaults retained

No seeded dimensions, material density or cosmetic feature is retained. The sole edit check is the reviewer-requested flangeOuterDiameter regeneration check in section5. The schema version 1, mm/deg units and one-solid expectation follow this task. Release status is prototype; material grade, density and fabrication process remain unselected. Digital parameter/radius/axis tolerances 0.05 mm, station/bbox/COM tolerances 0.1 mm, angle tolerances 0.1 deg and count tolerances 0.001 are declared inspection defaults, not fabrication promises. Nominal tip-gap tolerance 0.1 mm is expressly stated by the guide. The general physical fabrication tolerance remains+/-0.5 mm.

One-percent area/volume/export comparison bands, a 1 mm passage grid with a broad 790000..880000 mm³ band, a 3.9 mm p05 wall threshold over 200 samples, and the blockout+/-5% band are documented verification settings. The clearance evaluator requires a positive interference tolerance; 1e-6 is retained only for numerical contact classification, with no intended physical overlap. They do not invent geometry or measured performance. Exact topology and feature-location checks carry the shape requirements. No symmetry predicate is added because the sources do not separately declare a mirror-datum requirement. No deviation target exists without a reference mesh.

## 7. Unrepresentable or low-confidence features

This is a design contract, not a measured CAD result. The full-disc inlet is represented by its bore, annular rim, void probes, passage and an evaluator-only cylindrical keep-out; a solid FaceSpec cannot represent a nonexistent planar air disc. Real ports remain open. Cylinder specifications distinguish both coaxial radial-tap faces by signed t_ranges; their curved ends need the documented0.05 mm length allowance.

All external hardware keep-outs in this contract are source-dimensioned reference geometry only. M4 washer/head/locknut envelopes, support widths and fitting bodies are not invented. Full assembly alignment, actual stator geometry, printed material quality, clamp deformation, tubing routes, hardware engagement and cold-gap measurements require external evidence. No material density is selected and no mass, strength, pressure, containment or spin-release claim follows. The nominal guard is not part of this solid. Threads, tubing interiors, bearing internals and cosmetic edge blends are deliberately absent.

### open_questions

Revision record and unresolved items, also carried in contract.open_questions:

- Changed (revision 1, reviewer notes): Added one CAD-only flangeOuterDiameter +2 mm regeneration check because the evaluator fails an empty edit list as 0/0. The nominal diameter remains 130 mm. The exact added annulus gives volume increase pi/4*(132^2-130^2)*5 = 2057.743188101 mm3, with 5% numerical tolerance and bbox size delta [2,2,0] within the existing 0.1 mm tolerance. The edit evaluator requires one valid solid and preserves the undriven bore, inlet rim, overallLength, bolt and tap interface checks; inletRim plus overallLength pins the mating plane at z=35 although its area grows. No sweep, infeasible delta, performance expectation or hardware-release requirement is added; nominal geometry, safety limits and physical milestone are unchanged.
- Changed (revision 1, reviewer notes): Added the read-only verification record in section9 to demonstrate that the requested edit passes the existing solid and interface comparisons against the mechanical STEP. The edited source and STEP representation existed only in memory; neither the analytic expectation nor any mechanical source/export file was changed. The full pipeline edit stage and restore re-export remain for the orchestrator to rerun.

- Which documented ambient-service polymer grade and fabrication process will be used, with evidence that the load-carrying 4 mm wall is substantially solid and sound? Density is unselected; no mass claim is made.
- Which purchased M4 bolts, lengths, washers and locknuts will be selected, and do their heads/washers, seating, access and clamp loads suit the flange with its nominal 1.75 mm outer hole-edge ligament?
- What are the actual front support-clamp dimensions and loads near z=-45, and can it support the tube without bore distortion?
- The exported stator-duct and assembly must confirm bore coaxiality and zero-overlap contact at z35; hardware must demonstrate at least 2.0 mm cold rotor-tip gap through a full turn after clamping and alignment. These remain unverified.
- What fittings, sealing and protected tubing route will keep both taps flush and route upstream around the guard-band front at z=-30 without an assumed containment penetration? External tubing and hardware are not dimensioned here.

## 8. Blockout checkpoint log

| iteration | bbox measured | volume measured | verdict | adjustment |
|---|---|---|---|---|

## 9. Revision 1 verification

Executed a `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -` here-document from the repository root. It parsed the existing `parts/build123d/babyjet/parts/inlet-duct/main.py`, changed only the `flangeOuterDiameter` AST assignment from 130 to 132 in memory, and executed that copy. OpenCascade `STEPControl_Writer.WriteStream` and `STEPControl_Reader.ReadStream` round-tripped the resulting shape through an `io.BytesIO` buffer, matching the edit evaluator's exported-STEP representation without creating files. The existing exported mechanical STEP was the independent baseline. The original `interfaces.measure` and `interfaces.compare(..., mode='edit')` functions consumed the staged contract unchanged.

| quantity | measured | expected / verdict |
|---|---|---|
| Baseline STEP volume | 146306.3250320913 mm³ | 146306.325032 mm³ nominal, existing 1% band |
| Edited STEP-buffer volume | 148364.06822019262 mm³ | Baseline + analytic delta |
| Signed volume delta | +2057.7431881013326 mm³ | +2057.743188101 mm³, 5% band; pass |
| Bbox size delta | [2,2,0] mm | [2,2,0] mm, 0.1 mm tolerance; pass |
| Validity / solid count | true / 1 | true / 1; pass |
| Interface preservation | 14 undriven checks preserved out of 18 pinned checks | Original edit-mode comparison `ok=true` |
| Bore, bolt and tap cylinders | Axis/radius changes zero except negative-tap axis numerical shift 6.735e-15 mm | Existing tolerances; pass |
| Mating plane / overallLength | z=35 mm / 95 mm | z=35 mm / 95 mm; inlet rim remains z=-60 |

Before/after SHA256 hashes were identical: mechanical source `24505818d0796a451be7db8806b2709076750147a46d0d1b6336cdbb06ae6ea3`; mechanical STEP `54cc01cb40ed9a08e0e9d190d2c58aeda6a002efa3a84b782c3adf9402113698`. No edited geometry, scripts or reports were written outside this brief. This read-only comparison does not replace the orchestrator's complete edit-stage/restore-hash rerun and makes no hardware or pressure-rise claim.

Bundle validation command: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m opencad check-bundle /Users/stdio/dev/opencad/designs/.staging-babyjet-inlet-duct --name babyjet-inlet-duct`; result: `ok` (22 parameters, 5 features, 15 stated and 7 derived).
