# BabyJet T1 system and test requirements

Revision T1-PRE-1 · 2026-11-05 · Phase 1 source definition.

**Analytical pre-CAD; not CFD or hardware validation. These calculations do not authorize hardware.** This source replaces the fan-only bench assumptions for **T1 only**. The original BabyJet BJ-0 remains immutable. In particular, its prohibition on an external blower and its positive fan static-pressure-rise criterion do not govern T1. T1 requires an external cold-air pressure source and positive fluid-on-rotor work. No fuel, heater, combustion, flight or pressurized storage vessel is part of this scope.

## Source and provenance contract

The immutable source is `designs/babyjet/sources/babyjet_design_and_implementation_guide.md`, revision BJ-0. Its scale, provisional purchased interfaces, open guarding philosophy, inertia/speed limits and provenance discipline are retained; its flat rotor, row order, aerodynamic assumptions and motor-drive semantics are replaced. `babyjet_t1_evolution_plan.md` governs the phase boundaries. Source SHA-256 hashes and provenance IDs R1/R2/B1/B2/D1/A1/D2/U1 are in `trade-calculations.json`.

Requirements below are design requirements, not established hardware capabilities. Values marked A1 are illustrative assumptions; B1/B2 are retained inferred baseline provisions; U1 means unverified. No supplier, material, controller, guard or sensor has been selected or qualified.

## Pressure source and open flow path

| ID | Requirement | Basis |
|---|---|---|
| SYS-01 | External guarded low-pressure blower → settling plenum → upstream nozzle → rotor → structural support/load machine → guarded ambient outlet. The blower/plenum is the sole aerodynamic energy source. | R1 |
| SYS-02 | Gauge inlet **total** pressure 200 Pa nominal; analytical trade 100/200/300/400/500 Pa. Absolute rig pressure ceiling 500 Pa gauge, including shutdown overshoot. Outlet static boundary is ambient. Static wall taps cannot be silently substituted for total pressure. | R2, D1 |
| SYS-03 | Provide adjustable source capacity for at least 0.15 m³/s at 500 Pa at the IN interface, subject to actual source/system curves. Nominal analytical demand is 0.0702 m³/s at 200 Pa. This capacity is a planning requirement, not a purchased blower specification; enclosure losses must be added upstream. | D2, U1 |
| SYS-04 | Dry, filtered, ambient air; initial environmental range 288.15–303.15 K (15–30 °C), nominal 293.15 K. No heating. Record ambient absolute pressure, temperature and humidity before converting flow to mass. Nominal density 1.204 kg/m³ and viscosity 1.81×10⁻⁵ Pa·s are assumptions. | A1 |
| SYS-05 | Plenum should suppress a directed inlet jet and excessive inlet swirl. Planning turbulence intensity 5%, length scale 5 mm; later sensitivity envelope 1–10% and 2–10 mm. These quantities are absent from the algebraic loss model and must be measured or specified for later CFD. | D1, A1, U1 |
| SYS-06 | Maintain guarded open inlet, bypass/relief and outlet paths in every state, including trips, locked rotor and loss of power. Do not cap either end or use an outlet blockage to build pressure. A pressure boundary in a future fluid model is not a physical end plate. | R1, B2 |
| SYS-07 | Size the blower cutoff, fail-open diversion/vent and passive pressure-limiting path against the verified maximum blower delivery and plenum volume. Initial planning trip 450 Pa; demonstrate that total transient pressure stays below 500 Pa. Initial live command remains ≤200 Pa. A 500 Pa analytical point is not a permission to approach a 500 Pa hardware ceiling without margin. | D1, U1 |
| SYS-08 | The source motor and turbine load machine are separate devices. Source fan access, duct collapse/detachment, inlet debris and pressure-relief discharge paths require fixture review. Record plenum dimensions and stored energy; no pressure-vessel or containment rating is implied. | R1, U1 |

## Load machine, kinematics and operating cases

`+z` is downstream; `+θ` rotates from +x toward +y by the right-hand rule about +z. `ωz>0`, `Mfluid,z>0` and `Pextract=Mfluid,z ωz>0` define extraction. A generator/load has negative electric torque on the shaft at positive speed. A commanded rpm in an analytical/CFD model is a boundary/load condition, not proof of either turbine work or motor-supplied aerodynamic work.

| ID | Requirement | Basis |
|---|---|---|
| LOAD-01 | One rotating train: turbine rotor, shaft, adapter, purchased machine rotor and rotating fasteners. Generator housing, nozzle, duct and support remain fixed. Bearing and electrical-machine internals are purchased interfaces, not modeled aerodynamic drivers. | B1, D1 |
| LOAD-02 | Plan a controllable absorbing load over 0–0.15 N·m and 0–209.4395 rad/s (0–2000 rpm), with ≥32 W dissipation capability at the envelope corner. Verify actual continuous/short-duration torque, bearing, cogging, friction and thermal limits. No useful electrical output is claimed. | D2 sizing allowance, U1 |
| LOAD-03 | At nominal, predicted fluid torque is 0.02248 N·m, aerodynamic power 3.532 W. These are before mechanical bearing/disk/adapter and generator losses. Measure or bound parasitic torque separately; do not assume current times an unverified torque constant equals fluid torque. | D2, U1 |
| LOAD-04 | Steady balance: `J dω/dt=Mfluid+Melectric+Mfriction`. Speed control in turbine demonstrations must absorb torque or divert source flow. If holding a setpoint requires positive motor power, classify that point as externally motored/unachieved turbine operation and exclude it from extraction success. | R1 |
| LOAD-05 | Zero pressure, zero speed: isolated fit/operator zero case. Positive pressure, zero speed: mechanically locked rotor with a separately qualified holding fixture; torque can be finite, shaft power is exactly zero. Never infer torque from P/ω there. | R1, D1 |
| LOAD-06 | Zero commanded electric load is an unloaded acceleration/free-running case with residual friction, not an arbitrary fixed-rpm equilibrium. Test only under later source-cutoff/overspeed qualification. Open circuit alone is not an overspeed protection. | D1, U1 |
| LOAD-07 | Analytical load map: 500/1000/1500/2000 rpm at every pressure; 0 rpm results kept separately. Initial future bench command ceiling 1500 rpm, independent trip 1800 rpm, absolute bound 2000 rpm. 2000 rpm map points remain analytical; they do not change the initial bench ceiling. | R2, B2 |
| LOAD-08 | Complete rotating inertia ≤2×10⁻⁴ kg·m² remains a retained ceiling. At 1500/1800/2000 rpm, corresponding stored energies are 2.4674/3.5531/4.3865 J. Actual inertia, axial/radial bearing loads, retention, runout and material strength remain unresolved. | B2, D2, U1 |

## Pressure, vent and fragment-path rules

The existing metal-band/closed ventilated enclosure philosophy remains, but old dimensions and containment adequacy do not transfer automatically to the relocated nozzle, longer duct or new blades. Guard the entire rotating train and the external blower. Close access while retaining airflow. Use offset/baffled inlet, outlet, vent, cable and sensor routes with no direct fragment path toward people. Access mesh is not demonstrated fragment containment. The support and generator placement must not create an unguarded axial release path.

Retained nominal 3 mm rotor radial tip clearance must be assessed against diameter tolerance, runout, mounting offset, thermal changes and blade deformation. The baseline measured cold floor 2 mm and reserved radial running allowance 0.5 mm remain planning values, not as-built results. A 2 mm analytical sensitivity does not authorize reducing the measured hardware floor or consuming its running reserve. The new 2.2 mm rotor maximum thickness and 0.8 mm finite trailing edge are **not covered by BJ-0's ≥3.5 mm flat-blade hardware rule**. They require a new material/process/root-strength and inspectability review before fabrication/spin.

The later containment event budget must include stored rotating energy, actual released fragment masses/shapes, pressure-fed energy during the full shutdown delay, electrical energy, plenum energy and faulted load behavior. At nominal, the modeled pressure-flow energy supply is 14.03 W; this is neither the blower electrical input nor a complete fault-energy bound. No informal burst test or wall-thickness assertion is a substitute for fixture qualification.

## Controls and stop conditions

Before any future run, qualify a common E-stop/interlock chain that cuts blower delivery and initiates the reviewed fail-open diversion while preserving safe load/braking behavior. Simply disconnecting the generator can accelerate a pressure-fed rotor. Demonstrate worst-case delay/overshoot below the speed and pressure ceilings without a live overspeed trial. No automatic restart; retain guards through depressurization and confirmed zero speed.

Stop and isolate on pressure ≥450 Pa in the initial setup, rpm ≥1800, invalid speed data for 0.2 s, pressure-channel loss/range exceedance, load loss/saturation, positive motoring demand during a turbine case, blocked ventilation, interlock/guard fault, rotor rub, looseness, mounting motion, debris, unexpected vibration or electrical smell. Vibration stop: 2.5 mm/s RMS in 5–500 Hz, or twice a stable same-speed baseline above sensor noise. Temperature stop: 318.15 K (45 °C) or 15 K above starting ambient, whichever is reached first; use lower supplier limits. These are conservative project planning limits, not a cited machinery standard.

After separate release, begin at low pressure/load with brief supervised steps; initial nominal repeats are at most 60 s each with the last stable 20 s retained. Return within 5 K of starting ambient between repeats. No endurance or unattended-operation claim follows. A locked fixture must withstand measured pressure torque at zero speed and be removed only at isolated zero pressure/zero speed.

## Instrumentation and measurement contract

| Quantity | Planning resolution / uncertainty need | Notes |
|---|---|---|
| Supply and stage total pressure | ≥0–1000 Pa supply range; bidirectional ±500 Pa stage range; ≤0.1 Pa resolution; target expanded uncertainty ≤1 Pa | Calibrate differential sign/zero, reference ambient, tubing and probe angular response. Opposed wall taps measure static pressure only. |
| Mass/volume flow | ≤2×10⁻⁴ m³/s resolution; target expanded mass-flow uncertainty ≤0.002 kg/s near nominal | Calibrated method with profile/backflow corrections, no seed-count conversion. |
| Shaft/load torque | ≤1×10⁻⁴ N·m resolution; target expanded uncertainty ≤0.001 N·m including parasitics | Must resolve the predicted 0.0137–0.0314 N·m assumption band; bearing/cogging subtraction needs independent evidence. |
| Speed | ≤1 rpm resolution; target uncertainty ≤5 rpm; independent overspeed channel | Log at ≥20 Hz; protection response is not the logger interval. |
| Temperature | Ambient/static ≤0.1 K resolution; total-temperature energy work would need about 0.01 K resolution and ≤0.02 K uncertainty | Nominal total-temperature work signal is only 0.0416 K. Do not claim a thermodynamic closure from ordinary room-temperature probes. |
| Vibration/temperature safety | Vibration ≥2 ksample/s with anti-aliasing and 5–500 Hz response; temperature ≥1 Hz | Sensor invalidity is a stop; baseline and calibration must be recorded. |
| Flow direction, swirl and planes | Qualified traverses/field operators at S1/S2/S3/S9 | Need forward/reverse flux, reverse **area**, angular momentum and active inlet-flux streamline weights. |

Exact measurement planes are IN −64, S1 −54, S2 −8, S3 +40, S9 +116 and OUT +126 mm. Use `operators-v1.json`; all reporting normals are +z. Stage total-pressure drop is S1−S9; source-boundary IN−OUT drop additionally includes feed loss. Probe intrusion, no-slip layers, wakes and swirl are not resolved by this study.

## Hardware-independent acceptance and correction

Analytical completion requires five common radii, all 40 positive-speed pressure/load points plus separate locked cases, continuity and work identities within 10⁻⁶ relative, finite values, positive nominal work at ≥3 stations, no gross nominal turning/diffusion violation and pressure-energy consistency. This study passes that limited gate; it does not predict reverse-area compliance or outlet-trajectory success.

Future numerical/bench success requires positive downstream net flow at all measurement planes, torque/power and stage total-pressure-drop lower uncertainty bounds above zero, and three repeat nominal measurements where applicable. Smoke mechanical closure ≤10%; final ≤5%. Final mass defect ≤0.1% with a 10⁻⁶ kg/s near-zero floor; final mean drift ≤0.5% with explicitly frozen absolute floors. Final exit reverse area ≤10%, any internal plane ≤15%, and ≥80% of positive inlet **flux weight** reaches the outlet; no retained trajectory point lies outside the fluid mesh. CFD requires accepted mesh/time ladders and exact validation-envelope coverage. Efficiency remains ineligible until the applicable operator, conservation and uncertainty evidence exists; never clamp it.

If power is unresolved, first review sign/source/load/friction and pressure instrumentation, then use only the declared 100–500 Pa / 500–2000 rpm analytical trade. Incidence or loading failures return to section/loading definition. Pressure-fed overspeed requires source diversion and load redesign, never a raised rpm ceiling. All physical operation remains separately unapproved.
