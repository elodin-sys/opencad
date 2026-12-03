# BabyJet initialization intent — BJ-0

**Future invocation only. Goal: assembly.** No initialization, CAD or solver run is authorized by this source-package handback.

```text
/initialize-cad babyjet "Cold ambient-air electric axial-flow demonstrator per BabyJet BJ-0: three simple custom parts, one six-blade Ø100 rotor followed by one six-vane stator; ID106 split duct with generous gaps; purchased downstream motor using its own bearings; one +z-axis revolute joint; nominal 1500 rpm, independent trip 1800, absolute maximum 2000; derived connected external air region; optional non-blocking coarse cold-flow diagnostic; physical guard and hardware qualification required before spin. No combustion, hot section, thrust, efficiency, stall-map, precision-airfoil or edit-response requirement." @babyjet_design_and_implementation_guide.md @babyjet_meridional.svg @design-decisions.md --kind assembly
```

Resolve the relative source paths from this package; select the default **build123d** backend in the authorized workflow. Treat this as semantic intent, not ready-made YAML or a promise that every observable has a current schema implementation. Use the guide for authoritative dimensions, provenance and tests.

## Bodies

| Name | Kind | Scope |
|---|---|---|
| `rotor` | Modelled, one solid | Ø100 tip/Ø40 hub; six 24×4 flat untwisted blades at signed −45° pitch; hub z−5…25; simple adapter pockets and attachment holes |
| `inlet-duct` | Modelled, one solid | ID106/OD114, z−60…35, flange OD130 z30…35; upstream static taps |
| `stator-duct` | Modelled, one solid; datum | ID106/OD114 z35…120, flange z35…40; six straight 20×4 vanes z35…55 fused to duct and OD44 carrier; motor web and downstream taps |
| `motor-fixed` | Purchased envelope | Unselected Ø36×50 housing at z39…89; internal bearings abstracted |
| `drive-train` | Purchased logical moving envelope | Ø6 shaft to z14, matched clamp/flange adapter; include motor rotor, shaft, adapter and fasteners once in inertia |
| `fasteners`, `base-supports`, `guard`, `instruments` | Purchased / fixture envelopes | Simple representations; catalog and containment qualification pending; no threads or bearing internals |
| `air` | Derived fluid | Cylinder r53 z−60…120 minus wetted solids; explicit closures of hidden hardware cavities; one connected region, full-disc inlet/outlet; seed (35,0,−50) |

The guide's adapter and motor patterns are inferred placeholders, not selected catalog specifications. Preserve **CAD can proceed / spin pending interface qualification**. The guard is mandatory real hardware for any spin, although its source-stage CAD representation is only an envelope.

## Joints and placement

All custom parts share the assembly frame: origin at nominal rotor-row front, +z downstream, +x up, positive rotation +x toward +y. `rotorSpin` is the **only revolute joint**, parent `stator-duct`, child `drive-train`, axis +z through origin, driven by `speedRpm`. Rotor is rigid to drive-train; fixed motor housing, duct, base and guard are rigid to the datum. Abstract internal bearings; never rotate the housing. Identify intentional fixed flange/adapter contacts explicitly.

Nominal gaps: tip-to-bore **3 radial**, shaft-to-web **3 radial**, hub-rear-to-carrier **10 axial**, blade-row-to-vane **15.1005 axial**. Future CAD verifies nominal values; hardware requires cold **≥2 radial /≥8 hub axial** with reserved running allowances **≥1.5 radial /≥7 axial**. Check one 60° blade pitch in 12 intervals plus endpoints and swept-envelope reasoning. The present three-bolt attachment repeats at120°, so complete-train60° symmetry must not be assumed: bound the actual hardware, including axial head protrusions, by a checked swept envelope or inspect a full turn.

## Cases and observables

- `fit`: 0 rpm. `first-spin`: 300/10 s; `low`: 600/30 s; `intermediate`: 1000/30 s; `nominal`: 1500/up to60 s, three repeats. These are future bench stages after release, not jobs to run automatically.
- `trip-check`: simulate the 1800 rpm sensor threshold without a live overspeed run. `maximum-bound`: 2000 rpm for hand energy/containment arithmetic only; never an M1 command.
- Mandatory CAD evidence: three valid single solids, six fused correctly handed rotor blades, six vanes fused to both supports, reproducible geometry exports, one joint, measured clearances/no unintended interference, one connected capped air region. Avoid a tightly tuned volume target.
- Hardware records: all rotating inertia **≤2.0e-4 kg m²**, RPM, motor-support vibration, temperature, signed flow direction and `p3−p2` between z100 and z−30. In each of three nominal runs, require `mean(Δp)−U95>0` and stable speed within±5%; no pressure-ratio or efficiency target.
- Stop limits: independent trip1800 with proven overshoot below2000; 2.5mm/s RMS vibration in5…500Hz (or excessive same-speed change);45°C or15°C rise, whichever first; any rub, loosening, protection/sensor fault or guard opening. Follow the complete guide, including signal-loss cutoff and coast-down procedure.

## Deliberately non-blocking simulations

At most one cold incompressible rotating-flow case at1500 rpm, with two mesh levels maximum: roughly4/1mm background/local then3/0.75mm. Budget15minutes per level and1000iterations. Use ambient open boundaries that allow rotor-driven net flow and extract pressure at the internal taps. A prescribed positive inlet flow does not prove pumping direction. Solver unavailable, meshing failure or unresolved prediction **does not fail M1-CAD**; record the actual status. Check current adapter support and validation-envelope coverage before assigning evidence status. No FEA, modal, thermal or aerodynamic-map prerequisite.

Keep stages distinct: **M1-CAD**, optional flow diagnostic, **hardware release**, **M1-bench**. Hardware release needs documented rotor material/process, matched shaft/adapter retention, motor bearing and inertia evidence, qualified guarding and working protections. A printed fit rotor and a nominal guard envelope are insufficient spin authorization.

No fuel, combustion, hot gas, turbine wheel, nozzle thrust target, flight provisions, exact airfoil fidelity, root-radius family, endpoint continuation, formal edit-response test, tight clearances or optimizer is to be added before milestone1. Modelability and observable behavior govern this package.
