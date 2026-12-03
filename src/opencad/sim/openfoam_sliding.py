"""`openfoam_sliding` — physics cfd_transient, OpenCFD v2412 pimpleFoam.

This adapter accepts an ASCII native polyMesh in metres, in the verified assembly
rest frame: OpenGrid's full-annulus machine region, one cellZone and every
row-to-row interface already a disconnected `cyclicAMI` pair (`neighbourPatch`,
`transform noOrdering`), so no createPatch step runs. The machine record's
`ami_pairs` (machine.json beside the mesh's case, or `machine_record`) name the
pairs; each must be coplanar, of equal radial extent and covered, with both
weight-sum ranges in [0.945, 1.05], and the mesh must agree. No MRF dictionary,
guessed cylinder, sector replication or implicit steady fallback exists.
Boundary names that exist only in this supplied mesh (including its AMI pairs and
partition-derived wall splits) are declared with `select: mesh_patch`; they do
not claim faces from the authoritative CAD boundary.

Settings: fluid, rotor, rotation_joint, rotating_cell_zone, sliding_mesh (a path,
optionally containing {level}), optional machine_record (default
<sliding_mesh>/../../machine.json, also with {level}),
full_annulus=true, boundary_mode=reservoir_backpressure, machine_mode=turbine,
time_step_policy, end_time, write_interval, startup_periods (or startup_duration),
average_periods, phase_bins, min_samples_per_bin. Optional record_momentum_transport=true measures the net
signed convection work in W beyond inlet/outlet kinetic-energy transport at each time step. Its complete-period
means appear in momentum-transport.json with the physical power before storage, the endpoint kinetic-energy
change per second, and the remaining physical imbalance. Physical inputs are fluidDensity,
fluidViscosity, reservoirPressure and reservoirTemperature in SI; pressure_key
(default pressureDropPa) is inlet total minus outlet static pressure, signed Pa.
speed_key or the declared joint drive supplies signed rpm; angular_speed, if supplied,
must agree. The mesh is at the joint's declared rest angle at absolute time zero.

time_step_policy `passing` (the default) fixes delta_t at one blade passing over
steps_per_passing; a passing is the revolution over passing_count, which must equal the
machine record's largest row blade_count. Every step iterates PIMPLE outer correctors
to residualControl (p 1e-4, U/k/omega 1e-5, relaxation 0.3/0.7) up to
max_outer_correctors (default 40) on the second-order backward scheme; a step that ends
at the cap unconverged fails postflight. Courant numbers are recorded and bounded only
by an optional max_co. Written states are restart checkpoints every write_interval (a
whole number of steps), the last `checkpoints` (default 2) kept; the observer checks the
rotor motion every step and AMIWeights logs both AMI weight ranges every step. A cold
start must exclude two revolutions before averaging, a warm start one.
time_step_policy `courant` keeps the Courant-limited step: delta_t, optional mesh_delta_t
and max_co <= 1 bound an adjustable Euler step with two outer correctors, and every
state written at write_interval <= period/4 is kept and checked.

processes > 1 decomposes with scotch, gives each processor the points0 of its decomposed
original points, runs pimpleFoam -parallel and reconstructs only the kept checkpoints;
the observer reduces across ranks and the master writes the global history. memory
(default 8 kB per cell, at least 4G) sizes the container; remote (or OPENCAD_REMOTE)
runs each script on the remote runner. initial_case AND initial_time warm-start from a
steady MRF solution: that case's polyMesh files must equal the sliding mesh's byte for
byte (no interpolation), its MRFProperties must turn the rotating cell zone at the
joint's angular velocity about the joint's axis, and the U, p (and k, omega, nut for
SST) internal fields are copied, their source hashes bound in sliding-case.json and
phase-state.json. periodic_tolerance (default 0.01) bounds the change of the mass-flow
and torque means between the averaging window's halves.

Restart requires restart_case AND restart_time and a hash-bound phase-state.json
written by this adapter. Both original points0 and current mesh points are retained.
Only constant speed, one revolute ancestor, incompressible laminar or kOmegaSST are
supported. Temperature is a positive reference, not a solved field.
No benchmark qualification is implied. Validation remains solver-id specific.

`sim study ... --set 'time_steps=[...]' --set 'period_counts=[...]'` runs the
Cartesian temporal study on each explicitly supplied mesh level. Results preserve
every control, mesh/state hash and averaging window; a mesh ladder alone cannot
resolve a transient prediction. Absent native evidence always fails closed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import shlex
import shutil
from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from itertools import pairwise, product
from pathlib import Path
from typing import Any

import numpy as np

from opencad.io import dump_json, load_json, sha256_file
from opencad.sim import failed, predict, refinement, runtime, study, unavailable
from opencad.sim.openfoam import BASHRC, IMAGE, _write, solver_processes

DOC = __doc__
TAU = 2 * math.pi
CFL_SAFETY = 0.8
INITIAL_DT_SAFETY = 0.05
MAX_DT_SAFETY = 0.98
STEP_POLICIES = ("passing", "courant")
MAX_OUTER_CORRECTORS = 40
COLD_STARTUP_PERIODS = 2
MOTION_TOLERANCE_M = 1e-9
PERIODIC_TOLERANCE = 0.01
PERIODIC_QUANTITIES = ("mass_flow", "extracted_torque")
MEMORY_PER_CELL_GB = 8e-6
MESH_FILES = ("points", "faces", "owner", "neighbour", "boundary", "cellZones")
AMI_WEIGHT_BOUNDS = (0.945, 1.05)
AMI_PLANE_TOLERANCE_M = 1e-9
AMI_MESH_TOLERANCE_M = 1e-7
HISTORY_COLUMNS = (
    "time",
    "mass_in",
    "mass_out",
    "torque",
    "p_in",
    "p_out",
    "pt_in",
    "pt_out",
    "energy_in",
    "energy_out",
    "kinetic_energy",
    "dissipation",
    "stress_power",
    "wall_power",
    "wall_error",
    "motion_error",
    "stator_motion",
)
OBSERVABLE_UNITS = {
    "mass_flow": "kg/s",
    "volume_flow": "m3/s",
    "pressure_drop": "Pa",
    "total_pressure_drop": "Pa",
    "torque": "N m",
    "inlet_pressure": "Pa",
    "outlet_pressure": "Pa",
    "fluid_moment": "N m",
    "extracted_torque": "N m",
    "extracted_power": "W",
    "shaft_power": "W",
    "fluid_power": "W",
    "energy_balance": "W",
}


def number(value: Any, name: str, *, positive: bool = False, nonnegative: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, not bool")  # noqa: TRY004 - invalid numerical control
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result) or (positive and result <= 0) or (nonnegative and result < 0):
        raise ValueError(
            f"{name} must be finite and {'positive' if positive else 'nonnegative' if nonnegative else 'numeric'}"
        )
    return result


def integer(value: Any, name: str, minimum: int) -> int:
    result = number(value, name)
    if result != int(result) or result < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return int(result)


def word(value: Any, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", value):
        raise ValueError(f"{name} must name one explicit OpenFOAM identifier")
    return value


def vec(value: Any) -> str:
    return "(" + " ".join(format(float(v), ".17g") for v in value) + ")"


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def steps(span: float, step: float, name: str) -> int:
    """`span` as a whole number of fixed steps."""
    count = span / step
    if abs(count - round(count)) > 1e-6:
        raise ValueError(f"{name} must be a whole number of fixed {step:.9g} s steps")
    return round(count)


@dataclass(frozen=True)
class Controls:
    delta_t: float
    max_co: float | None
    end_time: float
    write_interval: float
    startup_duration: float
    average_periods: int
    phase_bins: int
    min_samples_per_bin: int
    omega: float
    start_time: float = 0.0
    mesh_delta_t: float | None = None
    policy: str = "courant"
    steps_per_passing: int | None = None
    passing_count: int | None = None
    max_outer_correctors: int = 2
    checkpoints: int | None = None

    @property
    def solver_delta_t(self) -> float:
        return self.delta_t if self.mesh_delta_t is None else min(self.delta_t, self.mesh_delta_t)

    @property
    def fixed(self) -> bool:
        return self.policy == "passing"

    @property
    def write_steps(self) -> int:
        return steps(self.write_interval, self.delta_t, "write_interval")

    @property
    def period(self) -> float:
        return TAU / abs(self.omega)

    @property
    def average_start(self) -> float:
        # Native histories start after the first solved step. A complete averaging
        # period must therefore begin strictly after the cold/restart instant.
        first = (math.floor(self.start_time / self.period + 1e-10) + 1) * self.period
        return max(first, math.ceil(self.startup_duration / self.period - 1e-10) * self.period)

    @property
    def average_end(self) -> float:
        return self.average_start + self.average_periods * self.period

    def validate(self) -> Controls:
        if self.policy not in STEP_POLICIES:
            raise ValueError(f"time_step_policy must be one of {STEP_POLICIES}")
        for key in ("delta_t", "end_time", "write_interval"):
            number(getattr(self, key), key, positive=True)
        if not self.fixed or self.max_co is not None:
            number(self.max_co, "max_co", positive=True)
        if self.mesh_delta_t is not None:
            number(self.mesh_delta_t, "mesh_delta_t", positive=True)
        number(self.omega, "angular speed")
        if self.omega == 0:
            raise ValueError("sliding mesh requires nonzero angular speed; use steady CFD for a locked rotor")
        number(self.period, "rotation period", positive=True)
        number(self.start_time, "restart_time", nonnegative=True)
        number(self.startup_duration, "startup_duration", nonnegative=True)
        number(self.omega * self.end_time, "end-time rotor angle")
        if self.start_time >= self.end_time or self.startup_duration >= self.end_time:
            raise ValueError("end_time must follow restart_time and startup_duration")
        integer(self.average_periods, "average_periods", 2)
        integer(self.phase_bins, "phase_bins", 4)
        integer(self.min_samples_per_bin, "min_samples_per_bin", 2)
        if self.delta_t > self.period / self.phase_bins / self.min_samples_per_bin * (1 + 1e-10):
            raise ValueError("delta_t cannot supply min_samples_per_bin in each phase bin of each period")
        if self.fixed:
            self.validate_fixed()
        else:
            if self.max_co > 1:
                raise ValueError("max_co must be <= 1 for the courant time_step_policy")
            if not self.delta_t <= self.write_interval <= self.period / 4 * (1 + 1e-10):
                raise ValueError(
                    "write_interval must be between delta_t and period/4 (unaliased motion/restart evidence)"
                )
        if self.end_time + 1e-10 * self.period < self.average_end:
            raise ValueError("end_time does not cover startup/restart and the requested complete averaging periods")
        return self

    def validate_fixed(self) -> None:
        if self.mesh_delta_t is not None:
            raise ValueError("mesh_delta_t belongs to the courant time_step_policy; the passing policy fixes the step")
        per_passing = integer(self.steps_per_passing, "steps_per_passing", 1)
        count = integer(self.passing_count, "passing_count", 1)
        if not math.isclose(self.delta_t, self.period / (count * per_passing), rel_tol=1e-9):
            raise ValueError("delta_t must be one blade passing (period / passing_count) over steps_per_passing")
        integer(self.max_outer_correctors, "max_outer_correctors", 2)
        integer(self.checkpoints, "checkpoints", 1)
        if not self.delta_t <= self.write_interval <= self.end_time:
            raise ValueError("write_interval must be between delta_t and end_time")
        steps(self.start_time, self.delta_t, "restart_time")
        steps(self.end_time - self.start_time, self.delta_t, "end_time - restart_time")
        if steps(self.end_time, self.delta_t, "end_time") % self.write_steps:
            raise ValueError("end_time must be a whole number of write_interval checkpoints")

    @classmethod
    def from_settings(cls, settings: dict[str, Any], omega: float) -> Controls:
        omega = number(omega, "angular speed")
        if omega == 0:
            raise ValueError("sliding mesh requires nonzero angular speed")
        period = TAU / abs(omega)
        if "startup_periods" not in settings and "startup_duration" not in settings:
            raise ValueError("declare startup_periods or startup_duration explicitly")
        startup = number(settings.get("startup_duration", 0), "startup_duration", nonnegative=True)
        if "startup_periods" in settings:
            periods = number(settings["startup_periods"], "startup_periods", nonnegative=True) * period
            if "startup_duration" in settings and not math.isclose(periods, startup, rel_tol=1e-10, abs_tol=1e-12):
                raise ValueError("startup_duration and startup_periods disagree")
            startup = periods
        write = number(settings.get("write_interval"), "write_interval", positive=True)
        if "restart_interval" in settings and number(settings["restart_interval"], "restart_interval") != write:
            raise ValueError("restart_interval must equal write_interval: every written state is an exact checkpoint")
        policy = settings.get("time_step_policy", "passing")
        if policy not in STEP_POLICIES:
            raise ValueError(f"time_step_policy must be one of {STEP_POLICIES}")
        fixed = {}
        if policy == "passing":
            per_passing = integer(settings.get("steps_per_passing"), "steps_per_passing", 1)
            count = integer(settings.get("passing_count"), "passing_count", 1)
            delta_t = period / (count * per_passing)
            if "delta_t" in settings and not math.isclose(
                number(settings["delta_t"], "delta_t", positive=True), delta_t, rel_tol=1e-9
            ):
                raise ValueError("delta_t disagrees with one blade passing over steps_per_passing")
            fixed = {
                "policy": policy,
                "steps_per_passing": per_passing,
                "passing_count": count,
                "max_outer_correctors": integer(
                    settings.get("max_outer_correctors", MAX_OUTER_CORRECTORS), "max_outer_correctors", 2
                ),
                "checkpoints": integer(settings.get("checkpoints", 2), "checkpoints", 1),
            }
            max_co = number(settings["max_co"], "max_co", positive=True) if "max_co" in settings else None
        else:
            delta_t = number(settings.get("delta_t"), "delta_t", positive=True)
            max_co = number(settings.get("max_co"), "max_co", positive=True)
        return cls(
            delta_t,
            max_co,
            number(settings.get("end_time"), "end_time", positive=True),
            write,
            startup,
            integer(settings.get("average_periods"), "average_periods", 2),
            integer(settings.get("phase_bins"), "phase_bins", 4),
            integer(settings.get("min_samples_per_bin", 2), "min_samples_per_bin", 2),
            omega,
            number(settings.get("restart_time", 0), "restart_time", nonnegative=True),
            (number(settings["mesh_delta_t"], "mesh_delta_t", positive=True) if "mesh_delta_t" in settings else None),
            **fixed,
        ).validate()


@dataclass(frozen=True)
class Rotation:
    joint: str
    origin_m: tuple[float, float, float]
    axis: tuple[float, float, float]
    rest_angle_rad: float
    ancestry: tuple[str, ...]
    placements_sha256: str


def rotation_ancestry(sim: Any, assembly: Any) -> tuple[list[Any], Any]:
    """One constant-speed tree ancestor, also checked before a contract can execute."""
    rotor = word(sim.settings.get("rotor"), "rotor")
    selected = word(sim.settings.get("rotation_joint"), "rotation_joint")
    joints = assembly.joints
    chain, current, seen = [], rotor, set()
    while current != assembly.datum_part:
        if current in seen:
            raise ValueError("cyclic rotor joint ancestry")
        seen.add(current)
        parents = [j for j in joints if j.child == current and not j.closure]
        if len(parents) != 1:
            raise ValueError(f"exact joint ancestry unavailable for {current}: need one tree parent")
        joint = parents[0]
        chain.append(joint)
        current = joint.parent
    moving = [j for j in chain if j.kind != "rigid"]
    if len(moving) != 1 or moving[0].name != selected or moving[0].kind != "revolute":
        raise ValueError(
            "rotation_joint must be the sole revolute ancestor; multiple axes/non-revolute motion unsupported"
        )
    if any(j.closure and (j.child in seen or j.parent in seen) for j in joints):
        raise ValueError("closed-loop rotor ancestry is unsupported")
    joint = moving[0]
    if joint.limits is not None:
        raise ValueError(
            "sliding mesh requires an unlimited revolute joint; bounded joint travel cannot make full periods"
        )
    if joint.drive and joint.drive.history:
        raise ValueError("variable speed/history is unsupported: exact phase requires constant angular speed")
    if joint.parent_frame.ref is None or joint.child_frame.ref is None:
        raise ValueError("exact rest phase requires parent_frame.ref and child_frame.ref on rotation_joint")
    if any(joint.name in (t.driver, t.driven, t.carrier) for t in getattr(assembly, "transmissions", [])):
        raise ValueError("transmission-coupled rotor ancestry is unsupported; declare an independent exact speed")
    return chain, joint


def resolve_rotation(sim: Any, geom: Any) -> tuple[Rotation, Any]:
    """Resolve the actual parent-frame transform, never Geometry.placements' identity fallback."""
    chain, joint = rotation_ancestry(sim, geom.contract)
    from opencad.backends.placements import read_placements

    placements = read_placements(geom.actx.results_dir / "export" / "placements.json") or {}
    if any(j.parent not in placements or j.child not in placements for j in chain):
        raise ValueError("exact ancestor placement missing from export/placements.json; identity fallback forbidden")
    from opencad.assembly.joints import fidelity

    for item in chain:
        for body in (item.parent, item.child):
            matrix = np.asarray(placements[body], float)
            if (
                matrix.shape != (4, 4)
                or not np.isfinite(matrix).all()
                or not np.allclose(matrix[3], [0, 0, 0, 1], rtol=0, atol=1e-12)
                or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), rtol=0, atol=1e-10)
                or not math.isclose(np.linalg.det(matrix[:3, :3]), 1.0, abs_tol=1e-10)
            ):
                raise ValueError("ancestor placement is not a finite rigid transform")
        if not fidelity(item, np.asarray(placements[item.parent]), np.asarray(placements[item.child]))["ok"]:
            raise ValueError(f"exported ancestor placement violates declared joint {item.name}")
    rest = fidelity(joint, np.asarray(placements[joint.parent]), np.asarray(placements[joint.child]))
    angle_error = (rest["checks"]["rest_angle_deg"]["measured"] - joint.angle + 180) % 360 - 180
    if abs(angle_error) > 1e-8:
        raise ValueError("exported joint reference frames do not prove the declared exact rest phase")
    matrix = np.asarray(placements[joint.parent], float)
    origin = (matrix[:3, :3] @ np.asarray(joint.parent_frame.origin) + matrix[:3, 3]) * 1e-3
    axis = matrix[:3, :3] @ np.asarray(joint.parent_frame.axis, float)
    if not np.isfinite(origin).all() or not np.isfinite(axis).all() or np.linalg.norm(axis) < 1e-12:
        raise ValueError("ancestor origin/axis must be finite and axis nonzero")
    axis /= np.linalg.norm(axis)
    return Rotation(
        joint.name,
        tuple(origin),
        tuple(axis),
        math.radians(number(joint.angle, "joint angle")),
        tuple(j.name for j in chain),
        sha256_file(geom.actx.results_dir / "export/placements.json"),
    ), joint


def angular_speed(sim: Any, case: Any, joint: Any) -> float:
    settings = sim.settings
    candidates = []
    key = settings.get("speed_key")
    if key:
        if case is None or key not in case.values:
            raise ValueError(f"speed_key {key!r} is missing from operating case")
        if case.units.get(key, "rpm") != "rpm":
            raise ValueError("speed_key must use rpm")
        candidates.append(number(case.values[key], "case RPM") * TAU / 60)
    drive = joint.drive
    if drive:
        if drive.case_value:
            if case is None or drive.case_value not in case.values:
                raise ValueError("declared joint drive case speed is missing")
            if case.units.get(drive.case_value, "rpm") != "rpm":
                raise ValueError("joint drive case speed must use rpm")
            candidates.append(number(case.values[drive.case_value], "drive RPM") * TAU / 60)
        elif drive.speed is not None:
            candidates.append(number(drive.speed, "drive RPM") * TAU / 60)
    if "angular_speed" in settings:
        candidates.append(number(settings["angular_speed"], "angular_speed"))
    if not candidates or any(not math.isclose(v, candidates[0], rel_tol=1e-10, abs_tol=1e-12) for v in candidates):
        raise ValueError("missing or inconsistent RPM/angular speed and ancestor drive")
    if candidates[0] == 0:
        raise ValueError("nonzero RPM required for sliding-mesh period averages")
    return candidates[0]


def validate_settings(sim: Any) -> None:
    s = sim.settings
    if not isinstance(s.get("record_momentum_transport", False), bool):
        raise ValueError("record_momentum_transport must be true or false")
    if sim.physics != "cfd_transient":
        raise ValueError("openfoam_sliding only implements cfd_transient")
    if s.get("boundary_mode") != "reservoir_backpressure" or s.get("machine_mode") != "turbine":
        raise ValueError("openfoam_sliding requires reservoir_backpressure and machine_mode turbine")
    if s.get("full_annulus") is not True:
        raise ValueError("declare full_annulus=true; sector topology is unsupported")
    for key in ("fluid", "rotor", "rotation_joint", "rotating_cell_zone"):
        word(s.get(key), key)
    if s["fluid"] not in sim.bodies or s["rotor"] not in sim.bodies or s["fluid"] == s["rotor"]:
        raise ValueError("fluid and rotor must name distinct simulated bodies")
    if not s.get("sliding_mesh") and not s.get("azure_sliding_machine"):
        raise ValueError(
            "sliding_mesh must name a native ASCII polyMesh with disconnected full-annulus cyclicAMI pairs"
        )
    if s.get("turbulence_model", "kOmegaSST") not in ("laminar", "kOmegaSST"):
        raise ValueError("unsupported turbulence_model")
    integer(s.get("processes", 1), "processes", 1)
    if "remote" in s and not isinstance(s["remote"], str):
        raise ValueError("remote must name a remote runner spec")
    if "memory" in s and not re.fullmatch(r"[1-9]\d*G", str(s["memory"])):
        raise ValueError("memory must be whole gigabytes such as 16G")
    if s.get("pressure_inlet_mode", "total") != "total" or s.get("flow_key") or "flowRate" in sim.inputs:
        raise ValueError("ambiguous pressure setup: require inlet total/outlet static pressure without prescribed flow")
    if bool(s.get("restart_case")) != ("restart_time" in s):
        raise ValueError("restart requires both restart_case and exact restart_time")
    if bool(s.get("initial_case")) != ("initial_time" in s):
        raise ValueError("warm start requires both initial_case and its exact initial_time")
    if s.get("initial_case") and s.get("restart_case"):
        raise ValueError("a restart continues its source state; it cannot also warm-start from a steady solution")
    if "initial_time" in s:
        number(s["initial_time"], "initial_time", nonnegative=True)
    policy = s.get("time_step_policy", "passing")
    if policy not in STEP_POLICIES:
        raise ValueError(f"time_step_policy must be one of {STEP_POLICIES}")
    for key in ("delta_t", "max_co") if policy == "courant" else ():
        number(s.get(key), key, positive=True)
    for key in ("end_time", "write_interval"):
        number(s.get(key), key, positive=True)
    if policy == "courant" and (
        float(s["max_co"]) > 1 or not float(s["delta_t"]) <= float(s["write_interval"]) <= float(s["end_time"])
    ):
        raise ValueError("require max_co <= 1 and delta_t <= write_interval <= end_time")
    if policy == "passing":
        integer(s.get("steps_per_passing"), "steps_per_passing", 1)
        integer(s.get("passing_count"), "passing_count", 1)
        integer(s.get("max_outer_correctors", MAX_OUTER_CORRECTORS), "max_outer_correctors", 2)
        integer(s.get("checkpoints", 2), "checkpoints", 1)
        if "max_co" in s:
            number(s["max_co"], "max_co", positive=True)
        if float(s["write_interval"]) > float(s["end_time"]):
            raise ValueError("require write_interval <= end_time")
    integer(s.get("average_periods"), "average_periods", 2)
    integer(s.get("phase_bins"), "phase_bins", 4)
    integer(s.get("min_samples_per_bin", 2), "min_samples_per_bin", 2)
    if "startup_duration" not in s and "startup_periods" not in s:
        raise ValueError("declare startup_duration or startup_periods")
    for key in ("startup_duration", "startup_periods", "restart_time"):
        if key in s:
            number(s[key], key, nonnegative=True)
    for key in (
        "mass_balance_tolerance",
        "energy_balance_tolerance",
        "refinement_tolerance",
        "temporal_tolerance",
        "periodic_tolerance",
    ):
        if key in s and not 0 < number(s[key], key) <= 0.1:
            raise ValueError(f"{key} must be > 0 and <= 0.1")
    if "mass_balance_absolute_kg_s" in s:
        number(s["mass_balance_absolute_kg_s"], "mass_balance_absolute_kg_s", positive=True)
    if "energy_balance_absolute_w" in s:
        number(s["energy_balance_absolute_w"], "energy_balance_absolute_w", positive=True)
    if getattr(sim, "regions", []):
        raise ValueError("native sliding meshes do not support generated refinement regions")
    if s.get("mesh_only") or s.get("require_mesh_ok") is False:
        raise ValueError("sliding-mesh evidence checks cannot be disabled")


def validate_observable(observable: Any) -> None:
    if OBSERVABLE_UNITS.get(observable.quantity) != observable.unit:
        raise ValueError(f"unsupported sliding observable/unit {observable.quantity!r}/{observable.unit!r}; use SI")
    if getattr(observable, "averaging", "time_averaged") != "time_averaged":
        raise ValueError(
            "sliding scalar outputs require averaging: time_averaged; phase curves are in transient-reduction.json"
        )
    if getattr(observable, "location", None) is not None or getattr(observable, "line", None) is not None:
        raise ValueError("sliding outputs are global surface integrals/averages; location/line probes unsupported")


def fluid_boundaries(sim: Any, assembly: Any) -> list[Any]:
    """The fluid's boundaries the native mesh must carry: its `select: mesh_patch` boundaries when it declares any (its
    CAD-selected boundaries then belong to the CAD-meshed simulations of the same body), else every one of them."""
    selected = [b for b in assembly.boundaries if b.body == sim.settings["fluid"]]
    native = [b for b in selected if getattr(b, "select", None) == "mesh_patch"]
    return native or selected


def validate_assembly(sim: Any, assembly: Any) -> None:
    """Contract checks without reading geometry or starting an OpenFOAM command."""
    validate_settings(sim)
    _, joint = rotation_ancestry(sim, assembly)
    interfaces = [b.name for b in fluid_boundaries(sim, assembly) if b.role == "interface"]
    if not interfaces or len(interfaces) % 2:
        raise ValueError("declare every cyclicAMI patch of the machine's interface pairs on the fluid body")
    cases = {c.id: c for c in assembly.operating_cases}
    for cid in sim.cases or [None]:
        case = cases[cid] if cid else None
        controls = Controls.from_settings(sim.settings, angular_speed(sim, case, joint))
        temporal_controls(controls, sim.settings)
        physical_inputs(sim, case)
    for observable in assembly.observables:
        if observable.id in sim.outputs:
            validate_observable(observable)


def physical_inputs(sim: Any, case: Any) -> dict[str, float]:
    units = {"fluidDensity": "kg/m3", "fluidViscosity": "Pa s", "reservoirPressure": "Pa", "reservoirTemperature": "K"}
    result = {}
    for key, unit in units.items():
        item = sim.inputs.get(key)
        if item is None or item.unit != unit:
            raise ValueError(f"{key} must be declared with unit {unit}")
        result[key] = number(item.value, key, positive=True)
    key = str(sim.settings.get("pressure_key", "pressureDropPa"))
    candidates = []
    if case is not None and key in case.values:
        if case.units.get(key, "Pa") != "Pa":
            raise ValueError("pressure drop must use Pa")
        candidates.append(number(case.values[key], key))
    if key in sim.inputs:
        if sim.inputs[key].unit != "Pa":
            raise ValueError("pressure drop input must use Pa")
        candidates.append(number(sim.inputs[key].value, key))
    if not candidates or any(v != candidates[0] for v in candidates):
        raise ValueError("missing/ambiguous inlet-total minus outlet-static pressure drop")
    result["pressure_drop_pa"] = candidates[0]
    number(result["reservoirPressure"] + candidates[0], "inlet absolute reservoir pressure", positive=True)
    if abs(candidates[0]) / result["reservoirPressure"] > 0.05:
        raise ValueError("pressure ratio exceeds this incompressible adapter's 5% bound")
    number(result["fluidViscosity"] / result["fluidDensity"], "kinematic viscosity", positive=True)
    number(candidates[0] / result["fluidDensity"], "kinematic inlet pressure")
    return result


def foam_text(path: Path) -> str:
    text = path.read_text(encoding="ascii")
    if not re.search(r"format\s+ascii\s*;", text):
        raise ValueError(f"{path}: only explicit ASCII OpenFOAM files are supported")
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.DOTALL)
    header = re.search(r"\bFoamFile\s*\{", text)
    if header:
        opening = text.find("{", header.start())
        depth = 0
        closing = None
        for index in range(opening, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    closing = index
                    break
        if closing is None:
            raise ValueError(f"{path}: malformed FoamFile header")
        text = text[: header.start()] + text[closing + 1 :]
    if "#" in text or "$" in text:
        raise ValueError(f"{path}: dictionary directives/substitutions are unsupported")
    return text.strip()


def list_body(text: str) -> tuple[int, str]:
    match = re.fullmatch(r"\s*(\d+)\s*\((.*)\)\s*;?\s*", text, re.DOTALL)
    if not match:
        raise ValueError("malformed native OpenFOAM list")
    return int(match[1]), match[2]


def points(path: Path) -> np.ndarray:
    count, body = list_body(foam_text(path))
    vectors = re.findall(r"\(([^()]*)\)", body)
    out = np.asarray([[float(v) for v in row.split()] for row in vectors])
    if out.shape != (count, 3) or not np.isfinite(out).all():
        raise ValueError("invalid/nonfinite native mesh points")
    return out


def labels(text: str) -> np.ndarray:
    count, body = list_body(text)
    values = np.asarray([int(v) for v in body.split()], dtype=int)
    if len(values) != count or (values < 0).any():
        raise ValueError("invalid native mesh label list")
    return values


def blocks(text: str) -> dict[str, str]:
    count, body = list_body(text)
    pairs = re.findall(r"([A-Za-z_]\w*)\s*\{([^{}]*)\}", body)
    if len(pairs) != count or len(dict(pairs)) != count:
        raise ValueError("ambiguous/unsupported native mesh dictionaries")
    return dict(pairs)


@dataclass
class Mesh:
    points: np.ndarray
    faces: list[np.ndarray]
    owner: np.ndarray
    neighbour: np.ndarray
    patches: dict[str, dict[str, Any]]
    zones: dict[str, np.ndarray]

    @classmethod
    def read(cls, root: Path) -> Mesh:
        xyz = points(root / "points")
        count, body = list_body(foam_text(root / "faces"))
        faces = [labels(n + "(" + row + ")") for n, row in re.findall(r"(\d+)\s*\(([^()]*)\)", body)]
        if len(faces) != count or any(len(f) < 3 or f.max() >= len(xyz) for f in faces):
            raise ValueError("invalid native mesh faces")
        owner, neighbour = labels(foam_text(root / "owner")), labels(foam_text(root / "neighbour"))
        if len(owner) != count or len(neighbour) > count or not len(owner):
            raise ValueError("invalid mesh ownership")
        patches = {}
        for name, block in blocks(foam_text(root / "boundary")).items():
            items = dict(re.findall(r"(\w+)\s+([^;{}]+);", block))
            patches[name] = {
                "type": items["type"].strip(),
                "nFaces": int(items["nFaces"]),
                "startFace": int(items["startFace"]),
                "neighbourPatch": items.get("neighbourPatch", "").strip(),
                "transform": items.get("transform", "").strip(),
            }
        zones = {}
        for name, block in blocks(foam_text(root / "cellZones")).items():
            match = re.search(r"cellLabels\s+(?:List<label>\s*)?(\d+\s*\(.*?\))\s*;", block, re.DOTALL)
            if not match:
                raise ValueError(f"cell zone {name} has no explicit cellLabels")
            zones[name] = labels(match[1])
        cursor = len(neighbour)
        for patch in sorted(patches.values(), key=lambda p: p["startFace"]):
            if patch["startFace"] != cursor or patch["nFaces"] <= 0:
                raise ValueError("empty, overlapping or incomplete boundary patches")
            cursor += patch["nFaces"]
        if cursor != count:
            raise ValueError("boundary patches do not cover all boundary faces")
        return cls(xyz, faces, owner, neighbour, patches, zones)

    def patch_faces(self, name: str) -> np.ndarray:
        p = self.patches[name]
        return np.arange(p["startFace"], p["startFace"] + p["nFaces"])

    def point_ids(self, face_ids: Any) -> np.ndarray:
        return np.unique(np.concatenate([self.faces[i] for i in face_ids]))

    def moving_points(self, zone: str) -> np.ndarray:
        selected = np.isin(self.owner, self.zones[zone])
        selected[: len(self.neighbour)] |= np.isin(self.neighbour, self.zones[zone])
        return self.point_ids(np.flatnonzero(selected))

    def fingerprint(self) -> str:
        """Invariant to native ASCII formatting and cyclicAMI patch reordering."""
        return digest(
            {
                "points": self.points.tolist(),
                "internal": sorted(
                    (int(self.owner[i]), int(n), self.faces[i].tolist()) for i, n in enumerate(self.neighbour)
                ),
                "zones": {k: sorted(v.tolist()) for k, v in self.zones.items()},
                "patches": {
                    k: sorted((int(self.owner[i]), self.faces[i].tolist()) for i in self.patch_faces(k))
                    for k in self.patches
                },
            }
        )


def require_annular_boundary(mesh: Mesh, face_ids: Any, rotation: Rotation) -> None:
    """Reject interface holes/cut sectors even when their remaining vertices span 360 degrees."""
    edges = Counter(
        tuple(sorted((int(a), int(b))))
        for face_id in face_ids
        for a, b in zip(mesh.faces[face_id], np.roll(mesh.faces[face_id], -1))
    )
    if any(a == b or count > 2 for (a, b), count in edges.items()):
        raise ValueError("full-annulus interface has degenerate or nonmanifold edges")
    adjacency: dict[int, list[int]] = defaultdict(list)
    for (a, b), count in edges.items():
        if count == 1:
            adjacency[a].append(b)
            adjacency[b].append(a)
    if any(len(neighbours) != 2 for neighbours in adjacency.values()):
        raise ValueError("full-annulus interface boundary is branched or open")
    axis, origin = np.asarray(rotation.axis), np.asarray(rotation.origin_m)
    ex = np.cross(axis, np.eye(3)[np.argmin(np.abs(axis))])
    ex /= np.linalg.norm(ex)
    ey = np.cross(axis, ex)
    remaining = set(adjacency)
    while remaining:
        start = min(remaining)
        previous, current = None, start
        cycle, visited = [], set()
        while current not in visited:
            cycle.append(current)
            visited.add(current)
            candidates = [n for n in adjacency[current] if n != previous]
            previous, current = current, candidates[0]
        if current != start:
            raise ValueError("full-annulus interface boundary does not close")
        remaining.difference_update(visited)
        rel = mesh.points[cycle] - origin
        angles = np.arctan2(rel @ ey, rel @ ex)
        increments = (np.diff(np.r_[angles, angles[0]]) + math.pi) % TAU - math.pi
        if np.any(np.abs(increments) >= math.pi - 1e-10) or not math.isclose(
            abs(float(increments.sum())), TAU, rel_tol=0, abs_tol=1e-7
        ):
            raise ValueError("absent full-annulus interface: a boundary loop encloses a hole or cut sector")


def require_axisymmetric_sliding_wall(mesh: Mesh, face_ids: Any, rotation: Rotation) -> None:
    """Moving mesh may slide under a stationary no-slip wall only on coaxial planes/cylinders."""
    axis, origin = np.asarray(rotation.axis), np.asarray(rotation.origin_m)
    for face_id in face_ids:
        relative = mesh.points[mesh.faces[face_id]] - origin
        axial = relative @ axis
        radial = np.linalg.norm(relative - np.outer(axial, axis), axis=1)
        if np.ptp(axial) <= 1e-9 or np.ptp(radial) <= 1e-9:
            continue
        raise ValueError("moving-zone wall must be a plane normal to, or cylinder coaxial with, the rotation axis")


def machine_record_path(sim: Any, mesh_dir: Path, label: str | None = None) -> Path:
    """The machine record of a sliding mesh: `machine_record` (optionally with {level}), else machine.json in the case
    whose constant/polyMesh the mesh is."""
    raw = sim.settings.get("machine_record")
    if not raw:
        return mesh_dir.parent.parent / "machine.json"
    path = Path(str(raw).format(level=label) if label is not None else str(raw))
    return path if path.is_absolute() else mesh_dir.parent.parent / path


def machine_pairs(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The record's `ami_pairs`, each coplanar, of equal radial extent on both sides, covered, and with both sides'
    weight-sum ranges within AMI_WEIGHT_BOUNDS."""
    pairs = record.get("ami_pairs")
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("the machine record lists no ami_pairs: no row-to-row interface to slide on")
    lo, hi = AMI_WEIGHT_BOUNDS
    names = []
    for pair in pairs:
        station = pair.get("station")
        patches = pair.get("patches") or []
        if len(patches) != 2 or patches[0] == patches[1]:
            raise ValueError(f"ami_pairs station {station}: needs two distinct patches, got {patches}")
        names += [word(p, "AMI patch") for p in patches]
        number(pair.get("z_m"), "AMI station z_m")
        if number(pair.get("coplanarity_m"), "AMI coplanarity_m", nonnegative=True) > AMI_PLANE_TOLERANCE_M:
            raise ValueError(f"ami_pairs station {station}: the pair is not coplanar ({pair['coplanarity_m']:g} m)")
        extents = pair.get("radial_extents_m") or []
        difference = pair.get("radial_extent_difference_m") or []
        if len(extents) != 2 or len(difference) != 2 or any(len(e) != 2 or not e[0] < e[1] for e in extents):
            raise ValueError(f"ami_pairs station {station}: malformed radial extents")
        if max(abs(number(d, "AMI radial extent difference")) for d in difference) > AMI_PLANE_TOLERANCE_M:
            raise ValueError(f"ami_pairs station {station}: the two sides' radial extents differ by {difference} m")
        ranges = pair.get("weight_sum_range") or []
        if len(ranges) != 2 or any(len(r) != 2 for r in ranges):
            raise ValueError(f"ami_pairs station {station}: needs both sides' weight-sum ranges")
        for side, (w0, w1) in zip(patches, ranges):
            if not lo <= number(w0, "AMI weight sum") <= number(w1, "AMI weight sum") <= hi:
                raise ValueError(
                    f"ami_pairs station {station}: {side}'s weight sums [{w0:g}, {w1:g}] leave [{lo}, {hi}]"
                )
        if pair.get("covered") is not True:
            raise ValueError(f"ami_pairs station {station}: the interface is not covered")
    if len(set(names)) != len(names):
        raise ValueError("a patch appears in more than one AMI pair")
    return pairs


def validate_mesh(
    mesh: Mesh, sim: Any, rotation: Rotation, roles: dict[str, str], pairs: list[dict[str, Any]]
) -> dict[str, str]:
    """The native mesh against the declared roles and the machine record's AMI pairs: patch types and pairing, the
    rotating zone's ownership, each pair's plane and radial extent measured on the mesh, a closed full-annulus boundary,
    and no point or internal face shared across the rotating zone's boundary."""
    zone = sim.settings["rotating_cell_zone"]
    if set(mesh.zones) != {zone} or not len(mesh.zones[zone]):
        raise ValueError("need exactly the declared nonempty rotating cell zone; ambiguous zones unsupported")
    cells = set(mesh.owner) | set(mesh.neighbour)
    if not set(mesh.zones[zone]) < cells or len(set(mesh.zones[zone])) != len(mesh.zones[zone]):
        raise ValueError("rotating cell zone must be a proper nonduplicated subset of fluid cells")
    if not roles:
        raise ValueError("declared fluid boundary roles are missing")
    paired = {p: q for pair in pairs for p, q in (pair["patches"], pair["patches"][::-1])}
    if set(roles) != set(mesh.patches) or {n for n, r in roles.items() if r == "interface"} != set(paired):
        raise ValueError(
            "native mesh patches must match all declared fluid boundaries, the interfaces exactly the AMI pairs' patches"
        )
    if set(roles.values()) - {
        "inlet",
        "outlet",
        "wall",
        "rotating_wall",
        "rotating_fixed_mesh_wall",
        "sliding_stationary_wall",
        "interface",
    }:
        raise ValueError(
            "unsupported boundary topology/role; full annulus cannot contain sector/empty/symmetry patches"
        )
    if list(roles.values()).count("inlet") != 1 or list(roles.values()).count("outlet") != 1:
        raise ValueError("one unambiguous inlet and outlet required")
    if "rotating_wall" not in roles.values() or "wall" not in roles.values():
        raise ValueError("require rotating walls and stationary walls")
    own = np.isin(mesh.owner, mesh.zones[zone])
    turning = set()
    for name, role in roles.items():
        patch = mesh.patches[name]
        expected = "cyclicAMI" if role == "interface" else "wall" if "wall" in role else "patch"
        if patch["type"] != expected:
            raise ValueError(f"patch {name}: expected {expected}, got {patch['type']}")
        if role == "interface" and patch["neighbourPatch"] != paired[name]:
            raise ValueError(f"cyclicAMI pairing is not reciprocal: {name} names {patch['neighbourPatch']!r}")
        if role == "interface" and patch.get("transform") != "noOrdering":
            raise ValueError(
                "full-annulus cyclicAMI requires explicit transform noOrdering; sector transforms forbidden"
            )
        owners = own[mesh.patch_faces(name)]
        if owners.any() != owners.all():
            raise ValueError(f"patch {name}: its faces lie both inside and outside the rotating cell zone")
        if owners.all():
            turning.add(name)
        required = {
            "rotating_wall": True,
            "sliding_stationary_wall": True,
            "wall": False,
            "rotating_fixed_mesh_wall": False,
        }
        if role in required and bool(owners.all()) != required[role]:
            raise ValueError(f"patch {name}: rotating/stationary ownership contradicts cell zone")
        if (
            role in ("sliding_stationary_wall", "rotating_fixed_mesh_wall")
            or role in ("inlet", "outlet")
            and owners.all()
        ):
            require_axisymmetric_sliding_wall(mesh, mesh.patch_faces(name), rotation)
    if not any((a in turning) != (b in turning) for a, b in (pair["patches"] for pair in pairs)):
        raise ValueError("no AMI pair separates the rotating cell zone from a stationary row")
    # Interface points are disconnected by construction: no point or internal face joins the zone to the rest.
    if np.any(own[: len(mesh.neighbour)] != np.isin(mesh.neighbour, mesh.zones[zone])):
        raise ValueError("rotating zone crosses internal faces: supply disconnected cyclicAMI pairs")
    rotor_points = mesh.moving_points(zone)
    stator_points = mesh.point_ids(np.flatnonzero(~own))
    if np.intersect1d(rotor_points, stator_points).size:
        raise ValueError("rotor and stator share points: the interface pairs are not disconnected")
    axis, origin = np.asarray(rotation.axis), np.asarray(rotation.origin_m)
    for pair in pairs:
        facing = []
        for name in pair["patches"]:
            normals = np.array(
                [
                    np.cross(mesh.points[f], mesh.points[np.roll(f, -1)]).sum(axis=0) @ axis
                    for f in (mesh.faces[i] for i in mesh.patch_faces(name))
                ]
            )
            if not (np.all(normals > 0) or np.all(normals < 0)):
                raise ValueError(f"patch {name}: its faces do not all face one way along the axis")
            facing.append(np.sign(normals[0]))
        if facing[0] == facing[1]:
            raise ValueError(f"ami_pairs station {pair['station']}: the sides are not an opposite-normal pair")
        for name, extent in zip(pair["patches"], pair["radial_extents_m"]):
            xyz = mesh.points[mesh.point_ids(mesh.patch_faces(name))]
            axial = xyz @ axis
            radii = np.linalg.norm((xyz - origin) - np.outer((xyz - origin) @ axis, axis), axis=1)
            if np.abs(axial - float(pair["z_m"])).max() > AMI_MESH_TOLERANCE_M:
                raise ValueError(f"patch {name}: not on its pair's station plane at {pair['z_m']:g} m")
            if np.abs(np.array([radii.min(), radii.max()]) - np.asarray(extent, float)).max() > AMI_MESH_TOLERANCE_M:
                raise ValueError(
                    f"patch {name}: radial extent [{radii.min():.9g}, {radii.max():.9g}] m, its record {extent}"
                )
            if radii.min() <= AMI_MESH_TOLERANCE_M:
                raise ValueError("interface must be full-annulus, not intersect the rotation axis")
            require_annular_boundary(mesh, mesh.patch_faces(name), rotation)
    return roles


def rotate_points(xyz: np.ndarray, rotation: Rotation, angle: float, moving: np.ndarray) -> np.ndarray:
    result = xyz.copy()
    axis, origin = np.asarray(rotation.axis), np.asarray(rotation.origin_m)
    v = xyz[moving] - origin
    result[moving] = (
        origin
        + v * math.cos(angle)
        + np.cross(axis, v) * math.sin(angle)
        + np.outer(v @ axis, axis) * (1 - math.cos(angle))
    )
    return result


def temporal_controls(base: Controls, settings: dict[str, Any]) -> list[Controls]:
    for key in ("time_steps", "period_counts"):
        if key in settings and not isinstance(settings[key], list):
            raise ValueError(f"{key} must be an explicit list of numerical controls")
    steps = [number(v, "time_steps", positive=True) for v in settings.get("time_steps", [base.delta_t])]
    periods = [integer(v, "period_counts", 2) for v in settings.get("period_counts", [base.average_periods])]
    if not steps or not periods or any(a <= b for a, b in pairwise(steps)) or any(a >= b for a, b in pairwise(periods)):
        raise ValueError("time_steps must strictly decrease and period_counts strictly increase (nonempty ladders)")
    if steps[-1] != base.delta_t or periods[-1] != base.average_periods:
        raise ValueError("finest temporal study controls must equal delta_t and average_periods")
    executed_steps = {min(step, base.mesh_delta_t) if base.mesh_delta_t is not None else step for step in steps}
    if len(executed_steps) != len(steps):
        raise ValueError("mesh_delta_t collapses requested time_steps; choose distinct executable steps")

    def per_passing(dt: float) -> dict[str, int]:
        # the passing policy's ladder coarsens whole steps per passing; validate refuses a step that is not one
        return {"steps_per_passing": max(1, round(base.period / base.passing_count / dt))} if base.fixed else {}

    return [
        replace(
            base,
            delta_t=dt,
            average_periods=n,
            end_time=base.end_time if n == base.average_periods else base.average_start + n * base.period,
            **per_passing(dt),
        ).validate()
        for dt, n in product(steps, periods)
    ]


# A native function object integrates fields on their actual mesh faces. No display
# interpolation, unsigned fluxes, or pressure*volume-flow proxy enters the balance.
# The mechanical budget includes storage, effective viscous dissipation, open-port
# stress work and all wall work. For SST this is a mean mechanical-energy budget,
# not a thermodynamic total-enthalpy or temperature prediction.
# Every sum is reduced across ranks and only the master writes, to the global case path. Motion is checked every step
# against each rank's own constant/polyMesh/points (the decomposed original mesh), independent of the solver's points0.
TRANSPORT_COLUMN = "momentum_transport_power"
# Signed power (W) evaluated on the final pressure-corrected velocity and relative face flux.
# Release the temporary vector field before the observer constructs the viscous fields.
TRANSPORT_WORK = r"""
        scalar transportPower = 0;
        {
            const volVectorField adv(fvc::div(phi,U));
            forAll(m.V(), i) transportPower += rho*m.V()[i]*(U[i] & adv[i]);
            forAll(m.boundary(), j)
            {
                const word& patch = m.boundary()[j].name();
                if (patch != "@INLET@" && patch != "@OUTLET@") continue;
                const auto& uf = U.boundaryField()[j];
                const auto& flux = phi.boundaryField()[j];
                forAll(uf, facei) transportPower -= 0.5*rho*flux[facei]*magSqr(uf[facei]);
            }
            reduce(transportPower, sumOp<scalar>());
        }
"""


OBSERVER = r"""#include "fvMeshFunctionObject.H"
#include "addToRunTimeSelectionTable.H"
#include "fvCFD.H"
#include "pointIOField.H"
#include <fstream>
#include <iomanip>

namespace Foam {
namespace functionObjects {
class opencadSlidingHistory : public fvMeshFunctionObject
{
    pointField original_;
    boolList moving_;
public:
    TypeName("opencadSlidingHistory");
    opencadSlidingHistory(const word& name, const Time& time, const dictionary& dict)
    :
        fvMeshFunctionObject(name, time, dict),
        original_(pointIOField(IOobject("points", time.constant(), polyMesh::meshSubDir, mesh_,
            IOobject::MUST_READ, IOobject::NO_WRITE, false))),
        moving_(mesh_.nPoints(), false)
    {
        const label zone = mesh_.cellZones().findZoneID("@ZONE@");
        if (zone >= 0)
        {
            for (const label celli : mesh_.cellZones()[zone])
            {
                for (const label facei : mesh_.cells()[celli])
                {
                    for (const label pointi : mesh_.faces()[facei]) moving_[pointi] = true;
                }
            }
        }
    }
    bool execute() override { return true; }
    bool write() override
    {
        const fvMesh& m = mesh_;
        const volVectorField& U = m.lookupObject<volVectorField>("U");
        const volScalarField& p = m.lookupObject<volScalarField>("p");
        const surfaceScalarField& phi = m.lookupObject<surfaceScalarField>("phi");
        const scalar rho = @RHO@;
        const scalar nu = @NU@;@TRANSPORT_WORK@
        const vector origin @ORIGIN@;
        const vector axis @AXIS@;
        const scalar omega = @OMEGA@;
        volScalarField nuEff(IOobject("slidingNu", m.time().timeName(), m,
            IOobject::NO_READ, IOobject::NO_WRITE), m, dimensionedScalar("nu", dimViscosity, nu));
        if (m.foundObject<volScalarField>("nut")) nuEff += m.lookupObject<volScalarField>("nut");
        volTensorField gradU(fvc::grad(U));
        volSymmTensorField stress(nuEff * dev(twoSymm(gradU)));
        scalar kinetic = 0, dissipation = 0;
        forAll(m.V(), celli)
        {
            kinetic += 0.5*rho*magSqr(U[celli])*m.V()[celli];
            dissipation += rho*(stress[celli] && gradU[celli])*m.V()[celli];
        }
        // Per port: mass, pressure*area, total pressure*area, area, energy flux.
        scalar inletSums[5] = {0, 0, 0, 0, 0}, outletSums[5] = {0, 0, 0, 0, 0};
        scalar stressPower=0, wallPower=0, wallError=0;
        vector moment(Zero);
        forAll(m.boundary(), patchi)
        {
            const word& name = m.boundary()[patchi].name();
            const bool inlet = name == "@INLET@";
            const bool outlet = name == "@OUTLET@";
            const bool rotor = @ROTOR@;
            const bool wall = @WALL@;
            const auto& ub = U.boundaryField()[patchi];
            const auto& pb = p.boundaryField()[patchi];
            const auto& sf = m.Sf().boundaryField()[patchi];
            const auto& cf = m.Cf().boundaryField()[patchi];
            const auto& sb = stress.boundaryField()[patchi];
            if (inlet || outlet)
            {
                scalar* port = inlet ? inletSums : outletSums;
                forAll(ub, facei)
                {
                    // A port turning with the rotor is a plane normal to the axis (preflight), so its mesh flux is
                    // zero and relative phi equals absolute flux, including backflow.
                    const scalar q = phi.boundaryField()[patchi][facei];
                    port[0] += rho*q;
                    port[1] += rho*pb[facei]*mag(sf[facei]);
                    port[2] += rho*(pb[facei] + 0.5*magSqr(ub[facei]))*mag(sf[facei]);
                    port[3] += mag(sf[facei]);
                    port[4] += rho*q*(pb[facei] + 0.5*magSqr(ub[facei]));
                    stressPower += rho*(ub[facei] & (sf[facei] & sb[facei]));
                }
            }
            if (rotor || wall)
            {
                forAll(ub, facei)
                {
                    // Outward fluid normal: positive force is fluid-on-solid.
                    const vector force = rho*(pb[facei]*sf[facei] - (sf[facei] & sb[facei]));
                    if (rotor) moment += (cf[facei]-origin) ^ force;
                    wallPower += ub[facei] & force;
                    const vector expected = rotor ? omega*(axis ^ (cf[facei]-origin)) : vector::zero;
                    wallError = max(wallError, mag(ub[facei]-expected)/max(mag(expected), scalar(1e-8)));
                }
            }
        }
        const scalar angle = omega*m.time().value();
        const scalar c = cos(angle), s = sin(angle);
        const pointField& meshPoints = m.points();
        scalar motionError = 0, statorMotion = 0;
        forAll(meshPoints, pointi)
        {
            const vector v = original_[pointi] - origin;
            if (moving_[pointi])
            {
                const vector exact = origin + v*c + (axis ^ v)*s + axis*(axis & v)*(1 - c);
                motionError = max(motionError, mag(meshPoints[pointi] - exact));
            }
            else
            {
                statorMotion = max(statorMotion, mag(meshPoints[pointi] - original_[pointi]));
            }
        }
        for (label i = 0; i < 5; ++i)
        {
            reduce(inletSums[i], sumOp<scalar>());
            reduce(outletSums[i], sumOp<scalar>());
        }
        reduce(kinetic, sumOp<scalar>());
        reduce(dissipation, sumOp<scalar>());
        reduce(stressPower, sumOp<scalar>());
        reduce(wallPower, sumOp<scalar>());
        reduce(moment, sumOp<vector>());
        reduce(wallError, maxOp<scalar>());
        reduce(motionError, maxOp<scalar>());
        reduce(statorMotion, maxOp<scalar>());
        if (!Pstream::master()) return true;
        const fileName directory(m.time().globalPath()/"postProcessing"/"sliding");
        mkDir(directory);
        const fileName file(directory/"history.csv");
        const bool exists = isFile(file);
        std::ofstream stream(file.c_str(), std::ios::app);
        if (!exists) stream << "@COLUMNS@\n";
        stream << std::setprecision(17) << m.time().value() << ',' << inletSums[0] << ',' << outletSums[0]
            << ',' << (moment & axis) << ',' << inletSums[1]/inletSums[3] << ',' << outletSums[1]/outletSums[3] << ',' << inletSums[2]/inletSums[3]
            << ',' << outletSums[2]/outletSums[3] << ',' << inletSums[4] << ',' << outletSums[4]
            << ',' << kinetic << ',' << dissipation << ',' << stressPower << ',' << wallPower
            << ',' << wallError << ',' << motionError << ',' << statorMotion@TRANSPORT_OUTPUT@ << '\n';
        return bool(stream);
    }
};
defineTypeNameAndDebug(opencadSlidingHistory, 0);
addToRunTimeSelectionTable(functionObject, opencadSlidingHistory, dictionary);
}}
"""


def observer(
    roles: dict[str, str], rotation: Rotation, physical: dict[str, float], controls: Controls, zone: str,
    *, record_momentum_transport: bool = False,
) -> str:
    values = {
        "ZONE": word(zone, "rotating_cell_zone"),
        "RHO": format(physical["fluidDensity"], ".17g"),
        "NU": format(physical["fluidViscosity"] / physical["fluidDensity"], ".17g"),
        "ORIGIN": "(" + ", ".join(format(v, ".17g") for v in rotation.origin_m) + ")",
        "AXIS": "(" + ", ".join(format(v, ".17g") for v in rotation.axis) + ")",
        "OMEGA": format(controls.omega, ".17g"),
        "INLET": next(k for k, v in roles.items() if v == "inlet"),
        "OUTLET": next(k for k, v in roles.items() if v == "outlet"),
        "ROTOR": " || ".join(
            f'name == "{k}"' for k, v in roles.items() if v in ("rotating_wall", "rotating_fixed_mesh_wall")
        ),
        "WALL": " || ".join(f'name == "{k}"' for k, v in roles.items() if v in ("wall", "sliding_stationary_wall")),
        "COLUMNS": ",".join((*HISTORY_COLUMNS, TRANSPORT_COLUMN) if record_momentum_transport else HISTORY_COLUMNS),
        "TRANSPORT_OUTPUT": " << ',' << transportPower" if record_momentum_transport else "",
    }
    code = OBSERVER.replace("@TRANSPORT_WORK@", TRANSPORT_WORK if record_momentum_transport else "")
    for key, value in values.items():
        code = code.replace(f"@{key}@", value)
    return code


COURANT_SOLUTION = """
solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-9; relTol 0.01; }
    pFinal { solver GAMG; smoother GaussSeidel; tolerance 1e-9; relTol 0; }
    pcorr { solver GAMG; smoother GaussSeidel; tolerance 1e-9; relTol 0; }
    pcorrFinal { solver GAMG; smoother GaussSeidel; tolerance 1e-9; relTol 0; }
    "(U|k|omega).*" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-9; relTol 0; }
}
PIMPLE
{
    nOuterCorrectors 2; nCorrectors 2; nNonOrthogonalCorrectors 1;
    momentumPredictor yes; correctPhi yes; checkMeshCourantNo yes;
    moveMeshOuterCorrectors no;
}
"""


def fixed_solution(controls: Controls, turbulent: bool) -> str:
    """Large-step PIMPLE: each step's outer correctors run to residualControl, relaxed except on the final corrector."""
    turbulence = '        "(k|omega)" { tolerance 1e-5; relTol 0; }\n' if turbulent else ""
    return f"""
solvers
{{
    p {{ solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.05; }}
    pFinal {{ solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.01; }}
    "pcorr.*" {{ solver GAMG; smoother GaussSeidel; tolerance 1e-5; relTol 0; }}
    "(U|k|omega)" {{ solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }}
    "(U|k|omega)Final" {{ solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.01; }}
}}
PIMPLE
{{
    nOuterCorrectors {controls.max_outer_correctors}; nCorrectors 2; nNonOrthogonalCorrectors 1;
    momentumPredictor yes; correctPhi yes; checkMeshCourantNo yes;
    moveMeshOuterCorrectors no; turbOnFinalIterOnly false;
    residualControl
    {{
        p {{ tolerance 1e-4; relTol 0; }}
        U {{ tolerance 1e-5; relTol 0; }}
{turbulence}    }}
}}
relaxationFactors
{{
    fields {{ p 0.3; pFinal 1; }}
    equations {{ "(U|k|omega)" 0.7; "(U|k|omega)Final" 1; }}
}}
"""


def write_dictionaries(
    root: Path,
    sim: Any,
    rotation: Rotation,
    physical: dict[str, float],
    controls: Controls,
    roles: dict[str, str],
    internal: dict[str, str] | None = None,
) -> None:
    """`internal` holds each field's internalField entry (a warm start); otherwise fields start uniform at rest."""
    s, c = sim.settings, controls
    # Explicit compilation works under the container's root user; dynamic coded
    # function objects refuse root execution in OpenCFD v2412.
    support = root / "slidingSupport"
    (support / "Make").mkdir(parents=True, exist_ok=True)
    for name, content in {
        "slidingHistory.C": observer(roles, rotation, physical, c, s["rotating_cell_zone"],
                                     record_momentum_transport=s.get("record_momentum_transport", False)),
        "Make/files": "slidingHistory.C\nLIB = $(FOAM_USER_LIBBIN)/libopencadSlidingHistory\n",
        "Make/options": "EXE_INC = -I$(LIB_SRC)/finiteVolume/lnInclude -I$(LIB_SRC)/meshTools/lnInclude\n"
        "LIB_LIBS = -lfiniteVolume -lmeshTools\n",
    }.items():
        (support / name).write_text(content, encoding="utf-8")
    rho, nu = physical["fluidDensity"], physical["fluidViscosity"] / physical["fluidDensity"]
    dp = physical["pressure_drop_pa"] / rho
    momentum_scheme = str(s.get("momentum_scheme", "linearUpwind"))
    if momentum_scheme == "linearUpwind":
        momentum_div = "Gauss linearUpwind grad(U)"
    elif momentum_scheme == "upwind":
        momentum_div = "Gauss upwind"
    else:
        raise ValueError(
            f"simulation {sim.id}: unsupported momentum_scheme {momentum_scheme!r}; use linearUpwind or upwind"
        )
    _write(
        root / "constant/dynamicMeshDict",
        "dictionary",
        "dynamicMeshDict",
        f"""
dynamicFvMesh dynamicMotionSolverFvMesh;
motionSolverLibs ("libfvMotionSolvers.so");
solver solidBody;
solidBodyCoeffs
{{
    cellZone {s["rotating_cell_zone"]};
    solidBodyMotionFunction rotatingMotion;
    rotatingMotionCoeffs {{ origin {vec(rotation.origin_m)}; axis {vec(rotation.axis)}; omega {c.omega:.17g}; }}
}}
""",
    )
    _write(
        root / "constant/transportProperties",
        "dictionary",
        "transportProperties",
        f"transportModel Newtonian; nu [0 2 -1 0 0 0 0] {nu:.17g};",
    )
    turbulent = s.get("turbulence_model", "kOmegaSST") == "kOmegaSST"
    _write(
        root / "constant/turbulenceProperties",
        "dictionary",
        "turbulenceProperties",
        "simulationType RAS; RAS { RASModel kOmegaSST; turbulence on; printCoeffs on; }"
        if turbulent
        else "simulationType laminar;",
    )
    fields = {"U": ("[0 1 -1 0 0 0 0]", "(0 0 0)"), "p": ("[0 2 -2 0 0 0 0]", "0")}
    if turbulent:
        fields.update(k=("[0 2 -2 0 0 0 0]", "1e-6"), omega=("[0 0 -1 0 0 0 0]", "1"), nut=("[0 2 -1 0 0 0 0]", "0"))
    for field, (dimensions, initial) in fields.items():
        boundaries = []
        for patch, role in roles.items():
            if role == "interface":
                bc = "type cyclicAMI;"
            elif field == "U":
                bc = (
                    "type movingWallVelocity; value uniform (0 0 0);"
                    if role == "rotating_wall"
                    else f"type rotatingWallVelocity; origin {vec(rotation.origin_m)}; axis {vec(rotation.axis)}; "
                    f"omega {c.omega:.17g}; value uniform (0 0 0);"
                    if role == "rotating_fixed_mesh_wall"
                    else "type noSlip;"
                    if role in ("wall", "sliding_stationary_wall")
                    else "type pressureInletOutletVelocity; value uniform (0 0 0);"
                )
            elif field == "p":
                bc = (
                    f"type totalPressure; p0 uniform {dp:.17g}; value uniform {dp:.17g};"
                    if role == "inlet"
                    else "type fixedValue; value uniform 0;"
                    if role == "outlet"
                    else "type zeroGradient;"
                )
            elif field == "nut":
                bc = (
                    "type nutkWallFunction; value uniform 0;" if "wall" in role else "type calculated; value uniform 0;"
                )
            elif "wall" in role:
                bc = f"type {'kqRWallFunction' if field == 'k' else 'omegaWallFunction'}; value uniform {initial};"
            else:
                bc = f"type inletOutlet; inletValue uniform {initial}; value uniform {initial};"
            boundaries.append(f"{patch} {{ {bc} }}")
        entry = (internal or {}).get(field, f"uniform {initial}")
        _write(
            root / "0" / field,
            "volVectorField" if field == "U" else "volScalarField",
            field,
            f"dimensions {dimensions};\ninternalField {entry};\nboundaryField {{\n" + "\n".join(boundaries) + "\n}",
        )
    _write(
        root / "system/fvSchemes",
        "dictionary",
        "fvSchemes",
        f"""
ddtSchemes {{ default {"backward" if c.fixed else "Euler"}; }}
gradSchemes {{ default Gauss linear; }}"""
        + f"""
divSchemes
{{
    default none;
    div(phi,U) {momentum_div};
"""
        + """
    div(phi,k) Gauss upwind;
    div(phi,omega) Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default linear; }
snGradSchemes { default corrected; }
fluxRequired { default no; p; }
wallDist { method meshWave; }
""",
    )
    _write(
        root / "system/fvSolution",
        "dictionary",
        "fvSolution",
        fixed_solution(c, turbulent) if c.fixed else COURANT_SOLUTION,
    )
    if c.fixed:
        timing = (
            f"deltaT {c.delta_t:.17g}; adjustTimeStep no;\n"
            f"writeControl timeStep; writeInterval {c.write_steps}; purgeWrite {c.checkpoints};"
        )
    else:
        timing = (
            f"deltaT {c.solver_delta_t * INITIAL_DT_SAFETY:.17g}; adjustTimeStep yes;\n"
            f"maxCo {c.max_co * CFL_SAFETY:.17g}; maxMeshCo {c.max_co * CFL_SAFETY:.17g};\n"
            f"maxDeltaT {c.solver_delta_t * MAX_DT_SAFETY:.17g};\n"
            f"writeControl adjustableRunTime; writeInterval {c.write_interval:.17g}; purgeWrite 0;"
        )
    processes = integer(solver_processes(s, 1), "processes", 1)
    if processes > 1:
        _write(
            root / "system/decomposeParDict",
            "dictionary",
            "decomposeParDict",
            f"numberOfSubdomains {processes}; method scotch;",
        )
    _write(
        root / "system/controlDict",
        "dictionary",
        "controlDict",
        f"""
application pimpleFoam;
startFrom startTime; startTime {c.start_time:.17g};
stopAt endTime; endTime {c.end_time:.17g};
{timing}
writeFormat ascii; writePrecision 17; writeCompression off;
timeFormat general; timePrecision 17; runTimeModifiable false;
functions
{{
    amiWeights {{ type AMIWeights; libs ("libfieldFunctionObjects.so");
        writeControl timeStep; writeInterval 1; writeFields false; log true; }}
    slidingHistory {{ type opencadSlidingHistory; libs ("/case/lib/libopencadSlidingHistory.so");
        writeControl timeStep; writeInterval 1; }}
}}
""",
    )


def phase_at(rotation: Rotation, controls: Controls, time: float) -> dict[str, float]:
    angle = rotation.rest_angle_rad + controls.omega * time
    return {
        "absolute_angle_rad": angle,
        "phase_rad": angle % TAU,
        "displacement_from_reference_rad": controls.omega * time,
    }


def state_files(root: Path, time_name: str) -> dict[str, str]:
    state = root / time_name
    required = [state / name for name in ("U", "p", "phi", "polyMesh/points")]
    model = (root / "constant/turbulenceProperties").read_text()
    if "simulationType RAS" in model:
        required += [state / name for name in ("k", "omega", "nut")]
    required += [root / "constant/polyMesh/points0"]
    if any(not path.is_file() for path in required):
        raise ValueError(f"restart {time_name}: required fields, flux or actual mesh points/points0 missing")
    paths = sorted(set(required + [p for p in state.rglob("*") if p.is_file()]))
    return {p.relative_to(root).as_posix(): sha256_file(p) for p in paths}


def restart_state(
    source: Path, requested_time: float, identity: str, rotation: Rotation, controls: Controls, *,
    previous_identity: str | None = None, previous_identities: tuple[str, ...] = ()
) -> dict[str, Any]:
    path = source / "phase-state.json"
    if not path.is_file():
        raise ValueError("exact restart phase cannot be proven: source phase-state.json is missing")
    record = load_json(path)
    if not record.get("identity") or record["identity"] not in (identity, previous_identity, *previous_identities) or record.get("solver") != "openfoam_sliding":
        raise ValueError("restart identity differs (geometry, physical inputs, motion or observer)")
    states = [state for state in record.get("states", []) if state["time"] == requested_time]
    if len(states) != 1:
        raise ValueError("restart requires one exact source time/state; latest-time guessing is forbidden")
    state = states[0]
    if not re.fullmatch(r"(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?", state["time_name"]) or float(state["time_name"]) != requested_time:
        raise ValueError("restart directory must name the exact requested time")
    if state_files(source, state["time_name"]) != state["files"]:
        raise ValueError("restart state fields/mesh hashes changed")
    for key, value in phase_at(rotation, controls, requested_time).items():
        if not math.isclose(number(state.get(key), key), value, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("restart absolute rotor angle/phase inconsistent with original time-zero motion")
    constant = {
        p.relative_to(source).as_posix(): sha256_file(p) for p in (source / "constant").rglob("*") if p.is_file()
    }
    if constant != record.get("constant_files"):
        raise ValueError("restart constant mesh/motion dictionaries changed")
    reference = Mesh.read(source / "constant/polyMesh")
    if not np.array_equal(points(source / "constant/polyMesh/points0"), reference.points):
        raise ValueError("restart points0 differs from original reference mesh")
    moving = reference.moving_points(record["cell_zone"])
    expected = rotate_points(reference.points, rotation, controls.omega * requested_time, moving)
    actual = points(source / state["time_name"] / "polyMesh/points")
    if actual.shape != expected.shape or not np.allclose(actual, expected, rtol=0, atol=1e-9):
        raise ValueError("restart actual mesh does not prove the recorded absolute phase")
    return {**state, "source_case": str(source.resolve()), "source_manifest_sha256": sha256_file(path)}


def require_startup(controls: Controls, settings: dict[str, Any]) -> None:
    """A cold large-step start settles from rest (order 104: about 1.5 revolutions on T1), so its window starts after
    COLD_STARTUP_PERIODS revolutions; a warm start or a restart may average from its first complete revolution."""
    if not controls.fixed or settings.get("initial_case") or settings.get("restart_case"):
        return
    if controls.average_start < COLD_STARTUP_PERIODS * controls.period * (1 - 1e-10):
        raise ValueError(
            f"a cold start must exclude {COLD_STARTUP_PERIODS} revolutions before averaging; warm-start from a steady "
            "MRF solution (initial_case, initial_time) to average from the first complete revolution"
        )


def record_passing_count(record: dict[str, Any]) -> int | None:
    """The fastest blade passing a row sees across an interface: the largest blade count of the machine's rows."""
    counts = [row.get("blade_count") for row in record.get("rows") or [] if row.get("blade_count") is not None]
    return max(integer(count, "row blade_count", 1) for count in counts) if counts else None


def internal_field(path: Path) -> tuple[bool, np.ndarray]:
    """A volField's internalField from an ASCII or binary (little-endian, 64-bit scalar) OpenFOAM file: whether it is
    uniform, and its values as rows of one (scalar) or three (vector) components."""
    data = path.read_bytes()
    header = re.search(rb"FoamFile\s*\{(.*?)\}", data, re.DOTALL)
    form = re.search(rb"\bformat\s+(ascii|binary)\s*;", header[1]) if header else None
    if not form:
        raise ValueError(f"{path}: no FoamFile header with an ascii or binary format")
    binary = form[1] == b"binary"
    arch = re.search(rb'\barch\s+"([^"]*)"', header[1])
    if binary and (not arch or b"LSB" not in arch[1] or b"scalar=64" not in arch[1]):
        raise ValueError(f"{path}: binary fields must be little-endian with 64-bit scalars")
    entry = re.compile(rb"\binternalField\s+").search(data, header.end())
    if not entry:
        raise ValueError(f"{path}: no internalField")
    uniform = re.compile(rb"uniform\s+(\([^()]*\)|[^;\s]+)\s*;").match(data, entry.end())
    if uniform:
        values = np.asarray(uniform[1].strip(b"()").split(), float).reshape(1, -1)
    else:
        listed = re.compile(rb"nonuniform\s+List<(scalar|vector)>\s*(\d+)\s*\(").match(data, entry.end())
        if not listed:
            raise ValueError(f"{path}: internalField is neither uniform nor a nonuniform scalar/vector list")
        width, count, start = 1 if listed[1] == b"scalar" else 3, int(listed[2]), listed.end()
        if binary:
            end = start + 8 * width * count
            if data[end : end + 1] != b")":
                raise ValueError(f"{path}: binary internalField list is truncated")
            values = np.frombuffer(data, "<f8", width * count, start)
        else:
            close = re.compile(rb"\)" if width == 1 else rb"\)\s*\)").search(data, start)
            if not close:
                raise ValueError(f"{path}: ASCII internalField list is not closed")
            values = np.asarray(
                data[start : close.start() + width // 3].replace(b"(", b" ").replace(b")", b" ").split(), float
            )
        if values.size != width * count:
            raise ValueError(f"{path}: internalField holds {values.size} values, not {count} x {width}")
        values = values.reshape(count, width)
    if values.shape[1] not in (1, 3) or not np.isfinite(values).all():
        raise ValueError(f"{path}: internalField is not a finite scalar or vector field")
    return bool(uniform), values


def internal_entry(uniform: bool, values: np.ndarray) -> str:
    if uniform:
        text = " ".join(format(v, ".17g") for v in values[0])
        return f"uniform {text if values.shape[1] == 1 else '(' + text + ')'}"
    if values.shape[1] == 1:
        rows = "\n".join(format(v, ".17g") for v in values[:, 0])
        return f"nonuniform List<scalar> {len(values)}\n(\n{rows}\n)"
    rows = "\n".join(f"({a:.17g} {b:.17g} {c:.17g})" for a, b, c in values)
    return f"nonuniform List<vector> {len(values)}\n(\n{rows}\n)"


def mrf_zone(path: Path, zone: str) -> dict[str, Any]:
    """The one active MRF zone of a steady case's MRFProperties, which must turn the rotating cell zone."""
    zones = [
        {k: v.strip() for k, v in re.findall(r"(\w+)\s+([^;{}]+);", body)}
        for _, body in re.findall(r"([A-Za-z_]\w*)\s*\{([^{}]*)\}", foam_text(path))
    ]
    active = [z for z in zones if z.get("active", "yes") in ("yes", "on", "true")]
    if len(active) != 1 or active[0].get("cellZone") != zone:
        raise ValueError(f"warm start: the steady case must have one active MRF zone on cell zone {zone}")
    item = active[0]
    try:
        origin = np.asarray(item["origin"].strip("()").split(), float)
        axis = np.asarray(item["axis"].strip("()").split(), float)
        omega = number(item["omega"], "MRF omega")
    except (KeyError, ValueError) as exc:
        raise ValueError("warm start: the steady MRF zone needs a numeric origin, axis and omega") from exc
    if origin.shape != (3,) or axis.shape != (3,) or np.linalg.norm(axis) == 0:
        raise ValueError("warm start: malformed steady MRF origin/axis")
    return {
        "cell_zone": zone,
        "origin_m": origin.tolist(),
        "axis": (axis / np.linalg.norm(axis)).tolist(),
        "omega": omega,
    }


def warm_start(
    sim: Any, mesh_dir: Path, rotation: Rotation, omega: float, physical: dict[str, float], cells: int
) -> tuple[dict[str, Any], dict[str, str]]:
    """A steady MRF solution on the same mesh files as the sliding case's initial internal fields (a direct copy: the
    adapter does not interpolate). MRF solves absolute velocity, the moving-mesh solver's variable; the relative flux
    is not copied (pimpleFoam rebuilds phi from U)."""
    s = sim.settings
    source = Path(str(s["initial_case"])).resolve()
    requested = number(s["initial_time"], "initial_time", nonnegative=True)
    states = []
    for directory in source.iterdir() if source.is_dir() else ():
        try:
            if directory.is_dir() and float(directory.name) == requested:
                states.append(directory)
        except ValueError:
            continue
    if len(states) != 1:
        raise ValueError("warm start needs exactly one steady state at initial_time; latest-time guessing is forbidden")
    state = states[0]
    if (state / "polyMesh").exists():
        raise ValueError("warm start: the steady state carries its own mesh; a steady MRF state does not move")
    meshes = {}
    for name in MESH_FILES:
        if not (source / "constant/polyMesh" / name).is_file():
            raise ValueError(f"warm start: the steady case has no constant/polyMesh/{name}")
        meshes[name] = sha256_file(source / "constant/polyMesh" / name)
    if meshes != {name: sha256_file(mesh_dir / name) for name in MESH_FILES}:
        raise ValueError(
            "warm start needs the steady solution on the sliding mesh's own polyMesh files; interpolating another mesh "
            "(mapFields) is not supported"
        )
    zone = sim.settings["rotating_cell_zone"]
    mrf = mrf_zone(source / "constant/MRFProperties", zone)
    spin, steady_spin = omega * np.asarray(rotation.axis), mrf["omega"] * np.asarray(mrf["axis"])
    if np.linalg.norm(spin - steady_spin) > 1e-6 * abs(omega):
        raise ValueError("warm start: the steady MRF angular velocity differs from the joint's")
    offset = np.asarray(mrf["origin_m"]) - np.asarray(rotation.origin_m)
    if np.linalg.norm(offset - (offset @ np.asarray(rotation.axis)) * np.asarray(rotation.axis)) > 1e-8:
        raise ValueError("warm start: the steady MRF origin is not on the joint's axis")
    turbulent = s.get("turbulence_model", "kOmegaSST") == "kOmegaSST"
    model = foam_text(source / "constant/turbulenceProperties")
    if bool(re.search(r"RASModel\s+kOmegaSST\s*;", model)) != turbulent or turbulent != ("simulationType RAS" in model):
        raise ValueError("warm start: the steady case's turbulence model differs")
    nu = re.search(r"\bnu\s+(?:\[[^\]]*\]\s*)?([^;\s]+)\s*;", foam_text(source / "constant/transportProperties"))
    kinematic = physical["fluidViscosity"] / physical["fluidDensity"]
    if not nu or not math.isclose(number(nu[1], "steady nu"), kinematic, rel_tol=1e-6):
        raise ValueError("warm start: the steady case's kinematic viscosity differs")
    p0 = re.search(rb"\bp0\s+uniform\s+([^;\s]+)\s*;", (state / "p").read_bytes())
    if not p0 or not math.isclose(
        float(p0[1]), physical["pressure_drop_pa"] / physical["fluidDensity"], rel_tol=1e-6, abs_tol=1e-9
    ):
        raise ValueError("warm start: the steady inlet total pressure is not this operating point's")
    internal, files = {}, {}
    for field in ("U", "p", "k", "omega", "nut") if turbulent else ("U", "p"):
        path = state / field
        if not path.is_file():
            raise ValueError(f"warm start: the steady state has no {field}")
        uniform, values = internal_field(path)
        if values.shape[1] != (3 if field == "U" else 1) or (not uniform and len(values) != cells):
            raise ValueError(
                f"warm start: steady {field} does not hold one {'vector' if field == 'U' else 'scalar'} per cell"
            )
        internal[field] = internal_entry(uniform, values)
        files[f"{state.name}/{field}"] = sha256_file(path)
    for name in ("constant/MRFProperties", "constant/turbulenceProperties", "constant/transportProperties"):
        files[name] = sha256_file(source / name)
    record = {
        "kind": "warm",
        "source_case": str(source),
        "source_time": requested,
        "source_time_name": state.name,
        "source_files": files,
        "source_mesh": meshes,
        "mesh_identical": True,
        "mrf": mrf,
        "fields": sorted(internal),
    }
    return record, internal


def write_case(
    root: Path,
    sim: Any,
    geom: Any,
    case: Any,
    mesh_dir: Path,
    controls: Controls | None = None,
    record_path: Path | None = None,
) -> dict[str, Any]:
    validate_settings(sim)
    rotation, joint = resolve_rotation(sim, geom)
    omega = angular_speed(sim, case, joint)
    controls = (controls or Controls.from_settings(sim.settings, omega)).validate()
    if controls.omega != omega:
        raise ValueError("controls angular speed disagrees with declared joint speed")
    require_startup(controls, sim.settings)
    physical = physical_inputs(sim, case)
    selected = fluid_boundaries(sim, geom.contract)
    roles = {word(b.name, "boundary name"): b.role for b in selected}
    if len(roles) != len(selected):
        raise ValueError("duplicate boundary names")
    mesh = Mesh.read(mesh_dir)
    record_path = record_path or machine_record_path(sim, mesh_dir)
    record = load_json(record_path)
    pairs = machine_pairs(record)
    validate_mesh(mesh, sim, rotation, roles, pairs)
    if controls.fixed and record_passing_count(record) not in (None, controls.passing_count):
        raise ValueError(
            f"passing_count {controls.passing_count} is not the machine record's largest blade count "
            f"{record_passing_count(record)}: the step would not resolve the fastest blade passing"
        )
    warm, internal = None, None
    if sim.settings.get("initial_case"):
        if controls.start_time > 0 or sim.settings.get("restart_case"):
            raise ValueError("a warm start begins at time zero; a restart continues its own sliding case")
        warm, internal = warm_start(sim, mesh_dir, rotation, omega, physical, mesh_cells(mesh))
    mesh_hashes = {name: sha256_file(mesh_dir / name) for name in MESH_FILES}
    problem = {
        "mesh": mesh_hashes,
        "mesh_fingerprint": mesh.fingerprint(),
        "machine_record_sha256": sha256_file(record_path),
        "rotation": asdict(rotation),
        "physical": physical,
        "roles": roles,
        "cell_zone": sim.settings["rotating_cell_zone"],
        "omega": omega,
        "turbulence_model": sim.settings.get("turbulence_model", "kOmegaSST"),
        "adapter_sha256": sha256_file(Path(__file__)),
        "image": IMAGE,
    }
    identity = digest(problem)
    restart = None
    if controls.start_time > 0 or sim.settings.get("restart_case"):
        source = Path(str(sim.settings["restart_case"])).resolve()
        if source == root.resolve() or source in root.resolve().parents:
            raise ValueError("restart destination must be separate from its immutable source case")
        # States bind the entire adapter source. These editions share the restart physics and motion.
        previous = tuple(digest({**problem, "adapter_sha256": pin}) for pin in (
            "f08771ae2625b5a9f427444bc2490c3534380d9d9f65f0cf364681079cd9354c",
            "f1d8bacb54c88bc3da39d00002772a6590f5bc0fd8bb115ba5af5d0a56ff2aa6",
            "ff3caf2076d73b042a41f05dda438e60b7cd9caef02303fe8aa4b5655d8426d4",
            "72274a5433284e9d5e88772422611537e9788c85ad7b5eebe160259d270e8d71",
        ))
        restart = restart_state(source, controls.start_time, identity, rotation, controls, previous_identities=previous)
    processes = integer(solver_processes(sim.settings, 1), "processes", 1)
    if root.exists() and any(root.iterdir()):
        raise ValueError(
            f"case destination {root} is not empty; use a new case directory, never reset phase implicitly"
        )
    root.mkdir(parents=True, exist_ok=True)
    if restart:
        source = Path(restart["source_case"])
        shutil.copytree(source / "constant", root / "constant")
        shutil.copytree(source / restart["time_name"], root / restart["time_name"])
    else:
        destination = root / "constant/polyMesh"
        destination.mkdir(parents=True)
        for name in MESH_FILES:
            shutil.copyfile(mesh_dir / name, destination / name)
        _write(destination / "points0", "vectorField", "points0", foam_text(destination / "points"))
    shutil.copyfile(record_path, root / "machine.json")
    write_dictionaries(root, sim, rotation, physical, controls, roles, internal)
    initialization = warm or {
        "kind": "restart" if restart else "cold",
        "velocity_m_s": 0.0 if not restart else None,
    }
    info = {
        "solver": "openfoam_sliding",
        "application": "pimpleFoam",
        "identity": identity,
        "problem": problem,
        "controls": asdict(controls),
        "processes": processes,
        "cells": mesh_cells(mesh),
        "initial_delta_t": controls.delta_t if controls.fixed else controls.solver_delta_t * INITIAL_DT_SAFETY,
        "solver_max_co": None if controls.max_co is None else controls.max_co * CFL_SAFETY,
        "rotation": asdict(rotation),
        "physical": physical,
        "patches": roles,
        "cell_zone": sim.settings["rotating_cell_zone"],
        "ami_pairs": [pair["patches"] for pair in pairs],
        "source_mesh": str(mesh_dir.resolve()),
        "machine_record": str(record_path.resolve()),
        "restart": restart,
        "start_phase": phase_at(rotation, controls, controls.start_time),
        "initialization": {
            **initialization,
            "absolute_pressure_pa": physical["reservoirPressure"],
            "temperature_K": physical["reservoirTemperature"],
            "temperature_solved": False,
        },
    }
    if sim.settings.get("record_momentum_transport", False):
        info["record_momentum_transport"] = True
    info["input_files"] = {
        p.relative_to(root).as_posix(): sha256_file(p)
        for directory in ("system", "constant", "0", "slidingSupport")
        for p in (root / directory).rglob("*")
        if p.is_file()
    }
    info["case_key"] = digest(
        {
            "identity": identity,
            "controls": asdict(controls),
            "restart": restart,
            "initialization": initialization,
            "processes": processes,
            "input_files": info["input_files"],
        }
    )
    dump_json(root / "sliding-case.json", info)
    return info


def mesh_cells(mesh: Mesh) -> int:
    return int(max(mesh.owner.max(), mesh.neighbour.max() if len(mesh.neighbour) else 0)) + 1


def container_memory(settings: dict[str, Any], cells: int) -> str:
    return str(settings.get("memory") or f"{max(4, math.ceil(cells * MEMORY_PER_CELL_GB))}G")


def execute(
    root: Path,
    script: str,
    name: str,
    *,
    timeout: float,
    processes: int = 1,
    memory: str | None = "4G",
    remote_spec: str = "",
) -> dict[str, Any]:
    """Only the shared runtime (or the remote runner, one VM per script) starts commands. No geometry/parser/reducer
    calls a solver."""
    path = root / name
    mpi = "export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1\n" if processes > 1 else ""
    path.write_text(f"source {BASHRC}\nset -e\ncd /case\n{mpi}" + script, encoding="utf-8")
    argv, log = ["bash", f"/case/{name}"], root / f"log.{name}"
    if remote_spec:
        from opencad.sim import remote

        job = {
            "case_dir": root,
            "image": IMAGE,
            "argv": argv,
            "cpus": processes,
            "memory": memory,
            "timeout": timeout,
            "log": log,
            "pull": ["*"],
            "upload_processors": name == "Allsolve" and processes > 1,
            "exclude": ["slidingSupport/Make/linux*"],
            # pimpleFoam writes no progress.json; the step log is the only liveness signal
            "watchdog": {"first_iteration_s": timeout, "no_progress_s": timeout, "preprocess_s": timeout},
            "monitor": {"solver": "openfoam_sliding", "case": root.name, "script": name},
        }
        results = remote.run_many([job], remote_spec)
        if len(results) != 1:
            raise RuntimeError(f"remote.run_many returned {len(results)} results for one job")
        return results[0]
    return runtime.run(
        IMAGE, argv, mounts={root: "/case"}, workdir="/case", cpus=processes, memory=memory, timeout=timeout, log=log
    )


def pre_script(processes: int, restart_time: str | None = None) -> str:
    script = "checkMesh -constant -allTopology -allGeometry -noFunctionObjects > log.checkMesh.pre 2>&1\n"
    if processes > 1:
        # Select the sealed state explicitly so decomposePar also writes that time's moved mesh and fields.
        selection = f" -time {shlex.quote(restart_time)} -noFunctionObjects" if restart_time else ""
        # decomposePar does not decompose points0; each processor's time-zero points are its share of the original mesh
        script += (
            f"decomposePar -force{selection} > log.decomposePar 2>&1\n"
            "for d in processor*; do\n"
            '    sed -e "1,20s/\\(object  *\\)points;/\\1points0;/" "$d/constant/polyMesh/points" '
            '> "$d/constant/polyMesh/points0"\n'
            "done\n"
        )
    return script


def solve_script(processes: int) -> str:
    script = (
        'export FOAM_USER_LIBBIN=/case/lib\nmkdir -p "$FOAM_USER_LIBBIN"\nwmake libso slidingSupport > log.wmake 2>&1\n'
    )
    if processes > 1:
        return (
            script + f"mpirun --oversubscribe -np {processes} pimpleFoam -parallel > log.pimpleFoam 2>&1\n"
            "reconstructPar -newTimes > log.reconstructPar 2>&1\n"
            "checkMesh -latestTime -allTopology -allGeometry -noFunctionObjects > log.checkMesh.post 2>&1\n"
        )
    return (
        script + "pimpleFoam > log.pimpleFoam 2>&1\n"
        "checkMesh -latestTime -allTopology -allGeometry -noFunctionObjects > log.checkMesh.post 2>&1\n"
    )


def parallel_preflight(root: Path, processes: int, restart_time: str | None = None) -> dict[str, Any]:
    """Every processor's points0 is its share of the original points (pointProcAddressing), so a parallel solidBody
    motion is measured from the absolute time-zero mesh, never from a decomposed later state."""
    directories = sorted(root.glob("processor[0-9]*"), key=lambda p: int(p.name[len("processor") :]))
    if [p.name for p in directories] != [f"processor{i}" for i in range(processes)]:
        raise ValueError(f"decomposition did not produce exactly {processes} processor directories")
    if "method scotch" not in foam_text(root / "system/decomposeParDict"):
        raise ValueError("parallel runs decompose with scotch")
    original = points(root / "constant/polyMesh/points0")
    moved = points(root / restart_time / "polyMesh/points") if restart_time else None
    fields = []
    if restart_time:
        source = root / restart_time
        fields = sorted(p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file() and p.relative_to(source).parts[0] != "polyMesh")
    covered = np.zeros(len(original), bool)
    files = {}
    for directory in directories:
        mesh = directory / "constant/polyMesh"
        address = labels(foam_text(mesh / "pointProcAddressing"))
        share = points(mesh / "points0")
        if address.min(initial=0) < 0 or address.max(initial=-1) >= len(original) or not np.array_equal(share, original[address]):
            raise ValueError(f"{directory.name} points0 is not its share of the original mesh")
        if not np.array_equal(points(mesh / "points"), share):
            raise ValueError(f"{directory.name} does not start at the original mesh")
        if moved is not None:
            state = directory / restart_time
            if not np.array_equal(points(state / "polyMesh/points"), moved[address]):
                raise ValueError(f"{directory.name} moved mesh differs from the sealed restart phase")
            missing = [name for name in fields if not (state / name).is_file()]
            if missing:
                raise ValueError(f"{directory.name} is missing restart fields or state files: {missing}")
        covered[address] = True
        files[f"{directory.name}/constant/polyMesh/points0"] = sha256_file(mesh / "points0")
    if not covered.all():
        raise ValueError("the decomposed points0 do not cover the original mesh")
    return {"processes": processes, "method": "scotch", "points0": files, **({"restart_time": restart_time, "restart_fields": fields} if restart_time else {})}


def preflight(root: Path, sim: Any, info: dict[str, Any]) -> None:
    for name in ("log.checkMesh.pre",):
        text = (root / name).read_text()
        if "Mesh OK." not in text or re.search(r"Failed\s+\d+\s+mesh checks|FOAM FATAL", text):
            raise ValueError(f"{name}: checkMesh did not pass")
    if (root / "system/createPatchDict").exists():
        raise ValueError("the native machine mesh carries its cyclicAMI pairs; a createPatch step is not allowed")
    if sha256_file(root / "machine.json") != info["problem"]["machine_record_sha256"]:
        raise ValueError("the machine record changed after the case was written")
    rotation = Rotation(**info["rotation"])
    mesh = Mesh.read(root / "constant/polyMesh")
    validate_mesh(mesh, sim, rotation, info["patches"], machine_pairs(load_json(root / "machine.json")))
    if mesh.fingerprint() != info["problem"]["mesh_fingerprint"]:
        raise ValueError("the case mesh differs from the native machine mesh it was written from")
    if (root / "constant/MRFProperties").exists():
        raise ValueError("MRFProperties cannot substitute for moving mesh")
    for name, expected in info["input_files"].items():
        if name.startswith("constant/polyMesh/"):
            continue  # native utility rewrites the mesh; the semantic fingerprint checks it
        if sha256_file(root / name) != expected:
            raise ValueError(f"generated motion/solver/boundary dictionary changed: {name}")
    if not np.array_equal(points(root / "constant/polyMesh/points0"), mesh.points):
        raise ValueError("points0 is not the original mesh: absolute rotor phase would reset")


def read_history(path: Path, *, record_momentum_transport: bool | None = None) -> dict[str, np.ndarray]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        columns = tuple(reader.fieldnames or ())
        allowed = (HISTORY_COLUMNS, (*HISTORY_COLUMNS, TRANSPORT_COLUMN))
        has_transport = columns == allowed[1]
        if columns not in allowed or (record_momentum_transport is not None and has_transport != record_momentum_transport):
            raise ValueError("required history columns missing or changed")
        rows = list(reader)
    if len(rows) < 3:
        raise ValueError("required native history is empty/too short")
    out = {key: np.asarray([number(row[key], f"history {key}") for row in rows]) for key in columns}
    if np.any(np.diff(out["time"]) <= 0):
        raise ValueError(
            "history timestamps must be strictly increasing; duplicate/restarted fragments cannot be spliced implicitly"
        )
    return out


def integrate(time: np.ndarray, values: np.ndarray, start: float, end: float) -> float:
    if time[0] > start + 1e-12 or time[-1] < end - 1e-12:
        raise ValueError("history does not bracket the requested averaging window")
    interior = (time > start) & (time < end)
    x = np.r_[start, time[interior], end]
    y = np.r_[np.interp(start, time, values), values[interior], np.interp(end, time, values)]
    return float(np.trapezoid(y, x))


def reduce_history(
    history: dict[str, np.ndarray], controls: Controls, rotation: Rotation, physical: dict[str, float]
) -> dict[str, Any]:
    """Time-weighted complete periods, never the steady adapter's iteration tail."""
    c = controls.validate()
    if set(HISTORY_COLUMNS) - set(history):
        raise ValueError("required mass/torque/pressure/energy history evidence is absent")
    h = {key: np.asarray(value, float) for key, value in history.items()}
    t = h["time"]
    if len(t) < 3 or any(v.shape != t.shape or not np.isfinite(v).all() for v in h.values()) or np.any(np.diff(t) <= 0):
        raise ValueError("nonfinite, mismatched or nonmonotonic history evidence")
    if np.diff(t).max() > c.solver_delta_t * (1 + 1e-6):
        raise ValueError("history gaps exceed delta_t: every transient time step is required")
    if t[0] > c.average_start + 1e-12 or t[-1] < c.average_end - 1e-12:
        raise ValueError("insufficient complete period coverage after startup/restart")
    rho = physical["fluidDensity"]
    h["mass_flow"] = (h["mass_out"] - h["mass_in"]) / 2
    h["volume_flow"] = h["mass_flow"] / rho
    h["mass_defect"] = h["mass_in"] + h["mass_out"]
    h["pressure_drop"] = h["p_in"] - h["p_out"]
    h["total_pressure_drop"] = h["pt_in"] - h["pt_out"]
    h["inlet_pressure"] = h["p_in"]
    h["outlet_pressure"] = h["p_out"]
    h["extracted_torque"] = h["torque"]
    h["fluid_moment"] = h["torque"]
    h["extracted_power"] = h["torque"] * c.omega
    h["shaft_power"] = h["extracted_power"]
    h["fluid_power"] = -(h["energy_in"] + h["energy_out"])
    h["kinetic_storage_power"] = np.gradient(h["kinetic_energy"], t, edge_order=2)
    h["energy_balance"] = (
        h["fluid_power"] + h["stress_power"] - h["wall_power"] - h["dissipation"] - h["kinetic_storage_power"]
    )
    h["absolute_angle_rad"] = rotation.rest_angle_rad + c.omega * t
    h["phase_rad"] = np.mod(h["absolute_angle_rad"], TAU)
    if any(not np.isfinite(values).all() for values in h.values()):
        raise ValueError("derived power/energy/phase histories overflowed finite physical values")
    quantities = [key for key in h if key not in ("time", "absolute_angle_rad", "phase_rad")]
    period_values = {key: [] for key in quantities}
    phase_values = {key: np.zeros(c.phase_bins) for key in quantities}
    counts = []
    for period in range(c.average_periods):
        start = c.average_start + period * c.period
        end = start + c.period
        for key in quantities:
            period_values[key].append(integrate(t, h[key], start, end) / c.period)
        # Exact storage change avoids treating a differentiated history as an independent closure witness.
        storage = (np.interp(end, t, h["kinetic_energy"]) - np.interp(start, t, h["kinetic_energy"])) / c.period
        period_values["kinetic_storage_power"][-1] = float(storage)
        period_values["energy_balance"][-1] = sum(
            sign * period_values[key][-1]
            for key, sign in (
                ("fluid_power", 1),
                ("stress_power", 1),
                ("wall_power", -1),
                ("dissipation", -1),
                ("kinetic_storage_power", -1),
            )
        )
        period_counts = []
        for phase in range(c.phase_bins):
            lo, hi = start + phase * c.period / c.phase_bins, start + (phase + 1) * c.period / c.phase_bins
            count = int(np.count_nonzero((t >= lo - 1e-12) & (t < hi - 1e-12)))
            if count < c.min_samples_per_bin:
                raise ValueError(f"insufficient phase samples in period {period}, bin {phase}: {count}")
            period_counts.append(count)
            for key in quantities:
                phase_values[key][phase] += integrate(t, h[key], lo, hi) / (hi - lo) / c.average_periods
        counts.append(period_counts)
    means = {key: float(np.mean(values)) for key, values in period_values.items()}
    standard_errors = {
        key: float(np.std(values, ddof=1) / math.sqrt(len(values))) for key, values in period_values.items()
    }
    if (
        any(not math.isfinite(v) for v in (*means.values(), *standard_errors.values()))
        or any(not np.isfinite(v).all() for v in phase_values.values())
        or any(not np.isfinite(v).all() for v in period_values.values())
    ):
        raise ValueError("period/phase averages or uncertainty overflowed finite physical values")
    return {
        "window": {
            "start": c.average_start,
            "end": c.average_end,
            "startup_excluded_until": c.startup_duration,
            "period_s": c.period,
            "periods": c.average_periods,
            "samples_per_bin_per_period": counts,
        },
        "means": means,
        "period_means": period_values,
        "period_standard_error": standard_errors,
        "phase_averages": {key: value.tolist() for key, value in phase_values.items()},
        "phase_centres_rad": [
            float((rotation.rest_angle_rad + math.copysign(TAU, c.omega) * (i + 0.5) / c.phase_bins) % TAU)
            for i in range(c.phase_bins)
        ],
        "histories": {key: value.tolist() for key, value in h.items()},
        "numerical_kinetic_energy_loss": numerical_kinetic_energy_loss(history, means, period_values),
    }


def numerical_kinetic_energy_loss(
    history: dict[str, np.ndarray], means: dict[str, float], period_values: dict[str, list[float]]
) -> dict[str, Any]:
    """The momentum scheme's kinetic-energy residual, kept apart from viscous dissipation."""
    definition = (
        "rho integral of U dot div(phi,U) dV minus the net outward port kinetic-energy flux; "
        "this is the discrete momentum scheme's kinetic-energy residual, not viscous dissipation"
    )
    if TRANSPORT_COLUMN not in history:
        return {
            "available": False,
            "value_w": None,
            "period_mean_w": None,
            "definition": definition,
            "reason": "the native history did not record momentum transport; numerical kinetic-energy loss is unavailable, not zero",
        }
    return {
        "available": True,
        "value_w": means[TRANSPORT_COLUMN],
        "period_mean_w": period_values[TRANSPORT_COLUMN],
        "definition": definition,
        "reason": None,
    }


def ami_evidence(log: str, times: list[float], controls: Controls) -> dict[str, Any]:
    """Require both native AMI weight ranges at every time step, not a dictionary claim."""
    records = {}
    current = None
    numeric = r"[-+0-9.eE]+"
    for line in log.splitlines():
        if match := re.fullmatch(r"Time = (\S+)\s*", line):
            current = float(match[1])
        match = re.search(
            rf"AMI: Patch (source|target) sum\(weights\) min:({numeric}) max:({numeric}) average:({numeric})", line
        )
        if match and current is not None:
            values = [number(v, "AMI weights") for v in match.groups()[1:]]
            ordering_tolerance = 1e-12
            if (
                min(values) < AMI_WEIGHT_BOUNDS[0]
                or max(values) > AMI_WEIGHT_BOUNDS[1]
                or values[0] > values[2] + ordering_tolerance
                or values[2] > values[1] + ordering_tolerance
            ):
                raise ValueError(f"AMI uncovered/poorly weighted interface at time {current}: {values}")
            records.setdefault(current, set()).add(match[1])
    if any(records.get(t) != {"source", "target"} for t in times):
        raise ValueError("missing AMI source/target interpolation evidence at a solver time")
    if not times or times[-1] < controls.end_time - 1e-10:
        raise ValueError("AMI evidence does not cover requested end_time")
    return {"times": times, "source_and_target_each_step": True, "weight_bounds": list(AMI_WEIGHT_BOUNDS)}


def pimple_evidence(log: str, times: list[float], controls: Controls) -> dict[str, Any]:
    """One `PIMPLE: converged in N iterations` per step at or below the cap; any step that stops at the cap unconverged
    refuses the run."""
    converged: dict[float, list[int]] = defaultdict(list)
    unconverged, current = [], None
    for line in log.splitlines():
        if match := re.fullmatch(r"Time = (\S+)\s*", line):
            current = float(match[1])
        elif current is None:
            continue
        elif match := re.fullmatch(r"PIMPLE: converged in (\d+) iterations\s*", line):
            converged[current].append(int(match[1]))
        elif line.startswith("PIMPLE: not converged within"):
            unconverged.append(current)
    if unconverged:
        raise ValueError(
            f"{len(unconverged)} step(s) ended unconverged at max_outer_correctors {controls.max_outer_correctors}, "
            f"first at t={unconverged[0]:.9g} s: shorten steps_per_passing's step or raise the cap"
        )
    if any(len(converged.get(t, ())) != 1 for t in times):
        raise ValueError("missing PIMPLE convergence evidence: require one converged outer loop per time step")
    iterations = [converged[t][0] for t in times]
    if max(iterations) > controls.max_outer_correctors:
        raise ValueError("PIMPLE reported more outer correctors than max_outer_correctors")
    return {
        "steps": len(times),
        "unconverged_steps": 0,
        "max_outer_correctors": controls.max_outer_correctors,
        "outer_iterations_max": max(iterations),
        "outer_iterations_mean": float(np.mean(iterations)),
        "outer_iterations_total": int(sum(iterations)),
    }


def periodic_state(reduced: dict[str, Any], tolerance: float) -> dict[str, Any]:
    """Whether the averaging window is periodic: the change of each quantity's mean between the window's halves and the
    least-squares trend of its period means across the window, both relative to the window mean."""
    window = reduced["window"]
    histories = reduced["histories"]
    t = np.asarray(histories["time"])
    middle = (window["start"] + window["end"]) / 2
    out: dict[str, Any] = {"tolerance": tolerance, "quantities": {}}
    for key in PERIODIC_QUANTITIES:
        values = np.asarray(histories[key])
        mean = reduced["means"][key]
        scale = max(abs(mean), 1e-12)
        first = integrate(t, values, window["start"], middle) / (middle - window["start"])
        second = integrate(t, values, middle, window["end"]) / (window["end"] - middle)
        period_means = reduced["period_means"][key]
        slope = float(np.polyfit(np.arange(len(period_means)), period_means, 1)[0])
        half_drift = (second - first) / scale
        trend = slope * (len(period_means) - 1) / scale
        out["quantities"][key] = {
            "mean": mean,
            "first_half_mean": first,
            "second_half_mean": second,
            "half_drift": half_drift,
            "period_means": period_means,
            "trend_per_period": slope / scale,
            "trend_across_window": trend,
            "ok": abs(half_drift) <= tolerance and abs(trend) <= tolerance,
        }
    out["ok"] = all(row["ok"] for row in out["quantities"].values())
    return out


def kept_checkpoints(controls: Controls) -> list[float]:
    """The passing policy keeps the last `checkpoints` states written every write_interval of absolute time."""
    first = steps(controls.start_time, controls.delta_t, "restart_time") // controls.write_steps + 1
    last = steps(controls.end_time, controls.delta_t, "end_time") // controls.write_steps
    indices = range(max(first, last - controls.checkpoints + 1), last + 1)
    return [i * controls.write_steps * controls.delta_t for i in indices]


def matched_history(path: Path, times: list[float], transport_requested: bool) -> dict[str, np.ndarray]:
    raw = read_history(path, record_momentum_transport=transport_requested)
    if len(raw["time"]) != len(times) or not np.allclose(raw["time"], times, rtol=1e-10, atol=1e-12):
        raise ValueError("native histories do not match every pimpleFoam solver time")
    return raw


def write_transport(root: Path, case_key: str, history_path: Path, reduced: dict[str, Any]) -> None:
    periods = reduced["period_means"]
    dump_json(root / "momentum-transport.json", {
        "case_key": case_key, "history_sha256": sha256_file(history_path), "window": reduced["window"],
        "definition": "rho integral U dot div(phi,U) dV minus net outward port kinetic-energy flux",
        "unit": "W",
        "period_mean_transport_power": periods[TRANSPORT_COLUMN],
        "numerical_kinetic_energy_loss": reduced["numerical_kinetic_energy_loss"],
        "period_mean_power_before_storage": [
            fluid + stress - wall - dissipation
            for fluid, stress, wall, dissipation in zip(
                periods["fluid_power"], periods["stress_power"], periods["wall_power"], periods["dissipation"], strict=True
            )
        ],
        "period_mean_kinetic_storage_power": periods["kinetic_storage_power"],
        "period_mean_physical_energy_balance": periods["energy_balance"],
    })


def postflight(root: Path, sim: Any, info: dict[str, Any]) -> dict[str, Any]:
    preflight(root, sim, info)
    controls, rotation = Controls(**info["controls"]), Rotation(**info["rotation"])
    library = root / "lib/libopencadSlidingHistory.so"
    if not library.is_file() or library.stat().st_size == 0 or not (root / "log.wmake").is_file():
        raise ValueError("missing compiled native history observer/library build evidence")
    log = (root / "log.pimpleFoam").read_text()
    if (
        not re.search(r"Exec\s*:\s*(?:\S*/)?pimpleFoam\b", log)
        or not re.search(r"^End\s*$", log, re.MULTILINE)
        or "FOAM FATAL" in log
        or "Selecting dynamicFvMesh dynamicMotionSolverFvMesh" not in log
    ):
        raise ValueError("missing successful pimpleFoam/dynamic mesh solver evidence")
    times = [float(v) for v in re.findall(r"^Time = (\S+)\s*$", log, re.MULTILINE)]
    if not times or any(not math.isfinite(v) for v in times) or np.any(np.diff(times) <= 0):
        raise ValueError("invalid solver time evidence")
    if times[0] <= controls.start_time or not math.isclose(times[-1], controls.end_time, rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError("solver times do not cover requested absolute start/end time")
    increments = np.diff([controls.start_time, *times])
    maximum_dt = float(increments.max())
    if maximum_dt > controls.solver_delta_t * (1 + 1e-6):
        raise ValueError("solver exceeded requested maximum delta_t")
    if controls.fixed and float(increments.min()) < controls.delta_t * (1 - 1e-6):
        raise ValueError("the passing policy's step is fixed; the solver shortened it")
    limit = math.inf if controls.max_co is None else controls.max_co * (1 + 1e-6)
    cfl = [
        number(v, "Courant number", nonnegative=True)
        for v in re.findall(r"^Courant Number mean: \S+ max: (\S+)", log, re.MULTILINE)
    ]
    if len(cfl) < len(times) or max(cfl) > limit:
        raise ValueError("missing or excessive max CFL evidence")
    mesh_cfl = [
        number(v, "mesh Courant number", nonnegative=True)
        for v in re.findall(r"^Mesh Courant Number mean: \S+ max: (\S+)", log, re.MULTILINE)
    ]
    if len(mesh_cfl) != len(times) or max(mesh_cfl) > limit:
        raise ValueError("missing or excessive mesh CFL evidence: require one mesh Courant number per time step")
    pimple = pimple_evidence(log, times, controls) if controls.fixed else None
    history_path = root / "postProcessing/sliding/history.csv"
    transport_requested = info.get("record_momentum_transport", False)
    if transport_requested:
        (root / "momentum-transport.json").unlink(missing_ok=True)
    try:
        ami = ami_evidence(log, times, controls)
    except ValueError:
        if transport_requested:
            # The signed native work is still measurable on a refused interface.
            # An absent or incomplete optional stream must preserve the original AMI refusal.
            with suppress(OSError, ValueError, csv.Error):
                raw = matched_history(history_path, times, True)
                reduced = reduce_history(raw, controls, rotation, info["physical"])
                write_transport(root, info["case_key"], history_path, reduced)
        raise
    final_check = (root / "log.checkMesh.post").read_text()
    if "Mesh OK." not in final_check or re.search(r"Failed\s+\d+\s+mesh checks|FOAM FATAL", final_check):
        raise ValueError("postflight checkMesh did not pass")
    mesh = Mesh.read(root / "constant/polyMesh")
    moving = mesh.moving_points(info["cell_zone"])
    states, error, changed = [], 0.0, False
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        try:
            time = float(directory.name)
        except ValueError:
            continue
        if not controls.start_time < time <= controls.end_time + 1e-12:
            continue
        actual = points(directory / "polyMesh/points")
        expected = rotate_points(mesh.points, rotation, controls.omega * time, moving)
        if actual.shape != expected.shape:
            raise ValueError("actual moving mesh changed topology unexpectedly")
        deviation = float(np.linalg.norm(actual - expected, axis=1).max())
        error = max(error, deviation)
        changed |= bool(np.linalg.norm(actual - mesh.points, axis=1).max() > 1e-8)
        if deviation > 1e-9:
            raise ValueError(f"actual mesh motion disagrees with exact joint rotation at {time}: {deviation:g} m")
        states.append(
            {
                "time": time,
                "time_name": directory.name,
                **phase_at(rotation, controls, time),
                "files": state_files(root, directory.name),
            }
        )
    states.sort(key=lambda row: row["time"])
    write_times = [controls.start_time, *[state["time"] for state in states]]
    raw = matched_history(history_path, times, transport_requested)
    step_motion = float(raw["motion_error"].max())
    stator_motion = float(raw["stator_motion"].max())
    if step_motion > MOTION_TOLERANCE_M or stator_motion > MOTION_TOLERANCE_M:
        raise ValueError(
            f"per-step mesh motion disagrees with the exact joint rotation: rotor {step_motion:g} m, "
            f"stator {stator_motion:g} m"
        )
    if controls.fixed:
        # checkpoints may fall on whole revolutions; the per-step check at every other angle proves the rotor turned
        changed |= bool(np.any(np.abs(np.sin(controls.omega * raw["time"] / 2)) > 1e-6))
        kept = kept_checkpoints(controls)
        cadence = len(states) == len(kept) and np.allclose(write_times[1:], kept, rtol=0, atol=1e-6 * controls.delta_t)
    else:
        cadence = bool(states) and np.diff(write_times).max() <= controls.write_interval * (1 + 1e-6)
    if not states or not changed or write_times[-1] < controls.end_time - 1e-10 or not cadence:
        raise ValueError("actual mesh motion/checkpoint cadence evidence is absent, stationary or aliased")
    reduced = reduce_history(raw, controls, rotation, info["physical"])
    reduced["numerical_kinetic_energy_loss"]["momentum_scheme"] = str(
        sim.settings.get("momentum_scheme", "linearUpwind")
    )
    if transport_requested:
        write_transport(root, info["case_key"], history_path, reduced)
    window = (raw["time"] >= controls.average_start) & (raw["time"] <= controls.average_end)
    if raw["wall_error"][window].max() > max(0.01, abs(controls.omega) * controls.solver_delta_t):
        raise ValueError("rotating/stationary wall velocity evidence disagrees with mesh rotation")
    periodic = periodic_state(
        reduced, number(sim.settings.get("periodic_tolerance", PERIODIC_TOLERANCE), "periodic_tolerance")
    )
    means = reduced["means"]
    mass_scale = max(abs(means["mass_in"]), abs(means["mass_out"]), 1e-12)
    energy_scale = max(abs(means["fluid_power"]), abs(means["wall_power"]), abs(means["dissipation"]), 1e-12)
    # Absolute per-period defects prevent opposite-sign errors cancelling across periods.
    mass_defect = max(abs(v) for v in reduced["period_means"]["mass_defect"]) / mass_scale
    mass_absolute_defect = max(abs(v) for v in reduced["period_means"]["mass_defect"])
    mass_relative_tolerance = number(
        sim.settings.get("mass_balance_tolerance", 0.02), "mass_balance_tolerance", positive=True
    )
    mass_absolute_tolerance = number(
        sim.settings.get("mass_balance_absolute_kg_s", 1e-9), "mass_balance_absolute_kg_s", positive=True
    )
    energy_defect = max(abs(v) for v in reduced["period_means"]["energy_balance"]) / energy_scale
    energy_absolute_defect = max(abs(v) for v in reduced["period_means"]["energy_balance"])
    energy_relative_tolerance = number(
        sim.settings.get("energy_balance_tolerance", 0.05), "energy_balance_tolerance", positive=True
    )
    energy_absolute_tolerance = number(
        sim.settings.get("energy_balance_absolute_w", 1e-6), "energy_balance_absolute_w", positive=True
    )
    conservation = {
        "mass_balance": {
            "value": mass_defect,
            "tolerance": mass_relative_tolerance,
            "absolute_value_kg_s": mass_absolute_defect,
            "absolute_tolerance_kg_s": mass_absolute_tolerance,
            "ok": mass_absolute_defect <= max(mass_absolute_tolerance, mass_relative_tolerance * mass_scale),
        },
        "mechanical_energy_balance": {
            "value": energy_defect,
            "tolerance": energy_relative_tolerance,
            "absolute_value_w": energy_absolute_defect,
            "absolute_tolerance_w": energy_absolute_tolerance,
        },
    }
    conservation["mechanical_energy_balance"]["ok"] = energy_absolute_defect <= max(
        energy_absolute_tolerance, energy_relative_tolerance * energy_scale
    )
    failures = []
    if not all(check["ok"] for check in conservation.values()):
        failures.append(f"transient conservation checks failed: {conservation}")
    if not periodic["ok"]:
        failures.append(
            "the averaging window has not reached a periodic state: "
            + ", ".join(
                f"{key} half drift {row['half_drift']:+.3%}, trend {row['trend_across_window']:+.3%}"
                for key, row in periodic["quantities"].items()
            )
            + f" (tolerance {periodic['tolerance']:.2%}); extend startup or end_time"
        )
    if failures:
        dump_json(
            root / "transient-refusal.json",
            {
                "status": "failed",
                "reasons": failures,
                "case_key": info["case_key"],
                "conservation": conservation,
                "periodic": periodic,
                "pimple": pimple,
                "window": reduced["window"],
                "means": reduced["means"],
                "period_means": reduced["period_means"],
            },
        )
        raise ValueError("; ".join(failures))
    constant = {p.relative_to(root).as_posix(): sha256_file(p) for p in (root / "constant").rglob("*") if p.is_file()}
    dump_json(
        root / "phase-state.json",
        {
            "solver": "openfoam_sliding",
            "identity": info["identity"],
            "case_key": info["case_key"],
            "cell_zone": info["cell_zone"],
            "constant_files": constant,
            "initialization": info["initialization"],
            "decomposition": info.get("decomposition"),
            "states": states,
        },
    )
    clock = re.findall(r"^ExecutionTime = (\S+) s\s+ClockTime = (\S+) s", log, re.MULTILINE)
    history_files = {
        "postProcessing/sliding/history.csv": sha256_file(root / "postProcessing/sliding/history.csv"),
        "log.pimpleFoam": sha256_file(root / "log.pimpleFoam"),
        "lib/libopencadSlidingHistory.so": sha256_file(library),
        "log.wmake": sha256_file(root / "log.wmake"),
    }
    result = {
        "status": "ok",
        "qualified": False,
        "qualification": "native run evidence only; no benchmark validation inherited",
        "case_key": info["case_key"],
        "identity": info["identity"],
        "controls": info["controls"],
        "restart": info["restart"],
        "pressure_reference_pa": info["physical"]["reservoirPressure"],
        "operators": {
            "pressure": "area-averaged gauge Pa relative to pressure_reference_pa",
            "torque": "fluid-on-rotor N m projected on the declared joint axis",
            "energy": "signed outward mechanical energy flux W; storage J; effective viscous dissipation W",
            "numerical_kinetic_energy_loss": "momentum-scheme kinetic-energy residual W, separate from viscous dissipation",
            "phase": "declared joint rest angle plus omega times absolute solver time, radians",
        },
        "cells": mesh_cells(mesh),
        "mesh_ok": True,
        "initialization": info["initialization"],
        "processes": info.get("processes", 1),
        "evidence": {
            "ami": ami,
            "motion_max_error_m": max(error, step_motion),
            "state_motion_max_error_m": error,
            "step_motion_max_error_m": step_motion,
            "stator_motion_max_m": stator_motion,
            "state_times": write_times[1:],
            "max_co": max(cfl),
            "max_mesh_co": max(mesh_cfl),
            "max_delta_t": maximum_dt,
            "pimple": pimple,
            "solver_clock_s": float(clock[-1][1]) if clock else None,
            "raw_files": history_files,
            "phase_manifest_sha256": sha256_file(root / "phase-state.json"),
        },
        "conservation": conservation,
        "periodic": periodic,
        "momentum_scheme": str(sim.settings.get("momentum_scheme", "linearUpwind")),
        **reduced,
    }
    dump_json(root / "transient-reduction.json", result)
    return result


def temporal_study(
    runs: list[dict[str, Any]], quantity: str, controls: list[Controls], tolerance: float
) -> dict[str, Any]:
    """Compare dt at longest window, then window length at finest dt; retain provenance."""

    def limit(c: Controls) -> float:
        return math.inf if c.max_co is None else c.max_co * (1 + 1e-6)

    expected = {(c.delta_t, c.average_periods) for c in controls}
    actual = {(r["controls"]["delta_t"], r["controls"]["average_periods"]): r for r in runs}
    why = []
    if set(actual) != expected or len(actual) != len(runs) or any(r["status"] != "ok" for r in runs):
        why.append("temporal study is missing, duplicate or failed runs")
    if len({r["case_key"] for r in runs}) != len(runs):
        why.append("temporal study reuses a case instead of independently executing its controls")
    requested = {(c.delta_t, c.average_periods): c for c in controls}
    for key, row in actual.items():
        c = requested.get(key)
        if c is None or digest(row["controls"]) != digest(asdict(c)):
            why.append("executed temporal controls differ from the requested study")
            continue
        if not math.isclose(row["window"]["start"], c.average_start, abs_tol=1e-12) or not math.isclose(
            row["window"]["end"], c.average_end, abs_tol=1e-12
        ):
            why.append("temporal averaging windows differ from the requested study")
        evidence = row.get("evidence", {})
        if not all(
            k in evidence
            for k in (
                "ami",
                "motion_max_error_m",
                "phase_manifest_sha256",
                "raw_files",
                "max_delta_t",
                "max_co",
                "max_mesh_co",
            )
        ):
            why.append("temporal run is missing required AMI/motion/phase/history/time-step/CFL evidence")
        elif (
            evidence["ami"].get("source_and_target_each_step") is not True
            or not evidence["phase_manifest_sha256"]
            or not evidence["raw_files"]
            or not 0 <= number(evidence["motion_max_error_m"], "motion error") <= 1e-9
            or not 0 < number(evidence["max_delta_t"], "executed delta_t") <= c.solver_delta_t * (1 + 1e-6)
            or not 0 <= number(evidence["max_co"], "fluid CFL") <= limit(c)
            or not 0 <= number(evidence["max_mesh_co"], "mesh CFL") <= limit(c)
            or (c.fixed and (evidence.get("pimple") or {}).get("unconverged_steps") != 0)
        ):
            why.append("temporal run AMI/motion/phase/history/time-step/CFL evidence failed")
    if len({r["identity"] for r in runs}) != 1 or len({digest(r.get("restart")) for r in runs}) != 1:
        why.append("temporal runs do not share geometry/physics/reference phase and restart state")
    steps = sorted({c.delta_t for c in controls}, reverse=True)
    periods = sorted({c.average_periods for c in controls})
    if len(steps) < 3 or len(periods) < 2:
        why.append("need at least three time steps and two averaging-period counts")
    rows = [
        {
            "case_key": r["case_key"],
            "identity": r["identity"],
            "controls": r["controls"],
            "restart": r.get("restart"),
            "window": r["window"],
            "value": r["means"][quantity],
            "evidence": r["evidence"],
            "execution": r.get("execution"),
        }
        for r in runs
    ]
    u_time = u_period = None
    if not why:
        from opencad.sim import gci

        measured_steps = [actual[dt, periods[-1]]["evidence"]["max_delta_t"] for dt in steps]
        if any(a <= b * (1 + 1e-6) for a, b in pairwise(measured_steps)):
            why.append("executed time steps do not form a distinct decreasing ladder")
        values = [actual[dt, periods[-1]]["means"][quantity] for dt in steps]
        order = 2.0 if all(c.fixed for c in controls) else 1.0
        g = gci(values, [a / b for a, b in pairwise(measured_steps)], formal_order=order)
        if g["convergence"] not in ("monotone", "converged") or g["gci"] is None:
            why.append("time-step ladder does not converge")
        else:
            u_time = g["gci"] * (abs(values[-1]) or 1.0)
        last = actual[steps[-1], periods[-1]]
        previous = actual[steps[-1], periods[-2]]
        u_period = abs(last["means"][quantity] - previous["means"][quantity])
        # Independent period-to-period variability must also settle, even if two
        # cumulative windows happen to have the same mean.
        period_values = last["period_means"][quantity]
        u_period = max(u_period, float(np.std(period_values, ddof=1)))
        scale = abs(values[-1]) or 1.0
        if u_time is not None and math.hypot(u_time, u_period) > tolerance * scale:
            why.append("time-step/period uncertainty exceeds tolerance")
    return {
        "resolved": not why,
        "unresolved_because": why,
        "runs": rows,
        "u_time_step": u_time,
        "u_period": u_period,
        "tolerance": tolerance,
    }


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any], *, dry_root: Path | None = None) -> dict[str, Any]:
    """Assembly/CLI adapter; all preparation precedes execution and failed evidence emits no prediction."""
    runs, prepared = [], []
    try:
        validate_settings(sim)
        for observable in obs:
            validate_observable(observable)
        _, joint = resolve_rotation(sim, geom)
        selected_cases = sim.cases or [None]
        if any(c not in cases for c in sim.cases):
            raise ValueError("declared operating case is missing")
        if len(selected_cases) > 1 and any(o.case is None for o in obs):
            raise ValueError("transient observables need an explicit case when running multiple cases")
        levels = sim.levels()
        if not levels:
            raise ValueError("at least one native mesh level is required")
        if len(levels) > 1 and "{level}" not in str(sim.settings["sliding_mesh"]):
            raise ValueError("mesh ladder requires sliding_mesh path containing {level}, one native mesh per level")
        for cid in selected_cases:
            case = cases[cid] if cid else None
            omega = angular_speed(sim, case, joint)
            base = Controls.from_settings(sim.settings, omega)
            controls = temporal_controls(base, sim.settings)
            hashes = set()
            for level in levels:
                if level.regions or level.iterations:
                    raise ValueError("sliding-mesh levels cannot use steady iterations or generated refinement regions")
                mesh_dir = Path(str(sim.settings["sliding_mesh"]).format(level=level.label))
                if not mesh_dir.is_absolute():
                    mesh_dir = geom.actx.design_dir / mesh_dir
                mesh_hash = digest({name: sha256_file(mesh_dir / name) for name in MESH_FILES})
                if mesh_hash in hashes:
                    raise ValueError("mesh refinement levels reuse the same native mesh")
                hashes.add(mesh_hash)
                for control in controls:
                    # Unique attempt directories preserve interrupted states. Reuse is
                    # intentionally explicit via restart_case/time, never latestTime.
                    label = f"{cid or 'case'}-level-{level.label}-dt-{control.delta_t:.12g}-periods-{control.average_periods}"
                    parent = dry_root / sim.id if dry_root else geom.work_dir(sim.id)
                    destination = parent / label
                    attempt = 1
                    while destination.exists():
                        destination = parent / f"{label}-attempt-{attempt}"
                        attempt += 1
                    record = machine_record_path(sim, mesh_dir, level.label)
                    if not record.is_absolute():
                        record = geom.actx.design_dir / record
                    info = write_case(destination, sim, geom, case, mesh_dir, control, record)
                    prepared.append((destination, info, cid, level, controls))
        if dry_root:
            return {
                "status": "prepared",
                "qualified": False,
                "observables": {},
                "runs": [
                    {
                        "case": cid,
                        "label": lv.label,
                        "controls": info["controls"],
                        "case_key": info["case_key"],
                        "restart": info["restart"],
                        "reuse": None,
                    }
                    for _, info, cid, lv, _ in prepared
                ],
            }
        remote_spec = str(sim.settings.get("remote") or os.environ.get("OPENCAD_REMOTE") or "")
        rt = None if remote_spec else runtime.detect()
        if not remote_spec and (rt is None or not runtime.has_image(IMAGE, rt)):
            return unavailable(
                "no usable OpenFOAM v2412 runtime/image; no real pimpleFoam transient ran",
                qualified=False,
                runs=[],
                prepared_cases=[str(p[0]) for p in prepared],
            )
        timeout = number(sim.settings.get("timeout_s", 3600), "timeout_s", positive=True)
        for directory, info, cid, level, _ in prepared:
            processes = info["processes"]
            options = {
                "timeout": timeout,
                "processes": processes,
                "memory": sim.settings.get("memory") if remote_spec else container_memory(sim.settings, info["cells"]),
                "remote_spec": remote_spec,
            }
            restart_time = info["restart"]["time_name"] if info["restart"] else None
            pre = execute(directory, pre_script(processes, restart_time), "Allpre", **options)
            if pre["code"] != 0:
                raise ValueError(f"transient mesh preflight command failed: {directory}")
            preflight(directory, sim, info)
            if processes > 1:
                info["decomposition"] = parallel_preflight(directory, processes, restart_time)
                dump_json(directory / "decomposition.json", info["decomposition"])
            result = execute(directory, solve_script(processes), "Allsolve", **options)
            result = {**result, "preflight": pre, "processes": processes, "memory": options["memory"]}
            dump_json(directory / "execution.json", result)
            if result["code"] != 0:
                raise ValueError(f"pimpleFoam/postflight command failed: {directory}")
            reduced = postflight(directory, sim, info)
            visual_time = max(reduced["evidence"]["state_times"])
            runs.append(
                {
                    **reduced,
                    "case": cid,
                    "label": level.label,
                    "factor": level.factor,
                    "regions": {},
                    "directory": str(directory),
                    "case_dir": str(directory),
                    "rho": info["physical"]["fluidDensity"],
                    "omega": info["controls"]["omega"],
                    "rotor_axis": info["rotation"]["axis"],
                    "rotor_origin_m": info["rotation"]["origin_m"],
                    "patches": info["patches"],
                    "mesh_key": info["identity"],
                    "solve_key": reduced["case_key"],
                    "converged": None,
                    "stop_reason": "completed transient averaging window",
                    "visualization_time_s": visual_time,
                    "visualization_displacement_rad": info["controls"]["omega"] * visual_time,
                    "visualization_phase_rad": (
                        info["rotation"]["rest_angle_rad"] + info["controls"]["omega"] * visual_time
                    )
                    % TAU,
                    "execution": result,
                }
            )
        predictions, studies, temporal = {}, {}, {}
        tolerance = float(sim.settings.get("refinement_tolerance", 0.05))
        for observable in obs:
            rows = []
            for level in levels:
                matching = [r for r in runs if r["case"] == observable.case and r["label"] == level.label]
                if observable.case is None and len(selected_cases) == 1:
                    matching = [r for r in runs if r["label"] == level.label]
                if not matching or observable.quantity not in matching[-1]["means"]:
                    raise ValueError(f"unsupported or missing transient observable {observable.quantity!r}")
                controls = next(
                    cs for _, _, cid, lv, cs in prepared if lv.label == level.label and cid == matching[-1]["case"]
                )
                ts = temporal_study(
                    matching, observable.quantity, controls, float(sim.settings.get("temporal_tolerance", 0.05))
                )
                temporal[f"{observable.id}:{level.label}"] = ts
                finest = matching[-1]
                value = finest["means"][observable.quantity]
                rows.append(
                    {
                        "value": value,
                        "factor": level.factor,
                        "regions": {},
                        "label": level.label,
                        "cells": finest["cells"],
                        "last": value,
                        "drift": 0.0,
                        "u_iteration": finest["period_standard_error"][observable.quantity],
                    }
                )
            st = study(rows, expected=len(levels), tolerance=tolerance)
            tstudies = [temporal[f"{observable.id}:{lv.label}"] for lv in levels]
            if not all(ts["resolved"] for ts in tstudies):
                st["resolved"] = False
                st["unresolved_because"].append("time-step and period convergence not established at every mesh level")
            if all(ts["u_time_step"] is not None and ts["u_period"] is not None for ts in tstudies):
                st["u_numerical"] = math.sqrt(
                    sum(
                        v * v
                        for v in (st.get("u_numerical") or 0, tstudies[-1]["u_time_step"], tstudies[-1]["u_period"])
                    )
                )
                if st["u_numerical"] > tolerance * (abs(rows[-1]["value"]) or 1.0):
                    st["resolved"] = False
                    st["unresolved_because"].append("combined spatial/temporal uncertainty exceeds tolerance")
            studies[observable.id] = st
            predictions[observable.id] = predict(rows, st, observable.unit, observable.case)
        conservation = {
            f"{i}:{name}": value for i, row in enumerate(runs) for name, value in row["conservation"].items()
        }
        return {
            "status": "ok",
            "qualified": False,
            "solver": {"name": "openfoam_sliding", "application": "pimpleFoam", "image": IMAGE},
            "model": "transient incompressible full-annulus sliding mesh",
            "observables": predictions,
            "runs": runs,
            "temporal_studies": temporal,
            "conservation": conservation,
            "refinement": refinement(studies, tolerance),
            "assumptions": [
                "constant density/speed; mechanical energy only; temperature is not solved",
                "native ASCII disconnected interface meshes; one revolute axis; "
                + ", ".join(sorted({f"{r['processes']} process(es)" for r in runs})),
                "no scored validation envelope coverage inherited from steady OpenFOAM",
            ],
        }
    except (ValueError, KeyError, OSError, TypeError, RuntimeError, OverflowError) as exc:
        return failed(
            str(exc),
            solver={"name": "openfoam_sliding"},
            qualified=False,
            runs=runs,
            errors=[str(exc)],
            prepared_cases=[str(p[0]) for p in prepared],
        )
