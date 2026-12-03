# Stage 35 derivation and verification notes

This case supplies a source-derived five-body reconstruction and all six published nominal 100% speed readings. No CFD prediction was performed. Every sha256 remains the literal string '0' for orchestrator review and pinning.

## Sources and reproduction

[NASA TP-1337](https://ntrs.nasa.gov/citations/19780025165) supplies design and manufacturing coordinates. [NASA TP-1338](https://ntrs.nasa.gov/citations/19790001889) supplies Stage 35 geometry, overall performance, radial blade-element distributions, measurement reduction, and instrument-error estimates. [Assessment of Stage 35 With APNASA](https://ntrs.nasa.gov/citations/20120012587) supplies the later-model rotor and stator clearances. Raw PDFs, extracted text, and retained source review images are inventoried in `../provenance.yaml`.

The repository Python environment supplies OCP, NumPy, SciPy and PyYAML. Reproduction entry points:

```sh
python scripts/derive_stage35_truth.py case/stage-35
python scripts/transcribe_stage35_performance.py case/stage-35
python scripts/verify_stage35_truth.py case/stage-35 --out verification --mutants --engine
```

The derivation is self-contained; it embeds the source coordinates and all geometry checks. `--verify-only` remeasures existing STEP files without rebuilding or recopying CAD. The final script exits nonzero on failed acceptance. All declared input CAD, mesh and geometry CSV copies are byte-identical to truth.

Execution trace: the full geometry-rebuild run completed every STEP/STL export, then failed only during NumPy-boolean JSON serialization. After fixing serialization, the canonical `--verify-only` run completed body, point, pitch and gap checks; its original silhouette-chord failure was retained in `verification/geometry/base-geometry-checks.json`. The final consolidation reran the corrected endpoint-vertex measurement, the hub-tip ratio check, and merged independently measured conical sections, checking the audited STEP files were unchanged. The self-contained embedded conical routine was smoke-tested separately. This is not a claim that the entire final `--verify-only` was rerun after consolidation. The independent final verifier used production manifest parsing and scoring on the exported assembly.

## Geometry measurements

| Check | Measured | Required |
| --- | --- | --- |
| Bodies | Five valid, closed, single solids | Five |
| Rotor / stator blade count | 36 / 46 | Exact |
| Rotor / stator pitch | 10 / 7.82608695652 degrees | Within 0.00001 degrees |
| Hub-to-tip ratio at z=0 | 177.8/254 = 0.7000000000000001 | 0.700 ±0.000001 |
| Rotor radial tip gap | 0.399999985501–0.400000000003 mm | 0.400 ±0.010 mm |
| Stator radial hub gap | 0.761999998862–0.762000000003 mm | 0.762 ±0.010 mm |
| 22 source aerodynamic sections: max chord / setting error | 0.228621% / 0.212279 degrees | 0.5% / 0.3 degrees |
| Six finished sections: max chord / setting error | 0.104491% / 0.100907 degrees | 0.5% / 0.3 degrees |
| Retained source-point maximum distance | 8.73e-12 mm | 0.02 mm |
| Production geometry baseline | 8/8 pass | All required observables |
| Altered assemblies rejected by named observables | 6/6 | All |

Adaptive-integration body volumes (mm³):

| Body | Volume |
| --- | ---: |
| rotor | 1841294.214390 |
| stator | 366234.217195 |
| hub_front | 1951342.842088 |
| hub_rear | 5047968.644426 |
| casing | 3428894.467845 |

The shortest three-dimensional rotor/casing distance is 0.376554565 mm. Casing slope makes it different from radial clearance. The production scorer switches these 332 faces to a mesh calculation with 0.039412581 mm deflection and measures 0.349722368 mm. The manifest's production scoring band is [0.287729403028, 0.465379726567] mm: exact distance ±(0.010 mm + two surface deflections). This numerical allowance is not a NASA physical uncertainty. The derivation separately checks the 0.400 ±0.010 mm radial gap. The original failure and the resolution-based allowance are recorded in [calibration-log.yaml](calibration-log.yaml); the orchestrator must incorporate that entry into the repository calibration log. Source dimensions and CAD were unchanged.

The backend `engine.analyze` completed successfully. Its process-monitor thread could not enumerate processes in the managed sandbox (`psutil`/`sysctl` permission error), so memory-monitor telemetry is incomplete. Geometry analysis, independent STEP validity, and scorer results completed. See [independent-verification.json](independent-verification.json) and [geometry-checks.json](geometry-checks.json).

## Geometry source limits and adopted values

Manufacturing sections are planes normal to a radial line; aerodynamic sections are cones. These are checked separately. Exact endwall sections lose material to clearance and trimming. Finished comparisons use retained nearby cones and linearly interpolated Table III expectations, with full contour retention checked on actual final STEP. Tip/mid/hub radial offsets are rotor −0.6/0/+0.6 mm and stator −0.2/0/+1.0 mm. Each contour has 132 sampled points and independently checked endpoint vertices.

Manufacturing chord joins actual leading- and trailing-edge section vertices. The cubic interpolation envelope at rotor RAD9.6100 in extends to 56.463042 mm versus the 56.057804 mm endpoint chord (+0.722894%). This diagnostic is retained, not hidden by changing tabulated ordinates or smoothing. All 22 aerodynamic source-cone chord and setting checks meet 0.5%/0.3 degrees.

The following are inferred placement or evaluator closure dimensions, not published as-built mechanical measurements:

| Quantity | Adopted value |
| --- | --- |
| Support bore | Radius 150 mm; diameter 300 mm |
| Casing wall / stator liner | 10 / 3 mm |
| Solid axial limits | −76.2 to +154 mm |
| Rotor hub axial limits | −2 to +43.5 mm |
| Stator shroud axial limits | +44 to +90 mm |
| Stationary front hub axial limits | −76.2 to −2 mm |
| Stationary rear hub axial limits | +43.5 to +154 mm |
| First-blade stacking azimuth, both rows | 0 degrees; arbitrary |
| Straight radial stacking translations | Rotor +19.65898155 mm; stator +65.52761835 mm |
| Retained rotor leading-edge root extrapolation | Approximately 1.2 mm below lowest manufacturing plane |

Interior manufacturing leading-edge axial positions agree with interpolated aerodynamic table positions within approximately 0.0293 mm rotor / 0.0211 mm stator. This supports the straight-line placement inference without proving uniqueness. Root/tip extensions use linear extrapolation; the retained root extension is not wholly sacrificial. Ring backing dimensions are not structural validation evidence.

The 0.400 mm rotor and 0.762 mm stator clearances are sourced from the later NASA APNASA model, not an uncertainty-qualified 1978 measurement. As-tested gap dimensions and their uncertainty remain unverified.

Exact station coordinates are not tabulated. The packet adopts schematic estimates z = −25, +45, +110 mm with our ±5 mm reading estimate; this is not a NASA instrument uncertainty. Fluid inlet/outlet are −25/+110 mm. Choke outlet 100 kPa is an initial numerical trial, not a measured pressure. Inlet turbulence intensity and length scale are unreported. Gamma = 1.4 is the benchmark consistency convention. The numerical rotor-stator interface must be placed in the supplied inter-row gap.

## Geometry transcription corrections

No printed NASA numerical value was changed. Five transcription errors were resolved from legible scans:

| Source location | Initial transcription | Retained scan value, inches |
| --- | --- | --- |
| TP1337 PDF40 stator RAD8.2500 L=.1500 HP | 0.0255 | 0.0252 |
| TP1337 PDF42 stator RAD9.4000 L=1.6000 HS | 0.0386 | 0.0385 |
| TP1337 PDF42 stator RAD9.4000 L=1.6500 HS | 0.0178 | 0.0179 |
| TP1337 PDF42 stator RAD9.5520 final L | 1.6853 | 1.6857 |
| TP1337 PDF38 rotor RAD9.6100 L=.5000 HP | -0.0181 | -0.018 |

The performance review below lists all individual and grouped text-layer corrections and the remaining measurement limitations. No source value was repaired using an efficiency target or smoothing.

## Performance transcription review

Original source: NASA TP-1338 (Reid and Moore, 1978), Table IV(a), printed p25/PDF p29, Tables V(a–f), printed pp28–33/PDF pp32–37, and Tables VI(a–f), printed pp47–52/PDF pp51–56.

Six nominal 100% speed overall readings are retained, including their actual corrected speeds. Each has nine published radial blade-element reductions. The source scan is authoritative. No printed numerical value was altered and no performance fit or smoothing was used.

The existing PDF text layers were extracted with PyMuPDF 1.28.2 using Page.get_text(sort=True); each page has a PDF PAGE marker and form-feed separator. No new OCR was necessary. The existing text layer contains OCR errors, so every retained performance value was checked against the scan. Inspection images are in verification/performance; they are evidence derived from the pinned PDF, not extra measurements.

### Verification

Command: `/Users/stdio/dev/opencad/.venv/bin/python scripts/transcribe_stage35_performance.py case/stage-35`.

| Check | Measured | Required |
| --- | --- | --- |
| Overall map points | 6 | all six Table IV(a) columns |
| Overall efficiency maximum absolute difference | 0.0024907587 | ≤ 0.005 |
| Rotor radial efficiency maximum absolute difference | 0.0026203996 | ≤ 0.005 |
| Radial points | 54 rotor and 54 stator | 6 readings × 9 radii each |
| Derived stage profile points | 54 | matched rotor/stator products; clearly marked derived |

An independent local output check confirmed six unique readings, all 12 overall efficiency comparisons, and 18 per-reading CSVs with nine ascending hub-to-tip span positions [5,10,15,30,50,70,85,90,95]. Three additional CSVs alias maximum flow, peak efficiency, and near stall.

### Source transcription and table corrections

These correct the extracted text layer against the scan. They do not repair the original printed table. The basis for every row below is direct reading of the named PDF page.

| PDF page | Location | Text-layer value | Value retained from scan |
| --- | --- | --- | --- |
| 32 | V(a), RP1 efficiency | 0.7Y9 | .799 |
| 32 | V(a), RP9 rotor exit angle | 38 1 9 | 38.9 deg |
| 33 | V(b), RP2 rotor inlet radius | 24.522 | 24.572 cm |
| 33 | V(b), RP5 rotor PR | 1.996 | 1.896 |
| 34 | V(c), RP9 rotor PR | t -965 | 1.965 |
| 35 | V(d), RP1 inlet P0 and rotor PR | 9 97; 1 9 R P | 9.93 N/cm2; 1.980 |
| 35 | V(d), RP2 top row | absent in extracted text | r_in24.572cm r_out23.932cm angle_out47.7deg T_in287.9K TR1.274 P_in10.13N/cm2 PR1.967 |
| 35 | V(d), RP9 top row | absent in extracted text | r_in18.158cm r_out19.004cm angle_out46.0deg T_in288.1K TR1.241 P_in10.12N/cm2 PR1.987 |
| 35 | V(d), RP3 efficiency | 3.804 | .804 |
| 36 | V(e), RP4 inlet T0 | 238.5 | 288.5 K |
| 36 | V(e), RP6 inlet P0 | 19.16 | 10.16 N/cm2 |
| 36 | V(e), RP7 rotor PR | 1.798 | 1.998 |
| 36 | V(e), RP8 rotor PR | 2 . ~ 1 7 | 2.017 |
| 37 | V(f), RP5 rotor PR | 1.022 | 2.022 |
| 37 | V(f), RP9 rotor inlet radius | 10.158 | 18.158 cm |
| 52 | VI(b), RP7 inlet P0 | 19.il | 19.11 N/cm2 |
| 54 | VI(d), RP6 inlet T0 | 35Y.1 | 359.1 K |
| 55 | VI(e), RP2 inlet P0 | j0.57 | 20.57 N/cm2 |
| 55 | VI(e), RP7 inlet P0 and stator PR | 23.30; e.949 | 20.30 N/cm2; .949 |
| 56 | VI(f), RP7 outlet radius | 19.950 | 19.990 cm |
| 56 | VI(f), RP8 inlet P0 | 20.20 | 20.24 N/cm2 |

The following grouped transcription issues are also recorded:

| Table / location | Extracted issue | Adopted value or method | Basis |
| --- | --- | --- | --- |
| V(b) / reading3978, RP5 total-pressure ratio | 1.996 | 1.896 | PDF33 scan clearly reads1.896; source scan is not altered. |
| IV(a) / rpm and percent design-speed rows | column order scrambled by text extraction | 17220.2,17119.1,17125.1,17196.8,17218.5,17224.5rpm in reading order4004,3978,3977,3974,3976,3975 | Read directly against PDF29 scan; no numerical source repair. |
| V(a-f) / repeated rotor radii, including scan damage on V(a) | scan/text damage | Common repeated radii transcribed from clearly legible V(b) PDF33; no interpolation. | Tables specify the same design streamline coordinates at every reading. |

All listed corrections are readings of the unaltered source scan, not changes to the NASA table. Ordinary OCR whitespace, letter-O for zero, minus/dot decimal substitutions and lost row labels are normalized by manual scan transcription. Damaged or omitted repeated radii are taken from the complete matching rows of V(b) and VI(b). No published numerical value is repaired using an efficiency target or smoothing.

### Uncertainties and limits

TP-1338 printed p3 gives estimated instrumentation errors: mass flow ±0.3 kg/s, speed ±30 rpm, angle ±1°, temperature ±0.6 K, station1 total pressure ±0.01 N/cm², and station3 total pressure ±0.17 N/cm². The last two become 50 Pa and 850 Pa at one sigma under the requested halving convention. The report does not state a coverage probability; this review does not call the errors 95% confidence intervals.

Inlet/outlet instrument errors are propagated independently to PR/TR and then efficiency. No reduction by the square root of the number of probe samples is applied. Rotor station2 uses the station3 sensor bound because it is inferred from those data; the unreported reconstruction error is absent.

Peak stage values and one-sigma uncertainties: PR 1.842 ±0.00844003, TR 1.225 ±0.00164608, efficiency 0.845 ±0.00929719. Near-stall stage: PR 1.923 ±0.00844443, TR 1.279 ±0.00169000, efficiency 0.737 ±0.00701952. Both mass-flow sigmas are 0.15 kg/s.

### Open questions

- The highest-flow surveyed reading4004 (20.95kg/s) is used as the choke reference proxy. The report labels it maximum flow; it does not tabulate an independently demonstrated asymptotic choke plateau.
- The lowest-flow surveyed reading3976 (18.20kg/s) is near stall. The separate plotted stall boundary is not a measured tabular performance point and is not substituted for it.
- The source does not state instrument-limit coverage probabilities or reconstruction model uncertainties.
- Raw circumferential station3 data are not numerically tabulated; published radial blade-edge reductions are preserved and derived stage profiles are identified as derived.

No unresolved numerical transcription values remain in the retained performance columns. The missing instrument coverage probabilities, station2 reconstruction uncertainties, raw station3 circumferential data, and demonstrated choke plateau are source limitations.
