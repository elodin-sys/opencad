# BabyJet design decisions

BabyJet is a **cold-flow, electrically driven benchtop assembly**, with one axial rotor followed by one stator. Its first objective is to model, assemble, spin and measure one credible flowpath successfully in opencad. It is not a flight engine, a combustion-ready turbine, or a scaled performance version of AXJET.

This decision record accompanies [the standalone guide](babyjet_design_and_implementation_guide.md), [the meridional schematic](babyjet_meridional.svg) and [the future initialization intent](babyjet_initialize_intent.md). The guide controls the dimensional baseline. The schematic is architecture only; neither document is a manufacturing release or evidence of containment.

## Source and provenance

The structural template was the original committed file obtained with:

```sh
git show HEAD:designs/axjet-c2/sources/axjet_design_and_implementation_guide.md
```

Its SHA-256 was independently verified as:

`c40b531fa23522311faeef914583f07ccabf09f123bd24fbb9fe16b467501490`

The working-tree guide and later amendments were not used. AXJET supplies an organizational pattern: one-page overview, stations, interfaces, explicit assumptions, an analysis ladder and evidence gates. Its numerical design targets and claims supply no BabyJet requirements.

The cold-air/electric/single-row-pair architecture is **stated by the BabyJet task**. New dimensions, operating limits and manufacturing choices are **inferred BabyJet design choices** made for simplicity and low energy; they are not measured values or inherited source dimensions. Formula results are **derived**. Purchased-component envelopes are **provisional selection envelopes**, not verified catalog data. A future contract may describe a frozen dimension as “stated by the BabyJet guide,” but must retain this original provenance and its rationale.

## Simplifications and their purpose

| AXJET template feature | BabyJet decision | Why this improves the first milestone; remaining limit |
|---|---|---|
| Aircraft engine and constrained installation bay | Benchtop rig with room for guarding, mounts and instrumentation; no flight packaging | Removes aerodynamic installation and mass constraints. Secure bench attachment remains a hardware requirement. |
| Combustion cycle, fuel, ignition and turbine-driven spool | Ambient air and an electric motor only | Removes ignition, hot gas, fuel handling and self-sustaining control. Electrical isolation and motor heating still matter. |
| Two compressor stages plus turbine and nozzle | One rotor followed by one stator; plain discharge | Reduces repeated geometry and interfaces. There is no nozzle thrust target or pressure-vessel duty. |
| High speed and high stage loading | Nominal 1,500 rpm, trip at 1,800 rpm, absolute maximum 2,000 rpm | At the selected 50 mm tip radius, tip speed is 7.854 m/s nominal and 10.472 m/s at the maximum. These are project limits, not a safety certification. The trip must act early enough to respect the absolute maximum. |
| Rotor energy estimated in tens of kilojoules | All rotating inertia, including motor internals and hardware, must be at most `2.0e-4 kg m²` | Conservative energy ceilings, rounded upward, are 2.468 J at nominal speed and 4.387 J at the maximum (calculated 2.467401 and 4.386491 J). The small bound is intentional; an incompatible motor is replaced, not accepted by raising the limit. Fragment and access protection remain necessary. |
| Many blade rows and high blade counts | Six rotor blades and six stator vanes | Small patterns are quick to build and inspect; one rotor pitch is 60°. Matching counts are acceptable because no acoustic or efficiency optimization is required. Hardware vibration remains a measured stop condition. |
| Multiple aerodynamic sections, twist and camber laws | Untwisted, thick planar rotor plates at one fixed pitch; straight axial stator vanes | Extrusions, patterns and a simple outer trim replace complex lofts. Handedness can be inspected directly. Airflow, pressure rise and swirl removal remain unverified until analysis or test. |
| Thin trailing edges and exact section fidelity | 4 mm true rotor plate thickness and broad overlap with the hub; similarly robust vane thickness | Reduces fragile features and near-tangent Boolean operations. No exact airfoil, leading-edge or trailing-edge audit is needed. |
| Root fillet families and detailed blade blends | Positive-volume blade-to-hub overlap, and positive-volume vane-to-carrier/tube overlaps | Fused solids are the gate. Cosmetic fillets cannot determine pass/fail. Root integrity still requires material/process review before spin. |
| Tight compressor running gaps and labyrinth seals | 3 mm nominal rotor-tip radial gap and 10 mm hub-to-carrier axial gap; no labyrinths | Millimetre-scale separation tolerates modest manufacturing and assembly error. Minimum measured clearance, eccentricity and runout still govern release. A nominal gap alone is insufficient. |
| Multiple casing rings, seal spacer and long shaft stack | Three modelled solids: `rotor`, `inlet-duct`, `stator-duct` | Limits Boolean complexity, part bookkeeping and placement chains. The rear duct integrates the stator carrier and motor support. |
| Independent high-speed bearing system, preload and lubrication | Purchased motor with integral bearings and a short direct drive | Avoids a second bearing axis and a custom lubrication system. Actual overhung load, thrust capacity, shaft runout and motor face mounting must be checked against the selected motor. |
| Interference fits, precision journals and detailed nuts | Loose static tolerances; simple bolt holes; purchased shaft adapter and positively retained hardware | Makes static parts compatible with FDM or simple machining. The real shaft/adapter fit and axial retention remain controlled purchased interfaces, not loose printed bores. No threads are modelled unless an interface genuinely needs them. |
| Cast superalloy turbine and forged aerodynamic blisks | One-piece machined virgin POM rotor as the initial spin candidate; simple polymer static parts | Removes hot-material and casting dependencies. Assumed POM density is 1,420 kg/m³ for arithmetic; batch data and manufacturing inspection are required. FDM rotors are fit/display prototypes unless separately qualified for spin. |
| CMM section fidelity and precision aerodynamic finish | Count, thickness, fusion, gross dimensions, visible defects and accessible clearances | Inspection effort follows the actual first-milestone risks. Balance, secure retention and runout checks are retained for rotating hardware. |
| Complex annulus transitions, hub seals and hot cavities | Cylindrical duct, simple hub/carrier and explicit inlet/outlet caps | Facilitates one connected derived air volume and traceable boundary names. Motor cavities, fastener holes and tap tubes must not produce unintended fluid bodies. |
| Whole-engine thermodynamic station predictions | Geometric stations plus ambient state and named pressure taps | Separates known placement from unknown flow. Inlet/outlet static pressure difference describes this rig, not a certified isolated-stage pressure ratio. |
| High OPR, thrust, SFC and efficiency acceptance | Repeated positive signed static pressure rise above measurement uncertainty | Success depends on an observable effect rather than an aggressive target. A zero, negative or uncertain result is reported as such, never converted into a pass by taking its magnitude. |
| Speed lines, stall margin and optimized deswirl | No efficiency, stall-margin, aerodynamic-map or zero-exit-swirl gate | Allows a blunt first rotor/stator pair to teach basic behavior. Straight vanes may dissipate swirl and incur loss; complete deswirling is not promised. |
| Multistage compressible CFD and several solvers before CAD release | One inexpensive cold-flow smoke case; at most one additional refinement level | Checks direction, domain setup and gross signs economically. Unavailable or unresolved simulation does not fail CAD, and two coarse levels do not establish a validated performance prediction by themselves. |
| Imposed flow used as a cold-flow setup | Prefer open pressure boundaries that permit the rotor to determine signed flow | A prescribed positive inlet flow is only a transport/setup check; it cannot prove that this rotor pumps in the intended direction. Rotating and stationary walls must be assigned correctly. |
| Structural, modal, thermal and rotor-dynamics solvers as initial prerequisites | No FEA, modal or critical-speed solver gate for initial CAD completion | Avoids expensive work before geometry exists. Hand speed, energy, load and containment checks plus staged measured spin are mandatory before hardware operation. A simple stress estimate is not a fatigue or burst qualification. |
| Mass and compactness targets | No total-rig mass optimization; retain the rotating-inertia ceiling | Gives room for thick static parts, generous assembly clearances and robust guarding. Added rotating mass is never hidden in the purchased BOM. |
| Long endurance and flight readiness gates | Short guarded runs, inspection between speed steps and repeatable measurements | Makes the first experiment achievable. No service life or endurance claim follows from a few successful runs. |
| Growth toward more stages, hotter turbines and reheat | First improve repeatability, instrumentation and simple cold-flow geometry | Prevents scope expansion before the basic milestone. Combustion, hot sections and flight applications require separate projects and new safety cases. |

## Evidence boundaries that must remain explicit

1. **CAD completion:** all modelled parts are valid solids; exports are repeatable; blades and vanes have the intended count, thickness, handedness and fusion; placement and one revolute joint are correct; running clearances remain positive over one rotor pitch; the air volume is connected with named inlet and outlet. A tight expected-volume match, a precision blend, an edit-response test or an aerodynamic section audit is not a substitute for these checks and is not an additional gate.
2. **Simulation result:** distinguish `unavailable`, `unresolved`, a completed qualitative smoke check, and a validated prediction. Finite positive pressure rise with correct mass-flow direction is useful qualitative evidence, not proof of containment or achieved bench performance. Flow-rate and pressure/power examples in the guide are dimensional estimates, not promised output. A negative result stays visible.
3. **Spin release:** the selected motor/adapter, rotor material/process, retention, rotating-inertia inventory, measured clearances and guarding need hardware evidence. CAD may pass while these remain pending. A control setpoint is not a physical speed ceiling.
4. **Measured flowpath success:** calibrated RPM, vibration and temperature stay within project limits, signed flow is toward the intended outlet, and repeated pressure measurements demonstrate a positive mean after measurement uncertainty is subtracted. No hardware measurement has been made by this source-design task.

## Remaining safety and feasibility questions

These are recorded work items for later hardware selection and release, not requests for an answer during this source-design task.

| Work item | Evidence needed | What it blocks |
|---|---|---|
| Motor and integral bearing selection | Actual motor drawing, shaft diameter/length, mounting pattern, inertia or a conservative documented bound, no-load speed at maximum available supply, overhung radial/axial load capability and thermal limits | Hardware purchase/final interface release and spin; provisional envelope CAD can proceed |
| Rotor-to-shaft adapter and retention | Actual adapter dimensions, positive torque transmission and axial retention, fastener engagement/locking, assembly access, measured runout and balance | Spin; the selected interface must be reflected before final hardware drawings |
| Rotor material and manufacture | Traceable virgin POM stock, batch properties/density, one-piece manufacture, no visible cracks or damaged roots, no loose balance weights, checked bore and mounting faces | Spin; a visual/static FDM prototype remains permissible |
| Inertia and energy | Sum of fan, adapter, rotating fasteners, motor shaft and internal rotor without double counting; verify `J_total ≤ 2.0e-4 kg m²`, then recompute `E = Jω²/2` at 2,000 rpm | Spin; no upward relaxation of the inertia or speed limit for convenience |
| Containment and access guard | Documented review of plausible blade/whole-rotor releases, radial and axial fragment paths, fasteners, seams, end deflectors, ventilation and access openings; include drive energy delivered before cutoff as well as initial stored energy; suitable evidence for the actual guard construction | Every powered rotor test |
| Proposed steel band and outer enclosure | The illustrated 2 mm steel band and ventilated box are provisional architecture. Thickness, bulk material strength or a low energy number alone does not establish impact containment; review local penetration and anchorage as well as global energy | Spin, not initial geometry completion |
| Speed protection and E-stop | Independent speed indication/protection, tested trip latency and worst-case coast/overshoot below 2,000 rpm; interlock behavior, restart prevention and removal of drive power | Spin; no software demand above the stated operating limit |
| Vibration and temperature measurement | Sensor calibration, usable frequency range at low shaft speed and blade-passing frequency, correct mounting, signal-loss detection, motor/bearing temperatures and the guide's stop thresholds | Every powered rotor test; checkout of protection circuits may be unpowered or use simulated inputs; invalid protection data means stop |
| Signed pressure measurement | Zero checks before/after each run, leak-free equalized tubing, static taps, correct polarity, calibration and a combined uncertainty including repeatability and tap bias | Measured positive-pressure success; no arbitrary pressure ratio may replace the uncertainty test |
| Actual fluid behavior | Evidence that the thick flat rotor pumps toward +z, that the stator does not overwhelm the available pressure rise, and that the motor/support blockage remains workable | Measured flowpath success; does not invalidate a correctly built CAD model |
| Test durability | Inspection after each staged run for rubbing, loosening, cracks and deformation | Further running; no inferred service-life claim |

## Requirements that must not return before milestone 1

Do not add a second rotor/stator stage, inlet guide vanes, variable geometry, pressure-vessel operation, a convergent thrust nozzle, fuel plumbing, combustion, a turbine wheel or hot-section interfaces. Do not raise speed or energy to rescue a weak pressure signal. Improve the measurement first; if the signal remains absent, report the unmet flowpath gate and make a separately reviewed simple cold-flow revision.

Do not require exact airfoil fidelity, free-vortex sections, high-order twist/camber laws, root-radius families, endpoint-continuation logic, precision blends, edit-response tests, tuned expected volume, tight submillimetre running gaps, aerodynamic maps, efficiency, stall margin, zero residual swirl, high thrust, low mass, flight suitability, modal FEA or a resolved CFD prediction as conditions for initial CAD completion.

Keep provenance, exported-solid authority, accessible clearances, robust blade/vane fusion, explicit signed observables and separate CAD/hardware evidence gates. Those are the useful disciplines retained from the source template.
