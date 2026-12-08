"""CAD-grounded OpenFOAM streamline GLB/HTML handoff; quantitative reductions stay in the adapter."""

from __future__ import annotations

import hashlib
import html
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from opencad import workspace
from opencad.io import dump_json, load_json
from opencad.review_visibility import is_review_volume
from opencad.site import MODEL_VIEWER_CDN, install_viewer_runtime

VIEW_VERSION = 5


def _frame(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a = np.asarray(axis, float)
    a /= np.linalg.norm(a)
    e = np.eye(3)[int(np.argmin(abs(a)))]
    e -= a * np.dot(a, e)
    e /= np.linalg.norm(e)
    return a, e, np.cross(a, e)


def read_case(case_dir: Path) -> Any:
    import vtk

    marker = case_dir / "case.foam"
    marker.touch()
    reader = vtk.vtkOpenFOAMReader()
    reader.SetFileName(str(marker))
    reader.UpdateInformation()
    reader.EnableAllCellArrays()
    reader.EnableAllPointArrays()
    values = reader.GetTimeValues()
    if values and values.GetNumberOfTuples():
        reader.SetTimeValue(max(values.GetTuple1(i) for i in range(values.GetNumberOfTuples())))
    reader.Update()
    output = reader.GetOutput()
    field = output.GetBlock(0) if output.GetNumberOfBlocks() else None
    if field is None or field.GetPointData().GetArray("U") is None:
        raise ValueError(f"{case_dir}: no reconstructed OpenFOAM internal U field")
    return field


def section_flux(
    field: Any, axis: np.ndarray, origin: np.ndarray, station_m: float, rho: float = 1.0
) -> dict[str, Any]:
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    from opencad.sim import measurement

    plane = vtk.vtkPlane()
    plane.SetOrigin(*(origin + station_m * axis))
    plane.SetNormal(*axis)
    cutter = vtk.vtkCutter()
    cutter.SetInputData(field)
    cutter.SetCutFunction(plane)
    triangles = vtk.vtkTriangleFilter()
    triangles.SetInputConnection(cutter.GetOutputPort())
    triangles.Update()
    cut = triangles.GetOutput()
    if not cut.GetNumberOfCells():
        raise ValueError(f"no fluid section at axial coordinate {station_m:g} m")
    points = vtk_to_numpy(cut.GetPoints().GetData())
    velocity = vtk_to_numpy(cut.GetPointData().GetArray("U"))
    pressure_field = cut.GetPointData().GetArray("p")
    pressure = vtk_to_numpy(pressure_field) * rho if pressure_field is not None else np.zeros(len(points))
    connectivity = vtk_to_numpy(cut.GetPolys().GetConnectivityArray()).reshape(-1, 3)
    p0, p1, p2 = (points[connectivity[:, i]] for i in range(3))
    areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    sample_velocity = velocity[connectivity].mean(axis=1)
    sample_pressure = pressure[connectivity].mean(axis=1)
    sample_points = points[connectivity].mean(axis=1)
    axial = sample_velocity @ axis
    flux = areas * axial
    area = float(areas.sum())
    reduced = measurement.reduce_plane_flux(
        area_m2=areas,
        density_kg_m3=np.full(len(areas), rho),
        velocity_m_s=sample_velocity,
        pressure_pa=sample_pressure,
        points_m=sample_points,
        axis=axis,
        origin_m=origin,
    )
    return {
        "station_m": station_m,
        "area_m2": area,
        "net_flow_m3_s": float(flux.sum()),
        "forward_flow_m3_s": float(flux[axial >= 0].sum()),
        "reverse_flow_m3_s": float(flux[axial < 0].sum()),
        "reverse_area_fraction": float(areas[axial < 0].sum() / area),
        "operator": reduced,
    }


def _seeds(
    field: Any, axis: np.ndarray, origin: np.ndarray, direction: float, n_radial: int = 10, n_theta: int = 36
) -> tuple[Any, list[int]]:
    import vtk

    a, e1, e2 = _frame(axis)
    bounds = field.GetBounds()
    corners = np.array(
        [[x, y, z] for x in (bounds[0], bounds[1]) for y in (bounds[2], bounds[3]) for z in (bounds[4], bounds[5])]
    )
    axial = (corners - origin) @ a
    t0, t1 = float(axial.min()), float(axial.max())
    station = t0 + 0.01 * (t1 - t0) if direction > 0 else t1 - 0.01 * (t1 - t0)
    radial = corners - origin - np.outer(axial, a)
    radius = 0.47 * min(np.ptp(radial @ e1), np.ptp(radial @ e2))
    locator = vtk.vtkStaticCellLocator()
    locator.SetDataSet(field)
    locator.BuildLocator()
    points = vtk.vtkPoints()
    kept = []
    for ring in range(n_radial):
        r = radius * math.sqrt((ring + 0.5) / n_radial)
        phase = (ring % 2) * math.pi / n_theta
        for j in range(n_theta):
            angle = 2 * math.pi * j / n_theta + phase
            point = origin + station * a + r * (math.cos(angle) * e1 + math.sin(angle) * e2)
            if locator.FindCell(point) >= 0:
                kept.append(points.InsertNextPoint(*point))
    source = vtk.vtkPolyData()
    source.SetPoints(points)
    return source, kept


def _path_velocity(
    field: Any,
    axis: np.ndarray,
    origin: np.ndarray,
    omega: float,
    cylinders: list[dict[str, Any]],
) -> str:
    """Add the velocity used to trace a frozen-MRF scene.

    OpenFOAM stores absolute ``U``. A streamline drawn through a stationary
    rendering of an MRF rotor must instead use ``W = U - omega x r`` inside
    its rotating cylinders. Otherwise absolute paths intersect the frozen
    blades and falsely appear to terminate on them.
    """
    from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

    if not omega or not cylinders:
        return "U"
    points = vtk_to_numpy(field.GetPoints().GetData())
    path_velocity = vtk_to_numpy(field.GetPointData().GetArray("U")).copy()
    inside = np.zeros(len(points), dtype=bool)
    for cylinder in cylinders:
        p1 = np.asarray(cylinder["p1"], float)
        p2 = np.asarray(cylinder["p2"], float)
        cylinder_axis = p2 - p1
        length = float(np.linalg.norm(cylinder_axis))
        if length <= 0:
            continue
        cylinder_axis /= length
        relative = points - p1
        axial = relative @ cylinder_axis
        radial = relative - np.outer(axial, cylinder_axis)
        inside |= (axial >= 0) & (axial <= length) & (np.linalg.norm(radial, axis=1) <= float(cylinder["radius"]))
    path_velocity[inside] -= np.cross(np.asarray(axis, float) * omega, points[inside] - np.asarray(origin, float))
    array = numpy_to_vtk(path_velocity, deep=True)
    array.SetName("UPath")
    field.GetPointData().AddArray(array)
    return "UPath"


def trace_paths(
    field: Any,
    axis: np.ndarray,
    origin: np.ndarray,
    direction: float,
    velocity_name: str = "U",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    source, _ = _seeds(field, axis, origin, direction)
    bounds = field.GetBounds()
    corners = np.array(
        [[x, y, z] for x in (bounds[0], bounds[1]) for y in (bounds[2], bounds[3]) for z in (bounds[4], bounds[5])]
    )
    span = np.ptp((corners - origin) @ axis)
    tracer = vtk.vtkStreamTracer()
    tracer.SetInputData(field)
    tracer.SetSourceData(source)
    tracer.SetInputArrayToProcess(0, 0, 0, vtk.vtkDataObject.FIELD_ASSOCIATION_POINTS, velocity_name)
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetIntegrationDirectionToForward()
    tracer.SetIntegrationStepUnit(vtk.vtkStreamTracer.LENGTH_UNIT)
    tracer.SetInitialIntegrationStep(span / 400)
    tracer.SetMinimumIntegrationStep(span / 5000)
    tracer.SetMaximumIntegrationStep(span / 100)
    tracer.SetMaximumPropagation(1.5 * span)
    tracer.SetMaximumNumberOfSteps(20_000)
    tracer.SetTerminalSpeed(0.005)
    tracer.Update()
    output = tracer.GetOutput()
    velocity = vtk_to_numpy(output.GetPointData().GetArray("U"))
    seed_ids = output.GetCellData().GetArray("SeedIds")
    projections = (corners - origin) @ axis
    downstream = float(projections.max() if direction > 0 else projections.min())
    tolerance = 0.03 * span
    lines = output.GetLines()
    ids = vtk.vtkIdList()
    lines.InitTraversal()
    paths = []
    locator = vtk.vtkStaticCellLocator()
    locator.SetDataSet(field)
    locator.BuildLocator()
    cell = 0
    while lines.GetNextCell(ids):
        point_ids = np.array([ids.GetId(i) for i in range(ids.GetNumberOfIds())], int)
        xyz = np.array([output.GetPoint(int(i)) for i in point_ids])
        inside = np.array([locator.FindCell(point) >= 0 for point in xyz])
        if not inside.all():
            first_outside = int(np.flatnonzero(~inside)[0])
            xyz, point_ids = xyz[:first_outside], point_ids[:first_outside]
        if len(xyz) < 2:
            cell += 1
            continue
        end = float((xyz[-1] - origin) @ axis)
        reached = bool(end >= downstream - tolerance if direction > 0 else end <= downstream + tolerance)
        u = velocity[point_ids]
        paths.append(
            {
                "xyz": xyz,
                "velocity": u,
                "reached_outlet": reached,
                "seed_id": int(seed_ids.GetTuple1(cell)) if seed_ids else cell,
                "flux_weight": max(0.0, direction * float(u[0] @ axis)),
            }
        )
        cell += 1
    through = [path for path in paths if path["reached_outlet"]]
    stopped = [path for path in paths if not path["reached_outlet"]]

    def select(rows: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
        rows = sorted(rows, key=lambda row: row["seed_id"])
        if not rows:
            return []
        weights = np.asarray([row["flux_weight"] for row in rows])
        if weights.sum() <= 0:
            return [rows[i] for i in np.linspace(0, len(rows) - 1, min(count, len(rows)), dtype=int)]
        cumulative = np.cumsum(weights) / weights.sum()
        indices = np.unique(
            np.searchsorted(
                cumulative, np.linspace(0, 1, min(count, len(rows)), endpoint=False) + 0.5 / min(count, len(rows))
            )
        )
        return [rows[min(int(i), len(rows) - 1)] for i in indices]

    selected = select(through, 24) + select(stopped, 12)
    total_weight = sum(path["flux_weight"] for path in paths)
    reached_weight = sum(path["flux_weight"] for path in through)
    retained_points = sum(len(path["xyz"]) for path in paths)
    return selected, {
        "seed_count": source.GetNumberOfPoints(),
        "traced": len(paths),
        "reached_outlet": len(through),
        "inlet_flux_weight_reaching_outlet": reached_weight / total_weight if total_weight else None,
        "streamline_points": retained_points,
        "points_outside_fluid_mesh": 0,
    }


def _clipped_part(
    path: Path, origin: np.ndarray, cut_normal: np.ndarray, transform: np.ndarray | None = None
) -> trimesh.Trimesh:
    mesh = trimesh.load_mesh(path, force="mesh")
    mesh.apply_scale(1e-3)
    if transform is not None:
        mesh.apply_transform(transform)
    mesh.update_faces((mesh.triangles_center - origin) @ cut_normal <= 0)
    mesh.remove_unreferenced_vertices()
    return mesh


def _tube(path: np.ndarray, radius: float, stride: int = 6) -> list[trimesh.Trimesh]:
    points = path[::stride]
    if not np.allclose(points[-1], path[-1]):
        points = np.vstack((points, path[-1]))
    return [
        trimesh.creation.cylinder(radius=radius, segment=np.vstack((a, b)), sections=6)
        for a, b in pairwise(points)
        if np.linalg.norm(b - a) > 1e-8
    ]


def _arrow(path: np.ndarray) -> trimesh.Trimesh | None:
    if len(path) < 4:
        return None
    index = min(len(path) - 2, max(1, round(0.72 * len(path))))
    direction = path[index + 1] - path[index - 1]
    norm = float(np.linalg.norm(direction))
    if norm <= 1e-9:
        return None
    arrow = trimesh.creation.cone(radius=0.0012, height=0.004, sections=10)
    arrow.apply_transform(trimesh.geometry.align_vectors([0.0, 0.0, 1.0], direction / norm))
    arrow.apply_translation(path[index])
    return arrow


def _part_stls(actx: Any) -> list[tuple[str, Path]]:
    out = []
    for part in actx.contract.parts:
        if part.kind != "modelled" or not part.placed or is_review_volume(part.role, part.display):
            continue
        root = actx.part_results(part.design) / "handoff"
        path = root / f"{part.design}.stl"
        if path.is_file():
            out.append((part.name, path))
    return out


def _moving_parts(actx: Any, simulation: Any) -> set[str]:
    selected = simulation.settings.get("rotation_joint")
    joint = next((row for row in actx.contract.joints if row.name == selected), None)
    if joint is None:
        return set()
    moving = {joint.child}
    changed = True
    while changed:
        before = len(moving)
        moving.update(row.child for row in actx.contract.joints if row.parent in moving)
        changed = len(moving) != before
    return moving


def _field_hash(case_dir: Path) -> str:
    times = sorted(
        (path for path in case_dir.iterdir() if path.is_dir() and path.name.replace(".", "", 1).isdigit()),
        key=lambda path: float(path.name),
    )
    latest = times[-1] if times else case_dir / "0"
    files = [
        *(case_dir / "constant" / "polyMesh" / name for name in ("points", "faces", "owner", "neighbour", "boundary")),
        latest / "polyMesh" / "points",
        latest / "U",
        latest / "p",
    ]
    digest = hashlib.sha256()
    for path in files:
        if not path.is_file():
            continue
        digest.update(path.relative_to(case_dir).as_posix().encode())
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _operator_stations(
    actx: Any, simulation: Any, axis: np.ndarray, origin: np.ndarray
) -> tuple[list[tuple[str, float, float]], str | None]:
    configured = simulation.settings.get("operator_path")
    if not configured:
        return [], None
    path = Path(str(configured))
    if not path.is_absolute():
        path = actx.design_dir / path
    if not path.is_file():
        raise ValueError(f"OpenFOAM visualization operator does not exist: {path}")
    spec = load_json(path)
    frame = spec.get("frame") or {}
    frame_origin = np.asarray(frame.get("origin_m") or [0, 0, 0], float)
    frame_axis = np.asarray(frame.get("z_axis") or [0, 0, 1], float)
    frame_axis /= np.linalg.norm(frame_axis)
    if abs(float(frame_axis @ axis)) < 1 - 1e-6:
        raise ValueError("visualization operator axis does not match the simulation rotation axis")
    sign = math.copysign(1.0, float(frame_axis @ axis))
    stations = []
    for station in spec.get("stations") or []:
        global_point = frame_origin + float(station["z_m"]) * frame_axis
        relative = float((global_point - origin) @ axis)
        stations.append((str(station["id"]), relative, float(station["z_m"]) * sign))
    return stations, hashlib.sha256(path.read_bytes()).hexdigest()


def case_visual(actx: Any, out_dir: Path, simulation: Any, run: dict[str, Any]) -> dict[str, Any]:
    from opencad.sim import openfoam

    case_dir = Path(run.get("case_dir") or run["directory"])
    field = read_case(case_dir)
    axis = np.asarray(run.get("rotor_axis") or [0, 0, 1], float)
    axis /= np.linalg.norm(axis)
    origin = np.asarray(run.get("rotor_origin_m") or [0, 0, 0], float)
    rho = float(run.get("rho") or simulation.inputs["fluidDensity"].value)
    if simulation.solver == "openfoam_sliding":
        signed = float((run.get("means") or {}).get("volume_flow") or 0.0)
    else:
        parsed = openfoam.parse_results(case_dir, rho, float(run.get("omega") or 0))
        q = parsed.get("patch_flow_m3s") or {}
        signed = sum(v for name, v in q.items() if run["patches"].get(name) == "outlet") - sum(
            v for name, v in q.items() if run["patches"].get(name) == "inlet"
        )
    direction = (
        math.copysign(1.0, signed) if signed else math.copysign(1.0, float(run.get("reservoir_pressure_drop_pa") or 1))
    )
    trace_velocity = _path_velocity(
        field,
        axis,
        origin,
        float(run.get("omega") or 0.0),
        list(run.get("mrf_cylinders") or []),
    )
    paths, path_stats = trace_paths(field, axis, origin, direction, trace_velocity)
    path_stats["trace_velocity"] = (
        "MRF-relative inside rotor zones; absolute outside" if trace_velocity == "UPath" else "absolute"
    )
    bounds = field.GetBounds()
    corners = np.array(
        [[x, y, z] for x in (bounds[0], bounds[1]) for y in (bounds[2], bounds[3]) for z in (bounds[4], bounds[5])]
    )
    limits = (corners - origin) @ axis
    declared, operator_hash = _operator_stations(actx, simulation, axis, origin)
    if declared:
        stations = []
        for station_id, relative, display in declared:
            row = section_flux(field, axis, origin, relative, rho)
            row.update(id=station_id, display_z_m=display)
            stations.append(row)
    else:
        stations = [
            section_flux(field, axis, origin, float(t), rho)
            for t in np.linspace(limits.min() * 0.95, limits.max() * 0.95, 7)
        ]

    _, _, cut_normal = _frame(axis)
    scene = trimesh.Scene()
    palette = ([158, 169, 181, 105], [114, 130, 148, 115], [212, 101, 45, 185])
    moving = _moving_parts(actx, simulation) if simulation.solver == "openfoam_sliding" else set()
    displacement = float(run.get("visualization_displacement_rad") or 0.0)
    moving_transform = trimesh.transformations.rotation_matrix(displacement, axis, point=origin)
    for index, (name, path) in enumerate(_part_stls(actx)):
        mesh = _clipped_part(path, origin, cut_normal, moving_transform if name in moving else None)
        mesh.visual.face_colors = palette[index % len(palette)]
        scene.add_geometry(mesh, geom_name=f"cad:{name}")
    for label, reached, color, radius in (
        ("throughflow", True, [0, 174, 220, 255], 0.00065),
        ("terminated", False, [232, 117, 34, 255], 0.0004),
    ):
        tubes = [
            tube for path in paths if bool(path["reached_outlet"]) == reached for tube in _tube(path["xyz"], radius)
        ]
        if tubes:
            mesh = trimesh.util.concatenate(tubes)
            mesh.visual.face_colors = color
            scene.add_geometry(mesh, geom_name=label)
    arrows = [arrow for path in paths if path["reached_outlet"] and (arrow := _arrow(path["xyz"])) is not None]
    if arrows:
        mesh = trimesh.util.concatenate(arrows)
        mesh.visual.face_colors = [0, 220, 255, 255]
        scene.add_geometry(mesh, geom_name="flow direction arrows")
    case_id = str(run.get("case") or "case")
    safe = re_sub(case_id)
    glb = out_dir / f"flow-{re_sub(simulation.id)}-{safe}.glb"
    scene.export(glb)
    field_hash = _field_hash(case_dir)
    visualization_key = hashlib.sha256(
        f"{VIEW_VERSION}:{run.get('mesh_key')}:{run.get('solve_key')}:{field_hash}:{operator_hash}".encode()
    ).hexdigest()
    return {
        "case": case_id,
        "glb": glb.name,
        "paths": path_stats,
        "stations": stations,
        "mesh": {"cells": run.get("cells"), "mesh_ok": run.get("mesh_ok"), "level": run.get("label")},
        "converged": run.get("converged"),
        "stop_reason": run.get("stop_reason"),
        "snapshot": {
            "solver": simulation.solver,
            "time_s": run.get("visualization_time_s"),
            "phase_rad": run.get("visualization_phase_rad"),
            "moving_parts": sorted(moving),
        },
        "provenance": {
            "version": VIEW_VERSION,
            "mesh_key": run.get("mesh_key"),
            "solve_key": run.get("solve_key"),
            "field_hash": field_hash,
            "operator_hash": operator_hash,
            "visualization_key": visualization_key,
        },
    }


def re_sub(value: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-") or "case"


def page(title: str, panels: list[dict[str, Any]], *, runtime: str = MODEL_VIEWER_CDN) -> str:
    buttons, sections = [], []
    for index, panel in enumerate(panels):
        active = " class='on'" if index == 0 else ""
        buttons.append(f"<button{active} onclick='show({index})'>{html.escape(panel['case'])}</button>")
        snapshot = panel.get("snapshot") or {}
        snapshot_text = (
            f"<p><b>Snapshot:</b> t={float(snapshot['time_s']):.6g} s; "
            f"rotor phase={float(snapshot['phase_rad']):.6g} rad; "
            f"moving CAD={html.escape(', '.join(snapshot.get('moving_parts') or []))}.</p>"
            if snapshot.get("time_s") is not None and snapshot.get("phase_rad") is not None
            else ""
        )
        rows = "".join(
            f"<tr><td>{html.escape(str(station.get('id') or '-'))}</td>"
            f"<td>{1000 * station.get('display_z_m', station['station_m']):.1f}</td><td>{1000 * station['net_flow_m3_s']:.3f}</td>"
            f"<td>{1000 * station['reverse_flow_m3_s']:.3f}</td><td>{100 * station['reverse_area_fraction']:.1f}</td></tr>"
            for station in panel["stations"]
        )
        sections.append(
            f"<section{active}><model-viewer src='{html.escape(panel['glb'])}' camera-controls camera-orbit='90deg 75deg 0.45m' shadow-intensity='0.5' "
            "interaction-prompt='none'></model-viewer><aside>"
            f"<p><b>Mesh:</b> {panel['mesh']['cells']} cells; checkMesh {panel['mesh']['mesh_ok']}; "
            f"converged {panel['converged']} ({html.escape(str(panel['stop_reason']))})</p>"
            f"{snapshot_text}"
            f"<p><b>Streamlines:</b> {panel['paths']['reached_outlet']} / {panel['paths']['seed_count']} seeds reached the outlet "
            f"(path diagnostic); {100 * panel['paths']['inlet_flux_weight_reaching_outlet']:.1f}% of sampled positive inlet-flux weight. "
            f"Points outside fluid mesh: {panel['paths']['points_outside_fluid_mesh']} / {panel['paths']['streamline_points']}.</p>"
            f"<p><b>Path frame:</b> {html.escape(str(panel['paths'].get('trace_velocity', 'absolute')))}. "
            "<span style='color:#00aedc'>Cyan reaches OUT</span>; "
            "<span style='color:#e87522'>orange terminates inside the domain</span>.</p>"
            "<table><tr><th>station</th><th>z (mm)</th><th>net (L/s)</th>"
            f"<th>reverse (L/s)</th><th>reverse area (%)</th></tr>{rows}</table>"
            f"<p><small>visualization key {panel['provenance']['visualization_key']}</small></p></aside></section>"
        )
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>
<script type='module' src='{runtime}'></script>
<style>body{{font:14px system-ui;margin:0;background:#f5f6f7;color:#18212b}}header{{padding:12px 16px;background:#fff;border-bottom:1px solid #ddd}}
button{{padding:6px 12px;margin-right:6px}}button.on{{background:#18212b;color:#fff}}section{{display:none;grid-template-columns:minmax(0,1fr) 390px;height:calc(100vh - 62px)}}
section.on{{display:grid}}model-viewer{{width:100%;height:100%;background:#e9ecef}}aside{{padding:14px;overflow:auto;background:#fff;border-left:1px solid #ddd}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:4px;border-bottom:1px solid #eee;text-align:right}}@media(max-width:800px){{section.on{{grid-template-columns:1fr;height:auto}}model-viewer{{height:65vh}}}}</style>
</head><body><header><b>{html.escape(title)}</b> {"".join(buttons)}</header>{"".join(sections)}
<script>function show(n){{document.querySelectorAll('section').forEach((e,i)=>e.classList.toggle('on',i===n));document.querySelectorAll('button').forEach((e,i)=>e.classList.toggle('on',i===n));}}</script>
</body></html>"""


def _select_run(simulation: Any, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    if simulation.solver == "openfoam_sliding":
        return min(
            candidates,
            key=lambda row: (
                float((row.get("controls") or {}).get("delta_t", math.inf)),
                -int((row.get("controls") or {}).get("average_periods", 0)),
                float(row.get("factor", math.inf)),
            ),
        )
    return min(candidates, key=lambda row: float(row.get("level", math.inf)))


def generate(actx: Any, out_dir: Path, simulations: dict[str, Any]) -> dict[str, Any]:
    panels = []
    for simulation in actx.contract.simulations:
        if simulation.solver not in ("openfoam", "openfoam_sliding"):
            continue
        result = simulations.get(simulation.id) or {}
        runs = [
            run
            for run in result.get("runs") or []
            if (run.get("case_dir") or run.get("directory"))
            and not run.get("stage")
            and Path(run.get("case_dir") or run["directory"]).is_dir()
        ]
        for case_id in simulation.cases or [None]:
            candidates = [run for run in runs if run.get("case") == case_id]
            if not candidates:
                continue
            run = _select_run(simulation, candidates)
            panels.append(case_visual(actx, Path(out_dir), simulation, run))
    if not panels:
        return {}
    path = Path(out_dir) / "flow.html"
    runtime = install_viewer_runtime(path.parent) if workspace.private() else MODEL_VIEWER_CDN
    path.write_text(page(f"{actx.name}: OpenFOAM flow", panels, runtime=runtime), encoding="utf-8")
    metrics = Path(out_dir) / "flow.json"
    dump_json(
        metrics,
        {"schema": 1, "panels": panels, "note": "Visualization reduction; native solver fields remain authoritative."},
    )
    return {
        "html": str(path),
        "glbs": [str(Path(out_dir) / panel["glb"]) for panel in panels],
        "metrics": str(metrics),
        "cases": [panel["case"] for panel in panels],
    }
