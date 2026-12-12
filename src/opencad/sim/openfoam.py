"""OpenFOAM adapter (ESI OpenFOAM v2412 with cfMesh: `IMAGE`, the stock `opencfd/openfoam-default:2412` plus cfMesh built from
docker/cfd-worker/cfmesh.Dockerfile, arm64, in the container runtime; the Azure worker image carries the same cfMesh): steady
incompressible MRF with simpleFoam and k-omega SST on the fluid body the assembly source builds.

Case from the domains stage: the fluid's labelled patch STL (metres) meshed by cfMesh's cartesianMesh (opencad.sim.openfoam_cfmesh),
or a blade-row domain meshed natively by OpenGrid; the rotor's MRF cell zone is a cylinder about its joint axis just past the blade tips. Patches by boundary
role: inlet (flowRateInletVelocity from the case flow), outlet (p = 0), rotating_wall (rotating with the zone), wall (noSlip).
Function objects give patch-averaged pressures, mass flows, rotor torque and point probes every 10 iterations; each observable is
the mean of its last TAIL of iterations (u_iteration its spread), and the refinement ladder's levels give the grid-convergence
index (opencad.sim.study). Named regions (a rotor's tip annulus, a cylinder, a box) refine further. Inputs: fluidDensity, fluidViscosity (dynamic); the case values named by
settings.flow_key (L/min), settings.speed_key (rpm, else the rotor's drive) and settings.turbulence_key (inlet turbulence intensity,
%; default key inletTurbulencePct, else settings.inlet_turbulence_pct). `boundary_mode: ambient_open` gives both ports
equal-reservoir total-pressure/pressure-inlet-outlet-velocity conditions; `reservoir_backpressure` uses the case value named by
`pressure_key` (default `pressureDropPa`) as inlet-total minus outlet-static pressure, or, with `pressure_outlet_mode: total`,
inlet-total minus outlet-total: the outlet is then a reservoir too (total pressure 0 where flow enters), so a reversed flow enters
from a reservoir on either side instead of through a fixed static pressure; the interior's initial pressure lies
initial_pressure_fraction (default 0) of the way from the downstream reservoir to the upstream one, so a reversed fixture starts
as the forward one does. Neither pressure-driven mode imposes flow.
`machine_mode: fan|turbine` selects drive-work versus extracted-work signs, and `rotation_joint` may name a rotating ancestor when
the physical rotor is attached to it by rigid joints."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from opencad.io import dump_json, load_json
from opencad.sim import FORMAL_ORDER, TAIL, failed, predict, refinement, runtime, study, tail, unavailable

DOC = """`openfoam` — physics cfd_steady (steady MRF simpleFoam, k-omega SST): bodies [fluid, rotor] (the derived fluid body and the rotating
part); inputs fluidDensity (kg/m3), fluidViscosity (Pa s, dynamic); settings boundary_mode
(prescribed_flow | ambient_open | reservoir_backpressure), machine_mode (fan | turbine), pressure_key (Pa), pressure_outlet_mode
(static | total: reservoir_backpressure's outlet), flow_key and speed_key
(operating-case value names in L/min and rpm), turbulence_key (the case value with the inlet turbulence intensity in %, default inletTurbulencePct; inlet_turbulence_pct when the
case has none, default 5), inlet_diameter_mm, cell_mm (interior cell size at level 1.0), surface_level (wall refinement levels below it,
default 1; level_<patch> overrides a patch, rotating walls keep one more maximum level), layers (prism layers on walls, default 0),
iterations (maximum), min_iterations (default 300), non_orthogonal_correctors (1), processes, timeout_s (per run); boundaries on the
fluid body by role inlet, outlet, rotating_wall, wall.
Meshing and solving have separate input keys. Changing ranks or iteration limits keeps completed work; matching partial solves resume
binary checkpoints every 250 iterations (two retained). The solve key leaves out sampling-only function objects (probes, patch
averages, the total-pressure field; not the forces object the stop controls read), so a changed sampling resumes a level from its last checkpoint; a history restarts
where its function object's header changes. Parallel cases mesh and rebalance on all ranks, then reconstruct the root mesh
and latest fields. A native runTimeControl ends the solve when pressure rise and axial rotor torque change by less than 1e-3 between
adjacent 100-iteration averages, after min_iterations. A small generated function-object library supplies these relative scalar changes.
Rotor cases first run a separate smoke case: smoke_factor times cell_mm (default 2; on OpenGrid blade-row domains the ladder's
coarsest level), no refinement regions, smoke_iterations (150).
It checks all rotating-wall triangles against the MRF-cylinder union before meshing (a rotating surface of revolution outside
it, a disc face or a drum, is a correct rotating-wall velocity boundary and is only counted), then smoke_mass_balance (0.02), rotating wall
velocity error (<5%), positive driving torque and positive mass-averaged total-pressure rise across every attached blade row. The
assertions and measurements are recorded; a failure prevents the ladder. settings.smoke: false disables it. The smoke is reused but
never contributes a ladder level. settings.remote or OPENCAD_REMOTE selects a remote spec: smoke runs alone, then all needed ladder
levels are submitted together (one host per level); the host memory cap applies only to local runs.
Refinement: `refinement` is the mesh ladder coarse to fine and the last level is the prediction; state three levels (e.g. [1.0, 0.7, 0.5])
for a grid-convergence index, two give only a conservative (Fs 3) estimate and one none. A level is a size factor or {factor, regions:
{<region>: n}, iterations}: `regions` (on the simulation: {name, shape: rotor_tip | cylinder | box, ...}) refines a zone n levels past the
finest surface cells, e.g. a tip gap. An optional cylinder/box surface_level sets its absolute inside level relative to cell_mm instead
of adding n to the finest surface level. Each step refines everywhere or only inside regions; a prediction is resolved only when its finest
steps refine everywhere with GCI <= settings.refinement_tolerance (0.05). Values are the mean of the last 20 % of the iterations.
Quantities: pressure_rise and pressure_drop (Pa, patch static), total_pressure_drop (Pa), volume_flow (m3/s), mass_flow (kg/s), fluid_moment,
drive_torque, extracted_torque (N m), shaft_power, extracted_power and fluid_power (W). `torque` is the fan drive torque in fan mode
and fluid-on-rotor extracted torque in turbine mode. `fluid_power` is the signed drop/gain in patch-integrated total-pressure
transport, `pressure_power_proxy` is Q times the total-pressure drop, and `turbine_efficiency` is extracted_power/fluid_power when resolved.
Also velocity_magnitude, velocity_x|y|z and
pressure at observable.location; with `averaging: circumferential` the probes also sample ring_points (default 72) points
spaced uniformly on the circle through the location about the rotation axis, and the series is their per-sample mean (a point
outside the fluid is an error naming it). An observable with `of: [a, b]` is the per-sample difference a - b. A series that
starts after its run began (sampling changed at a restart) is averaged over the run's tail window when it holds that window and
the one before it, else over the last half of its samples split into tail and trend windows.
Blade rows: `blade_rows` (the bodies whose blades the domain holds, upstream to downstream, comma-separated) selects OpenGrid
and refuses a `mesher` setting. Every other domain is meshed by the general mesher, cfMesh cartesianMesh, from the labelled fluid
STL (interior cell_mm, surface_level / level_<patch> wall sizes, rotating walls one level finer, refinement regions as object
refinements, `layers` on the walls, feature_angle_deg (45) and mesh_threads (16); see opencad.sim.openfoam_cfmesh); `mesher`
may only name it (`cfmesh`), and the retired snappyHexMesh route's settings are refused. OpenGrid meshes the full annulus about the
rotation joint's axis as one region with the rotating row's `rotor` cell zone and a disconnected `cyclicAMI noOrdering` pair at every
row-to-row station, written natively to constant/polyMesh with a MeshProvenance (provenance.json: every polyMesh file's SHA-256 and
OpenGrid's perf); nothing rewrites that mesh and stock checkMesh reads it once per mesh key (the machine spec and OpenGrid's build). A
machine off +z through the origin is read and meshed in OpenGrid's frame and placed back on its axis before anything checks the mesh.
Settings: stations_mm (one more axial station than rows), hub_mm and shroud_mm (the endwalls as [z0, r0, z1, r1, ...] mm; the axial
coordinate is the assembly point's component along the axis), a row's
row_<body>_count|chord|thickness (a number or an assembly parameter name; a flat-bladed row is plate/1, measured on the placed STEP
and held to its statements), row_<body>_shroud (the bodies bounding a cambered row, which goes through the geometry intake),
row_<body>_outlet_break_columns (default: on when an endwall slope break lies between the row's trailing edge and its outlet station),
wall_um, hmax_mm, max_tangential_mm (along-blade spacing, defaults to hmax_mm), le_mm, inlet_mm, growth, first_layer_margin
(1.25), span_hmax_mm, opengrid_max_cells, opengrid_wall_s. A level's
factor scales OpenGrid's spacing (refinement factor 1/factor); refinement regions and cell_mm do not apply. An OpenGrid mesh is
wall-resolved: after the solve, `simpleFoam -postProcess -dict system/yPlusDict -latestTime` writes y+ per wall patch (face mean,
maximum and area mean) to log.yPlus, outside the solve key, and yplus_area_max / yplus_peak_max hold every ladder level to it."""

# the local image: cfMesh (integration-cfmesh @3ff85555) on the stock OpenFOAM v2412 image, built for arm64 with
#   container build --platform linux/arm64 -f docker/cfd-worker/cfmesh.Dockerfile \
#     --build-arg BASE_IMAGE=docker.io/opencfd/openfoam-default@sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50 \
#     -t opencad/openfoam-cfmesh:2412-cfmesh3ff8555 <directory holding the Dockerfile>
IMAGE = "opencad/openfoam-cfmesh:2412-cfmesh3ff8555"
BASHRC = "/usr/lib/openfoam/openfoam2412/etc/bashrc"
MM = 1e-3
MEMORY_CAP_GB = float(
    os.environ.get("OPENCAD_CFD_MEMORY_CAP_GB", "40.0")
)  # this host's container budget; 0 runs nothing new here
TURBULENCE_PCT = 5.0
RING_POINTS = 72  # 12 per blade pitch of a six-bladed row: a tap ring is dominated by m <= 12
# function objects that only read the solution; the solve key leaves them out. opencadObservables feeds the stop controls
# and reads the `torque` forces object's moments, so both stay keyed.
SAMPLING_TYPES = (
    "probes",
    "patchProbes",
    "surfaceFieldValue",
    "volFieldValue",
    "yPlus",
    "pressure",
    "sets",
    "surfaces",
)
SOLVE_KEY_FORM = 2
HEADER = "FoamFile {{ version 2.0; format ascii; class {cls}; object {obj}; }}\n"


def solver_processes(settings: dict[str, Any], local_default: int) -> Any:
    """Resolve the Azure allocation or the local value for the solver's own input validator."""
    if settings.get("remote") or os.environ.get("OPENCAD_REMOTE"):
        from opencad.sim.remote import AZURE_CORES

        return AZURE_CORES
    return settings.get("processes", local_default)


def _v(sim: Any, key: str, default: float | None = None) -> float:
    if key in sim.inputs:
        return float(sim.inputs[key].value)
    if default is None:
        raise KeyError(f"simulation {sim.id}: input {key!r} is missing")
    return default


def _vec(v: Any) -> str:
    return "(" + " ".join(f"{float(x):.9g}" for x in v) + ")"


def _boundary_mode(sim: Any) -> str:
    mode = str(sim.settings.get("boundary_mode", "prescribed_flow"))
    if mode not in ("prescribed_flow", "ambient_open", "reservoir_backpressure"):
        raise ValueError(f"simulation {sim.id}: unsupported OpenFOAM boundary_mode {mode!r}")
    return mode


def _machine_mode(sim: Any) -> str:
    mode = str(sim.settings.get("machine_mode", "fan"))
    if mode not in ("fan", "turbine"):
        raise ValueError(f"simulation {sim.id}: unsupported OpenFOAM machine_mode {mode!r}")
    return mode


def _pressure_drop_pa(sim: Any, case: Any) -> float:
    """Inlet total minus outlet static pressure for a reservoir-backpressure case, Pa; signed for reversible fixtures."""
    if _boundary_mode(sim) != "reservoir_backpressure":
        return 0.0
    key = str(sim.settings.get("pressure_key", "pressureDropPa"))
    if case is not None and key in case.values:
        value = float(case.values[key])
    elif key in sim.inputs:
        value = _v(sim, key)
    else:
        raise KeyError(f"simulation {sim.id}: reservoir_backpressure needs case value or input {key!r}")
    if not math.isfinite(value):
        raise ValueError(f"simulation {sim.id}: pressure drop is not finite")
    return value


def _rotation_joint(sim: Any, geom: Any, rotor: str | None) -> Any:
    if rotor is None:
        return None
    name = sim.settings.get("rotation_joint")
    if not name:
        return geom.joint_of(rotor)
    from opencad.assembly.joints import chain

    joints = {j.name: j for j in chain(geom.contract, rotor)}
    if name not in joints:
        raise ValueError(f"simulation {sim.id}: rotation_joint {name!r} is not an ancestor of rotor {rotor!r}")
    joint = joints[name]
    if not joint.rotates:
        raise ValueError(f"simulation {sim.id}: rotation_joint {name!r} does not rotate")
    return joint


def _write(path: Path, cls: str, obj: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER.format(cls=cls, obj=obj) + body.strip() + "\n", encoding="utf-8")


def _acceptance_key(sim: Any) -> str:
    import hashlib
    import json

    names = (
        "require_mesh_ok",
        "smoke_mass_balance",
        "smoke_mass_balance_absolute_m3_s",
        "mass_balance_tolerance",
        "refinement_tolerance",
        "pressure_drift_abs_pa",
        "flow_drift_abs_m3_s",
        "torque_drift_abs_nm",
        "yplus_area_max",
        "yplus_peak_max",
    )
    payload = {name: sim.settings.get(name) for name in names}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def scaled_stl(src: Path, dest: Path, scale: float = MM, areas: dict[str, float] | None = None) -> dict[str, int]:
    """Copy a multi-solid ASCII STL in metres without its degenerate facets (two coincident vertices open an otherwise closed
    surface); returns triangles per region (and fills `areas`, m2 per region, the enclosed `_signed_volume` in m3, positive for
    outward triangles, and `_dropped` facets, when given)."""
    counts: dict[str, int] = {}
    out, facet, region, dropped = [], [], None, 0
    for line in src.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("solid "):
            region = s.split(None, 1)[1]
            counts[region] = 0
            out.append(line)
        elif s.startswith("facet ") and region is not None:
            facet = [line]
        elif facet:
            facet.append(
                f"      vertex {' '.join(f'{float(t) * scale:.9e}' for t in s.split()[1:4])}"
                if s.startswith("vertex ")
                else line
            )
            if s.startswith("endfacet"):
                verts = [ln.split()[1:4] for ln in facet if ln.strip().startswith("vertex ")]
                if len({tuple(v) for v in verts}) < 3:
                    dropped += 1
                else:
                    out += facet
                    counts[region] += 1
                    if areas is not None:
                        a, b, c = (np.asarray([float(t) for t in v]) for v in verts)
                        areas[region] = areas.get(region, 0.0) + 0.5 * float(np.linalg.norm(np.cross(b - a, c - a)))
                        areas["_signed_volume"] = (
                            areas.get("_signed_volume", 0.0) + float(np.dot(a, np.cross(b, c))) / 6.0
                        )
                facet = []
        else:
            out.append(line)
    if areas is not None:
        areas["_dropped"] = float(dropped)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(out) + "\n", encoding="utf-8")
    return counts


def _case_values(sim: Any, geom: Any, case: Any, rotor: str | None) -> tuple[float, float]:
    """(volumetric flow m3/s, rotor omega rad/s) for one operating case."""
    flow_key, speed_key = sim.settings.get("flow_key"), sim.settings.get("speed_key")
    if _boundary_mode(sim) in ("ambient_open", "reservoir_backpressure"):
        q_lmin = 0.0
    else:
        q_lmin = float(case.values[flow_key]) if case is not None and flow_key else _v(sim, "flowRate", None) * 60000.0
    rpm = None
    if case is not None and speed_key:
        rpm = float(case.values[speed_key])
    elif rotor is not None:
        j = _rotation_joint(sim, geom, rotor)
        d = j.drive if j is not None else None
        if d is not None:
            rpm = (
                d.speed
                if d.speed is not None
                else (float(case.values[d.case_value]) if case is not None and d.case_value else None)
            )
    if rpm is None:
        raise KeyError("no rotor speed: set settings.speed_key or a drive speed")
    return q_lmin / 60000.0, rpm * 2 * math.pi / 60


def inlet_turbulence(sim: Any, case: Any) -> float:
    """Inlet turbulence intensity, %: the operating case's value under settings.turbulence_key, else the simulation's default."""
    key = str(sim.settings.get("turbulence_key", "inletTurbulencePct"))
    if case is not None and key in case.values:
        return float(case.values[key])
    return float(sim.settings.get("inlet_turbulence_pct", TURBULENCE_PCT))


def _marker(case_dir: Path, name: str) -> dict[str, Any]:
    path = case_dir / name
    return load_json(path) if path.exists() else {}


def mesh_ready(case_dir: Path, key: str) -> bool:
    """Allrun commits this marker only after meshing, checking and redistributing the mesh."""
    marker = case_dir / "mesh.key"
    return (
        marker.exists()
        and marker.read_text().strip() == key
        and any(
            (p / "constant" / "polyMesh" / "boundary").exists() for p in [case_dir, *case_dir.glob("processor[0-9]*")]
        )
    )


def fresh(case_dir: Path, mesh_key: str | None = None, solve_key: str | None = None) -> None:
    """Invalidate only changed inputs: keep a committed mesh, and keep checkpoints of the same solve.

    A changed solve leaves distributed constant meshes in place; Allrun reconstructs those before decomposing the new initial
    fields. An interrupted matching solve retains its distributed checkpoints, including when no root checkpoint exists yet.
    """
    keep_mesh = mesh_key is not None and mesh_ready(case_dir, mesh_key)
    previous = _marker(case_dir, "started.json") or _marker(case_dir, "result.json")
    if keep_mesh and solve_key is not None and previous.get("solve_key") == solve_key:
        return
    for p in case_dir.iterdir():
        try:
            later = float(p.name) > 0
        except ValueError:
            later = False
        if p.is_dir() and (later or p.name == "postProcessing" or p.name.startswith("processor") and not keep_mesh):
            shutil.rmtree(p)
        elif keep_mesh and p.is_dir() and p.name.startswith("processor"):
            for time_dir in p.iterdir():
                if time_dir.is_dir() and re.fullmatch(r"\d+(\.\d+)?", time_dir.name):
                    shutil.rmtree(time_dir)
    if keep_mesh:
        (case_dir / ".solve-reset").touch()
    else:
        shutil.rmtree(case_dir / "constant" / "polyMesh", ignore_errors=True)
        (case_dir / "mesh.key").unlink(missing_ok=True)
        (case_dir / ".solve-reset").unlink(missing_ok=True)
    for p in case_dir.glob("log.*"):
        if not keep_mesh or p.name not in (
            "log.checkMesh",
            "log.surfaceFeatureEdges",
            "log.cartesianMesh",
        ):
            p.unlink()
    for f in ("result.json", "started.json"):
        (case_dir / f).unlink(missing_ok=True)


def recovered(
    case_dir: Path,
    key: str,
    iterations: int,
    procs: int,
    *,
    force_iteration_limit: bool = False,
) -> bool:
    """A run whose driver died after starting it (the container went on alone) counts as finished when its start marker names these
    inputs, the solver reached endTime or converged, and the parallel run was reconstructed."""
    marker = case_dir / "started.json"
    started = _marker(case_dir, "started.json")
    if not marker.exists() or started.get("solve_key") != key:
        return False
    log, rec = case_dir / "log.simpleFoam", case_dir / "log.reconstructPar"
    text = log.read_text(errors="replace") if log.exists() else ""
    times = [float(p.name) for p in case_dir.iterdir() if p.is_dir() and re.fullmatch(r"\d+(\.\d+)?", p.name)]
    logged = re.findall(r"^Time = ([0-9.eE+-]+)", text, flags=re.MULTILINE)
    if not logged or max(times, default=0) < float(logged[-1]) or max(times, default=0) <= 0:
        return False
    done = max(times, default=0) >= iterations or (
        not force_iteration_limit
        and _stop_reason(text)
        in (
            "observable_convergence",
            "residual_convergence",
        )
    )
    producer_procs = started.get("processes", procs)
    return (
        "\nEnd" in text[-3000:]
        and done
        and (producer_procs <= 1 or rec.exists() and "\nEnd" in rec.read_text(errors="replace")[-500:])
    )


def _satisfied(
    result: dict[str, Any],
    key: str,
    iterations: int,
    *,
    force_iteration_limit: bool = False,
) -> bool:
    return result.get("solve_key") == key and (
        result.get("iterations", 0) >= iterations
        or not force_iteration_limit
        and result.get("stop_reason") in ("observable_convergence", "residual_convergence")
    )


def resumable(case_dir: Path, key: str) -> bool:
    """A checkpoint of this solve lies in the case: its marker names the key and a solved time directory exists."""
    marker = _marker(case_dir, "started.json") or _marker(case_dir, "result.json")
    if marker.get("solve_key") != key:
        return False
    return any(
        p.is_dir() and re.fullmatch(r"\d+(\.\d+)?", p.name) and float(p.name) > 0
        for d in [case_dir, *case_dir.glob("processor[0-9]*")]
        for p in d.iterdir()
    )


def adopt(
    case_dir: Path,
    old: Path,
    key: str,
    iterations: int,
    procs: int,
    mesh_key: str | None = None,
    *,
    force_iteration_limit: bool = False,
) -> None:
    """Adopt results, checkpoints or a matching mesh, retaining the newly requested input dictionaries."""
    if (
        not old.is_dir()
        or _satisfied(
            _marker(case_dir, "result.json"),
            key,
            iterations,
            force_iteration_limit=force_iteration_limit,
        )
        or recovered(
            case_dir,
            key,
            iterations,
            procs,
            force_iteration_limit=force_iteration_limit,
        )
    ):
        return
    reusable = _satisfied(
        _marker(old, "result.json"),
        key,
        iterations,
        force_iteration_limit=force_iteration_limit,
    ) or recovered(
        old,
        key,
        iterations,
        procs,
        force_iteration_limit=force_iteration_limit,
    )
    # a native (OpenGrid) case dir holds its mesh before adoption, so a same-mesh old dir is taken only for its checkpoints
    reusable = reusable or (
        mesh_key is not None
        and mesh_ready(old, mesh_key)
        and (not mesh_ready(case_dir, mesh_key) or resumable(old, key))
    )
    if reusable:
        if (case_dir / "observationSupport").exists():
            shutil.copytree(case_dir / "observationSupport", old / "observationSupport", dirs_exist_ok=True)
        for path in [
            case_dir / "Allrun",
            case_dir / "mesh.request",
            *case_dir.glob("system/*"),
            *case_dir.glob("0/*"),
            *case_dir.glob("constant/*Properties"),
            case_dir / "constant" / "triSurface" / "fluid.stl",
        ]:
            if path.is_file():
                target = old / path.relative_to(case_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        shutil.rmtree(case_dir)
        old.rename(case_dir)


def container_run(
    image: str, case_dir: Path, *, rt: str, procs: int, need_gb: float, mem_cap: float, settings: dict[str, Any]
) -> dict[str, Any]:
    """Run the case's Allrun. The request is twice the memory estimate (the mesher holds more than the final mesh while it
    builds it); a run killed for memory (exit 137) is retried once at twice that, up to the cap."""
    gb = min(mem_cap, max(12.0, float(math.ceil(2 * need_gb))))
    while True:
        memory = str(settings.get("memory") or f"{gb:g}G")
        r = runtime.run(
            image,
            ["bash", "/case/Allrun"],
            mounts={case_dir: "/case"},
            workdir="/case",
            rt=rt,
            cpus=procs,
            memory=memory,
            timeout=float(settings.get("timeout_s", 7200)),
            log=case_dir / "log.container",
        )
        r["memory"] = memory
        if r.get("code") != 137 or settings.get("memory") or gb >= mem_cap:
            return r
        gb = min(mem_cap, 2 * gb)


def yplus_report(case_dir: Path) -> dict[str, dict[str, float]]:
    """Latest per-patch y+ summary emitted by OpenFOAM's yPlus function object: the post-solve log.yPlus of an OpenGrid case
    (with each patch's area mean), else the solver log."""
    log = case_dir / "log.yPlus"
    if not log.exists():
        log = case_dir / "log.simpleFoam"
    if not log.exists():
        return {}
    text = log.read_text(errors="replace")
    out = {}
    for match in re.finditer(
        r"patch\s+(\w+)\s+y\+\s*:\s*min\s*=\s*([0-9.eE+-]+),\s*max\s*=\s*([0-9.eE+-]+),\s*average\s*=\s*([0-9.eE+-]+)",
        text,
    ):
        out[match.group(1)] = {
            "min": float(match.group(2)),
            "max": float(match.group(3)),
            "average": float(match.group(4)),
        }
    for match in re.finditer(r"areaAverage\((\w+)\) of yPlus = ([0-9.eE+-]+)", text):
        if match.group(1) in out:
            out[match.group(1)]["area_average"] = float(match.group(2))
    return out


def yplus_dict(walls: list[str]) -> str:
    """The post-solve y+ functions: the yPlus field (its per-patch min / max / face mean in the log) and each wall's area mean."""
    areas = " ".join(
        f"yPlusArea_{lab} {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl writeTime; log true; "
        f"writeFields false; regionType patch; name {lab}; operation areaAverage; fields (yPlus); }}"
        for lab in walls
    )
    return f"functions {{ yPlus1 {{ type yPlus; libs (fieldFunctionObjects); writeControl writeTime; }} {areas} }}"


def tip_band(geom: Any, body: str, depth: float) -> tuple[np.ndarray, np.ndarray, float, float, float]:
    """(axis origin, axis, tip radius, axial start, axial end) of the body's surface within `depth` of its largest radius."""
    import trimesh

    o, ax = geom.joint_axis(geom.joint_of(body).name)
    w = np.asarray(trimesh.load(geom.stl(body), force="mesh").vertices) - o
    t = w @ ax
    r = np.linalg.norm(w - np.outer(t, ax), axis=1)
    tip = r >= r.max() - max(depth, 1e-3)
    return o, ax, float(r.max()), float(t[tip].min()), float(t[tip].max())


BLADE_BAND = 0.75  # a co-rotating body's MRF cylinder spans the surface beyond this fraction of its tip radius


def blade_bands(
    sim: Any, geom: Any, rotor: str, fluid: str, o: np.ndarray, ax: np.ndarray
) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """(p1 m, p2 m, radius m) per simulated body fixed to the rotor's spinning joint (a blade row on a drum): a cylinder over the axial
    span of its surface beyond BLADE_BAND of its tip radius, so a spool's rows turn while the stator rows between them stay put."""
    import trimesh

    from opencad.assembly.joints import chain

    spin = _rotation_joint(sim, geom, rotor).name
    out = []
    for b in sim.bodies:
        if b in (rotor, fluid) or spin not in {j.name for j in chain(geom.contract, b)}:
            continue
        w = np.asarray(trimesh.load(geom.stl(b), force="mesh").vertices) - o
        t = w @ ax
        r = np.linalg.norm(w - np.outer(t, ax), axis=1)
        band = t[r >= BLADE_BAND * r.max()]
        m = float(
            sim.settings.get("mrf_margin_mm", max(0.5, 0.03 * r.max()))
        )  # reaches the longer hub chord, short of the next row
        out.append(((o + (band.min() - m) * ax) * MM, (o + (band.max() + m) * ax) * MM, (float(r.max()) + m) * MM))
    return out


def _rotating_accessory_cylinders(
    case_dir: Path,
    sim: Any,
    geom: Any,
    rotor: str,
    fluid: str,
    rotation_joint: Any,
    o: np.ndarray,
    ax: np.ndarray,
    roles: dict[str, str],
    cyls: list[tuple[np.ndarray, np.ndarray, float]],
    omega: float,
) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """Coaxial MRF cylinders for non-revolved rotating-chain bodies outside the primary rotor cylinder (e.g. a bolted hub disc),
    added only when the tight cylinder clears every stationary patch of fluid.stl."""
    stl = case_dir / "constant" / "triSurface" / "fluid.stl"
    if not stl.is_file():
        return []
    info = {
        "patches": roles,
        "mrf_cylinders": [{"p1": p1.tolist(), "p2": p2.tolist(), "radius": r} for p1, p2, r in cyls],
        "omega": omega,
    }
    uncovered = {c["patch"] for c in rotating_triangles_outside(case_dir, info) if not c["ok"]}
    if not uncovered:
        return []
    from opencad.assembly.joints import chain

    rotating_chain_by_patch: dict[str, str] = {}
    for b in getattr(geom.contract, "boundaries", None) or ():
        if (
            b.name in uncovered
            and getattr(b, "body", None) == fluid
            and getattr(b, "select", None) == "touching"
            and getattr(b, "touching", None)
            and b.touching != rotor
        ):
            try:
                if rotation_joint.name in {j.name for j in chain(geom.contract, b.touching)}:
                    rotating_chain_by_patch[b.name] = b.touching
            except Exception:
                continue
    if not rotating_chain_by_patch:
        return []
    verts_by_patch: dict[str, list[list[float]]] = {}
    patch = None
    for line in stl.read_text(encoding="utf-8", errors="replace").splitlines():
        words = line.split()
        if words and words[0] == "solid":
            patch = words[1]
            verts_by_patch.setdefault(patch, [])
        elif words and words[0] == "vertex" and patch is not None:
            verts_by_patch[patch].append([float(x) for x in words[1:4]])
    o_m = np.asarray(o, float) * MM
    ax_u = np.asarray(ax, float)
    ax_u = ax_u / np.linalg.norm(ax_u)
    stationary_pts = [
        np.asarray(pts, float) - o_m
        for name, pts in verts_by_patch.items()
        if pts and roles.get(name) not in ("rotating_wall", "moving_wall")
    ]
    stationary = np.vstack(stationary_pts) if stationary_pts else np.empty((0, 3))
    st_t = stationary @ ax_u if len(stationary) else np.empty(0)
    st_r = np.linalg.norm(stationary - np.outer(st_t, ax_u), axis=1) if len(stationary) else np.empty(0)
    added: list[tuple[np.ndarray, np.ndarray, float]] = []
    for patch_name in sorted(rotating_chain_by_patch):
        pts_list = verts_by_patch.get(patch_name) or []
        if not pts_list:
            continue
        pts = np.asarray(pts_list, float) - o_m
        t = pts @ ax_u
        r = np.linalg.norm(pts - np.outer(t, ax_u), axis=1)
        r_max_m = float(r.max())
        margin_m = float(sim.settings.get("mrf_margin_mm", max(0.5, 0.03 * (r_max_m / MM)))) * MM
        t0, t1, rad = float(t.min()) - margin_m, float(t.max()) + margin_m, r_max_m + margin_m
        if len(stationary) and bool(((st_t >= t0) & (st_t <= t1) & (st_r <= rad)).any()):
            continue
        added.append((o_m + t0 * ax_u, o_m + t1 * ax_u, rad))
    return added


# ------------------------------------------------------------------------------------------- OpenGrid blade-row domains

SNAP_DECIMALS = (
    9  # a measured plate dimension or ratio, mm: 1e-9 mm below any CAD tolerance, so the stated value is exact
)
STATED_TOLERANCE_MM = 1e-6  # a stated plate dimension against the placed STEP
ENDWALL_TOLERANCE_MM = 0.05  # a declared endwall against the CAD hub/casing over a geometry row's blades
ROW_PLANE_INSET_MM = 0.5  # the smoke's row total-pressure planes sit this far inside the row's stations


SNAPPY_SETTINGS = (  # the retired snappyHexMesh route's settings: refused, so a contract never carries one that does nothing
    "background_cells_max",
    "mesh_processes",
    "mesh_transition_cells",
    "snap_smooth_patch",
    "snap_tolerance",
    "snap_solve_iterations",
    "snap_relax_iterations",
    "snap_feature_iterations",
    "quality_smooth_scale",
    "quality_error_reduction",
    "final_layer_thickness",
    "minimum_layer_mm",
)


def mesher(sim: Any) -> str:
    """The domain mesher: OpenGrid for a simulation that declares blade_rows, the general mesher (cfMesh) for every other. A
    `mesher` setting may only name the general mesher; snappyHexMesh is retired, and its settings are refused."""
    from opencad.sim import openfoam_cfmesh

    s = sim.settings
    if s.get("blade_rows"):
        if "mesher" in s:
            raise ValueError(
                f"simulation {sim.id}: a blade_rows domain meshes with OpenGrid; remove the mesher setting"
            )
        return "opengrid"
    if "mesher" in s and s["mesher"] != openfoam_cfmesh.NAME:
        raise ValueError(
            f"simulation {sim.id}: mesher {s['mesher']!r} is not offered: snappyHexMesh is retired; remove the mesher setting "
            f"(the general mesher {openfoam_cfmesh.NAME!r} meshes every domain without blade_rows)"
        )
    retired = [name for name in SNAPPY_SETTINGS if name in s]
    if retired:
        raise ValueError(
            f"simulation {sim.id}: settings {retired} belong to the retired snappyHexMesh route and do nothing on cfMesh; "
            "remove them (cfMesh's mesh is set by cell_mm, surface_level, level_<patch>, regions and layers)"
        )
    return openfoam_cfmesh.NAME


def smoke_factor(sim: Any) -> float:
    """The smoke case's size factor: settings.smoke_factor, else 2 on general-mesher (cfMesh) domains and the ladder's coarsest
    level on OpenGrid blade-row domains, whose wall-fidelity profile refuses a row coarser than the ladder's."""
    if "smoke_factor" in sim.settings:
        return float(sim.settings["smoke_factor"])
    return max(lv.factor for lv in sim.levels()) if mesher(sim) == "opengrid" else 2.0


def _row_names(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    text = str(value).strip()
    return (
        [str(v) for v in json.loads(text)]
        if text.startswith("[")
        else [t.strip() for t in text.split(",") if t.strip()]
    )


def _polyline(sim: Any, key: str) -> tuple[tuple[float, float], ...]:
    """A declared endwall, settings `hub_mm` / `shroud_mm` as the flat list [z0, r0, z1, r1, ...] in mm, z increasing."""
    flat = [float(v) for v in sim.settings.get(key) or []]
    if len(flat) < 4 or len(flat) % 2:
        raise ValueError(f"simulation {sim.id}: {key} must be [z0, r0, z1, r1, ...] (mm) with at least two points")
    pts = tuple((flat[i], flat[i + 1]) for i in range(0, len(flat), 2))
    if any(b[0] <= a[0] for a, b in pairwise(pts)) or any(r <= 0 for _, r in pts):
        raise ValueError(f"simulation {sim.id}: {key} must increase strictly in z with positive radii")
    return pts


def _stated(sim: Any, geom: Any, key: str) -> tuple[float, str] | None:
    """A row setting stated as a number or as the name of an assembly parameter: (value, its source)."""
    if key not in sim.settings:
        return None
    raw = sim.settings[key]
    if isinstance(raw, str) and not re.fullmatch(r"[-+0-9.eE]+", raw):
        value = geom.asm_parameter(raw)
        if value is None:
            raise ValueError(f"simulation {sim.id}: {key} names {raw!r}, which is not an assembly parameter")
        return float(value), f"parameter {raw}"
    return float(raw), f"setting {key}"


def _breaks(curve: tuple[tuple[float, float], ...]) -> list[float]:
    """Axial positions of a polyline's slope breaks."""
    z, r = np.asarray(curve).T
    slope = np.diff(r) / np.diff(z)
    return [float(z[i + 1]) for i in range(len(slope) - 1) if abs(slope[i + 1] - slope[i]) > 1e-12]


def machine_axis(sim: Any, geom: Any, rotor: str) -> tuple[np.ndarray, np.ndarray]:
    """The rotation joint's axis (origin mm, unit direction), its origin the point on it where p . axis = 0, so a row setting's
    axial coordinate (stations_mm, hub_mm, shroud_mm) is p . axis: exactly +z through the origin, OpenGrid's own frame, for a
    joint within 1e-9 mm and 1e-12 of it."""
    o, ax = geom.joint_axis(_rotation_joint(sim, geom, rotor).name)
    o, ax = np.asarray(o, float), np.asarray(ax, float) / np.linalg.norm(ax)
    if np.linalg.norm(o[:2]) <= 1e-9 and abs(ax[2] - 1.0) <= 1e-12:
        return np.array([0.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])
    return o - float(o @ ax) * ax, ax


class Placement:
    """A machine's rigid map into OpenGrid's frame (its axis +z through the origin): canonical(p) = rotation (p - origin) mm,
    the rotation's rows e1, e2 and the axis, with e1 the radial reference opengrid.intake._frame picks (x, or y for an axis
    near x). assembly() maps OpenGrid's points back."""

    def __init__(self, origin: np.ndarray, axis: np.ndarray):
        reference = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        e1 = reference - axis * float(reference @ axis)
        e1 /= np.linalg.norm(e1)
        self.origin, self.rotation = np.asarray(origin, float), np.array([e1, np.cross(axis, e1), axis])

    def canonical(self, p: np.ndarray) -> np.ndarray:
        return (np.asarray(p, float) - self.origin) @ self.rotation.T

    def assembly(self, q: np.ndarray, scale: float = 1.0) -> np.ndarray:
        """Canonical points back in the assembly frame, both in units of `scale` mm (MM: metres)."""
        return np.asarray(q, float) @ self.rotation + self.origin * scale

    def record(self) -> dict[str, Any]:
        return {"origin_mm": self.origin.tolist(), "rotation": self.rotation.tolist(), "canonical": "rotation (p - origin)"}


def machine_placement(axis: tuple[np.ndarray, np.ndarray]) -> Placement | None:
    """machine_axis's axis as a Placement into OpenGrid's frame; None for +z through the origin, where the machine is meshed
    in the assembly frame as it is."""
    o, ax = axis
    if not np.any(o) and np.array_equal(ax, [0.0, 0.0, 1.0]):
        return None
    return Placement(o, ax)


class CanonicalGeometry:
    """A Geometry read in a machine's canonical frame: each body its placed shape under the placement's location (the same
    surfaces evaluated through an exact rigid map, so an axis-permutation placement reads them exactly as the machine placed
    on +z), joint axes mapped; every other attribute is the geometry's own (STEP paths, contract)."""

    def __init__(self, geom: Any, placement: Placement):
        self.geom, self.placement, self._shapes = geom, placement, {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self.geom, name)

    def shape(self, body: str) -> Any:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Trsf

        if body not in self._shapes:
            r, d = self.placement.rotation, -self.placement.rotation @ self.placement.origin
            t = gp_Trsf()
            t.SetValues(*r[0], d[0], *r[1], d[1], *r[2], d[2])
            self._shapes[body] = BRepBuilderAPI_Transform(self.geom.shape(body), t, False).Shape()
        return self._shapes[body]

    def joint_axis(self, joint: str) -> tuple[np.ndarray, np.ndarray]:
        o, ax = self.geom.joint_axis(joint)
        return self.placement.canonical(o), self.placement.rotation @ np.asarray(ax, float)

    def bbox(self, body: str) -> tuple[list[float], list[float]]:
        from opencad.geomcheck import brep

        return brep.bbox(self.shape(body))


def probe_layout(
    obs: list[Any], axis: tuple[np.ndarray, np.ndarray] | None, ring_points: int = RING_POINTS
) -> tuple[list[list[float]], dict[str, list[int]]]:
    """The probe points (mm) in observable order and each probe observable's columns among them: its location, or for
    circumferential averaging `ring_points` points spaced uniformly on the circle through it about `axis` (origin mm,
    direction), the first at the location itself."""
    points: list[list[float]] = []
    columns: dict[str, list[int]] = {}
    for o in obs:
        if o.location is None:
            continue
        if getattr(o, "averaging", None) != "circumferential":
            columns[o.id] = [len(points)]
            points.append(list(o.location))
            continue
        if axis is None:
            raise ValueError(
                f"observable {o.id}: circumferential averaging needs the simulation's rotation axis (a rotor)"
            )
        origin, direction = np.asarray(axis[0], float), np.asarray(axis[1], float) / np.linalg.norm(axis[1])
        p = np.asarray(o.location, float)
        centre = origin + np.dot(p - origin, direction) * direction
        radius = float(np.linalg.norm(p - centre))
        if radius < 1e-6:
            raise ValueError(f"observable {o.id}: its location lies on the rotation axis, so it has no ring")
        e1 = (p - centre) / radius
        e2 = np.cross(direction, e1)
        theta = 2 * np.pi * np.arange(ring_points) / ring_points
        ring = centre + radius * (np.outer(np.cos(theta), e1) + np.outer(np.sin(theta), e2))
        columns[o.id] = list(range(len(points), len(points) + ring_points))
        points += [list(o.location)] + ring[1:].tolist()
    return points, columns


def outside_annulus(
    sim: Any, points: list[list[float]], axis: tuple[np.ndarray, np.ndarray] | None = None
) -> list[list[float]]:
    """The points (mm) outside an OpenGrid machine's meridional annulus about `axis` (machine_axis; +z through the origin when
    None): beyond the endwall polylines' axial span, or not strictly between the hub and the shroud radius at their z."""
    hub, shroud = _polyline(sim, "hub_mm"), _polyline(sim, "shroud_mm")
    z0, z1 = max(hub[0][0], shroud[0][0]), min(hub[-1][0], shroud[-1][0])
    placement = None if axis is None else machine_placement(axis)
    out = []
    for p in points:
        x, y, z = p if placement is None else placement.canonical(p)
        r = math.hypot(x, y)
        r_hub = float(np.interp(z, [p[0] for p in hub], [p[1] for p in hub]))
        r_shroud = float(np.interp(z, [p[0] for p in shroud], [p[1] for p in shroud]))
        if not z0 < z < z1 or not r_hub < r < r_shroud:
            out.append([round(v, 6) for v in p])
    return out


def plate_blades(shape: Any) -> list[dict[str, Any]]:
    """Every flat radially extruded blade of a solid: its plane faces parallel to a radial line, grouped by that line's angle
    (rad, about +z from +x); each with the faces' vertices (mm) and the line's angle. Plane faces normal to the axis are
    endwalls, flanges and pockets, not blades. A blade has at least its two sides (a vane fused to both endwalls with axial
    edges has nothing else); a lone plane face (a cambered blade's flat trailing edge) is not one, nor is a single group."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    groups: dict[float, dict[str, Any]] = {}
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        d = surface.Plane().Axis().Direction()
        n = np.array([d.X(), d.Y(), d.Z()])
        if np.linalg.norm(n[:2]) < 1e-9:
            continue
        vertices = []
        explorer = TopExp_Explorer(face, TopAbs_VERTEX)
        while explorer.More():
            p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(explorer.Current()))
            vertices.append([p.X(), p.Y(), p.Z()])
            explorer.Next()
        centre = np.mean(vertices, axis=0)
        theta = math.atan2(n[0], -n[1])  # the radial line in the plane: n . e_r(theta) = 0
        if abs(math.sin(theta - math.atan2(centre[1], centre[0]))) > 0.5:
            continue  # the face lies across its radial line, not along it: a tip or root end, a flat or a pocket wall
        if math.cos(theta - math.atan2(centre[1], centre[0])) < 0:
            theta += math.pi
        theta = math.remainder(theta, 2 * math.pi)
        key = round(theta, 6)
        group = groups.setdefault(key, {"theta": theta, "vertices": [], "faces": 0})
        group["vertices"] += vertices
        group["faces"] += 1
    blades = [g for _, g in sorted(groups.items()) if g["faces"] >= 2]
    return blades if len(blades) >= 2 else []


def plate_rectangle(vertices: np.ndarray) -> dict[str, Any]:
    """The (y, z) rectangle of a blade on the radial line at theta 0 (mm): centre, chord direction (downstream), chord and
    thickness, from the convex hull of its faces' vertices projected along the line."""
    from scipy.spatial import ConvexHull

    def turn(u: np.ndarray, v: np.ndarray) -> float:
        return float(u[0] * v[1] - u[1] * v[0])

    yz = np.asarray(vertices, float)[:, 1:3]
    hull = yz[ConvexHull(yz).vertices]
    corners = [
        q
        for p, q, s in zip(np.roll(hull, 1, axis=0), hull, np.roll(hull, -1, axis=0))
        if abs(turn(q - p, s - q)) > 1e-9 * max(1.0, float(np.linalg.norm(q - p) * np.linalg.norm(s - q)))
    ]
    if len(corners) != 4:
        raise ValueError(f"the blade's section is not a rectangle ({len(corners)} corners)")
    c = np.asarray(corners)
    sides = [c[(i + 1) % 4] - c[i] for i in range(4)]
    lengths = [float(np.linalg.norm(s)) for s in sides]
    if (
        abs(lengths[0] - lengths[2]) > 1e-6
        or abs(lengths[1] - lengths[3]) > 1e-6
        or abs(float(sides[0] @ sides[1])) > 1e-6
    ):
        raise ValueError(f"the blade's section is not a rectangle (sides {lengths})")
    k = 0 if lengths[0] >= lengths[1] else 1
    d = sides[k] / lengths[k]
    if d[1] < 0 or d[1] == 0 and d[0] < 0:
        d = -d
    return {"centre": c.mean(axis=0), "direction": d, "chord": lengths[k], "thickness": lengths[1 - k]}


def _snap(x: float) -> float:
    return round(float(x), SNAP_DECIMALS) + 0.0


def plate_row(
    sim: Any, geom: Any, body: str, stations: tuple[float, float], hub: Any, shroud: Any, rotating: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`plate/1` from a flat-bladed body: the blade on the radial line at theta 0 measured on the placed STEP, its chord,
    thickness and count taken from the statements (`row_<body>_chord|thickness|count`: a number or an assembly parameter)
    within STATED_TOLERANCE_MM of the measurement, the rest measured and snapped to 1e-9 mm. Returns the sealed spec and
    its record."""
    from opencad.paths import REPO_ROOT
    from opengrid import cad

    blades = plate_blades(geom.shape(body))
    if not blades:
        raise ValueError(f"{body}: no flat radially extruded blades")
    ref = min(blades, key=lambda g: abs(g["theta"]))
    if abs(ref["theta"]) > 1e-9:
        raise ValueError(
            f"{body}: plate/1 seeds its blade on the radial line at theta 0; the nearest is at {ref['theta']:.3g} rad"
        )
    rect = plate_rectangle(np.asarray(ref["vertices"]))
    measured = {"count": float(len(blades)), "chord": rect["chord"], "thickness": rect["thickness"]}
    values, stated = {}, {}
    for key, value in measured.items():
        statement = _stated(sim, geom, f"row_{body}_{key}")
        if statement is not None and abs(statement[0] - value) > STATED_TOLERANCE_MM:
            raise ValueError(
                f"{body}: the placed STEP's {key} is {value:.9g}, its statement ({statement[1]}) {statement[0]:.9g}"
            )
        values[key] = statement[0] if statement is not None else _snap(value)
        if statement is not None:
            stated[key] = statement[1]
    d = rect["direction"]
    chord_dir = (_snap(d[0] / np.abs(d).max()), _snap(d[1] / np.abs(d).max()))
    r_blade = float(np.linalg.norm(np.asarray(ref["vertices"])[:, :2], axis=1).max())
    z_blade = float(rect["centre"][1])
    r_casing = float(np.interp(z_blade, *np.asarray(shroud).T))
    gap = _snap(r_casing - r_blade) if r_casing - r_blade > STATED_TOLERANCE_MM else 0.0
    root = Path(
        os.path.commonpath(
            [str(REPO_ROOT.resolve()), str(geom.actx.design_dir.resolve()), str(geom.step(body).resolve())]
        )
    )
    sources = (
        (
            os.path.relpath(geom.actx.design_dir / "assembly.yaml", root),
            "stated dimensions: " + (", ".join(f"{k} {v}" for k, v in stated.items()) or "none"),
        ),
        (os.path.relpath(geom.step(body), root), f"placed {body} STEP (plate measured)"),
    )
    row = cad.PlateRow(
        name=f"{geom.contract.name}-{body}",
        blade_count=int(values["count"]),
        centre_mm=(_snap(rect["centre"][0]), _snap(rect["centre"][1])),
        chord_mm=values["chord"],
        thickness_mm=values["thickness"],
        chord_dir=chord_dir,
        hub_mm=tuple(hub),
        shroud_mm=tuple(shroud),
        inlet_mm=stations[0],
        outlet_mm=stations[1],
        tip_gap_mm=gap,
        rotating=rotating,
        omega_rad_s=None,
        sources=sources,
        authority=(
            f"plate/1 from {body}'s placed STEP: {len(blades)} flat radially extruded blades, the theta-0 blade's rectangle "
            f"measured and snapped to 1e-9 mm ({'stated ' + ', '.join(f'{k} from {v}' for k, v in stated.items()) if stated else 'nothing stated'}); "
            f"endwalls declared by simulation {sim.id} (hub_mm, shroud_mm)."
            + (f" Read in OpenGrid's frame: {json.dumps(geom.placement.record())}." if isinstance(geom, CanonicalGeometry) else "")
        ),
    )
    previous = cad.REPO_ROOT
    cad.REPO_ROOT = root  # plate_row_spec records its sources relative to this root
    try:
        spec = cad.plate_row_spec(row)
    finally:
        cad.REPO_ROOT = previous
    record = {
        "template": "plate",
        "body": body,
        "blades": len(blades),
        "faces": ref["faces"],
        "measured_mm": {k: v for k, v in measured.items()},
        "stated": stated,
        "centre_mm": list(row.centre_mm),
        "chord_dir": list(chord_dir),
        "tip_gap_mm": gap,
        "blade_tip_r_mm": r_blade,
    }
    return spec, record


def geometry_row(
    sim: Any, geom: Any, body: str, stations: tuple[float, float], hub: Any, shroud: Any, rotating: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Order 056's intake on a cambered row: su2.rotor_geometry's stream-surface cuts of the placed blade, sealed by
    opengrid.intake on the declared endwalls, which must lie within ENDWALL_TOLERANCE_MM of the CAD hub and casing over the
    blade's axial extent."""
    from opengrid.intake import row_spec_from_geometry

    from opencad.sim import su2

    shrouds = _row_names(
        sim.settings.get(f"row_{body}_shroud") or [b for b in sim.bodies if b != sim.settings.get("fluid")]
    )
    count = _stated(sim, geom, f"row_{body}_count")
    rg = su2.rotor_geometry(
        geom,
        sim,
        body,
        shrouds,
        stations[0],
        stations[1],
        frame=(np.zeros(3), np.array([0.0, 0.0, 1.0])),
        blade_count=int(count[0]) if count else None,
    )
    z_blade = np.concatenate([s[:, 0] for s in rg["sections"]])
    zs = np.linspace(z_blade.min(), z_blade.max(), 64)
    hub_z, hub_r = np.asarray(hub).T
    case_z, case_r = np.asarray(shroud).T
    off = max(
        float(np.abs(rg["flowpath"].hub(zs) - np.interp(zs, hub_z, hub_r)).max()),
        float(np.abs(rg["flowpath"].casing(zs) - np.interp(zs, case_z, case_r)).max()),
    )
    if off > float(sim.settings.get("endwall_tolerance_mm", ENDWALL_TOLERANCE_MM)):
        raise ValueError(f"{body}: the declared endwalls leave the CAD hub or casing by {off:.4g} mm over the blade")
    source = su2.rotor_provenance(
        geom, sim, body, shrouds, sim.settings.get("fluid"), "machine axis", *stations, geometry=rg
    )
    if isinstance(geom, CanonicalGeometry):
        source["extraction"]["placement"] = geom.placement.record()
    declared = {**rg, "flowpath": {"hub_z": hub_z, "hub_r": hub_r, "case_z": case_z, "case_r": case_r}}
    intake = row_spec_from_geometry(
        declared,
        name=f"{geom.contract.name}-{body}",
        stations_mm=stations,
        rotating=rotating,
        sources=source["sources"],
        deflection_mm=source["deflection_mm"],
        extraction=source["extraction"],
        omega_rad_s=None,
    )
    record = {
        "template": "geometry",
        "body": body,
        "blades": int(rg["blade_count"]),
        "clearance_mm": rg["clearance"],
        "endwall_offset_mm": off,
        "intake_record_sha256": intake.record["record_sha256"],
    }
    return intake.spec, record


def row_mesh_spec(sim: Any, factor: float, stations: tuple[float, float], breaks: bool) -> dict[str, Any]:
    """A row's OpenGrid MeshSpec under opencad's SU2 spacing settings, including the independent along-blade spacing,
    the `openfoam` profile with D32's first-layer margin, refinement factor 1/factor."""
    from opencad.sim import su2

    sp = su2._spacing(sim)
    margin = float(sim.settings.get("first_layer_margin", 1.25))
    rule = {"kind": "d32_margin", "margin": margin}
    span = sim.settings.get("span_hmax_mm")
    return {
        "schema_version": 2,
        "topology": "OH",
        "profile": "openfoam",
        "spacing": {
            "first_layer_m": sp.wall * MM,
            "first_layer_rule": rule,
            "growth": sp.growth,
            "le_te_m": sp.le * MM,
            "max_tangential_m": sp.tangential * MM,
            "core_m": sp.hmax * MM,
            "inlet_outlet_m": sp.inlet * MM,
        },
        "stations": {"kind": "explicit", "inlet_m": stations[0] * MM, "outlet_m": stations[1] * MM},
        "refinement_factor": 1.0 / factor,
        "periodic": {"kind": "blade_row"},
        "section": {"span_fraction": None, "extrusion_thickness_m": None},
        "targets": {
            "max_non_orthogonality_deg": 65.0,
            "max_skewness": 2.0,
            "min_determinant": 0.01,
            "min_weight": 0.2,
            "min_scaled_corner_jacobian": 0.2,
            "max_periodic_mismatch_m": 1e-12,
        },
        "budget": {
            "max_cells": int(sim.settings.get("opengrid_max_cells", 40_000_000)),
            "wall_s": float(sim.settings.get("opengrid_wall_s", 600.0)),
        },
        "row": {
            "endwall_first_layer": rule,
            "max_span_spacing_m": None if span is None else float(span) * MM,
            "clearance": {"kind": "gap"},
            "confirm_refusal": True,
            "outlet_break_columns": bool(breaks),
        },
    }


def machine_rows(sim: Any, geom: Any, rotor: str) -> list[dict[str, Any]]:
    """Each declared blade row's sealed blade-row spec (plate/1 when every blade face is a plane, else the geometry intake),
    upstream to downstream, with its stations, rotation and D82's outlet break columns: on when an endwall slope break lies
    between the blade's trailing edge and the row's outlet station (`row_<body>_outlet_break_columns` overrides). The specs
    carry no speed (MRFProperties does), so every operating case shares a level's mesh. A machine off +z through the origin is
    read in its canonical frame (machine_placement, CanonicalGeometry), where its specs are those of the same machine placed
    on +z."""
    from opencad.assembly.joints import chain

    bodies = _row_names(sim.settings["blade_rows"])
    stations = [float(z) for z in sim.settings.get("stations_mm") or []]
    if len(stations) != len(bodies) + 1 or any(b <= a for a, b in pairwise(stations)):
        raise ValueError(
            f"simulation {sim.id}: stations_mm needs {len(bodies) + 1} increasing axial stations for {len(bodies)} blade rows"
        )
    placement = machine_placement(machine_axis(sim, geom, rotor))
    read = geom if placement is None else CanonicalGeometry(geom, placement)
    hub, shroud = _polyline(sim, "hub_mm"), _polyline(sim, "shroud_mm")
    spin = _rotation_joint(sim, geom, rotor).name
    out = []
    for k, body in enumerate(bodies):
        rotating = spin in {j.name for j in chain(geom.contract, body)}
        span = (stations[k], stations[k + 1])
        template = "plate" if plate_blades(read.shape(body)) else "geometry"
        build = plate_row if template == "plate" else geometry_row
        spec, record = build(sim, read, body, span, hub, shroud, rotating)
        te = max(p["z"] for s in spec["blade"]["sections"] for p in s["points_m"]) / MM
        inside = sorted({z for z in _breaks(hub) + _breaks(shroud) if te < z < span[1]})
        override = sim.settings.get(f"row_{body}_outlet_break_columns")
        out.append(
            {
                "body": body,
                "id": "rotor" if rotating else body,
                "spec": spec,
                "stations_mm": span,
                "rotating": rotating,
                "outlet_break_columns": bool(inside) if override is None else bool(override),
                "breaks_in_outlet_mm": inside,
                "trailing_edge_mm": te,
                **record,
            }
        )
    if sum(r["rotating"] for r in out) != 1:
        raise ValueError(
            f"simulation {sim.id}: the frozen-rotor zone is one rotating blade row; {sum(r['rotating'] for r in out)} rotate"
        )
    return out


def machine_spec(sim: Any, geom: Any, rows: list[dict[str, Any]], factor: float) -> dict[str, Any]:
    """The full-annulus MachineSpec (every row replicated to its blade count, cases under rows/)."""
    stations = [rows[0]["stations_mm"][0]] + [r["stations_mm"][1] for r in rows]
    return {
        "schema_version": 1,
        "name": f"{geom.contract.name}-{sim.id}",
        "rows": [
            {
                "id": r["id"],
                "case": {"path": f"rows/{r['id']}.json", "semantic_sha256": r["spec"]["semantic_sha256"]},
                "spec": row_mesh_spec(sim, factor, r["stations_mm"], r["outlet_break_columns"]),
                "passages": int(r["spec"]["blade_count"]),
            }
            for r in rows
        ],
        "stations_m": [z * MM for z in stations],
        "interfaces": [{} for _ in rows[1:]],
    }


def opengrid_key(spec: dict[str, Any], rows: list[dict[str, Any]], placement: Placement | None = None) -> str:
    """The OpenGrid mesh key: the machine spec, each row by its sealed spec without provenance, OpenGrid's build identity and,
    off +z through the origin, the machine's placement. A row's semantic hash covers its provenance, whose sources hash whole
    files (the contract among them), so keying on it would re-mesh every level on any contract edit, a settings-only
    amendment included."""
    import hashlib

    from opencad.sim.su2 import opengrid_build

    def geometry(row: dict[str, Any]) -> str:
        body = {k: v for k, v in row.items() if k not in ("provenance", "semantic_sha256")}
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    by_id = {r["id"]: geometry(r["spec"]) for r in rows}
    machine = {
        **spec,
        "rows": [{**r, "case": {"path": r["case"]["path"], "row_sha256": by_id[r["id"]]}} for r in spec["rows"]],
    }
    keyed = {"machine": machine, "opengrid": opengrid_build()}
    if placement is not None:
        keyed["placement"] = placement.record()
    payload = json.dumps(keyed, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def patch_roles(record: dict[str, Any]) -> dict[str, str]:
    """Roles of the machine's boundary-condition patches: its inlet and outlet and its walls (a rotating row's blade and hub
    turn with it; its shroud and every stationary row's walls stay still). The cyclicAMI pairs take their constraint type."""
    roles = {"inlet": "inlet", "outlet": "outlet"}
    for k, row in enumerate(record["rows"], 1):
        turning = row.get("rotating")
        roles.update(
            {
                f"blade{k}": "rotating_wall" if turning else "wall",
                f"hub{k}": "rotating_wall" if turning else "wall",
                f"shroud{k}": "wall",
            }
        )
    return roles


def write_opengrid_mesh(
    case_dir: Path, spec: dict[str, Any], rows: list[dict[str, Any]], key: str, placement: Placement | None = None
) -> dict[str, Any]:
    """Mesh the machine into the case's constant/polyMesh (one region, `cyclicAMI noOrdering` pairs, the `rotor` cell zone),
    write its record (machine.json), spec (machine-spec.json, rows/*.json) and MeshProvenance (provenance.json: SHA-256 of
    every polyMesh file and OpenGrid's perf), then commit mesh.key. A refused or failing machine raises. With a placement,
    the mesh OpenGrid wrote in its frame is checked against its write record and then placed (place_mesh, recorded as the
    record's `placement`) before anything is hashed or committed, so checkMesh reads and the solver solves the placed mesh."""
    import hashlib

    import opengrid
    from opencad.sim.interchange import MeshProvenance

    poly = case_dir / "constant" / "polyMesh"
    shutil.rmtree(poly, ignore_errors=True)
    (case_dir / "mesh.key").unlink(missing_ok=True)
    for name in ("log.checkMesh", "mesh.checked"):
        (case_dir / name).unlink(missing_ok=True)
    (case_dir / "rows").mkdir(parents=True, exist_ok=True)
    for r in rows:
        (case_dir / "rows" / f"{r['id']}.json").write_text(json.dumps(r["spec"], sort_keys=True, separators=(",", ":")))
    text = json.dumps(spec, sort_keys=True, indent=1)
    (case_dir / "machine-spec.json").write_text(text)
    record = json.loads(opengrid.mesh_machine(text, str(case_dir), str(case_dir)))
    dump_json(case_dir / "machine.json", record)
    if record.get("verdict") not in ("PASS", "PASS_WITH_NOTES"):
        raise ValueError(
            f"OpenGrid machine verdict {record.get('verdict')}: rows "
            + ", ".join(f"{r['id']} {r['verdict']} {r.get('failed_gates')}" for r in record["rows"])
        )
    files = {
        f"constant/polyMesh/{p.name}": hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(poly.iterdir())
        if p.is_file()
    }
    written = (record.get("writes") or {}).get("files") or {}
    if {k.rsplit("/", 1)[1]: v for k, v in files.items()} != written:
        raise ValueError("the written polyMesh does not match OpenGrid's write record")
    if placement is not None:
        record["placement"] = place_mesh(poly, placement)
        dump_json(case_dir / "machine.json", record)
        files = {
            f"constant/polyMesh/{p.name}": hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(poly.iterdir())
            if p.is_file()
        }
    provenance = MeshProvenance(
        generator="opengrid",
        version=opengrid.__version__,
        topology="OH full annulus (cyclicAMI noOrdering)",
        native_to_solver=True,
        files={
            **files,
            **{
                name: hashlib.sha256((case_dir / name).read_bytes()).hexdigest()
                for name in ("machine.json", "machine-spec.json")
            },
        },
        cells=int(record["cells"]),
        points=int(record["points"]),
        perf=record["perf"],
    )
    dump_json(case_dir / "provenance.json", provenance.model_dump(mode="json", exclude_none=True))
    (case_dir / "mesh.key").write_text(key + "\n")
    return record


def _foam_vectors(vectors: np.ndarray) -> bytes:
    """Vectors as OpenGrid writes them: `(x y z)` lines, each component %.17e (every double round-trips) with Rust's
    exponent (e-2, e0)."""
    text = "".join(f"({a:.17e} {b:.17e} {c:.17e})\n" for a, b, c in np.asarray(vectors, float).tolist()).encode()
    return re.sub(rb"e\+?(-?)0*(?=\d)", rb"e\1", text)


def place_mesh(poly: Path, placement: Placement, chunk: int = 1 << 20) -> dict[str, Any]:
    """Move a polyMesh OpenGrid wrote in its frame (metres) into the assembly frame, in place: every point, and the
    rotationAxis, rotationCentre and separationVector of each coupled patch in boundary (topology, zones and the order of
    everything are unchanged). Returns the placement's record."""
    from itertools import islice

    rotation, shift = placement.rotation, placement.origin * MM
    placed = poly / "points.placed"
    with (poly / "points").open("rb") as src, placed.open("wb") as out:
        for line in src:  # the header, through the count and the opening parenthesis
            out.write(line)
            if line.strip() == b"(":
                break
        while lines := list(islice(src, chunk)):
            n = next((i for i, line in enumerate(lines) if not line.startswith(b"(")), len(lines))
            if n:
                q = np.fromstring(b"".join(lines[:n]).translate(None, b"()"), sep=" ").reshape(n, 3)
                out.write(_foam_vectors(placement.assembly(q, MM)))
            out.writelines(lines[n:])
    placed.replace(poly / "points")

    def vector(m: re.Match[str]) -> str:
        v = np.array([float(x) for x in m.group(2).split()]) @ rotation + (shift if m.group(1) == "rotationCentre" else 0.0)
        return f"{m.group(1)} {_foam_vectors(v[None]).decode().strip()};"

    boundary = poly / "boundary"
    text = boundary.read_text()
    moved = re.sub(r"\b(rotationAxis|rotationCentre|separationVector)\s+\(([^)]*)\)\s*;", vector, text)
    if moved != text:
        boundary.write_text(moved)
    return placement.record()


def opengrid_layout(
    case_dir: Path,
    rows: list[dict[str, Any]],
    record: dict[str, Any],
    hub: Any,
    shroud: Any,
    axis: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, Any]:
    """What write_case needs from a written OpenGrid mesh: patch roles, cells, the rotating row's total-pressure planes (m)
    about `axis` (machine_axis; +z through the origin when None) and the inlet annulus area (m2)."""
    turning = next(r for r in rows if r["rotating"])
    z0, z1 = turning["stations_mm"]
    o, ax = (np.zeros(3), np.array([0.0, 0.0, 1.0])) if axis is None else axis
    r_in = (
        float(np.interp(rows[0]["stations_mm"][0], *np.asarray(hub).T)),
        float(np.interp(rows[0]["stations_mm"][0], *np.asarray(shroud).T)),
    )
    roles = patch_roles(record)
    ami = {p for pair in record.get("ami_pairs", []) for p in pair["patches"]}
    written = set(patch_faces(case_dir))
    if written != set(roles) | ami:
        raise ValueError(
            f"the OpenGrid mesh's patches {sorted(written)} are not the machine's {sorted(set(roles) | ami)}"
        )
    return {
        "roles": roles,
        "ami_patches": sorted(ami),
        "cells": int(record["cells"]),
        "row_bands": [
            (turning["body"], (o + (z0 + ROW_PLANE_INSET_MM) * ax) * MM, (o + (z1 - ROW_PLANE_INSET_MM) * ax) * MM, 0.0)
        ],
        "inlet_area_m2": math.pi * (r_in[1] ** 2 - r_in[0] ** 2) * MM**2,
        "provenance": load_json(case_dir / "provenance.json"),
        "machine": {
            "verdict": record["verdict"],
            "cells": record["cells"],
            "points": record["points"],
            "streamed": record.get("streamed", False),
            "ami_pairs": record.get("ami_pairs", []),
            "perf_total_s": record["perf"]["total_wall_s"],
            "rows": [
                {
                    "id": r["id"],
                    "body": r["body"],
                    "template": r["template"],
                    "verdict": rr["verdict"],
                    "cells": rr["cells"],
                    "outlet_break_columns": r["outlet_break_columns"],
                    "breaks_in_outlet_mm": r["breaks_in_outlet_mm"],
                    "spec_semantic_sha256": r["spec"]["semantic_sha256"],
                }
                for r, rr in zip(rows, record["rows"])
            ],
        },
    }


def write_case(
    case_dir: Path,
    *,
    sim: Any,
    geom: Any,
    fluid: str,
    rotor: str | None,
    cell_mm: float,
    flow_m3s: float,
    omega: float,
    probes: list[list[float]],
    iterations: int,
    procs: int,
    turbulence_pct: float = TURBULENCE_PCT,
    regions: dict[str, int] | None = None,
    smoke: bool = False,
    pressure_drop_pa: float = 0.0,
    opengrid: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The case's dictionaries, fields and Allrun inputs. `opengrid` is opengrid_layout's record of a machine mesh already
    written to constant/polyMesh (the OpenGrid route); without it the case carries cfMesh's inputs."""
    boundary_mode = _boundary_mode(sim)
    machine_mode = _machine_mode(sim)
    operator_hash = None
    if sim.settings.get("operator_path"):
        import hashlib

        operator_path = Path(str(sim.settings["operator_path"]))
        if not operator_path.is_absolute():
            operator_path = geom.actx.design_dir / operator_path
        if not operator_path.is_file():
            raise ValueError(f"simulation {sim.id}: operator_path does not exist: {operator_path}")
        operator_hash = hashlib.sha256(operator_path.read_bytes()).hexdigest()
    if opengrid is None:
        from opencad.sim import openfoam_cfmesh

        mesher(sim)  # refuses a retired mesher or its settings
        mesh = openfoam_cfmesh.case(
            case_dir, sim=sim, geom=geom, fluid=fluid, rotor=rotor, cell_mm=cell_mm, regions=regions
        )
    else:
        shutil.rmtree(case_dir / "constant" / "triSurface", ignore_errors=True)
        mesh = {
            "mesher": "opengrid",
            "cell_mm": None,
            "layers": 0,
            "wall_resolved": True,
            "cells_estimate": opengrid["cells"],
            "patches": opengrid["roles"],
            "ami_patches": opengrid["ami_patches"],
            "patch_area_m2": {},
            "regions": {},
            "layer_sizing": "opengrid",
            "first_layer_mm": None,
            "machine": opengrid["machine"],
            "provenance": opengrid["provenance"],
        }
    roles, areas, n_layers = mesh["patches"], mesh["patch_area_m2"], mesh["layers"]
    rho, mu = _v(sim, "fluidDensity"), _v(sim, "fluidViscosity")
    nu = mu / rho
    inlets = [lab for lab, r in roles.items() if r == "inlet"]
    outlets = [lab for lab, r in roles.items() if r == "outlet"]
    rotating = [lab for lab, r in roles.items() if r in ("rotating_wall", "moving_wall")]
    walls = [lab for lab, r in roles.items() if r not in ("inlet", "outlet", "rotating_wall", "moving_wall")]
    zone = ""
    mrf = ""
    cyls, row_bands = [], []
    o, ax = np.zeros(3), np.array([0.0, 0.0, 1.0])
    # MRF sets the wall velocity only on faces inside the zone; a rotating wall outside it would stay still
    u_rotating = "type fixedValue; value uniform (0 0 0);"
    if rotor is not None and omega and opengrid is not None:
        o, ax = machine_axis(sim, geom, rotor)
        if machine_mode == "turbine" or sim.settings.get("smoke_primary_row", False):
            row_bands = list(opengrid["row_bands"])
        # cyclicAMIPolyPatch::coupled() is false in v2412: unlisted, MRF takes the rotor-side interface faces for rotating
        # walls and zeroes their relative flux, so the interface stops conserving mass
        fixed = walls + inlets + outlets + list(opengrid["ami_patches"])
        mrf = f"MRF1 {{ cellZone rotor; active yes; nonRotatingPatches ({' '.join(fixed)}); origin {_vec(o * MM)}; axis {_vec(ax)}; omega {omega:.9g}; }}"
        u_rotating = f"type rotatingWallVelocity; origin {_vec(o * MM)}; axis {_vec(ax)}; omega {omega:.9g}; value uniform (0 0 0);"
    elif rotor is not None and omega:
        rotation_joint = _rotation_joint(sim, geom, rotor)
        o, ax = geom.joint_axis(rotation_joint.name)
        _, r_max = geom.radial_extent(rotor)
        lo_r, hi_r = np.asarray(geom.bbox(rotor)[0]), np.asarray(geom.bbox(rotor)[1])
        corners = np.array(
            [[x, y, z] for x in (lo_r[0], hi_r[0]) for y in (lo_r[1], hi_r[1]) for z in (lo_r[2], hi_r[2])]
        )
        t = (corners - o) @ ax
        margin = float(sim.settings.get("mrf_margin_mm", max(0.5, 0.05 * r_max)))
        cyls = [((o + (t.min() - margin) * ax) * MM, (o + (t.max() + margin) * ax) * MM, (r_max + margin) * MM)]
        if machine_mode == "turbine" or sim.settings.get("smoke_primary_row", False):
            row_bands = [(rotor, *cyls[0])]
        bands = blade_bands(sim, geom, rotor, fluid, o, ax)
        cyls += [c for c in bands if c[2] > cyls[0][2]]
        cyls += _rotating_accessory_cylinders(case_dir, sim, geom, rotor, fluid, rotation_joint, o, ax, roles, cyls, omega)
        if bands:
            from opencad.assembly.joints import chain

            names = [
                b
                for b in sim.bodies
                if b not in (rotor, fluid) and rotation_joint.name in {j.name for j in chain(geom.contract, b)}
            ]
            row_bands += [(name, *band) for name, band in zip(names, bands)]
        zone = " ".join(
            f"{{ name rotor; type cellZoneSet; action {'add' if i else 'new'}; source cylinderToCell; p1 {_vec(p1)}; p2 {_vec(p2)}; "
            f"radius {r:.9g}; }}"
            for i, (p1, p2, r) in enumerate(cyls)
        )
        mrf = f"MRF1 {{ cellZone rotor; active yes; nonRotatingPatches ({' '.join(walls + inlets + outlets)}); origin {_vec(o * MM)}; axis {_vec(ax)}; omega {omega:.9g}; }}"
        u_rotating = f"type rotatingWallVelocity; origin {_vec(o * MM)}; axis {_vec(ax)}; omega {omega:.9g}; value uniform (0 0 0);"
    _write(case_dir / "system" / "topoSetDict", "dictionary", "topoSetDict", f"actions ( {zone} );")
    _write(case_dir / "constant" / "MRFProperties", "dictionary", "MRFProperties", mrf)
    _write(
        case_dir / "constant" / "transportProperties",
        "dictionary",
        "transportProperties",
        f"transportModel Newtonian; nu {nu:.9g};",
    )
    turbulence_model = str(sim.settings.get("turbulence_model", "kOmegaSST"))
    if turbulence_model not in ("kOmegaSST", "laminar"):
        raise ValueError(f"simulation {sim.id}: unsupported OpenFOAM turbulence_model {turbulence_model!r}")
    turbulence_properties = (
        "simulationType laminar;"
        if turbulence_model == "laminar"
        else "simulationType RAS; RAS { RASModel kOmegaSST; turbulence on; printCoeffs off; }"
    )
    _write(case_dir / "constant" / "turbulenceProperties", "dictionary", "turbulenceProperties", turbulence_properties)
    d_in = float(sim.settings.get("inlet_diameter_mm", 10.0)) * MM
    area_in = math.pi * d_in**2 / 4
    u_in = flow_m3s / area_in
    pressure_driven = boundary_mode in ("ambient_open", "reservoir_backpressure")
    turbulence_speed = float(sim.settings.get("ambient_turbulence_speed_m_s", 1.0)) if pressure_driven else abs(u_in)
    turbulence_length = (
        float(sim.settings.get("ambient_turbulence_length_mm", 1.0)) * MM if pressure_driven else 0.07 * d_in
    )
    k_in = 1.5 * (turbulence_pct / 100.0 * turbulence_speed) ** 2
    om_in = math.sqrt(k_in) / (0.09**0.25 * turbulence_length)
    initial_axial_velocity = float(sim.settings.get("initial_axial_velocity_m_s", 0.0))
    initial_velocity = _vec(ax * initial_axial_velocity)
    initial_pressure_fraction = float(sim.settings.get("initial_pressure_fraction", 0.0))
    if not 0 <= initial_pressure_fraction <= 1:
        raise ValueError(f"simulation {sim.id}: initial_pressure_fraction must be in [0, 1]")
    velocity_ports = (
        {
            "inlet": f"type pressureInletOutletVelocity; value uniform {initial_velocity};",
            "outlet": f"type pressureInletOutletVelocity; value uniform {initial_velocity};",
        }
        if pressure_driven
        else {
            "inlet": f"type flowRateInletVelocity; volumetricFlowRate {flow_m3s:.9g}; value uniform (0 0 0);",
            "outlet": "type inletOutlet; inletValue uniform (0 0 0); value uniform (0 0 0);",
        }
    )
    pressure_inlet_mode = str(sim.settings.get("pressure_inlet_mode", "total"))
    if pressure_inlet_mode not in ("total", "static"):
        raise ValueError(f"simulation {sim.id}: unsupported pressure_inlet_mode {pressure_inlet_mode!r}")
    # reservoir_backpressure's outlet: a fixed static pressure (the default), or a reservoir at total pressure 0, which is
    # the well-posed boundary wherever flow can enter there (a reversed reservoir fixture); on outflow both hold p = 0
    pressure_outlet_mode = str(sim.settings.get("pressure_outlet_mode", "static"))
    if pressure_outlet_mode not in ("static", "total"):
        raise ValueError(f"simulation {sim.id}: unsupported pressure_outlet_mode {pressure_outlet_mode!r}")
    if boundary_mode == "ambient_open":
        pressure_ports = {
            "inlet": "type totalPressure; p0 uniform 0; value uniform 0;",
            "outlet": "type totalPressure; p0 uniform 0; value uniform 0;",
        }
    elif boundary_mode == "reservoir_backpressure":
        inlet_pressure = pressure_drop_pa / rho
        pressure_ports = {
            "inlet": (
                f"type totalPressure; p0 uniform {inlet_pressure:.9g}; value uniform {inlet_pressure:.9g};"
                if pressure_inlet_mode == "total"
                else f"type fixedValue; value uniform {inlet_pressure:.9g};"
            ),
            "outlet": (
                "type totalPressure; p0 uniform 0; value uniform 0;"
                if pressure_outlet_mode == "total"
                else "type fixedValue; value uniform 0;"
            ),
        }
    else:
        pressure_ports = {"inlet": "type zeroGradient;", "outlet": "type fixedValue; value uniform 0;"}
    # the interior starts initial_pressure_fraction of the way from the downstream reservoir to the upstream one; with a negative
    # drop (a reversed fixture) the inlet port is downstream, so both directions start alike (0 at the default fraction)
    drop = pressure_drop_pa / rho if boundary_mode == "reservoir_backpressure" else 0.0
    initial_pressure = drop * initial_pressure_fraction if drop >= 0 else drop * (1.0 - initial_pressure_fraction)
    turbulence_ports = {
        "inlet": (
            f"type inletOutlet; inletValue uniform {k_in:.9g}; value uniform {k_in:.9g};"
            if pressure_driven
            else f"type fixedValue; value uniform {k_in:.9g};"
        ),
        "outlet": f"type inletOutlet; inletValue uniform {k_in:.9g}; value uniform {k_in:.9g};",
    }
    omega_ports = {
        "inlet": (
            f"type inletOutlet; inletValue uniform {om_in:.9g}; value uniform {om_in:.9g};"
            if pressure_driven
            else f"type fixedValue; value uniform {om_in:.9g};"
        ),
        "outlet": f"type inletOutlet; inletValue uniform {om_in:.9g}; value uniform {om_in:.9g};",
    }
    bc = {
        "U": (
            "volVectorField",
            "[0 1 -1 0 0 0 0]",
            f"uniform {initial_velocity}",
            {**velocity_ports, "rotating_wall": u_rotating, "wall": "type noSlip;"},
        ),
        "p": (
            "volScalarField",
            "[0 2 -2 0 0 0 0]",
            f"uniform {initial_pressure:.9g}",
            {**pressure_ports, "rotating_wall": "type zeroGradient;", "wall": "type zeroGradient;"},
        ),
    }
    if turbulence_model == "kOmegaSST":
        bc.update(
            {
                "k": (
                    "volScalarField",
                    "[0 2 -2 0 0 0 0]",
                    f"uniform {k_in:.9g}",
                    {
                        **turbulence_ports,
                        "rotating_wall": f"type kqRWallFunction; value uniform {k_in:.9g};",
                        "wall": f"type kqRWallFunction; value uniform {k_in:.9g};",
                    },
                ),
                "omega": (
                    "volScalarField",
                    "[0 0 -1 0 0 0 0]",
                    f"uniform {om_in:.9g}",
                    {
                        **omega_ports,
                        "rotating_wall": f"type omegaWallFunction; value uniform {om_in:.9g};",
                        "wall": f"type omegaWallFunction; value uniform {om_in:.9g};",
                    },
                ),
                "nut": (
                    "volScalarField",
                    "[0 2 -1 0 0 0 0]",
                    "uniform 0",
                    {
                        "inlet": "type calculated; value uniform 0;",
                        "outlet": "type calculated; value uniform 0;",
                        "rotating_wall": "type nutkWallFunction; value uniform 0;",
                        "wall": "type nutkWallFunction; value uniform 0;",
                    },
                ),
            }
        )
    for field, (cls, dim, internal, by_role) in bc.items():
        patches = "\n".join(
            f"    {lab} {{ {by_role['rotating_wall' if r in ('rotating_wall', 'moving_wall') else (r if r in ('inlet', 'outlet') else 'wall')]} }}"
            for lab, r in roles.items()
        )
        _write(
            case_dir / "0" / field,
            cls,
            field,
            f'dimensions {dim};\ninternalField {internal};\nboundaryField {{\n{patches}\n    ".*" {{ type zeroGradient; }}\n'
            '#includeEtc "caseDicts/setConstraintTypes"\n}',
        )
    fo = []
    if inlets or outlets:
        fo.append(f"""totalPressureField
        {{ type pressure; libs (fieldFunctionObjects); mode total; field p; U U; rho rhoInf; rhoInf {rho:.9g};
          result totalPressurePa; executeControl timeStep; executeInterval 1; writeControl none; }}""")
    for tag, labs in (("pIn", inlets), ("pOut", outlets)):
        for lab in labs:
            fo.append(
                f"{tag}_{lab} {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 10; log false; writeFields false; "
                f"regionType patch; name {lab}; operation areaAverage; fields (p); }}"
            )
            fo.append(
                f"pt{tag[1:]}_{lab} {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 10; log false; writeFields false; "
                f"regionType patch; name {lab}; operation weightedAverage; weightField phi; fields (totalPressurePa); }}"
            )
            fo.append(
                f"e{tag[1:]}_{lab} {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 10; log false; writeFields false; "
                f"regionType patch; name {lab}; operation weightedSum; weightField phi; fields (totalPressurePa); }}"
            )
            fo.append(
                f"q{tag[1:]}_{lab} {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 10; log false; writeFields false; "
                f"regionType patch; name {lab}; operation sum; fields (phi); }}"
            )
    if rotating and rotor is not None:
        o, _ = geom.joint_axis(_rotation_joint(sim, geom, rotor).name)
        fo.append(
            f"torque {{ type forces; libs (forces); writeControl timeStep; writeInterval 10; log false; patches ({' '.join(rotating)}); rho rhoInf; rhoInf {rho:.9g}; CofR {_vec(o * MM)}; }}"
        )
    if probes:
        fo.append(
            f"probes {{ type probes; libs (sampling); writeControl timeStep; writeInterval 10; fields (U p); probeLocations ({' '.join(_vec(np.asarray(p) * MM) for p in probes)}); }}"
        )
    if n_layers:
        fo.append(
            "yPlusField { type yPlus; libs (fieldFunctionObjects); executeControl writeTime; writeControl writeTime; }"
        )
    if smoke:
        fo.append(smoke_functions(rotating=rotating, axis=ax, rho=rho, rows=row_bands))
    fo.append(
        write_observation_support(
            case_dir,
            inlets=inlets,
            outlets=outlets,
            rotating=rotating if rotor is not None else [],
            axis=ax,
            rho=rho,
            omega=omega,
            min_iterations=int(sim.settings.get("min_iterations", 300)),
            iterations=iterations,
            pressure_abs_tol=float(sim.settings.get("pressure_drift_abs_pa", 0.01)),
            flow_abs_tol=float(sim.settings.get("flow_drift_abs_m3_s", 1e-6)),
            torque_abs_tol=float(sim.settings.get("torque_drift_abs_nm", 1e-6)),
            force_iteration_limit=bool(sim.settings.get("force_iteration_limit", False)),
        )
    )
    functions = "\n    ".join(fo)
    _write(
        case_dir / "system" / "controlDict",
        "dictionary",
        "controlDict",
        f"""
application simpleFoam; startFrom latestTime; startTime 0; stopAt endTime; endTime {iterations}; deltaT 1;
writeControl timeStep; writeInterval 250; purgeWrite 2; writeFormat binary; writePrecision 8; writeCompression off; timeFormat general; timePrecision 6; runTimeModifiable false;
functions
{{
    {functions}
}}
""",
    )
    momentum_scheme = str(sim.settings.get("momentum_scheme", "linearUpwind"))
    if momentum_scheme not in ("linearUpwind", "upwind"):
        raise ValueError(f"simulation {sim.id}: unsupported momentum_scheme {momentum_scheme!r}")
    momentum_div = "bounded Gauss linearUpwind limited" if momentum_scheme == "linearUpwind" else "bounded Gauss upwind"
    velocity_relaxation = float(sim.settings.get("velocity_relaxation", 0.8))
    pressure_relaxation = float(sim.settings.get("pressure_relaxation", 1.0))
    if not 0 < velocity_relaxation <= 1 or not 0 < pressure_relaxation <= 1:
        raise ValueError(f"simulation {sim.id}: relaxation factors must be in (0, 1]")
    consistent_simple = bool(sim.settings.get("consistent_simple", True))
    pressure_solver = str(sim.settings.get("pressure_solver", "GAMG"))
    if pressure_solver not in ("GAMG", "smoothSolver"):
        raise ValueError(f"simulation {sim.id}: unsupported pressure_solver {pressure_solver!r}")
    pressure_config = (
        "solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.05;"
        if pressure_solver == "GAMG"
        else "solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.05;"
    )
    potential_initialise = bool(sim.settings.get("potential_initialise", False))
    _write(
        case_dir / "system" / "fvSchemes",
        "dictionary",
        "fvSchemes",
        f"""
ddtSchemes {{ default steadyState; }}
gradSchemes {{ default Gauss linear; limited cellLimited Gauss linear 1; grad(U) $limited; grad(k) $limited; grad(omega) $limited; }}
divSchemes {{ default none; div(phi,U) {momentum_div}; turbulence bounded Gauss upwind; div(phi,k) $turbulence; div(phi,omega) $turbulence;
    div((nuEff*dev2(T(grad(U))))) Gauss linear; }}
laplacianSchemes {{ default Gauss linear limited corrected 0.33; }}
interpolationSchemes {{ default linear; }}
snGradSchemes {{ default limited corrected 0.33; }}
wallDist {{ method meshWave; }}
""",
    )
    _write(
        case_dir / "system" / "fvSolution",
        "dictionary",
        "fvSolution",
        f"""
// potentialInitialise {str(potential_initialise).lower()}
solvers {{ p {{ {pressure_config} }} Phi {{ solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0; }} "(U|k|omega)" {{ solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }} }}
SIMPLE {{ nNonOrthogonalCorrectors {int(sim.settings.get("non_orthogonal_correctors", 1))}; consistent {"yes" if consistent_simple else "no"}; }}
relaxationFactors {{ equations {{ U {velocity_relaxation:g}; ".*" {velocity_relaxation:g}; }} fields {{ p {pressure_relaxation:g}; }} }}
""",
    )
    _write(
        case_dir / "system" / "decomposeParDict",
        "dictionary",
        "decomposeParDict",
        f"numberOfSubdomains {procs}; method scotch;",
    )
    if opengrid is not None:
        _write(case_dir / "system" / "yPlusDict", "dictionary", "yPlusDict", yplus_dict(walls + rotating))
    inlet_area = opengrid["inlet_area_m2"] if opengrid is not None else sum(areas.get(lab, 0.0) for lab in inlets)
    return {
        **mesh,
        "mrf_cylinders": [{"p1": p1.tolist(), "p2": p2.tolist(), "radius": r} for p1, p2, r in cyls],
        "rotor_origin_m": (o * MM).tolist(),
        "rotor_axis": ax.tolist(),
        "blade_rows": [row[0] for row in row_bands],
        "rho": rho,
        "nu": nu,
        "u_inlet": u_in,
        "flow_m3s": flow_m3s,
        "omega": omega,
        "boundary_mode": boundary_mode,
        "machine_mode": machine_mode,
        "reservoir_pressure_drop_pa": pressure_drop_pa,
        "reduction_operator_hash": operator_hash,
        "acceptance_key": _acceptance_key(sim),
        "turbulence_model": turbulence_model,
        "power_resolution_w": float(sim.settings.get("power_resolution_w", 1e-9)),
        "rotation_joint": _rotation_joint(sim, geom, rotor).name if rotor is not None else None,
        "inlet_turbulence_pct": turbulence_pct,
        "turbulence_reference_speed_m_s": turbulence_speed,
        "inlet_area_m2": inlet_area,
        "momentum_scheme": momentum_scheme,
        "velocity_relaxation": velocity_relaxation,
        "pressure_relaxation": pressure_relaxation,
        "consistent_simple": consistent_simple,
        "pressure_solver": pressure_solver,
        "potential_initialise": potential_initialise,
        "pressure_inlet_mode": pressure_inlet_mode,
        **({"pressure_outlet_mode": pressure_outlet_mode} if pressure_outlet_mode != "static" else {}),
        "initial_axial_velocity_m_s": initial_axial_velocity,
        "initial_pressure_fraction": initial_pressure_fraction,
        "force_iteration_limit": bool(sim.settings.get("force_iteration_limit", False)),
        "inlet_dynamic_pa": 0.5 * rho * (flow_m3s / inlet_area) ** 2
        if boundary_mode == "prescribed_flow" and inlet_area > 0
        else None,
    }


SCRIPT = """source {bashrc}
set -e
cd /case
progress() {{
    printf '{{"phase":"%s","updated":%s}}\\n' "$1" "$(date +%s)" > progress.json.tmp
    mv progress.json.tmp progress.json
}}
progress startup
export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
if [ -f parallel-checkpoint.tar ]; then
    tar -xf parallel-checkpoint.tar
    rm -f parallel-checkpoint.tar
fi
if ! cmp -s mesh.key mesh.request; then
{mesh}
else
{native_check}    oldProcs=$(find . -maxdepth 1 -type d -name 'processor[0-9]*' | wc -l)
    if [ "$oldProcs" -gt 0 ] && {{ [ "$oldProcs" -ne {procs} ] || [ -e .solve-reset ]; }}; then
        {reconstruct_mesh}
        if [ ! -e .solve-reset ]; then reconstructPar -latestTime > log.reconstructPar 2>&1; fi
        rm -rf processor[0-9]*
    fi
    if [ {procs} -gt 1 ]; then
        if [ ! -d processor0 ]; then decomposePar -force -latestTime > log.decomposePar 2>&1; fi
        {topo_set_parallel}
    else
        {topo_set}
    fi
fi
if [ {mesh_only} -eq 1 ]; then
    progress complete
    exit 0
fi
rm -f .solve-reset
progress preprocess
export FOAM_USER_LIBBIN=/case/lib
mkdir -p "$FOAM_USER_LIBBIN"
{{ uname -m; echo "$WM_OPTIONS"; sha256sum observationSupport/observations.C observationSupport/Make/files observationSupport/Make/options; }} > observationSupport/source.new
if [ ! -f lib/libopencadObservables.so ] || ! cmp -s observationSupport/source.new observationSupport/source.built; then
    if [ -n "$WM_OPTIONS" ]; then rm -rf "observationSupport/Make/$WM_OPTIONS"; fi
    wmake libso observationSupport > log.wmake 2>&1
    mv observationSupport/source.new observationSupport/source.built
fi
if [ {potential_initialise} -eq 1 ]; then
    progress initialise
    if [ {procs} -gt 1 ]; then
        mpirun -np {procs} potentialFoam -parallel -initialiseUBCs > log.potentialFoam 2>&1
    else
        potentialFoam -initialiseUBCs > log.potentialFoam 2>&1
    fi
fi
progress solver
if [ {procs} -gt 1 ]; then
    mpirun -np {procs} simpleFoam -parallel >> log.simpleFoam 2>&1
    progress postprocess
{post_parallel}    {reconstruct_mesh}
    reconstructPar -latestTime > log.reconstructPar 2>&1
else
    simpleFoam >> log.simpleFoam 2>&1
{post_serial}fi
progress complete
"""
# a wall-resolved (native) mesh's y+ is written after the solve, outside the solve key; its failure never fails the solve
YPLUS = "simpleFoam{parallel} -postProcess -dict system/yPlusDict -latestTime > log.yPlus 2>&1 || true"


def script(
    procs: int,
    *,
    bashrc: str = BASHRC,
    mesh_only: bool = False,
    potential_initialise: bool = False,
    native: bool = False,
    settings: dict[str, Any] | None = None,
) -> str:
    """The case's Allrun: mesh (cfMesh's cartesianMesh with its OpenMP threads, then decompose), then solve at procs. A native
    case (the OpenGrid route) arrives meshed: stock checkMesh reads it once per mesh key, and nothing rewrites
    constant/polyMesh, so the solver reads the files its MeshProvenance hashes."""
    if native:
        mesh = '    echo "constant/polyMesh is not the requested native mesh" >&2\n    exit 3'
        native_check = (
            "    if ! cmp -s mesh.key mesh.checked; then\n"
            "        progress mesh\n"
            "        checkMesh -allGeometry -allTopology -noFunctionObjects > log.checkMesh 2>&1 || true\n"
            "        cp mesh.key mesh.checked\n"
            "    fi\n"
        )
    else:
        from opencad.sim import openfoam_cfmesh

        mesh = openfoam_cfmesh.mesh_script(procs, settings or {})
        native_check = ""
    return SCRIPT.format(
        bashrc=bashrc,
        procs=procs,
        mesh=mesh,
        mesh_only=int(mesh_only),
        potential_initialise=int(potential_initialise),
        native_check=native_check,
        reconstruct_mesh=":" if native else "reconstructParMesh -constant > log.reconstructParMesh 2>&1",
        topo_set=":" if native else "topoSet > log.topoSet 2>&1",
        topo_set_parallel=":" if native else f"mpirun -np {procs} topoSet -parallel > log.topoSet 2>&1",
        post_parallel=f"    mpirun -np {procs} {YPLUS.format(parallel=' -parallel')}\n" if native else "",
        post_serial=f"    progress postprocess\n    {YPLUS.format(parallel='')}\n" if native else "",
    )


def _start(path: Path) -> float:
    try:
        return float(path.parent.name)
    except ValueError:
        return -1.0


def _table(case_dir: Path, name: str, fname: str) -> np.ndarray:
    """A function object's rows (time first, vector parentheses dropped) across every start-time directory (a run restarted from a
    later time writes a new one); later rows replace earlier ones from the same iteration on. A start whose header differs (the
    object samples other points or columns since that restart) begins the history again."""
    out, header = np.empty((0, 0)), None
    for path in sorted((case_dir / "postProcessing" / name).glob(f"*/{fname}"), key=_start):
        lines = path.read_text(errors="replace").splitlines()
        rows = [ln.replace("(", " ").replace(")", " ").split() for ln in lines if ln.strip() and not ln.startswith("#")]
        tab = np.asarray(rows, float) if rows else np.empty((0, 0))
        head = [ln.split() for ln in lines if ln.startswith("#")]
        if header is not None and head != header:
            out = np.empty((0, 0))
        header = head
        if tab.size:
            out = np.vstack([out[out[:, 0] < tab[0, 0]], tab]) if out.size else tab
    return out


def probe_header(case_dir: Path) -> tuple[np.ndarray, list[int]] | None:
    """The latest probes table's points (m) and the indices it marks not found, from its `# Probe i (x y z)` header lines."""
    paths = sorted((case_dir / "postProcessing" / "probes").glob("*/p"), key=_start)
    if not paths:
        return None
    found = re.findall(r"^# Probe (\d+) \(([^)]*)\)(.*)$", paths[-1].read_text(errors="replace"), flags=re.MULTILINE)
    if not found:
        return None
    points = np.asarray([[float(v) for v in xyz.split()] for _, xyz, _ in found], float)
    return points, [int(i) for i, _, rest in found if "not found" in rest.lower()]


def _digest(case_dir: Path, files: list[Path], extra: str = "") -> str:
    import hashlib

    h = hashlib.sha256(extra.encode())
    for f in files:
        if f.is_file():
            h.update(f.relative_to(case_dir).as_posix().encode())
            h.update(b"\0")
            h.update(f.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def _mesh_key(case_dir: Path) -> str:
    """cfMesh's inputs: the fluid surface and its dictionaries (a file that is absent adds nothing, so the key of a case built
    before snappyHexMesh's dictionaries left this list is unchanged)."""
    return _digest(
        case_dir,
        [case_dir / "constant" / "triSurface" / "fluid.stl", case_dir / "system" / "meshDict"]
        + sorted((case_dir / "system").glob("meshDict.retry*")),
    )


def _functions(case_dir: Path) -> str:
    """controlDict's functions block without its marked stopping controls."""
    control = (case_dir / "system" / "controlDict").read_text()
    match = re.search(r"\bfunctions\s*\{", control)
    functions = ""
    if match:
        depth = 1
        for end in range(match.end(), len(control)):
            depth += (control[end] == "{") - (control[end] == "}")
            if depth == 0:
                functions = control[match.end() : end]
                break
    return re.sub(r"// opencad stopping begin.*?// opencad stopping end", "", functions, flags=re.DOTALL)


def function_objects(functions: str) -> list[tuple[str, str]]:
    """(text, type) of each top-level `name { ... }` entry of a functions block; the type is the entry's own `type`, not a
    nested dictionary's."""
    out, depth, begin = [], 0, None
    for i, ch in enumerate(functions):
        if depth == 0 and begin is None and not ch.isspace():
            begin = i
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and begin is not None:
                text = functions[begin : i + 1]
                body = text[text.index("{") + 1 : -1]
                while re.search(r"\{[^{}]*\}", body):
                    body = re.sub(r"\{[^{}]*\}", "", body)
                kind = re.search(r"\btype\s+(\w+)\s*;", body)
                out.append((text.strip(), kind.group(1) if kind else ""))
                begin = None
    return out


def _solve_files(case_dir: Path) -> list[Path]:
    return [
        # Allrun's mesh stage writes 0/cellToRegion after started.json records the key.
        *sorted(p for p in (case_dir / "0").glob("*") if p.name != "cellToRegion"),
        *sorted((case_dir / "constant").glob("*Properties")),
        *(case_dir / "system" / name for name in ("fvSchemes", "fvSolution", "topoSetDict")),
    ]


def _solve_key(case_dir: Path, mesh_key: str | None = None) -> str:
    """Only physical/numerical inputs and the function objects that change the solution or feed its stop controls; resource,
    checkpoint and stopping controls and sampling-only objects (SAMPLING_TYPES) are excluded."""
    kept = "\n".join(text for text, kind in function_objects(_functions(case_dir)) if kind not in SAMPLING_TYPES)
    return _digest(case_dir, _solve_files(case_dir), (mesh_key or _mesh_key(case_dir)) + kept)


def _legacy_solve_key(case_dir: Path, mesh_key: str | None = None) -> str:
    """The solve key before SOLVE_KEY_FORM 2, which hashed every function object, sampling included."""
    return _digest(case_dir, _solve_files(case_dir), (mesh_key or _mesh_key(case_dir)) + _functions(case_dir))


def migrate_solve_key(case_dir: Path, *, write: bool = True) -> dict[str, str]:
    """Re-key the start and result markers written before SOLVE_KEY_FORM 2. A marker whose key its case's own inputs still
    reproduce takes the current form of the key over those inputs (the old one kept as legacy_solve_key), so the finished or
    partial solve stays satisfied or resumable when only its sampling changes; a marker they do not reproduce is left as it is
    and matches nothing. Returns each re-keyed marker's new key."""
    out = {}
    if not (case_dir / "system" / "controlDict").is_file():
        return out
    for name in ("started.json", "result.json"):
        marker = _marker(case_dir, name)
        if not marker.get("solve_key") or marker.get("solve_key_form") == SOLVE_KEY_FORM:
            continue
        if _legacy_solve_key(case_dir, marker.get("mesh_key")) != marker["solve_key"]:
            continue
        out[name] = _solve_key(case_dir, marker.get("mesh_key"))
        if write:
            dump_json(
                case_dir / name,
                {
                    **marker,
                    "solve_key": out[name],
                    "legacy_solve_key": marker["solve_key"],
                    "solve_key_form": SOLVE_KEY_FORM,
                },
            )
    return out


def _stop_reason(text: str) -> str:
    text = re.split(r"^Time = ", text, flags=re.MULTILINE)[-1]  # appended restart logs may contain an earlier stop
    # v2412 prints a construction banner for every control, including controls that never fire. Bound the executing block so
    # an observableStop banner cannot claim iterationLimit's later "Stopping calculation" as observable convergence.
    blocks = re.finditer(
        r"^runTimeControl\s+(\w+)\s+(?:output|write):(?P<body>.*?)(?=^runTimeControl\b|^Time =|\Z)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    for block in blocks:
        name, body = block.group(1), block.group("body")
        if name in ("observableStop", "observableConvergence") and (
            "Stopping calculation" in body
            or name == "observableConvergence"
            and re.search(r"^\s+Satisfied\s*$", body, re.MULTILINE)
        ):
            return "observable_convergence"
    if "SIMPLE solution converged" in text:
        return "residual_convergence"
    return "iterations"


def patch_faces(case_dir: Path) -> dict[str, int]:
    """Face count per physical patch of the final serial or distributed mesh.

    A parallel mesh-only run keeps ``processor*`` directories for reuse by the
    solve, so the physical patches are summed across the processor meshes
    (processor interfaces ignored) whenever they exist.
    """

    def read(path: Path) -> dict[str, int]:
        if not path.exists():
            return {}
        return {
            m.group(1): int(m.group(2))
            for m in re.finditer(r"(\w+)\s*\{[^}]*?nFaces\s+(\d+);", path.read_text(errors="replace"))
            if not m.group(1).startswith("procBoundary")
        }

    distributed = sorted(case_dir.glob("processor*/constant/polyMesh/boundary"))
    if distributed:
        counts: dict[str, int] = {}
        for path in distributed:
            for name, faces in read(path).items():
                counts[name] = counts.get(name, 0) + faces
        return counts
    return read(case_dir / "constant" / "polyMesh" / "boundary")


def parse_results(case_dir: Path, rho: float, omega: float) -> dict[str, Any]:
    """Iteration histories of the function objects (patch pressures in Pa, patch flows, rotor moment, probes) with the patch values as
    their means over the last TAIL of the iterations; residuals, iterations and convergence from the solver log; the mesh's cells."""
    out: dict[str, Any] = {
        "patch_pressure_pa": {},
        "patch_total_pressure_pa": {},
        "patch_flow_m3s": {},
        "patch_mechanical_power_w": {},
        "history": {},
    }
    h = out["history"]
    for d in sorted((case_dir / "postProcessing").glob("*")) if (case_dir / "postProcessing").exists() else []:
        kind, _, lab = d.name.partition("_")
        if kind not in ("pIn", "pOut", "ptIn", "ptOut", "eIn", "eOut", "qIn", "qOut"):
            continue
        tab = _table(case_dir, d.name, "surfaceFieldValue.dat")
        if not tab.size:
            continue
        if kind in ("pIn", "pOut"):
            h[f"time_p_{lab}"] = tab[:, 0]
            h[f"p_{lab}"] = rho * tab[:, -1]
            out["patch_pressure_pa"][lab] = tail(h[f"p_{lab}"])["mean"]
        elif kind in ("ptIn", "ptOut"):
            h[f"time_pt_{lab}"] = tab[:, 0]
            h[f"pt_{lab}"] = tab[:, -1]
            out["patch_total_pressure_pa"][lab] = tail(h[f"pt_{lab}"])["mean"]
        elif kind in ("eIn", "eOut"):
            h[f"time_energy_{lab}"] = tab[:, 0]
            h[f"energy_{lab}"] = tab[:, -1]
            out["patch_mechanical_power_w"][lab] = tail(h[f"energy_{lab}"])["mean"]
        elif kind in ("qIn", "qOut"):
            h[f"time_q_{lab}"] = tab[:, 0]
            h[f"q_{lab}"] = tab[:, -1]
            out["patch_flow_m3s"][lab] = tail(h[f"q_{lab}"])["mean"]
    tab = _table(case_dir, "torque", "moment.dat")
    if tab.size:
        h["time_moment"] = tab[:, 0]
        h["moment"] = tab[:, 1:4]
        samples = tail(tab[:, 1])["samples"]
        out["moment_nm"] = h["moment"][-samples:].mean(axis=0).tolist()
        if tab.shape[1] >= 10:
            h["pressure_moment"] = tab[:, 4:7]
            h["viscous_moment"] = tab[:, 7:10]
            out["pressure_moment_nm"] = h["pressure_moment"][-samples:].mean(axis=0).tolist()
            out["viscous_moment_nm"] = h["viscous_moment"][-samples:].mean(axis=0).tolist()
    tab = _table(case_dir, "probes", "U")
    if tab.size:
        h["time_probe_u"] = tab[:, 0]
        h["probe_u"] = tab[:, 1:].reshape(len(tab), -1, 3)
    tab = _table(case_dir, "probes", "p")
    if tab.size:
        h["time_probe_p"] = tab[:, 0]
        h["probe_p"] = rho * tab[:, 1:]
    header = probe_header(case_dir)
    if header is not None:
        h["probe_points_m"], h["probe_not_found"] = header
    log = case_dir / "log.simpleFoam"
    if log.exists():
        text = log.read_text(errors="replace")
        res = {}
        for fld in ("Ux", "Uy", "Uz", "p", "k", "omega"):
            m = re.findall(rf"Solving for {fld}, Initial residual = ([0-9.eE+-]+)", text)
            if m:
                res[fld] = float(m[-1])
        out["final_residuals"] = res
        times = re.findall(r"^Time = ([0-9.eE+-]+)", text, flags=re.MULTILINE)
        out["iterations"] = int(float(times[-1])) if times else 0
        out["stop_reason"] = _stop_reason(text)
        out["converged"] = out["stop_reason"] in ("observable_convergence", "residual_convergence")
    cm = case_dir / "log.checkMesh"
    if cm.exists():
        m = re.search(r"cells:\s+(\d+)", cm.read_text(errors="replace"))
        out["cells"] = int(m.group(1)) if m else None
        out["mesh_ok"] = "Mesh OK." in cm.read_text(errors="replace")
    return out


def _history(
    o: Any,
    h: dict[str, Any],
    info: dict[str, Any],
    geom: Any,
    rotor: str | None,
    omega: float,
    probe_obs: list[Any],
    columns: dict[str, list[int]] | None = None,
    by_id: dict[str, Any] | None = None,
) -> np.ndarray | None:
    """An observable's value at every written iteration of one run."""
    if columns is None:
        columns = {p.id: [i] for i, p in enumerate(probe_obs)}
    series = _series(o, h, info, geom, rotor, omega, columns, by_id or {})
    return None if series is None else series[1]


def _series(
    o: Any,
    h: dict[str, Any],
    info: dict[str, Any],
    geom: Any,
    rotor: str | None,
    omega: float,
    columns: dict[str, list[int]],
    by_id: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray] | None:
    """(iterations, values) of an observable over one run: a probe observable's per-sample mean over its probe columns,
    a difference (`of`) the per-sample difference of its operands at their shared iterations."""

    def common(entries: list[tuple[str, np.ndarray, np.ndarray]]) -> tuple[np.ndarray, list[str], np.ndarray] | None:
        if not entries:
            return None
        shared = set(map(float, entries[0][1]))
        for _, times, _ in entries[1:]:
            shared &= set(map(float, times))
        times = np.asarray(sorted(shared), float)
        if not len(times):
            return None
        rows = []
        for _, source_times, values in entries:
            index = {float(t): i for i, t in enumerate(source_times)}
            rows.append(np.asarray([values[index[float(t)]] for t in times]))
        return times, [lab for lab, _, _ in entries], np.asarray(rows)

    def entries(prefix: str, roles: tuple[str, ...]) -> list[tuple[str, np.ndarray, np.ndarray]]:
        out = []
        for lab, role in info["patches"].items():
            key = f"{prefix}_{lab}"
            if role in roles and key in h:
                values = np.asarray(h[key])
                times = np.asarray(h.get(f"time_{prefix}_{lab}", np.arange(len(values))), float)
                out.append((lab, times, values))
        return out

    def area_mean(prefix: str, role_name: str) -> tuple[np.ndarray, np.ndarray] | None:
        aligned = common(entries(prefix, (role_name,)))
        if aligned is None:
            return None
        times, labs, values = aligned
        weights = np.asarray([info.get("patch_area_m2", {}).get(lab, 1.0) for lab in labs], float)
        return times, np.average(values, axis=0, weights=weights)

    def flux_mean(prefix: str, role_name: str) -> tuple[np.ndarray, np.ndarray] | None:
        value_rows = entries(prefix, (role_name,))
        flux_rows = {lab: (times, values) for lab, times, values in entries("q", (role_name,))}
        joined = [(f"{lab}:value", times, values) for lab, times, values in value_rows if lab in flux_rows]
        joined += [(f"{lab}:flux", *flux_rows[lab]) for lab, _, _ in value_rows if lab in flux_rows]
        aligned = common(joined)
        if aligned is None:
            return area_mean(prefix, role_name)
        times, names, values = aligned
        by_name = {name: values[i] for i, name in enumerate(names)}
        labs = [lab for lab, _, _ in value_rows if lab in flux_rows]
        field = np.asarray([by_name[f"{lab}:value"] for lab in labs])
        weights = np.abs(np.asarray([by_name[f"{lab}:flux"] for lab in labs]))
        denominator = weights.sum(axis=0)
        mean = np.divide(
            (field * weights).sum(axis=0), denominator, out=np.full(len(times), np.nan), where=denominator > 1e-15
        )
        return times, mean

    def sum_series(prefix: str, roles: tuple[str, ...]) -> tuple[np.ndarray, np.ndarray] | None:
        aligned = common(entries(prefix, roles))
        return None if aligned is None else (aligned[0], aligned[2].sum(axis=0))

    def subtract(
        a: tuple[np.ndarray, np.ndarray] | None, b: tuple[np.ndarray, np.ndarray] | None
    ) -> tuple[np.ndarray, np.ndarray] | None:
        if a is None or b is None:
            return None
        aligned = common([("a", *a), ("b", *b)])
        return None if aligned is None else (aligned[0], aligned[2][0] - aligned[2][1])

    rise_series = subtract(area_mean("p", "outlet"), area_mean("p", "inlet"))
    rise = rise_series[1] if rise_series is not None else None
    total_drop_series = subtract(flux_mean("pt", "inlet"), flux_mean("pt", "outlet"))
    total_drop = total_drop_series[1] if total_drop_series is not None else None
    qin, qout = sum_series("q", ("inlet",)), sum_series("q", ("outlet",))
    flow_series = subtract(qout, qin)
    flow = 0.5 * flow_series[1] if flow_series is not None else None
    energy_series = sum_series("energy", ("inlet", "outlet"))
    energy_change = energy_series[1] if energy_series is not None else None
    fluid_power = (
        (-energy_change if info.get("machine_mode") == "turbine" else energy_change)
        if energy_change is not None
        else None
    )
    if getattr(o, "of", None):
        operands = [_series(by_id[oid], h, info, geom, rotor, omega, columns, by_id) for oid in o.of]
        return subtract(*operands)
    if o.quantity == "pressure_rise" and o.location is None:
        return rise_series
    if o.quantity == "pressure_drop" and o.location is None:
        return (rise_series[0], -rise) if rise is not None else None
    if o.quantity == "total_pressure_drop" and o.location is None:
        return total_drop_series
    if o.quantity == "pressure_rise_total_to_static":
        return (
            (rise_series[0], rise - info["inlet_dynamic_pa"])
            if rise is not None and info.get("inlet_dynamic_pa") is not None
            else None
        )
    if o.quantity == "volume_flow":
        return (flow_series[0], flow) if flow is not None else None
    if o.quantity == "mass_flow" and flow is not None:
        return flow_series[0], flow * float(info["rho"])
    axis = info.get("rotor_axis")
    if rotor is not None and axis is None and any(k in h for k in ("moment", "pressure_moment", "viscous_moment")):
        joint_name = info.get("rotation_joint") or geom.joint_of(rotor).name
        axis = geom.joint_axis(joint_name)[1]
    moment = h["moment"] @ np.asarray(axis) if "moment" in h and rotor is not None else None
    pressure_moment = h["pressure_moment"] @ np.asarray(axis) if "pressure_moment" in h and rotor is not None else None
    viscous_moment = h["viscous_moment"] @ np.asarray(axis) if "viscous_moment" in h and rotor is not None else None
    some_moment = next((m for m in (moment, pressure_moment, viscous_moment) if m is not None), None)
    moment_times = (
        np.asarray(h.get("time_moment", np.arange(len(some_moment))), float) if some_moment is not None else None
    )

    def timed(values: np.ndarray | None) -> tuple[np.ndarray, np.ndarray] | None:
        return None if values is None else (moment_times, values)

    if o.quantity == "fluid_moment":
        return timed(moment)
    if o.quantity == "fluid_pressure_moment":
        return timed(pressure_moment)
    if o.quantity == "fluid_viscous_moment":
        return timed(viscous_moment)
    if o.quantity == "drive_torque" and moment is not None:
        return timed(-moment * math.copysign(1.0, omega))
    if o.quantity == "extracted_torque" and moment is not None:
        return timed(moment)
    if o.quantity == "torque" and moment is not None:
        if info.get("machine_mode") == "turbine":
            return timed(moment)
        return timed(-moment if info.get("boundary_mode") == "ambient_open" else -moment * math.copysign(1.0, omega))
    if o.quantity in ("shaft_power", "extracted_power") and moment is not None:
        return timed(
            moment * omega
            if info.get("machine_mode") == "turbine" or o.quantity == "extracted_power"
            else -moment * omega
        )
    if o.quantity == "pressure_power_proxy" and flow_series is not None and total_drop_series is not None:
        aligned = common([("flow", flow_series[0], flow), ("drop", total_drop_series[0], total_drop)])
        return (aligned[0], aligned[2][0] * aligned[2][1]) if aligned is not None else None
    if o.quantity == "mechanical_energy_change":
        return energy_series
    if o.quantity == "fluid_power":
        return (energy_series[0], fluid_power) if fluid_power is not None else None
    if (
        o.quantity in ("unrecovered_power", "turbine_efficiency")
        and moment is not None
        and fluid_power is not None
        and energy_series is not None
    ):
        aligned = common([("moment", moment_times, moment), ("fluid", energy_series[0], fluid_power)])
        if aligned is None:
            return None
        extracted, available = aligned[2][0] * omega, aligned[2][1]
        if o.quantity == "unrecovered_power":
            return aligned[0], available - extracted
        if (available <= float(info.get("power_resolution_w", 1e-9))).any():
            return None
        return aligned[0], extracted / available
    cols = columns.get(o.id)
    if cols and o.quantity == "pressure":
        if "probe_p" not in h or h["probe_p"].shape[1] <= max(cols):
            return None
        return np.asarray(h["time_probe_p"], float), h["probe_p"][:, cols].mean(axis=1)
    if cols and "probe_u" in h and h["probe_u"].shape[1] > max(cols):
        u = h["probe_u"][:, cols, :]
        per_point = {
            "velocity_magnitude": np.linalg.norm(u, axis=2),
            "velocity_x": u[:, :, 0],
            "velocity_y": u[:, :, 1],
            "velocity_z": u[:, :, 2],
        }.get(o.quantity)
        return None if per_point is None else (np.asarray(h["time_probe_u"], float), per_point.mean(axis=1))
    return None


def sampling_problem(h: dict[str, Any], probes: list[list[float]], cols: list[int]) -> str | None:
    """Why a run's probe history cannot give these probe columns, if it cannot: it sampled other points than the case asks
    for, or OpenFOAM found some of them in no cell (marked in the header, or written as -VGREAT)."""
    expected = np.asarray(probes, float) * MM
    points = h.get("probe_points_m")
    if points is not None and (points.shape != expected.shape or np.abs(points - expected).max() > 1e-6):
        return (
            f"the run sampled {len(points)} other probe points than the case's {len(expected)}: it finished before its "
            "sampling changed; raise iterations so the level resumes from its checkpoint and samples them"
        )
    if "probe_p" in h and h["probe_p"].shape[1] <= max(cols):
        return f"the run's probe history has {h['probe_p'].shape[1]} columns, not the case's {len(expected)}"
    lost = set(h.get("probe_not_found", []))
    if "probe_p" in h:
        lost |= {c for c in cols if not np.all(np.abs(h["probe_p"][:, c]) < 1e299)}
    lost &= set(cols)
    if lost:
        named = [[round(v, 6) for v in probes[c]] for c in sorted(lost)]
        return f"{len(named)} probe points lie outside the fluid mesh (mm): {named[:12]}"
    return None


def tail_fraction(times: np.ndarray, run_start: float | None) -> float:
    """tail()'s fraction for a series: TAIL when it spans its run; when it starts later (its sampling changed at a restart),
    the run's tail window if the series holds that window and the one before it, else the last half of its samples split
    into the tail and the trend window."""
    if run_start is None or not len(times) or times[0] <= run_start + 1e-9:
        return TAIL
    n = min(int(np.count_nonzero(times > (1 - TAIL) * times[-1])), len(times) // 2)
    return max(n, 1) / len(times)


def finished(
    geom: Any,
    sim_id: str,
    name: str,
    key: str,
    iterations: int,
    procs: int,
    *,
    force_iteration_limit: bool = False,
) -> str | None:
    """Where a finished run with these inputs lies (this attempt's work directory or the last one's), if anywhere."""
    for d in (geom.work_dir(sim_id) / name, geom.previous_dir(sim_id) / name):
        if (
            _satisfied(
                _marker(d, "result.json"),
                key,
                iterations,
                force_iteration_limit=force_iteration_limit,
            )
            or d.is_dir()
            and recovered(
                d,
                key,
                iterations,
                procs,
                force_iteration_limit=force_iteration_limit,
            )
        ):
            return str(d)
    return None


def rotating_triangles_outside(case_dir: Path, info: dict[str, Any]) -> list[dict[str, Any]]:
    """Exact containment in the union of the coaxial MRF cylinders, including a triangle's interior.

    Most triangles fit a single convex cylinder. For the remaining triangles, clip at every cylinder end plane: within each slab
    the union is one disk, and a clipped polygon lies in that convex disk precisely when all of its vertices do.
    """
    patches = {name: [] for name, role in info["patches"].items() if role in ("rotating_wall", "moving_wall")}
    patch, vertices = None, []
    for line in (case_dir / "constant" / "triSurface" / "fluid.stl").read_text().splitlines():
        words = line.split()
        if words and words[0] == "solid":
            patch = words[1]
        elif words and words[0] == "vertex" and patch in patches:
            vertices.append([float(x) for x in words[1:4]])
            if len(vertices) == 3:
                patches[patch].append(vertices)
                vertices = []
    cylinders = info.get("mrf_cylinders", [])
    if not cylinders:
        if abs(float(info.get("omega") or 0.0)) <= 1e-12:
            return [
                {"patch": name, "triangles_outside": 0, "ok": True, "note": "locked rotor: no moving MRF zone required"}
                for name in patches
            ]
        return [{"patch": name, "triangles_outside": len(tris), "ok": not tris} for name, tris in patches.items()]
    origin = np.asarray(cylinders[0]["p1"], dtype=float)
    axis = np.subtract(cylinders[0]["p2"], origin)
    axis /= np.linalg.norm(axis)
    spans = [
        (float((np.asarray(c["p1"]) - origin) @ axis), float((np.asarray(c["p2"]) - origin) @ axis), c["radius"])
        for c in cylinders
    ]
    eps = 1e-10  # metres; the STL and dictionaries are written to nine significant figures

    def clip(poly: list[np.ndarray], at: float, sign: int) -> list[np.ndarray]:
        out = []
        for a, b in zip(poly, poly[1:] + poly[:1]):
            da, db = sign * (float(a @ axis) - at), sign * (float(b @ axis) - at)
            if da >= -eps:
                out.append(a)
            if (da > eps and db < -eps) or (da < -eps and db > eps):
                out.append(a + (b - a) * da / (da - db))
        return out

    def covered(tri: np.ndarray) -> bool:
        ts = tri @ axis
        cuts = sorted(
            {float(ts.min()), float(ts.max()), *(t for span in spans for t in span[:2] if ts.min() < t < ts.max())}
        )
        intervals = list(pairwise(cuts)) or [(cuts[0], cuts[0])]
        for start, end in intervals:
            radius = max((r for a, b, r in spans if a - eps <= (start + end) / 2 <= b + eps), default=-1.0)
            if radius < 0:
                return False
            poly = clip(clip(list(tri), start, 1), end, -1)
            if any(np.linalg.norm(v - float(v @ axis) * axis) > radius + eps for v in poly):
                return False
        return True

    def revolved(tri: np.ndarray) -> bool:
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        if np.linalg.norm(n) < 1e-30:
            return True
        n /= np.linalg.norm(n)
        # A triangulated cylinder's facet normal is radial at the facet centre,
        # not at each endpoint. Testing every vertex falsely rejects a coarse
        # but valid drum by roughly sin(half its angular facet width). A true
        # surface-of-revolution facet has no circumferential normal component
        # at its centroid; a blade-like meridional facet does.
        centre = tri.mean(axis=0)
        rad = centre - float(centre @ axis) * axis
        r = float(np.linalg.norm(rad))
        return r <= 1e-9 or abs(float(n @ np.cross(axis, rad / r))) <= 0.05

    checks = []
    for name, triangles in patches.items():
        if not triangles:
            checks.append({"patch": name, "triangles_outside": 0, "ok": True})
            continue
        pts = np.asarray(triangles) - origin
        axial = pts @ axis
        radial = np.linalg.norm(pts - axial[..., None] * axis, axis=2)
        inside = np.zeros(len(pts), dtype=bool)
        for start, end, radius in spans:
            inside |= ((axial >= start - eps) & (axial <= end + eps) & (radial <= radius + eps)).all(axis=1)
        out = [tri for tri in pts[~inside] if not covered(tri)]
        # a rotating surface of revolution outside the zones (a disc face, a drum) is a correct rotating-wall velocity boundary;
        # a blade outside them is not
        swept = sum(revolved(tri) for tri in out)
        row = {"patch": name, "triangles_outside": len(out) - swept, "ok": len(out) == swept}
        checks.append({**row, "revolved_outside": swept} if swept else row)
    return checks


def _mesh_patches(case_dir: Path) -> dict[str, int] | None:
    """Faces per patch of the reconstructed mesh (constant/polyMesh/boundary), or None when there is no mesh to read."""
    path = case_dir / "constant" / "polyMesh" / "boundary"
    if not path.exists():
        return None
    text = path.read_text(errors="replace")
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"(\w+)\s*\{[^{}]*?nFaces\s+(\d+);", text)}


def smoke_checks(
    case_dir: Path, info: dict[str, Any], res: dict[str, Any], settings: dict[str, Any]
) -> list[dict[str, Any]]:
    """Assertions use actual solver measurements; absent or nonfinite samples fail, never imply success."""
    q = res.get("patch_flow_m3s", {})
    qin = abs(sum(v for lab, v in q.items() if info["patches"].get(lab) == "inlet"))
    absolute_balance = abs(sum(q.values()))
    balance = absolute_balance / qin if qin > 1e-12 else absolute_balance
    limit = float(
        settings.get("smoke_mass_balance", 0.02)
    )  # an unconverged coarse solve; a mislabelled wall lost 7.9 %
    if qin <= 1e-12:
        limit = float(settings.get("smoke_mass_balance_absolute_m3_s", 1e-8))
    checks = [
        {"assertion": "mass_balance", "value": balance, "limit": limit, "ok": balance is not None and balance < limit}
    ]
    origin, axis, omega = np.asarray(info["rotor_origin_m"]), np.asarray(info["rotor_axis"]), info["omega"]
    meshed = _mesh_patches(case_dir)
    for lab, role in info["patches"].items():
        if role not in ("rotating_wall", "moving_wall"):
            continue
        if meshed is not None and not meshed.get(lab):
            # a labelled surface the fluid never touches (inside a closed hub) has no faces in any mesh, so nothing to test
            checks.append(
                {
                    "assertion": "wall_velocity",
                    "patch": lab,
                    "value": None,
                    "absent": True,
                    "ok": True,
                    "note": "no faces in the mesh: the fluid region does not touch this surface",
                }
            )
            continue
        root = case_dir / "postProcessing" / f"smokeWall_{lab}"
        times = sorted(
            (p for p in root.glob("*") if p.is_dir() and re.fullmatch(r"\d+(\.\d+)?", p.name)),
            key=lambda p: float(p.name),
        )
        samples = []
        current = times and (res.get("iterations") is None or float(times[-1].name) == res["iterations"])
        for path in times[-1].rglob("*.raw") if current else []:
            try:
                data = np.loadtxt(path, comments="#", ndmin=2)
            except (OSError, ValueError):
                samples = []
                break
            if data.shape[1] == 6:
                samples.extend(data)
        error = moving = None
        if samples:
            data = np.asarray(samples)
            expected = omega * np.cross(axis, data[:, :3] - origin)
            u = data[:, 3:]
            e2 = np.einsum("ij,ij->i", expected, expected)
            turning = e2 > 1e-24
            if turning.any():
                # rotatingWallVelocity imposes the wall-tangential part of omega x r (MRF zeroes the relative flux through
                # the wall), so a wall moving with the rotor satisfies U.E = |U|^2 face by face without knowing its normal;
                # a still wall (U = 0) passes that but not the motion test, a wrong sense fails both
                uu = np.einsum("ij,ij->i", u, u)
                error = float(np.mean(np.abs(np.einsum("ij,ij->i", u, expected) - uu)[turning] / e2[turning]))
                moving = float(np.linalg.norm(u[turning], axis=1).sum() / np.sqrt(e2[turning]).sum())
            else:
                error = float(np.linalg.norm(u, axis=1).max(initial=0.0))
                moving = 0.0
        locked = abs(omega) <= 1e-12
        limit_velocity = float(settings.get("smoke_locked_wall_velocity_m_s", 1e-8))
        checks.append(
            {
                "assertion": "wall_velocity",
                "patch": lab,
                "value": error,
                "moving_fraction": moving,
                "limit": limit_velocity if locked else 0.05,
                "ok": error is not None
                and math.isfinite(error)
                and (error <= limit_velocity if locked else error < 0.05 and moving is not None and moving > 0.1),
            }
        )
    moment = res.get("moment_nm")
    diagnostic = info.get("boundary_mode") == "ambient_open"
    machine_mode = info.get("machine_mode", "fan")
    fluid_moment = float(np.asarray(moment) @ axis) if moment is not None else None
    if machine_mode == "turbine":
        direction = float(settings.get("turbine_direction", math.copysign(1.0, omega) if omega else 1.0))
        extracted_power = fluid_moment * omega if fluid_moment is not None else None
        checks.append(
            {
                "assertion": "extracted_torque",
                "value": fluid_moment,
                "unit": "N m",
                "ok": fluid_moment is not None
                and math.isfinite(fluid_moment)
                and (diagnostic or direction * fluid_moment > 0),
            }
        )
        checks.append(
            {
                "assertion": "extracted_power",
                "value": extracted_power,
                "unit": "W",
                "ok": extracted_power is not None
                and math.isfinite(extracted_power)
                and (diagnostic or not omega or extracted_power > 0),
            }
        )
    else:
        torque = -fluid_moment * math.copysign(1.0, omega) if fluid_moment is not None else None
        checks.append(
            {
                "assertion": "driving_torque",
                "value": torque,
                "unit": "N m",
                "ok": torque is not None and math.isfinite(torque) and (diagnostic or torque > 0),
            }
        )
    for name in info.get("blade_rows", []):
        try:
            up = _table(case_dir, f"smokeRow_{name}_up", "surfaceFieldValue.dat")
            down = _table(case_dir, f"smokeRow_{name}_down", "surfaceFieldValue.dat")
        except (OSError, ValueError):
            up = down = np.empty((0, 0))
        current = (
            up.size
            and down.size
            and up[-1, 0] == down[-1, 0]
            and (res.get("iterations") is None or up[-1, 0] == res["iterations"])
        )
        rise = float(down[-1, -1] - up[-1, -1]) if current else None
        expected = "row_total_pressure_drop" if machine_mode == "turbine" else "row_total_pressure_rise"
        sign_ok = False if rise is None else diagnostic or (rise < 0 if machine_mode == "turbine" else rise > 0)
        checks.append(
            {
                "assertion": expected,
                "row": name,
                "value": -rise if machine_mode == "turbine" and rise is not None else rise,
                "unit": "Pa",
                "ok": rise is not None and math.isfinite(rise) and sign_ok,
            }
        )
    return checks


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any], *, dry_root: Path | None = None) -> dict[str, Any]:
    """Prepare keyed cases; smoke runs first, remote levels fan out together, local levels run sequentially."""
    physics = getattr(sim, "physics", "cfd_steady")
    if physics != "cfd_steady":
        return failed(
            f"openfoam steady-MRF adapter does not implement physics {physics!r}; use a separately qualified transient/energy adapter"
        )
    remote_spec = str(sim.settings.get("remote") or os.environ.get("OPENCAD_REMOTE") or "")
    rt = "remote" if remote_spec else (None if dry_root else runtime.detect())
    if rt is None and not dry_root:
        return unavailable("no container runtime is running (Apple `container system start`, or OrbStack/Docker)")
    image = str(sim.settings.get("image", IMAGE))
    if rt and not remote_spec and not runtime.has_image(image, rt):
        return unavailable(
            f"image {image} is not available: build it from docker/cfd-worker/cfmesh.Dockerfile (command at openfoam.IMAGE)"
        )
    fluid = str(sim.settings.get("fluid") or next(b for b in sim.bodies if geom.contract.part(b).role == "fluid"))
    rotor = sim.settings.get("rotor") or next(
        (b for b in sim.bodies if b != fluid and geom.joint_of(b) is not None and geom.joint_of(b).rotates), None
    )
    rho = _v(sim, "fluidDensity")
    cell0 = float(sim.settings.get("cell_mm", 2.0))
    iterations = int(sim.settings.get("iterations", 600))
    procs = int(solver_processes(sim.settings, 8))
    probe_obs = [o for o in obs if o.location is not None]
    route = mesher(sim)
    ring_axis = None
    if any(getattr(o, "averaging", None) == "circumferential" for o in probe_obs) and rotor is not None:
        ring_axis = (
            machine_axis(sim, geom, rotor)
            if route == "opengrid"
            else geom.joint_axis(_rotation_joint(sim, geom, rotor).name)
        )
    probes, probe_columns = probe_layout(probe_obs, ring_axis, int(sim.settings.get("ring_points", RING_POINTS)))
    if route == "opengrid" and ring_axis is not None:
        rings = [probes[i] for o in probe_obs if len(probe_columns[o.id]) > 1 for i in probe_columns[o.id]]
        outside = outside_annulus(sim, rings, ring_axis)
        if outside:
            return failed(
                f"circumferential probes outside the fluid annulus (hub_mm / shroud_mm): {len(outside)} points, e.g. {outside[:6]}"
            )
    by_id = {o.id: o for o in obs}
    levels = sim.levels()
    rows: dict[str, list[dict[str, Any]]] = {}
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    per_case: dict[str, dict[str, Any]] = {}
    mem_cap = float(sim.settings.get("memory_cap_gb", MEMORY_CAP_GB))
    skipped: list[str] = []
    mesh_only = bool(sim.settings.get("mesh_only", False))
    force_iteration_limit = bool(sim.settings.get("force_iteration_limit", False))

    def prepare(
        cid: str | None, case: Any, factor: float, label: str, regions: dict[str, int], n_it: int, smoke: bool = False
    ) -> dict[str, Any]:
        flow, omega = _case_values(sim, geom, case, rotor)
        pressure_drop = _pressure_drop_pa(sim, case)
        name = f"{cid or 'case'}-smoke" if smoke else f"{cid or 'case'}-level-{label}"
        case_dir = (dry_root / sim.id if dry_root else geom.work_dir(sim.id)) / name
        if not dry_root:
            # before write_case replaces this case's inputs: a pre-form-2 marker is re-keyed over the inputs it ran on
            for d in (case_dir, geom.previous_dir(sim.id) / name):
                if d.is_dir():
                    migrate_solve_key(d)
        layout, native_key = None, None
        if route == "opengrid":
            machine = machine_rows(sim, geom, rotor)
            spec = machine_spec(sim, geom, machine, factor)
            axis = machine_axis(sim, geom, rotor)
            placement = machine_placement(axis)
            native_key = opengrid_key(spec, machine, placement)
            where = {
                "case": cid,
                "level": factor,
                "label": label,
                "level_regions": regions,
                **({"stage": "smoke"} if smoke else {}),
            }
            if dry_root:
                runs.append(
                    {
                        **where,
                        "mesher": "opengrid",
                        "mesh_key": native_key,
                        "machine_spec": spec,
                        **({"placement": placement.record()} if placement is not None else {}),
                        "rows": [
                            {
                                k: r[k]
                                for k in (
                                    "id",
                                    "body",
                                    "template",
                                    "stations_mm",
                                    "outlet_break_columns",
                                    "breaks_in_outlet_mm",
                                )
                            }
                            for r in machine
                        ],
                        "reuse": None,
                        "skipped": False,
                    }
                )
                return {"case_dir": case_dir, "info": {}, "where": where, "smoke": smoke}
            if not mesh_ready(case_dir, native_key):
                write_opengrid_mesh(case_dir, spec, machine, native_key, placement)
            layout = opengrid_layout(
                case_dir,
                machine,
                load_json(case_dir / "machine.json"),
                _polyline(sim, "hub_mm"),
                _polyline(sim, "shroud_mm"),
                axis,
            )
        info = write_case(
            case_dir,
            sim=sim,
            geom=geom,
            fluid=fluid,
            rotor=rotor,
            cell_mm=cell0 * factor,
            flow_m3s=flow,
            omega=omega,
            probes=probes,
            iterations=n_it,
            procs=procs,
            turbulence_pct=inlet_turbulence(sim, case),
            regions=regions,
            smoke=smoke,
            pressure_drop_pa=pressure_drop,
            opengrid=layout,
        )
        (case_dir / "Allrun").write_text(
            script(
                procs,
                mesh_only=mesh_only,
                potential_initialise=bool(sim.settings.get("potential_initialise", False)),
                native=layout is not None,
                settings=sim.settings,
            ),
            encoding="utf-8",
        )
        need_gb = info["cells_estimate"] * 1.5e-6
        info["memory_estimate_gb"] = round(need_gb, 1)
        where = {
            "case": cid,
            "level": factor,
            "label": label,
            "level_regions": regions,
            **({"stage": "smoke"} if smoke else {}),
        }
        mesh_key = native_key or _mesh_key(case_dir)
        key = _solve_key(case_dir, mesh_key)
        (case_dir / "mesh.request").write_text(mesh_key + "\n")
        job = {
            "case_dir": case_dir,
            "info": info,
            "where": where,
            "mesh_key": mesh_key,
            "solve_key": key,
            "iterations": n_it,
            "need_gb": need_gb,
            "smoke": smoke,
        }
        if dry_root:
            reuse = finished(
                geom,
                sim.id,
                name,
                key,
                n_it,
                procs,
                force_iteration_limit=force_iteration_limit,
            )
            runs.append(
                {**where, **info, "reuse": reuse, "skipped": not remote_spec and need_gb > mem_cap and not reuse}
            )
            return job
        adopt(
            case_dir,
            geom.previous_dir(sim.id) / name,
            key,
            n_it,
            procs,
            mesh_key,
            force_iteration_limit=force_iteration_limit,
        )
        previous = _marker(case_dir, "result.json")
        if _satisfied(
            previous,
            key,
            n_it,
            force_iteration_limit=force_iteration_limit,
        ):
            job["result"] = {**previous.get("run", {}), "reused": True}
        elif recovered(
            case_dir,
            key,
            n_it,
            procs,
            force_iteration_limit=force_iteration_limit,
        ):
            job["result"] = {"code": 0, "runtime": rt, "recovered": True}
        elif not remote_spec and need_gb > mem_cap:
            why = f"{cid} {label}: about {info['cells_estimate'] / 1e6:.1f} M cells need {need_gb:.0f} GB (> {mem_cap:g} GB); level skipped"
            job["result"] = {"skipped": why}
        return job

    def execute(jobs: list[dict[str, Any]]) -> None:
        pending = [j for j in jobs if "result" not in j]
        for j in pending:
            fresh(j["case_dir"], j["mesh_key"], j["solve_key"])
            dump_json(
                j["case_dir"] / "started.json",
                {
                    "mesh_key": j["mesh_key"],
                    "solve_key": j["solve_key"],
                    "solve_key_form": SOLVE_KEY_FORM,
                    "processes": procs,
                },
            )
        if remote_spec and pending:
            import tarfile

            from opencad.sim import remote

            # Remote upload excludes processor directories. An archive preserves distributed checkpoints when the destination
            # must reconstruct/repartition them, including when there is no local container runtime.
            archives = []
            for j in pending:
                processors = list(j["case_dir"].glob("processor[0-9]*"))
                if processors:
                    archive = j["case_dir"] / "parallel-checkpoint.tar"
                    with tarfile.open(archive, "w") as tar:
                        for processor in processors:
                            tar.add(processor, arcname=processor.name)
                    archives.append(archive)
            requests = [
                {
                    "case_dir": j["case_dir"],
                    "image": image,
                    "argv": ["bash", "/case/Allrun"],
                    "cpus": procs,
                    "memory": str(sim.settings["memory"]) if sim.settings.get("memory") else None,
                    "timeout": float(sim.settings.get("timeout_s", 7200)),
                    "log": j["case_dir"] / "log.container",
                    "pull": ["*"],
                    "exclude": ["observationSupport/Make/linux*", "lib", "parallel-checkpoint.tar"],
                    "monitor": {
                        "solver": "openfoam",
                        "simulation": sim.id,
                        "level": j["where"]["label"],
                        "case": j["where"]["case"],
                        "cells": j["info"].get("cells_estimate"),
                    },
                }
                for j in pending
            ]
            try:
                results = remote.run_many(requests, remote_spec)
            finally:
                for archive in archives:
                    archive.unlink(missing_ok=True)
            if len(results) != len(pending):
                raise RuntimeError(f"remote.run_many returned {len(results)} results for {len(pending)} jobs")
            for j, result in zip(pending, results):
                j["result"] = result
        else:
            for j in pending:
                j["result"] = container_run(
                    image,
                    j["case_dir"],
                    rt=rt,
                    procs=procs,
                    need_gb=j["need_gb"],
                    mem_cap=mem_cap,
                    settings=sim.settings,
                )

    def consume(j: dict[str, Any]) -> dict[str, Any] | None:
        case_dir, info, where, r = j["case_dir"], j["info"], j["where"], j["result"]
        record = {
            **where,
            **info,
            **r,
            "case_dir": str(case_dir),
            "mesh_key": j["mesh_key"],
            "solve_key": j["solve_key"],
        }
        runs.append(record)
        if r.get("skipped"):
            errors.append(r["skipped"])
            skipped.append(errors[-1])
            return None
        res = parse_results(case_dir, rho, info["omega"])
        faces = patch_faces(case_dir)
        if (case_dir / "mesh.attempt").is_file():  # the cfMesh retry kept (0 = the first mesh)
            record["mesh_attempt"] = int((case_dir / "mesh.attempt").read_text().strip() or 0)
        record.update(
            patch_faces=faces,
            **{
                k: res.get(k) for k in ("cells", "mesh_ok", "iterations", "converged", "stop_reason", "final_residuals")
            },
        )
        if info["layers"] or info.get("wall_resolved"):
            record["yplus"] = yplus_report(case_dir)
        context = f"({where['case']}, {where['label']})"
        if r.get("code") in (124, 137):
            why = (
                f"timed out after {r.get('seconds')} s (timeout_s)"
                if r["code"] == 124
                else f"was killed at {r.get('memory')} (out of memory)"
            )
            errors.append(f"OpenFOAM run {context} {why}")
            skipped.append(errors[-1])
            return None
        empty = [lab for lab, role in info["patches"].items() if role in ("inlet", "outlet") and not faces.get(lab)]
        if faces and empty:
            errors.append(
                f"cfMesh {context}: port patches without faces {empty}; the fluid surface is open or a port is not resolved at "
                f"cell_mm {info['cell_mm']:g}"
            )
            return None
        if sim.settings.get("require_mesh_ok", True) and res.get("mesh_ok") is not True:
            errors.append(
                f"checkMesh {context} did not report `Mesh OK.`; set require_mesh_ok=false only for an explicitly reviewed exploratory run"
            )
            return None
        if mesh_only:
            if r.get("code") != 0 or not faces:
                errors.append(f"OpenFOAM mesh-only run failed {context}, exit {r.get('code')}")
                return None
            dump_json(
                case_dir / "mesh-result.json",
                {
                    "mesh_key": j["mesh_key"],
                    "cells": res.get("cells"),
                    "mesh_ok": res.get("mesh_ok"),
                    "patch_faces": faces,
                    "run": r,
                },
            )
            return res
        if r.get("code") != 0 or not res.get("patch_pressure_pa"):
            log_tail = next(
                (
                    p.read_text(errors="replace")[-800:]
                    for p in sorted(case_dir.glob("log.*"), key=lambda p: p.stat().st_mtime, reverse=True)
                ),
                "",
            )
            errors.append(f"OpenFOAM run failed {context}, exit {r.get('code')}: {log_tail}")
            return None
        if not r.get("reused") and not recovered(
            case_dir,
            j["solve_key"],
            j["iterations"],
            procs,
            force_iteration_limit=force_iteration_limit,
        ):
            errors.append(
                f"OpenFOAM run {context} did not finish its requested iterations or convergence control and reconstruct its final checkpoint"
            )
            return None
        # an OpenGrid smoke is a reused start-up check, not a ladder level: its y+ is reported, never held to the limits
        yplus_checked = info["layers"] or info.get("wall_resolved") and not j["smoke"]
        if yplus_checked and ("yplus_area_max" in sim.settings or "yplus_peak_max" in sim.settings):
            yplus = record.get("yplus") or {}
            if not yplus:
                errors.append(f"OpenFOAM run {context} did not emit required y+ evidence")
                return None
            average_limit = float(sim.settings.get("yplus_area_max", math.inf))
            peak_limit = float(sim.settings.get("yplus_peak_max", math.inf))
            bad = {
                patch: values
                for patch, values in yplus.items()
                if values.get("area_average", values["average"]) > average_limit or values["max"] > peak_limit
            }
            if bad:
                errors.append(
                    f"OpenFOAM run {context} exceeds y+ limits average<={average_limit:g}, peak<={peak_limit:g}: {bad}"
                )
                return None
        if not r.get("reused"):
            dump_json(
                case_dir / "result.json",
                {
                    "mesh_key": j["mesh_key"],
                    "solve_key": j["solve_key"],
                    "solve_key_form": SOLVE_KEY_FORM,
                    "iterations": res.get("iterations", 0),
                    "stop_reason": res.get("stop_reason"),
                    "run": r,
                },
            )
            for path in case_dir.glob("processor[0-9]*"):
                shutil.rmtree(path)
        return res

    prepared = []
    for cid in sim.cases or [None]:
        case = cases.get(cid) if cid else None
        if rotor is not None and sim.settings.get("smoke", True) and not mesh_only:
            smoke = prepare(
                cid,
                case,
                smoke_factor(sim),
                "smoke",
                {},
                int(sim.settings.get("smoke_iterations", 150)),
                True,
            )
            # the OpenGrid route's rotor zone is its rotating row's cells, so no rotating wall can lie outside it
            geometry_checks = rotating_triangles_outside(smoke["case_dir"], smoke["info"]) if route != "opengrid" else []
            bad = [c for c in geometry_checks if not c["ok"]]
            if bad:
                runs.append({**smoke["where"], **smoke["info"], "assertions": geometry_checks})
                return failed(
                    "smoke geometry: "
                    + "; ".join(
                        f"patch {c['patch']}: {c['triangles_outside']} rotating-wall triangles outside the MRF cylinders"
                        for c in bad
                    ),
                    runs=runs,
                )
            if not dry_root:
                execute([smoke])
                res = consume(smoke)
                runs[-1]["assertions"] = geometry_checks
                if res is None:
                    return failed("smoke: " + "; ".join(errors), runs=runs)
                checks = smoke_checks(smoke["case_dir"], smoke["info"], res, sim.settings)
                runs[-1]["assertions"] += checks
                bad = [c for c in checks if not c["ok"]]
                if bad:
                    return failed(
                        "smoke: "
                        + "; ".join(
                            f"{c['assertion']} {c.get('patch', c.get('row', ''))}: measured {c['value']}" for c in bad
                        ),
                        runs=runs,
                    )
        for lv in levels:
            prepared.append(prepare(cid, case, lv.factor, lv.label, lv.regions, lv.iterations or iterations))
    if dry_root:
        return {"status": "dry-run", "runs": runs, "observables": {}}
    if remote_spec:
        execute(prepared)
    for j in prepared:
        if not remote_spec:
            execute([j])
        res = consume(j)
        if res is None:
            continue
        cid, label, factor = j["where"]["case"], j["where"]["label"], j["where"]["level"]
        per_case.setdefault(cid or "case", {})[label] = res
        h = res["history"]
        run_start = min((float(v[0]) for k, v in h.items() if k.startswith("time_") and len(v)), default=None)
        for o in obs:
            if o.case not in (cid, None):
                continue
            cols = [c for oid in (getattr(o, "of", None) or [o.id]) for c in probe_columns.get(oid, [])]
            problem = sampling_problem(h, probes, cols) if cols else None
            if problem:
                errors.append(f"observable {o.id} ({cid}, {label}): {problem}")
                continue
            series = _series(o, h, j["info"], geom, rotor, j["info"]["omega"], probe_columns, by_id)
            if series is not None and len(series[1]):
                times, y = series
                st = tail(y, tail_fraction(times, run_start))
                rows.setdefault(o.id, []).append(
                    {
                        "label": label,
                        "factor": factor,
                        "regions": j["where"]["level_regions"],
                        "value": st["mean"],
                        "last": st["last"],
                        "u_iteration": st["std"],
                        "drift": st["drift"],
                        "samples": st["samples"],
                        "cells": res.get("cells"),
                        "iterations": res.get("iterations"),
                    }
                )
    if not per_case:
        return failed("; ".join(errors) or "no OpenFOAM case ran", runs=runs)
    flows = []
    for byf in per_case.values():
        q = list(byf.values())[-1]["patch_flow_m3s"]
        if q:
            qin = sum(v for v in q.values() if v < 0)
            flows.append(abs(sum(q.values())) / (abs(qin) or 1.0))
    ref_tol = float(sim.settings.get("refinement_tolerance", 0.05))
    order = float(sim.settings.get("formal_order", FORMAL_ORDER))
    studies = {
        o.id: study(rows.get(o.id, []), expected=len(levels), tolerance=ref_tol, formal_order=order) for o in obs
    }
    out = {o.id: predict(rows.get(o.id, []), studies[o.id], o.unit, o.case) for o in obs}
    tol = float(sim.settings.get("mass_balance_tolerance", 0.01))
    worst = max(flows, default=None)
    ref = refinement(studies, ref_tol, skipped) if len(levels) > 1 else None
    n_layers = int(sim.settings.get("layers", 0))
    mode = _machine_mode(sim)
    boundary = _boundary_mode(sim)
    turbulence = str(sim.settings.get("turbulence_model", "kOmegaSST"))
    return {
        "status": "ok",
        "solver": {
            "name": "openfoam",
            "image": image,
            "runtime": rt,
            "digest": runs[-1].get("digest") if runs else None,
        },
        "model": f"steady MRF simpleFoam, {turbulence}, {mode}, {boundary}",
        "observables": out,
        "runs": runs,
        "errors": errors,
        "conservation": {"mass_balance": {"value": worst, "tolerance": tol, "ok": worst is not None and worst <= tol}}
        if flows
        else {},
        "refinement": ref,
        "assumptions": [
            "steady frozen-rotor MRF (no blade-passage unsteadiness)",
            (
                f"{turbulence}{' with wall functions' if turbulence != 'laminar' else ''}, "
                + (
                    "a wall-resolved OpenGrid mesh (y+ reported per wall patch)"
                    if route == "opengrid"
                    else f"{f'{n_layers} prism layers on the walls' if n_layers else 'no prism layers'}"
                )
            ),
            "incompressible Newtonian fluid with the stated density and viscosity",
            f"{mode} torque/power sign convention with {boundary} ports",
            f"each value is the mean over the last {TAIL:.0%} of a run's iterations; u_iteration is its spread there",
        ],
    }


def smoke_functions(
    *, rotating: list[str], axis: np.ndarray, rho: float, rows: list[tuple[str, np.ndarray, np.ndarray, float]]
) -> str:
    """Native v2412 measurements: boundary face-centre velocities and flux-weighted total pressure on each row's end planes.

    The pressure object converts kinematic p to Pa. For incompressible constant-density flow, weighting by U dot Sf is exactly
    mass weighting (rho cancels); sampled surfaces cannot use the mesh-face phi field. Raw patch U retains its boundary values.
    """
    entries = []
    for lab in rotating:
        entries.append(f"""smokeWall_{lab}
{{
    type surfaces; libs (sampling); writeControl writeTime; surfaceFormat raw; fields (U);
    surfaces {{ {lab} {{ type patch; patches ({lab}); interpolate false; triangulate false; }} }}
}}""")
    if rows:
        entries.append(f"""smokePressure
{{
    type pressure; libs (fieldFunctionObjects); mode total; field p; U U; rho rhoInf; rhoInf {rho:.9g};
    result smokeTotalPressure; executeControl timeStep; executeInterval 1; writeControl none;
}}""")
        for name, p1, p2, _radius in rows:
            for side, point in (("up", p1), ("down", p2)):
                entries.append(f"""smokeRow_{name}_{side}
{{
    type surfaceFieldValue; libs (fieldFunctionObjects); writeControl writeTime; log false; writeFields false;
    regionType sampledSurface; name {name}_{side}; operation weightedAreaAverage; weightField U;
    fields (smokeTotalPressure);
    sampledSurfaceDict
    {{
        type cuttingPlane; planeType pointAndNormal;
        pointAndNormalDict {{ point {_vec(point)}; normal {_vec(axis)}; }}
        interpolate false;
    }}
}}""")
    return "\n".join(entries)


# An ordinary function-object library is intentional: v2412's dynamic `coded` objects refuse to execute as root, which is the
# solver image's user. Its native average condition uses an absolute, dimensionful tolerance, so it cannot implement this test.
OBSERVATION_SOURCE = r"""#include "fvMeshFunctionObject.H"
#include "addToRunTimeSelectionTable.H"
#include "volFields.H"
#include "surfaceFields.H"
#include <deque>

namespace Foam {
namespace functionObjects {
class opencadObservables : public fvMeshFunctionObject
{
    wordList inlets_, outlets_;
    vector axis_;
    scalar rho_, direction_, pressureAbsTol_, flowAbsTol_, torqueAbsTol_, lastTime_;
    bool torque_;
    std::deque<scalar> pressureHistory_, flowHistory_, torqueHistory_;

    scalar pressure(const wordList& patches) const
    {
        const auto& p = mesh_.lookupObject<volScalarField>("p");
        scalar value = 0;
        for (const word& patch : patches)
        {
            const label i = mesh_.boundaryMesh().findPatchID(patch);
            if (i < 0)
            {
                FatalErrorInFunction << "Missing pressure patch " << patch << exit(FatalError);
            }
            const auto& areas = mesh_.magSf().boundaryField()[i];
            const scalar area = gSum(areas);
            if (area <= VSMALL)
            {
                FatalErrorInFunction << "Empty pressure patch " << patch << exit(FatalError);
            }
            value += rho_*gSum(p.boundaryField()[i]*areas)/area;
        }
        return patches.empty() ? 0 : value/scalar(patches.size());
    }

    scalar patchFlow(const wordList& patches) const
    {
        const auto& phi = mesh_.lookupObject<surfaceScalarField>("phi");
        scalar value = 0;
        for (const word& patch : patches)
        {
            const label i = mesh_.boundaryMesh().findPatchID(patch);
            if (i < 0)
            {
                FatalErrorInFunction << "Missing flow patch " << patch << exit(FatalError);
            }
            value += gSum(phi.boundaryField()[i]);
        }
        return value;
    }

    static scalar drift(std::deque<scalar>& values, const scalar value, const scalar absoluteTolerance)
    {
        values.push_back(value);
        if (values.size() > 200) values.pop_front();
        if (values.size() < 200) return GREAT;
        scalar before = 0, after = 0;
        for (unsigned i = 0; i < 100; ++i)
        {
            before += values[i]/100;
            after += values[i + 100]/100;
        }
        return mag(after - before)/max(max(max(mag(after), mag(before)), absoluteTolerance), SMALL);
    }

public:
    TypeName("opencadObservables");

    opencadObservables(const word& name, const Time& time, const dictionary& dict)
    : fvMeshFunctionObject(name, time, dict),
      inlets_(dict.get<wordList>("inlets")), outlets_(dict.get<wordList>("outlets")),
      axis_(dict.get<vector>("axis")), rho_(dict.get<scalar>("rho")),
      direction_(dict.get<scalar>("direction")),
      pressureAbsTol_(dict.getOrDefault<scalar>("pressureAbsTol", 0.01)),
      flowAbsTol_(dict.getOrDefault<scalar>("flowAbsTol", 1e-6)),
      torqueAbsTol_(dict.getOrDefault<scalar>("torqueAbsTol", 1e-6)),
      lastTime_(-GREAT),
      torque_(dict.get<bool>("torque"))
    {}

    bool execute() override
    {
        const scalar time = mesh_.time().value();
        // runTimeControl calls Time::run again while writing its final state.
        if (time == lastTime_) return true;
        lastTime_ = time;
        const scalar dp = pressure(outlets_) - pressure(inlets_);
        setResult("iteration", time);
        setResult("pressureRise", dp);
        setResult("pressureDrift", drift(pressureHistory_, dp, pressureAbsTol_));
        const scalar flow = 0.5*(patchFlow(outlets_) - patchFlow(inlets_));
        setResult("volumeFlow", flow);
        setResult("flowDrift", drift(flowHistory_, flow, flowAbsTol_));
        if (torque_)
        {
            const vector moment = getObjectResult<vector>("torque", "pressureMoment")
                                + getObjectResult<vector>("torque", "viscousMoment")
                                + getObjectResult<vector>("torque", "internalMoment");
            const scalar axial = -direction_*(moment & axis_);
            setResult("axialTorque", axial);
            setResult("torqueDrift", drift(torqueHistory_, axial, torqueAbsTol_));
        }
        return true;
    }

    bool write() override { return true; }
};
defineTypeNameAndDebug(opencadObservables, 0);
addToRunTimeSelectionTable(functionObject, opencadObservables, dictionary);
}
}
"""


def write_observation_support(
    case_dir: Path,
    *,
    inlets: list[str],
    outlets: list[str],
    rotating: list[str],
    axis: np.ndarray,
    rho: float,
    omega: float,
    min_iterations: int,
    iterations: int,
    pressure_abs_tol: float = 0.01,
    flow_abs_tol: float = 1e-6,
    torque_abs_tol: float = 1e-6,
    force_iteration_limit: bool = False,
) -> str:
    """Scalar observable support plus native runTimeControl; windows contain 100 iterations, with two complete windows required.

    The source digest is part of the measured function object and therefore the solve key. The min/maximum iteration controls
    only govern when to stop, so their marked block is excluded from that key. History restarts conservatively at a checkpoint.
    """
    import hashlib

    source = case_dir / "observationSupport"
    (source / "Make").mkdir(parents=True, exist_ok=True)
    for name, text in {
        "observations.C": OBSERVATION_SOURCE,
        "Make/files": "observations.C\nLIB = $(FOAM_USER_LIBBIN)/libopencadObservables\n",
        "Make/options": "EXE_INC = -I$(LIB_SRC)/finiteVolume/lnInclude -I$(LIB_SRC)/meshTools/lnInclude\nLIB_LIBS = -lfiniteVolume -lmeshTools\n",
    }.items():
        dest = source / name
        if not dest.exists() or dest.read_text(encoding="utf-8") != text:
            dest.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(OBSERVATION_SOURCE.encode()).hexdigest()
    torque = bool(rotating)
    convergence_minimum = iterations if force_iteration_limit else min_iterations
    torque_condition = (
        (
            "torque { type minMax; functionObject opencadObservables; fields (torqueDrift); "
            "mode minimum; value 1e-3; groupID 1; }"
        )
        if torque
        else ""
    )
    return f"""opencadObservables
{{
    type opencadObservables; libs (\"/case/lib/libopencadObservables.so\"); sourceDigest \"{digest}\";
    inlets ({" ".join(inlets)}); outlets ({" ".join(outlets)}); axis {_vec(axis)};
    rho {rho:.9g}; direction {math.copysign(1.0, omega):g}; torque {"true" if torque else "false"};
    pressureAbsTol {pressure_abs_tol:.9g}; flowAbsTol {flow_abs_tol:.9g}; torqueAbsTol {torque_abs_tol:.9g};
    executeControl timeStep; executeInterval 1;
}}
// opencad stopping begin
observableStop
{{
    type runTimeControl; libs (utilityFunctionObjects); executeControl timeStep; executeInterval 1;
    satisfiedAction end;
    conditions
    {{
        pressure {{ type minMax; functionObject opencadObservables; fields (pressureDrift); mode minimum; value 1e-3; groupID 1; }}
        flow {{ type minMax; functionObject opencadObservables; fields (flowDrift); mode minimum; value 1e-3; groupID 1; }}
        {torque_condition}
        minimumIterations {{ type minMax; functionObject opencadObservables; fields (iteration);
                             mode maximum; value {convergence_minimum - 0.5:g}; groupID 1; }}
    }}
}}
iterationLimit
{{
    type runTimeControl; libs (utilityFunctionObjects); executeControl timeStep; executeInterval 1;
    satisfiedAction end;
    conditions
    {{
        iterationLimit {{ type minMax; functionObject opencadObservables; fields (iteration);
                          mode maximum; value {iterations - 0.5:g}; }}
    }}
}}
// opencad stopping end"""
