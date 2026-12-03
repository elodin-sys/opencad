"""Deterministic CAD/table extraction for Rust-owned ``BladeRowSpec`` values.

Python is deliberately limited to source parsing and OpenCascade calls.  The
canonical model, validation, schema, semantic hash, and span evaluation are
owned by :mod:`opengrid._opengrid`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from ._opengrid import (
    benchmark_blade_surface,
    blade_row_semantic_sha256,
    blade_row_spec_schema_json,
    canonical_blade_row_spec_without_telemetry,
    evaluate_blade_surface,
    seal_blade_row_spec,
    validate_blade_row_spec,
)


SCHEMA_VERSION = 1
EXTRACTOR_VERSION = "opengrid-cad-2"
MM_TO_M = 1.0e-3
IN_TO_M = 0.0254
SECTION_DEFLECTION_MM = 2.0e-4
SECTION_CONNECT_TOLERANCE_MM = 5.0e-4
LSRR_SECTION_POINTS = 4097
ROTOR37_SECTION_POINTS = 2049
BABYJET_SECTION_POINTS = 1025
STANDARD_SECTION_POINTS = 1025
STAGE35_SECTION_POINTS = 1025
AUDIT_SPAN_DENOMINATOR = 99
STAGE35_SPAN_DEGREE = 7
SIDE_DENSE_POINTS = 4097
SIDE_FOLD_TOLERANCE_MM = 1.0e-7
SIDE_BRIDGE_ANGLE_DEG = 10.0
SIDE_KINK_ANGLE_DEG = 2.0
D36_SCAN_INTERVALS = 200
D36_BISECTION_STEPS = 24
D36_CREASE_BRACKET_POINTS = 129
D36_CLUSTER_NODES = 2
D36_CLUSTER_SPACING = 1.0 / 3.0
D36_BRIDGE_DEGREE = 7
D36_TE_FADE = 0.05
D36_REFERENCE_REFINEMENT = 4
SECTION_REENTRANT_LIMIT_DEG = 30.0
SECTION_REENTRANT_WINDOW_CHORD = 0.0025
SECTION_TE_GAP_TOLERANCE_MM = 0.05
SECTION_TE_GAP_RELATIVE = 0.1

OPENGRID_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = OPENGRID_ROOT.parent

LSRR_ROOT = OPENGRID_ROOT / "cases/lsrr/sources"
LSRR_CANONICAL = LSRR_ROOT
LSRR_DATA = LSRR_ROOT
LSRR_MASTERS = LSRR_ROOT

TWO_FACE_CASES = frozenset({"stage-35/rotor", "stage-35/stator"})

CASE_PATHS = {
    "lsrr/s1": Path("lsrr/s1.json"),
    "lsrr/r1": Path("lsrr/r1.json"),
    "lsrr/s2": Path("lsrr/s2.json"),
    "ls-89/vane": Path("ls-89/vane.json"),
    "rotor-37/rotor": Path("rotor-37/rotor.json"),
    "stage-35/rotor": Path("stage-35/rotor.json"),
    "stage-35/stator": Path("stage-35/stator.json"),
    "babyjet-t1/rotor": Path("babyjet-t1/rotor.json"),
    "babyjet-t1/nozzle": Path("babyjet-t1/nozzle.json"),
    "babyjet-t1/supports": Path("babyjet-t1/supports.json"),
    "babyjet/rotor": Path("babyjet/rotor.json"),
    "babyjet/stator": Path("babyjet/stator.json"),
}

PLATE_SPAN_COUNTS = (9, 17, 33, 65, 129)
PLATE_LOFT_ERROR_M = 0.25e-6
PLATE_ERROR_SAMPLES = 801
PLATE_POINTS_PER_SIDE = 512
PLATE_BRANCH_ID = "opengrid-plate-template"


@dataclass(frozen=True)
class ExtractedSections:
    sections: list[dict[str, Any]]
    selected_component_index: int
    candidate_component_count: int
    selected_face_count: int
    edge_piece_counts: list[int]
    closure_errors_mm: list[float]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _repo_path(path: Path) -> str:
    return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()


def _sources(items: Iterable[tuple[Path, str]]) -> list[dict[str, str]]:
    sources = [
        {"path": _repo_path(path), "sha256": _sha256(path), "role": role}
        for path, role in items
    ]
    return sorted(sources, key=lambda source: source["path"])


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _read_commented_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as stream:
        lines = [line for line in stream if not line.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


def _point_dict(point_m: Sequence[float]) -> dict[str, float]:
    return {
        "x": float(point_m[0]),
        "y": float(point_m[1]),
        "z": float(point_m[2]),
    }


def _section_from_points(
    points_m: np.ndarray, span_fraction: float
) -> dict[str, Any]:
    points = np.asarray(points_m, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 9:
        raise ValueError("canonical section points must have shape (n>=9, 3)")
    if len(points) % 2 == 0:
        raise ValueError("canonical section point count must be odd")
    leading_edge_index = len(points) // 2
    return {
        "span_fraction": float(span_fraction),
        "u": [float(value) for value in np.linspace(0.0, 1.0, len(points))],
        "points_m": [_point_dict(point) for point in points],
        "leading_edge_index": leading_edge_index,
        "trailing_edge_indices": [0, len(points) - 1],
    }


def _cylindrical_points(points_m: np.ndarray) -> np.ndarray:
    points = np.asarray(points_m, dtype=float)
    return np.column_stack(
        [
            points[:, 2],
            np.hypot(points[:, 0], points[:, 1]),
            np.unwrap(np.arctan2(points[:, 1], points[:, 0])),
        ]
    )


def _span_polynomial_representation(
    sections: Sequence[dict[str, Any]],
    evaluate_points: Any,
    *,
    degree: int,
) -> dict[str, Any]:
    """Fit a deterministic tensor polynomial between sparse authority anchors."""
    if not 1 <= degree <= 15:
        raise ValueError("span polynomial degree must be in [1, 15]")
    breaks = np.asarray(
        [section["span_fraction"] for section in sections], dtype=float
    )
    point_count = len(sections[0]["u"])
    node = np.sort(
        0.5
        * (1.0 - np.cos(np.pi * np.arange(degree + 1, dtype=float) / degree))
    )
    vandermonde = np.vander(node, degree + 1, increasing=True)
    intervals: list[list[list[list[float]]]] = []
    for start, end in zip(breaks, breaks[1:]):
        samples = np.stack(
            [
                _cylindrical_points(
                    np.asarray(evaluate_points(start + (end - start) * value))
                )
                for value in node
            ]
        )
        if samples.shape != (degree + 1, point_count, 3):
            raise ValueError(
                f"span evaluator returned {samples.shape}, expected "
                f"{(degree + 1, point_count, 3)}"
            )
        reference_theta = samples[0, :, 2]
        for sample in samples[1:]:
            turns = np.round(
                np.median(sample[:, 2] - reference_theta) / (2.0 * np.pi)
            )
            sample[:, 2] -= turns * 2.0 * np.pi
        coefficients = np.linalg.solve(
            vandermonde, samples.reshape(degree + 1, -1)
        ).reshape(degree + 1, point_count, 3)
        intervals.append(coefficients.tolist())
    return {
        "kind": "sampled_span_polynomial",
        "u_interpolation": "cubic_hermite",
        "span_degree": degree,
        "span_breaks": [float(value) for value in breaks],
        "cylindrical_coefficients": intervals,
    }


def _audit_span_fractions(anchor_spans: Sequence[float]) -> tuple[list[float], float]:
    """49 odd-numerator spans (2i+1)/D, D = 99 unless that grid meets an anchor (99 = 9 * 11
    meets anchors at k/9 or k/11), then the first of 98, 100, 101, ... that stays clear."""
    anchors = [float(value) for value in anchor_spans]
    for denominator in [AUDIT_SPAN_DENOMINATOR, 98, *range(100, 200)]:
        spans = [(2.0 * index + 1.0) / denominator for index in range(49)]
        minimum = min(abs(audit - anchor) for audit in spans for anchor in anchors)
        if minimum >= 1.0e-6:
            return spans, float(minimum)
    raise AssertionError("audit spans must contain 49 non-knots at least 1e-6 from anchors")


def _meridional_curve(points_mm: Sequence[tuple[float, float]]) -> dict[str, Any]:
    ordered = sorted((float(axial), float(radius)) for axial, radius in points_mm)
    unique: list[tuple[float, float]] = []
    for point in ordered:
        if unique and abs(point[0] - unique[-1][0]) <= 1.0e-12:
            unique[-1] = point
        else:
            unique.append(point)
    return {
        "interpolation": "linear",
        "points": [
            {"axial_m": axial * MM_TO_M, "radius_m": radius * MM_TO_M}
            for axial, radius in unique
        ],
    }


def _constant_curve(
    inlet_mm: float, outlet_mm: float, radius_mm: float
) -> dict[str, Any]:
    return _meridional_curve([(inlet_mm, radius_mm), (outlet_mm, radius_mm)])


def _curve_arrays(curve: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    points = curve["points"]
    return (
        np.asarray([point["axial_m"] / MM_TO_M for point in points], dtype=float),
        np.asarray([point["radius_m"] / MM_TO_M for point in points], dtype=float),
    )


def _read_step(path: Path) -> Any:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    status = reader.ReadFile(str(path))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"{path}: STEP read failed with status {status}")
    if reader.TransferRoots() == 0:
        raise RuntimeError(f"{path}: STEP contains no transferable roots")
    return reader.OneShape()


def _blade_components(shape: Any) -> list[list[Any]]:
    """Group non-planar/non-revolution faces into deterministic blade skins."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_SurfaceOfRevolution,
        GeomAbs_Torus,
    )
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import (
        TopTools_IndexedDataMapOfShapeListOfShape,
        TopTools_IndexedMapOfShape,
    )

    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    excluded = (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_SurfaceOfRevolution,
        GeomAbs_Torus,
    )
    blade = {
        index
        for index in range(1, faces.Extent() + 1)
        if BRepAdaptor_Surface(TopoDS.Face_s(faces.FindKey(index))).GetType()
        not in excluded
    }
    parent = {index: index for index in blade}

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for edge_index in range(1, edge_faces.Extent() + 1):
        adjacent = [
            index
            for index in (
                faces.FindIndex(face)
                for face in edge_faces.FindFromIndex(edge_index)
            )
            if index in blade
        ]
        for index in adjacent[1:]:
            first, second = find(adjacent[0]), find(index)
            if first != second:
                parent[first] = second
    groups: dict[int, list[int]] = {}
    for index in sorted(blade):
        groups.setdefault(find(index), []).append(index)
    return [
        [TopoDS.Face_s(faces.FindKey(index)) for index in indices]
        for _, indices in sorted(groups.items())
    ]


def _component_angle(faces: Sequence[Any]) -> float:
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    angles: list[float] = []
    for face in faces:
        surface = BRepAdaptor_Surface(face)
        for u in np.linspace(surface.FirstUParameter(), surface.LastUParameter(), 5):
            for v in np.linspace(
                surface.FirstVParameter(), surface.LastVParameter(), 5
            ):
                point = surface.Value(float(u), float(v))
                angles.append(math.atan2(point.Y(), point.X()))
    return float(np.angle(np.mean(np.exp(1j * np.asarray(angles)))))


def _selected_blade(shape: Any) -> tuple[list[Any], int, int]:
    components = _blade_components(shape)
    if not components:
        raise ValueError("STEP has no non-planar blade face component")
    ranked = sorted(
        enumerate(components),
        key=lambda item: (abs(_component_angle(item[1])), item[0]),
    )
    index, faces = ranked[0]
    return faces, index, len(components)


def _lsrr_step_surface_evaluator(
    step_path: Path,
    hub: dict[str, Any],
    shroud: dict[str, Any],
    point_count: int,
) -> tuple[Any, int, int]:
    """Return common-face-parameter sections of the authoritative LSRR loft."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Vec

    shape = _read_step(step_path)
    faces, selected_index, component_count = _selected_blade(shape)
    if len(faces) != 2:
        raise ValueError(f"LSRR blade skin must contain two faces, found {len(faces)}")
    surfaces = [BRep_Tool.Surface_s(face) for face in faces]
    bounds = [BRepTools.UVBounds_s(face) for face in faces]
    midpoints = [
        surface.Value(
            0.5 * (bound[0] + bound[1]), 0.5 * (bound[2] + bound[3])
        )
        for surface, bound in zip(surfaces, bounds, strict=True)
    ]
    order = sorted(
        range(2), key=lambda index: math.atan2(midpoints[index].Y(), midpoints[index].X())
    )
    side_count = (point_count + 1) // 2
    parameter = np.linspace(0.0, 1.0, side_count)
    side_data: list[tuple[Any, tuple[float, float, float, float], np.ndarray]] = []
    for position, face_index in enumerate(order):
        surface = surfaces[face_index]
        bound = bounds[face_index]
        u_min, u_max, v_min, v_max = bound
        at_min = surface.Value(u_min, 0.5 * (v_min + v_max)).Z()
        at_max = surface.Value(u_max, 0.5 * (v_min + v_max)).Z()
        leading = u_min if at_min < at_max else u_max
        trailing = u_max if leading == u_min else u_min
        if position == 0:
            chord_parameters = trailing + (leading - trailing) * parameter
        else:
            chord_parameters = leading + (trailing - leading) * parameter
        side_data.append((surface, bound, chord_parameters))

    hub_radii = np.asarray(
        [point["radius_m"] / MM_TO_M for point in hub["points"]], dtype=float
    )
    shroud_radii = np.asarray(
        [point["radius_m"] / MM_TO_M for point in shroud["points"]], dtype=float
    )
    if np.ptp(hub_radii) > 1.0e-9 or np.ptp(shroud_radii) > 1.0e-9:
        raise ValueError("LSRR face-parameter extraction requires cylindrical endwalls")
    root_radius_mm = float(hub_radii.mean())
    span_radius_mm = float(shroud_radii.mean() - root_radius_mm)
    cache: dict[float, np.ndarray] = {}

    def evaluate(span_fraction: float) -> np.ndarray:
        key = round(float(span_fraction), 15)
        if key in cache:
            return cache[key]
        target_radius_mm = root_radius_mm + key * span_radius_mm
        sides: list[np.ndarray] = []
        for surface, bound, chord_parameters in side_data:
            _, _, v_min, v_max = bound
            first_radius = math.hypot(
                surface.Value(float(chord_parameters[len(chord_parameters) // 2]), v_min).X(),
                surface.Value(float(chord_parameters[len(chord_parameters) // 2]), v_min).Y(),
            )
            last_radius = math.hypot(
                surface.Value(float(chord_parameters[len(chord_parameters) // 2]), v_max).X(),
                surface.Value(float(chord_parameters[len(chord_parameters) // 2]), v_max).Y(),
            )
            start_v, end_v = (
                (v_min, v_max) if first_radius <= last_radius else (v_max, v_min)
            )
            values: list[list[float]] = []
            for chord_parameter in chord_parameters:
                span_parameter = start_v + key * (end_v - start_v)
                for _ in range(3):
                    point = gp_Pnt()
                    derivative_u = gp_Vec()
                    derivative_v = gp_Vec()
                    surface.D1(
                        float(chord_parameter),
                        float(span_parameter),
                        point,
                        derivative_u,
                        derivative_v,
                    )
                    radius = math.hypot(point.X(), point.Y())
                    radial_derivative = (
                        point.X() * derivative_v.X()
                        + point.Y() * derivative_v.Y()
                    ) / radius
                    span_parameter = float(
                        np.clip(
                            span_parameter
                            - (radius - target_radius_mm) / radial_derivative,
                            min(v_min, v_max),
                            max(v_min, v_max),
                        )
                    )
                point = surface.Value(float(chord_parameter), span_parameter)
                values.append(
                    [
                        point.X() * MM_TO_M,
                        point.Y() * MM_TO_M,
                        point.Z() * MM_TO_M,
                    ]
                )
            sides.append(np.asarray(values))
        points = np.vstack([sides[0], sides[1][1:]])
        cache[key] = points
        return points

    return evaluate, selected_index, component_count


def _rotor37_source_span_bounds(
    faces: Sequence[Any],
    hub: dict[str, Any],
    shroud: dict[str, Any],
    tip_gap_mm: float,
) -> tuple[float, float]:
    """Map the untrimmed MERIDL tensor coordinate to the physical blade span."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools

    surfaces = [BRep_Tool.Surface_s(face) for face in faces]
    bounds = [BRepTools.UVBounds_s(face) for face in faces]
    hub_z, hub_r = _curve_arrays(hub)
    shroud_z, shroud_r = _curve_arrays(shroud)

    def violations(source_span: float) -> tuple[float, float]:
        radial: list[float] = []
        axial: list[float] = []
        for surface, bound in zip(surfaces, bounds, strict=True):
            _, _, v_min, v_max = bound
            for chord_parameter in np.linspace(v_min, v_max, 257):
                point = surface.Value(float(source_span), float(chord_parameter))
                radial.append(math.hypot(point.X(), point.Y()))
                axial.append(point.Z())
        radius = np.asarray(radial)
        z = np.asarray(axial)
        root = np.interp(z, hub_z, hub_r)
        tip = np.interp(z, shroud_z, shroud_r) - tip_gap_mm
        return float(np.max(root - radius)), float(np.max(radius - tip))

    lower_a, lower_b = 0.0, 0.02
    upper_a, upper_b = 0.98, 1.0
    for _ in range(40):
        middle = 0.5 * (lower_a + lower_b)
        if violations(middle)[0] > 0.0:
            lower_a = middle
        else:
            lower_b = middle
    for _ in range(40):
        middle = 0.5 * (upper_a + upper_b)
        if violations(middle)[1] > 0.0:
            upper_b = middle
        else:
            upper_a = middle
    return float(lower_b), float(upper_a)


def _rotor37_surface_evaluator(
    step_path: Path,
    point_count: int,
    hub: dict[str, Any],
    shroud: dict[str, Any],
    tip_gap_mm: float,
) -> tuple[Any, int, int, tuple[float, float]]:
    """Return sections on the exact two tensor splines built from 21 cuts."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools

    shape = _read_step(step_path)
    faces, selected_index, component_count = _selected_blade(shape)
    if len(faces) != 2:
        raise ValueError(
            f"Rotor 37 blade skin must contain two faces, found {len(faces)}"
        )
    surfaces = [BRep_Tool.Surface_s(face) for face in faces]
    bounds = [BRepTools.UVBounds_s(face) for face in faces]
    source_span_bounds = _rotor37_source_span_bounds(
        faces, hub, shroud, tip_gap_mm
    )
    midpoints = [
        surface.Value(0.5, 0.5 * (bound[2] + bound[3]))
        for surface, bound in zip(surfaces, bounds, strict=True)
    ]
    order = sorted(
        range(2), key=lambda index: math.atan2(midpoints[index].Y(), midpoints[index].X())
    )
    side_count = (point_count + 1) // 2
    parameter = np.linspace(0.0, 1.0, side_count)
    side_data: list[tuple[Any, np.ndarray]] = []
    for position, face_index in enumerate(order):
        surface = surfaces[face_index]
        _, _, v_min, v_max = bounds[face_index]
        at_min = surface.Value(0.5, v_min).Z()
        at_max = surface.Value(0.5, v_max).Z()
        leading = v_min if at_min < at_max else v_max
        trailing = v_max if leading == v_min else v_min
        if position == 0:
            chord_parameters = trailing + (leading - trailing) * parameter
        else:
            chord_parameters = leading + (trailing - leading) * parameter
        side_data.append((surface, chord_parameters))
    cache: dict[float, np.ndarray] = {}

    def evaluate(span_fraction: float) -> np.ndarray:
        key = round(float(span_fraction), 15)
        if key in cache:
            return cache[key]
        source_span = source_span_bounds[0] + key * (
            source_span_bounds[1] - source_span_bounds[0]
        )
        sides = [
            np.asarray(
                [
                    [
                        point.X() * MM_TO_M,
                        point.Y() * MM_TO_M,
                        point.Z() * MM_TO_M,
                    ]
                    for point in (
                        surface.Value(source_span, float(chord_parameter))
                        for chord_parameter in chord_parameters
                    )
                ]
            )
            for surface, chord_parameters in side_data
        ]
        points = np.vstack([sides[0], sides[1][1:]])
        cache[key] = points
        return points

    return evaluate, selected_index, component_count, source_span_bounds


def _compound(faces: Sequence[Any]) -> Any:
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for face in faces:
        builder.Add(compound, face)
    return compound


def _stream_surface(
    hub: dict[str, Any],
    shroud: dict[str, Any],
    span_fraction: float,
    *,
    tip_gap_mm: float = 0.0,
    hub_gap_mm: float = 0.0,
) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    hub_z, hub_r = _curve_arrays(hub)
    shroud_z, shroud_r = _curve_arrays(shroud)
    axial = np.unique(np.concatenate([hub_z, shroud_z]))
    root = np.interp(axial, hub_z, hub_r) + hub_gap_mm
    tip = np.interp(axial, shroud_z, shroud_r) - tip_gap_mm
    if np.any(tip <= root):
        raise ValueError("stream surface has non-positive blade span")
    radius = root + float(span_fraction) * (tip - root)
    polygon = BRepBuilderAPI_MakePolygon()
    for axial_mm, radius_mm in zip(axial, radius, strict=True):
        polygon.Add(gp_Pnt(float(radius_mm), 0.0, float(axial_mm)))
    if not polygon.IsDone():
        raise RuntimeError("OpenCascade could not build meridional stream curve")
    return BRepPrimAPI_MakeRevol(
        polygon.Wire(),
        gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)),
        2.0 * math.pi,
        True,
    ).Shape()


def _edge_points(
    edge: Any, deflection_mm: float = SECTION_DEFLECTION_MM
) -> np.ndarray:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection

    curve = BRepAdaptor_Curve(edge)
    discretizer = GCPnts_QuasiUniformDeflection(curve, deflection_mm)
    if not discretizer.IsDone() or discretizer.NbPoints() < 2:
        raise RuntimeError("OpenCascade could not discretize an exact section edge")
    return np.asarray(
        [
            [
                discretizer.Value(index).X(),
                discretizer.Value(index).Y(),
                discretizer.Value(index).Z(),
            ]
            for index in range(1, discretizer.NbPoints() + 1)
        ],
        dtype=float,
    )


def _edge_points_on_face(
    edge: Any, face: Any, deflection_mm: float
) -> np.ndarray:
    """Evaluate a section edge through its exact argument-face pcurve."""
    from OCP.BRepAdaptor import (
        BRepAdaptor_Curve,
        BRepAdaptor_Curve2d,
        BRepAdaptor_Surface,
    )
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection

    curve = BRepAdaptor_Curve(edge)
    discretizer = GCPnts_QuasiUniformDeflection(curve, deflection_mm)
    if not discretizer.IsDone() or discretizer.NbPoints() < 2:
        raise RuntimeError("OpenCascade could not discretize a section pcurve")
    pcurve = BRepAdaptor_Curve2d(edge, face)
    surface = BRepAdaptor_Surface(face)
    points: list[list[float]] = []
    for index in range(1, discretizer.NbPoints() + 1):
        uv = pcurve.Value(discretizer.Parameter(index))
        point = surface.Value(uv.X(), uv.Y())
        points.append([point.X(), point.Y(), point.Z()])
    return np.asarray(points, dtype=float)


def _chain_edges(pieces: list[np.ndarray]) -> np.ndarray:
    pieces = [piece for piece in pieces if len(piece) > 1]
    pieces.sort(
        key=lambda piece: tuple(
            np.round(np.concatenate([piece[0], piece[-1]]), decimals=10)
        )
    )
    chains: list[np.ndarray] = []
    while pieces:
        current = pieces.pop(0)
        changed = True
        while changed and pieces:
            changed = False
            candidates: list[tuple[float, int, str]] = []
            for index, piece in enumerate(pieces):
                candidates.extend(
                    [
                        (float(np.linalg.norm(current[-1] - piece[0])), index, "fr"),
                        (float(np.linalg.norm(current[-1] - piece[-1])), index, "ff"),
                        (float(np.linalg.norm(current[0] - piece[-1])), index, "br"),
                        (float(np.linalg.norm(current[0] - piece[0])), index, "bf"),
                    ]
                )
            distance, index, mode = min(candidates)
            if distance > SECTION_CONNECT_TOLERANCE_MM:
                break
            piece = pieces.pop(index)
            if mode == "fr":
                current = np.vstack([current, piece[1:]])
            elif mode == "ff":
                current = np.vstack([current, piece[-2::-1]])
            elif mode == "br":
                current = np.vstack([piece[:-1], current])
            else:
                current = np.vstack([piece[:0:-1], current])
            changed = True
        chains.append(current)
    if len(chains) != 1:
        endpoint_gaps = [
            float(
                min(
                    np.linalg.norm(first[0] - second[0]),
                    np.linalg.norm(first[0] - second[-1]),
                    np.linalg.norm(first[-1] - second[0]),
                    np.linalg.norm(first[-1] - second[-1]),
                )
            )
            for first_index, first in enumerate(chains)
            for second in chains[first_index + 1 :]
        ]
        details = [
            {
                "points": len(chain),
                "closure_mm": float(np.linalg.norm(chain[0] - chain[-1])),
                "axial_mm": [float(chain[:, 2].min()), float(chain[:, 2].max())],
            }
            for chain in chains
        ]
        raise RuntimeError(
            "exact section did not form one blade loop: "
            f"nearest_chain_gap_mm={min(endpoint_gaps, default=float('inf')):.9g}; "
            f"{details}"
        )
    loop = chains[0]
    closure = float(np.linalg.norm(loop[0] - loop[-1]))
    if closure > SECTION_CONNECT_TOLERANCE_MM:
        raise RuntimeError(f"blade section is open by {closure:.9g} mm")
    loop[-1] = loop[0]
    keep = np.concatenate(
        [[True], np.linalg.norm(np.diff(loop, axis=0), axis=1) > 1.0e-12]
    )
    return loop[keep]


def _exact_section_loop(
    blade: Any,
    stream_surface: Any,
    *,
    deflection_mm: float = SECTION_DEFLECTION_MM,
    sample_on_blade_faces: bool = False,
) -> tuple[np.ndarray, int]:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shape

    section = BRepAlgoAPI_Section(blade, stream_surface, False)
    section.Approximation(True)
    if sample_on_blade_faces:
        section.ComputePCurveOn1(True)
    section.Build()
    if not section.IsDone():
        raise RuntimeError("OpenCascade exact blade/stream-surface section failed")
    pieces: list[np.ndarray] = []
    explorer = TopExp_Explorer(section.Shape(), TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        if sample_on_blade_faces:
            ancestor = TopoDS_Shape()
            if not section.HasAncestorFaceOn1(edge, ancestor):
                raise RuntimeError("section edge has no authoritative blade ancestor")
            pieces.append(
                _edge_points_on_face(
                    edge, TopoDS.Face_s(ancestor), deflection_mm
                )
            )
        else:
            pieces.append(_edge_points(edge, deflection_mm=deflection_mm))
        explorer.Next()
    if not pieces:
        raise RuntimeError("OpenCascade exact section produced no edges")
    return _chain_edges(pieces), len(pieces)


def _project_points_to_faces(points_mm: np.ndarray, faces: Sequence[Any]) -> np.ndarray:
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt

    prepared = [
        (BRep_Tool.Surface_s(face), BRepTools.UVBounds_s(face)) for face in faces
    ]
    projected = np.empty_like(points_mm)
    for index, point in enumerate(points_mm):
        query = gp_Pnt(*(float(value) for value in point))
        best_distance = math.inf
        best_point: list[float] | None = None
        for surface, (u_min, u_max, v_min, v_max) in prepared:
            projection = GeomAPI_ProjectPointOnSurf(
                query,
                surface,
                u_min,
                u_max,
                v_min,
                v_max,
                1.0e-10,
            )
            if projection.NbPoints() and projection.LowerDistance() < best_distance:
                nearest = projection.NearestPoint()
                best_distance = float(projection.LowerDistance())
                best_point = [nearest.X(), nearest.Y(), nearest.Z()]
        if best_point is None:
            raise RuntimeError("OpenCascade could not project extracted section")
        projected[index] = best_point
    if float(np.linalg.norm(points_mm[0] - points_mm[-1])) <= 1.0e-7:
        projected[-1] = projected[0]
    return projected


def _cyclic_path(points: np.ndarray, start: int, end: int, step: int) -> np.ndarray:
    indices = [start]
    index = start
    while index != end:
        index = (index + step) % len(points)
        indices.append(index)
        if len(indices) > len(points) + 1:
            raise RuntimeError("cyclic section path did not terminate")
    return points[np.asarray(indices)]


def _resample_polyline(points: np.ndarray, count: int) -> np.ndarray:
    distance = np.concatenate(
        [[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    )
    if distance[-1] <= 0.0:
        raise ValueError("cannot resample a zero-length blade side")
    parameter = np.linspace(0.0, 1.0, count)
    targets = 0.5 * (1.0 - np.cos(np.pi * parameter)) * distance[-1]
    return np.column_stack(
        [np.interp(targets, distance, points[:, axis]) for axis in range(3)]
    )


def _oriented_section(
    loop_mm: np.ndarray, span_fraction: float, point_count: int
) -> dict[str, Any]:
    if point_count < 9 or point_count % 2 == 0:
        raise ValueError("point_count must be an odd integer of at least nine")
    points = loop_mm[:-1] if np.linalg.norm(loop_mm[0] - loop_mm[-1]) < 1e-10 else loop_mm
    leading_edge = int(np.argmin(points[:, 2]))
    vectors_in = points - np.roll(points, 1, axis=0)
    vectors_out = np.roll(points, -1, axis=0) - points
    vectors_in /= np.linalg.norm(vectors_in, axis=1)[:, None]
    vectors_out /= np.linalg.norm(vectors_out, axis=1)[:, None]
    turn_deg = np.degrees(
        np.arccos(np.clip(np.sum(vectors_in * vectors_out, axis=1), -1.0, 1.0))
    )
    axial_min, axial_max = float(points[:, 2].min()), float(points[:, 2].max())
    finite_te = np.flatnonzero(
        (turn_deg > 30.0)
        & (points[:, 2] > axial_min + 0.7 * (axial_max - axial_min))
    )
    if len(finite_te) >= 2:
        raise RuntimeError(
            f"section at span {span_fraction:.12g} has {len(finite_te)} aft vertices turning "
            "more than 30 deg; a turn angle cannot tell blunt-TE corners from surface folds, so "
            "the TE must come from the blade topology"
        )
    trailing_edge = int(np.argmax(points[:, 2]))
    first = _cyclic_path(points, trailing_edge, leading_edge, 1)
    second = _cyclic_path(points, trailing_edge, leading_edge, -1)

    def side_theta(path: np.ndarray) -> float:
        return float(np.unwrap(np.arctan2(path[:, 1], path[:, 0])).mean())

    if side_theta(first) <= side_theta(second):
        side_a, side_b = first, second
    else:
        side_a, side_b = second, first
    side_count = (point_count + 1) // 2
    a = _resample_polyline(side_a, side_count)
    b = _resample_polyline(side_b, side_count)
    ordered_mm = np.vstack([a, b[::-1][1:]])
    ordered_m = ordered_mm * MM_TO_M
    u = np.linspace(0.0, 1.0, point_count)
    return {
        "span_fraction": float(span_fraction),
        "u": [float(value) for value in u],
        "points_m": [_point_dict(point) for point in ordered_m],
        "leading_edge_index": side_count - 1,
        "trailing_edge_indices": [0, point_count - 1],
    }


def _extract_step_sections(
    step_path: Path,
    hub: dict[str, Any],
    shroud: dict[str, Any],
    spans: Sequence[float],
    *,
    point_count: int,
    tip_gap_mm: float = 0.0,
    hub_gap_mm: float = 0.0,
    edge_deflection_mm: float = SECTION_DEFLECTION_MM,
    project_to_blade_faces: bool = False,
    sample_on_blade_faces: bool = False,
) -> ExtractedSections:
    shape = _read_step(step_path)
    faces, selected_index, component_count = _selected_blade(shape)
    blade = _compound(faces)
    sections: list[dict[str, Any]] = []
    edge_piece_counts: list[int] = []
    closure_errors: list[float] = []
    for span in spans:
        surface = _stream_surface(
            hub,
            shroud,
            float(span),
            tip_gap_mm=tip_gap_mm,
            hub_gap_mm=hub_gap_mm,
        )
        try:
            loop, edge_count = _exact_section_loop(
                blade,
                surface,
                deflection_mm=edge_deflection_mm,
                sample_on_blade_faces=sample_on_blade_faces,
            )
        except Exception as error:
            raise RuntimeError(
                f"{step_path}: exact section failed at physical span {float(span):.12g}: "
                f"{error}"
            ) from error
        if project_to_blade_faces:
            loop = _project_points_to_faces(loop, faces)
        closure_errors.append(float(np.linalg.norm(loop[0] - loop[-1])))
        edge_piece_counts.append(edge_count)
        sections.append(_oriented_section(loop, float(span), point_count))
    return ExtractedSections(
        sections=sections,
        selected_component_index=selected_index,
        candidate_component_count=component_count,
        selected_face_count=len(faces),
        edge_piece_counts=edge_piece_counts,
        closure_errors_mm=closure_errors,
    )


def _stream_radius_function(
    hub: dict[str, Any],
    shroud: dict[str, Any],
    *,
    tip_gap_mm: float = 0.0,
    hub_gap_mm: float = 0.0,
) -> Any:
    """Radius of the `_stream_surface` cone family at an axial station and span."""
    hub_z, hub_r = _curve_arrays(hub)
    shroud_z, shroud_r = _curve_arrays(shroud)
    axial = np.unique(np.concatenate([hub_z, shroud_z]))
    root = np.interp(axial, hub_z, hub_r) + hub_gap_mm
    tip = np.interp(axial, shroud_z, shroud_r) - tip_gap_mm
    if np.any(tip <= root):
        raise ValueError("stream surface has non-positive blade span")

    def radius(axial_mm: float, span_fraction: float) -> float:
        return float(np.interp(axial_mm, axial, root + span_fraction * (tip - root)))

    return radius


def _bracketed_root(
    function: Any, lower: float, upper: float, *, endpoint_tolerance: float, what: str
) -> float:
    """Illinois false position on a sign-changing bracket; endpoints accepted within tolerance."""
    f_lower, f_upper = function(lower), function(upper)
    if abs(f_lower) <= endpoint_tolerance:
        return lower
    if abs(f_upper) <= endpoint_tolerance:
        return upper
    if (f_lower > 0.0) == (f_upper > 0.0):
        raise RuntimeError(f"{what}: no sign change on [{lower:.12g}, {upper:.12g}]")
    retained = 0
    for _ in range(200):
        x = (lower * f_upper - upper * f_lower) / (f_upper - f_lower)
        f_x = function(x)
        if f_x == 0.0 or upper - lower <= 4.0e-15 * max(1.0, abs(x)):
            return x
        if (f_x > 0.0) == (f_upper > 0.0):
            upper, f_upper = x, f_x
            if retained == -1:
                f_lower *= 0.5
            retained = -1
        else:
            lower, f_lower = x, f_x
            if retained == 1:
                f_upper *= 0.5
            retained = 1
    raise RuntimeError(f"{what}: false position did not converge")


@dataclass(frozen=True)
class _SideFace:
    """One blade side face; `chord` is its parameter along the LE/TE edges' normal direction."""

    surface: Any
    chord_is_v: bool
    chord_le: float
    chord_te: float
    span_lower: float
    span_upper: float

    def value(self, span_parameter: float, chord: float) -> Any:
        if self.chord_is_v:
            return self.surface.Value(span_parameter, chord)
        return self.surface.Value(chord, span_parameter)

    def on_stream_surface(self, chord: float, span_fraction: float, radius: Any) -> np.ndarray:
        def mismatch(span_parameter: float) -> float:
            point = self.value(span_parameter, chord)
            return math.hypot(point.X(), point.Y()) - radius(point.Z(), span_fraction)

        span_parameter = _bracketed_root(
            mismatch,
            self.span_lower,
            self.span_upper,
            endpoint_tolerance=0.0,
            what=f"side face chord {chord:.12g} at span {span_fraction:.12g}",
        )
        point = self.value(span_parameter, chord)
        return np.array([point.X(), point.Y(), point.Z()])


def _edge_on_stream_surface(edge: Any, span_fraction: float, radius: Any) -> np.ndarray:
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    curve = BRepAdaptor_Curve(edge)

    def mismatch(parameter: float) -> float:
        point = curve.Value(parameter)
        return math.hypot(point.X(), point.Y()) - radius(point.Z(), span_fraction)

    parameter = _bracketed_root(
        mismatch,
        curve.FirstParameter(),
        curve.LastParameter(),
        endpoint_tolerance=1.0e-6,
        what=f"shared blade edge at span {span_fraction:.12g}",
    )
    point = curve.Value(parameter)
    return np.array([point.X(), point.Y(), point.Z()])


def _two_side_faces(shape: Any) -> tuple[list[_SideFace], Any, Any, int, int]:
    """The two side faces of the selected blade and their shared LE and TE edges."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

    faces, selected_index, component_count = _selected_blade(shape)
    if len(faces) != 2:
        raise ValueError(f"blade must have two side faces, found {len(faces)}")
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(_compound(faces), TopAbs_EDGE, TopAbs_FACE, edge_faces)
    shared = []
    for index in range(1, edge_faces.Extent() + 1):
        owners = list(edge_faces.FindFromIndex(index))
        if any(owner.IsSame(faces[0]) for owner in owners) and any(
            owner.IsSame(faces[1]) for owner in owners
        ):
            shared.append(TopoDS.Edge_s(edge_faces.FindKey(index)))
    if len(shared) != 2:
        raise ValueError(
            f"side faces must share exactly an LE and a TE edge, found {len(shared)}"
        )

    def mean_axial(edge: Any) -> float:
        curve = BRepAdaptor_Curve(edge)
        return float(
            np.mean(
                [
                    curve.Value(float(parameter)).Z()
                    for parameter in np.linspace(
                        curve.FirstParameter(), curve.LastParameter(), 9
                    )
                ]
            )
        )

    le_edge, te_edge = sorted(shared, key=mean_axial)
    sides: list[_SideFace] = []
    for face in faces:
        constants: list[tuple[float, float, float, float]] = []
        for edge in (le_edge, te_edge):
            pcurve = BRepAdaptor_Curve2d(edge, face)
            uv = np.asarray(
                [
                    [pcurve.Value(float(t)).X(), pcurve.Value(float(t)).Y()]
                    for t in np.linspace(
                        pcurve.FirstParameter(), pcurve.LastParameter(), 9
                    )
                ]
            )
            constants.append(
                (float(np.ptp(uv[:, 0])), float(np.ptp(uv[:, 1])), *uv.mean(axis=0))
            )
        surface = BRep_Tool.Surface_s(face)
        u_lower, u_upper, v_lower, v_upper = surface.Bounds()
        scale = 1.0e-9 * max(1.0, abs(u_upper - u_lower), abs(v_upper - v_lower))
        if all(spread_v <= scale < spread_u for spread_u, spread_v, _, _ in constants):
            chord_is_v, chord_le, chord_te = True, constants[0][3], constants[1][3]
            span_lower, span_upper = u_lower, u_upper
        elif all(spread_u <= scale < spread_v for spread_u, spread_v, _, _ in constants):
            chord_is_v, chord_le, chord_te = False, constants[0][2], constants[1][2]
            span_lower, span_upper = v_lower, v_upper
        else:
            raise ValueError("shared LE/TE edges are not iso-parametric on a side face")
        sides.append(
            _SideFace(
                surface=surface,
                chord_is_v=chord_is_v,
                chord_le=float(chord_le),
                chord_te=float(chord_te),
                span_lower=float(span_lower),
                span_upper=float(span_upper),
            )
        )
    return sides, le_edge, te_edge, selected_index, component_count


class _SectionSide:
    """One side of one section in the blade-to-blade chart (s along the LE->TE chord, n normal)."""

    def __init__(
        self,
        face: _SideFace,
        span_fraction: float,
        radius: Any,
        le_point: np.ndarray,
        te_point: np.ndarray,
    ) -> None:
        self.face = face
        self.span_fraction = span_fraction
        self.radius = radius
        self.le_point = le_point
        self.te_point = te_point
        self.reference_radius = math.hypot(le_point[0], le_point[1])
        self.reference_theta = math.atan2(le_point[1], le_point[0])
        self.origin = self._chart(le_point)
        chord = self._chart(te_point) - self.origin
        self.chord_unit = chord / np.linalg.norm(chord)
        self.normal_unit = np.array([-self.chord_unit[1], self.chord_unit[0]])

    def _chart(self, point: np.ndarray) -> np.ndarray:
        theta = self.reference_theta + math.remainder(
            math.atan2(point[1], point[0]) - self.reference_theta, 2.0 * math.pi
        )
        return np.array([point[2], self.reference_radius * theta])

    def coordinates(self, point: np.ndarray) -> tuple[float, float]:
        offset = self._chart(point) - self.origin
        return float(offset @ self.chord_unit), float(offset @ self.normal_unit)

    def point(self, chord: float) -> np.ndarray:
        if chord == self.face.chord_le:
            return self.le_point.copy()
        if chord == self.face.chord_te:
            return self.te_point.copy()
        return self.face.on_stream_surface(chord, self.span_fraction, self.radius)

    def chordwise(self, chord: float) -> float:
        return self.coordinates(self.point(chord))[0]

    def slope(self, chord: float) -> float:
        step = 1.0e-6 * abs(self.face.chord_te - self.face.chord_le)
        low, high = sorted((self.face.chord_le, self.face.chord_te))
        s0, n0 = self.coordinates(self.point(max(low, chord - step)))
        s1, n1 = self.coordinates(self.point(min(high, chord + step)))
        return (n1 - n0) / (s1 - s0)

    def from_coordinates(self, s: float, n: float) -> np.ndarray:
        axial, arc = self.origin + s * self.chord_unit + n * self.normal_unit
        theta = arc / self.reference_radius
        radius = self.radius(float(axial), self.span_fraction)
        return np.array([radius * math.cos(theta), radius * math.sin(theta), float(axial)])


def _smoothstep(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3.0 - 2.0 * x)


def _cosine_clustering(tau: Any) -> np.ndarray:
    return 0.5 * (1.0 - np.cos(np.pi * np.asarray(tau, dtype=float)))


def _side_criterion(side: _SectionSide, chords: np.ndarray) -> dict[str, Any]:
    """D36's authority criterion on one side's dense samples: chordwise fold-back (s not
    increasing beyond SIDE_FOLD_TOLERANCE_MM) or a kink of more than SIDE_KINK_ANGLE_DEG between
    the local tangent and the secant over +-SECTION_REENTRANT_WINDOW_CHORD of the axial chord."""
    dense = np.asarray([side.point(float(chord)) for chord in chords])
    chart = np.asarray([side.coordinates(point) for point in dense])
    s = chart[:, 0]
    first = int(np.argmin(s))
    keep = np.ones(len(s), dtype=bool)
    tail = s[first:]
    past = np.maximum.accumulate(tail)
    future = np.minimum.accumulate(tail[::-1])[::-1]
    keep[first + 1 :] &= tail[1:] > past[:-1] + SIDE_FOLD_TOLERANCE_MM
    keep[first:-1] &= tail[:-1] < future[1:] - SIDE_FOLD_TOLERANCE_MM
    keep[first] = keep[-1] = True
    arc = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(chart, axis=0), axis=1))])
    window = SECTION_REENTRANT_WINDOW_CHORD * float(np.ptp(dense[:, 2]))
    secant = np.column_stack(
        [
            np.interp(arc + window, arc, chart[:, axis])
            - np.interp(arc - window, arc, chart[:, axis])
            for axis in range(2)
        ]
    )
    tangent = np.zeros_like(chart)
    tangent[1:-1] = chart[2:] - chart[:-2]
    alignment = np.einsum("ij,ij->i", tangent, secant) / np.maximum(
        np.linalg.norm(tangent, axis=1) * np.linalg.norm(secant, axis=1), 1.0e-300
    )
    kink = np.zeros(len(s))
    kink[1:-1] = np.degrees(np.arccos(np.clip(alignment[1:-1], -1.0, 1.0)))
    defect = ~keep
    defect[first + 1 : -1] |= kink[first + 1 : -1] > SIDE_KINK_ANGLE_DEG
    defect[: first + 1] = False
    defect[-1] = False
    s_te = side.coordinates(side.te_point)[0]
    return {
        "dense": dense,
        "defect": defect,
        "folded": bool((~keep).any()),
        "fold_mm": float(np.max(np.maximum.accumulate(tail) - tail)),
        "kink_max_deg": float(kink[first + 1 : -1].max(initial=0.0)),
        "overshoot_mm": float(s.max() - s_te),
    }


@dataclass(frozen=True)
class _CreaseAnchor:
    """A stream-surface crease (hub/shroud knot at `axial_mm`) pinned to node `node` of a side.
    Between a crease's entry/exit span and the neighbouring stored span the anchor engages by a
    smoothstep (`ramp_in`, `ramp_out`), so every stored section has the crossing as a node."""

    side: int
    axial_mm: float
    node: int
    exists: tuple[float, float]
    ramp_in: tuple[float, float] | None
    ramp_out: tuple[float, float] | None

    def engagement(self, span: float) -> float:
        if not self.exists[0] <= span <= self.exists[1]:
            return 0.0
        sigma = 1.0
        if self.ramp_in is not None:
            low, high = self.ramp_in
            sigma *= _smoothstep((span - low) / (high - low))
        if self.ramp_out is not None:
            low, high = self.ramp_out
            sigma *= 1.0 - _smoothstep((span - low) / (high - low))
        return sigma


@dataclass(frozen=True)
class _D36Window:
    """One declared bridge: nodes `start_node`..`end_node` of a side inside the zone `band`.
    The weight rises by a smoothstep from the zone edge to the first fold, is 1 while the
    authority folds (`plateau`) and falls back to 0 at the other zone edge."""

    side: int
    band: tuple[float, float]
    plateau: tuple[float, float]
    start_node: int
    end_node: int
    cut_back: bool

    def weight(self, span: float) -> float:
        low, high = self.band
        rise, fall = self.plateau
        if not low <= span <= high:
            return 0.0
        if span < rise:
            return _smoothstep((span - low) / (rise - low))
        if span > fall:
            return 1.0 - _smoothstep((span - fall) / (high - fall))
        return 1.0


class _D36Sections:
    """Sections of a two-face blade with D36's declared, span-smooth regularization.

    Every point lies on its authority side face and on the spec stream surface of the span
    (`_stream_surface`); LE and TE are the faces' shared edges, so the TE is closed where the
    faces close and the anchors are consistent across span (FR-5).  Each side has `side_intervals`
    node intervals at node parameter t = i / side_intervals, mapped to the cosine index
    tau = warp(t) and the face chord parameter by cosine clustering.  The warp is piecewise linear
    with a fixed node on every stream-surface crease crossing (and D36_CLUSTER_NODES nodes either
    side at D36_CLUSTER_SPACING of the natural index step), so the polyline has a vertex on every
    kink and no node trajectory crosses a crease in span.

    Zones are the maximal span intervals where D36's criterion (`_side_criterion`) holds on a
    side, scanned on D36_SCAN_INTERVALS intervals and bisected.  In a zone, each connected group
    of flagged node ranges (union over the zone's spans) is a fixed node window, so no node enters
    or leaves a bridge as the span changes.  The bridge is a graph n = N(s) on the stream surface,
    C2 to the strand at its window ends and through the TE point when the window reaches the TE:
    the least-squares polynomial of degree D36_BRIDGE_DEGREE through the window's authority nodes
    (nodes within D36_TE_FADE of the window length of the TE fade out), or, when the side passes
    the TE station by more than that fade at a span of the zone, the C2 quartic cut back to the TE
    point along the convex TE tangent (2 d - m: the start tangent mirrored in the secant).
    Bridge nodes keep the authority's cosine clustering as if its chordwise speed were
    uniform over the window, piecewise between the bridge's own crease crossings.  The section is
    (1 - w) A + w B in the blade-to-blade chart with the zone's weight w.  Stored sections sit at
    the uniform spans `max_span_interval` apart and at every zone edge, fold span and crease
    entry/exit, so each polynomial piece sees a smooth regularization."""

    def __init__(
        self,
        step_path: Path,
        hub: dict[str, Any],
        shroud: dict[str, Any],
        side_intervals: int,
        max_span_interval: float,
        *,
        tip_gap_mm: float = 0.0,
        hub_gap_mm: float = 0.0,
    ) -> None:
        faces, le_edge, te_edge, selected, count = _two_side_faces(_read_step(step_path))
        self.faces, self.le_edge, self.te_edge = faces, le_edge, te_edge
        self.selected_component_index, self.candidate_component_count = selected, count
        self.radius = _stream_radius_function(
            hub, shroud, tip_gap_mm=tip_gap_mm, hub_gap_mm=hub_gap_mm
        )
        hub_z, _ = _curve_arrays(hub)
        shroud_z, _ = _curve_arrays(shroud)
        self.crease_axial_mm = sorted({float(z) for z in np.concatenate([hub_z, shroud_z])})
        self.side_intervals = int(side_intervals)
        self.max_span_interval = float(max_span_interval)
        self.dense_tau = np.linspace(0.0, 1.0, SIDE_DENSE_POINTS)
        self.anchors: list[_CreaseAnchor] = []
        self.windows: list[_D36Window] = []
        self._sides: dict[float, list[_SectionSide]] = {}
        self._criterion: dict[float, list[dict[str, Any]]] = {}
        self._warp: dict[tuple[float, int], tuple[np.ndarray, np.ndarray]] = {}
        self._sections: dict[float, np.ndarray] = {}
        self._build()
        middle = self.sides_at(0.5)
        theta = []
        for j, side in enumerate(middle):
            points = np.asarray(
                [side.point(float(chord)) for chord in self._chords(j, np.linspace(0, 1, 65))]
            )
            theta.append(float(np.unwrap(np.arctan2(points[:, 1], points[:, 0])).mean()))
        self.order = [int(index) for index in np.argsort(theta)]

    def _chords(self, j: int, tau: np.ndarray) -> np.ndarray:
        face = self.faces[j]
        tau = np.asarray(tau, dtype=float)
        chords = face.chord_le + _cosine_clustering(tau) * (face.chord_te - face.chord_le)
        chords[tau <= 0.0] = face.chord_le
        chords[tau >= 1.0] = face.chord_te
        return chords

    def sides_at(self, span: float) -> list[_SectionSide]:
        key = round(float(span), 15)
        if key not in self._sides:
            le = _edge_on_stream_surface(self.le_edge, key, self.radius)
            te = _edge_on_stream_surface(self.te_edge, key, self.radius)
            self._sides[key] = [_SectionSide(face, key, self.radius, le, te) for face in self.faces]
        return self._sides[key]

    def criterion(self, span: float) -> list[dict[str, Any]]:
        key = round(float(span), 15)
        if key not in self._criterion:
            self._criterion[key] = [
                _side_criterion(side, self._chords(j, self.dense_tau))
                for j, side in enumerate(self.sides_at(key))
            ]
        return self._criterion[key]

    def criterion_holds(self, span: float) -> bool:
        return any(bool(side["defect"].any()) for side in self.criterion(span))

    def _folded(self, span: float) -> bool:
        return any(side["folded"] for side in self.criterion(span))

    def zone(self, span: float) -> dict[str, Any] | None:
        return next((b for b in self.bands if b["band"][0] <= span <= b["band"][1]), None)

    def _crease_tau(self, side: _SectionSide, j: int, axial_mm: float) -> float | None:
        """Cosine index of the side's single crossing of the crease; None outside the side."""
        if not side.le_point[2] < axial_mm < side.te_point[2]:
            return None
        grid = np.linspace(0.0, 1.0, D36_CREASE_BRACKET_POINTS)
        z = np.asarray([side.point(float(chord))[2] for chord in self._chords(j, grid)])
        changes = np.flatnonzero(np.sign(z[:-1] - axial_mm) != np.sign(z[1:] - axial_mm))
        if len(changes) != 1:
            raise RuntimeError(
                f"crease z={axial_mm:.6g} mm crosses side {j} {len(changes)} times at span "
                f"{side.span_fraction:.12g}"
            )

        def mismatch(tau: float) -> float:
            chord = float(self._chords(j, np.array([tau]))[0])
            return float(side.point(chord)[2] - axial_mm)

        return _bracketed_root(
            mismatch,
            float(grid[changes[0]]),
            float(grid[changes[0] + 1]),
            endpoint_tolerance=0.0,
            what=f"crease z={axial_mm:.6g} mm on side {j}",
        )

    def _warp_knots(self, span: float, j: int) -> tuple[np.ndarray, np.ndarray]:
        key = (round(float(span), 15), j)
        if key in self._warp:
            return self._warp[key]
        side = self.sides_at(span)[j]
        mine = sorted((a for a in self.anchors if a.side == j), key=lambda a: a.node)
        q, rho, m = D36_CLUSTER_NODES, D36_CLUSTER_SPACING, self.side_intervals
        knots_t, knots_tau = [0.0], [0.0]
        for k, anchor in enumerate(mine):
            natural = anchor.node / m
            sigma = anchor.engagement(span)
            target = natural
            if sigma > 0.0:
                crossing = self._crease_tau(side, j, anchor.axial_mm)
                if crossing is None:
                    raise RuntimeError("an engaged crease anchor has no crossing")
                target = natural + sigma * (crossing - natural)
            if k == 0 or anchor.node - mine[k - 1].node > 2 * q:
                knots_t.append((anchor.node - q) / m)
                knots_tau.append(target - rho * q / m)
            knots_t.append(natural)
            knots_tau.append(target)
            if k == len(mine) - 1 or mine[k + 1].node - anchor.node > 2 * q:
                knots_t.append((anchor.node + q) / m)
                knots_tau.append(target + rho * q / m)
        knots_t.append(1.0)
        knots_tau.append(1.0)
        result = np.asarray(knots_t), np.asarray(knots_tau)
        if np.any(np.diff(result[1]) <= 0.0):
            raise RuntimeError(f"crease anchors out of order on side {j} at span {span:.12g}")
        self._warp[key] = result
        return result

    def _transition(self, low: float, high: float, predicate: Any) -> float:
        """Bisection between spans of different `predicate`; returns the end where it holds."""
        low_value = predicate(low)
        for _ in range(D36_BISECTION_STEPS):
            middle = 0.5 * (low + high)
            if predicate(middle) == low_value:
                low = middle
            else:
                high = middle
        return low if low_value else high

    def _build(self) -> None:
        scan = [float(span) for span in np.linspace(0.0, 1.0, D36_SCAN_INTERVALS + 1)]
        inside = [self.criterion_holds(span) for span in scan]
        self.bands: list[dict[str, Any]] = []
        index = 0
        while index < len(scan):
            if not inside[index]:
                index += 1
                continue
            end = index
            while end + 1 < len(scan) and inside[end + 1]:
                end += 1
            low = 0.0 if index == 0 else self._transition(
                scan[index - 1], scan[index], self.criterion_holds
            )
            high = 1.0 if end == len(scan) - 1 else self._transition(
                scan[end], scan[end + 1], self.criterion_holds
            )
            members = sorted({low, high, *scan[index : end + 1]})
            folded = [span for span in members if self._folded(span)]
            if folded:
                first, last = members.index(folded[0]), members.index(folded[-1])
                rise = folded[0] if first == 0 else self._transition(
                    members[first - 1], folded[0], self._folded
                )
                fall = folded[-1] if last == len(members) - 1 else self._transition(
                    folded[-1], members[last + 1], self._folded
                )
                if (rise == low and low > 0.0) or (fall == high and high < 1.0):
                    raise RuntimeError("the authority folds at a D36 zone edge")
            else:
                rise = fall = 0.5 * (low + high)
            rise = 0.0 if low == 0.0 else rise
            fall = 1.0 if high == 1.0 else fall
            self.bands.append(
                {
                    "band": (low, high),
                    "plateau": (rise, fall),
                    "members": sorted(set(members) | {rise, fall}),
                }
            )
            index = end + 1
        knots = {0.0, 1.0}
        for band in self.bands:
            knots.update(v for v in (*band["band"], *band["plateau"]) if 0.0 < v < 1.0)
        crease_ranges: dict[float, tuple[float, float]] = {}
        for axial in self.crease_axial_mm:

            def inside_axial(span: float, axial: float = axial) -> bool:
                side = self.sides_at(span)[0]
                return side.le_point[2] < axial < side.te_point[2]

            states = [inside_axial(span) for span in scan]
            if not any(states):
                continue
            first = states.index(True)
            last = len(states) - 1 - states[::-1].index(True)
            if not all(states[first : last + 1]):
                raise RuntimeError(f"crease z={axial:.6g} mm enters the blade more than once")
            low = 0.0 if first == 0 else self._transition(
                scan[first - 1], scan[first], inside_axial
            )
            high = 1.0 if last == len(scan) - 1 else self._transition(
                scan[last], scan[last + 1], inside_axial
            )
            crease_ranges[axial] = (low, high)
            knots.update(v for v in (low, high) if 0.0 < v < 1.0)
        intervals = round(1.0 / self.max_span_interval)
        knots.update(k / intervals for k in range(1, intervals))
        stored = [0.0]
        for value in sorted(knots)[1:]:
            if value - stored[-1] > 1.0e-9:
                stored.append(value)
        stored[-1] = 1.0
        self.stored_spans = stored
        self.crease_ranges = crease_ranges
        anchors: list[_CreaseAnchor] = []
        for axial, (low, high) in crease_ranges.items():
            ramp_in = ramp_out = None
            if low > 0.0:
                ramp_in = (low, min(v for v in stored if v > low + 1.0e-12))
            if high < 1.0:
                ramp_out = (max(v for v in stored if v < high - 1.0e-12), high)
            engaged = [
                v
                for v in stored
                if (ramp_in is None or v >= ramp_in[1]) and (ramp_out is None or v <= ramp_out[0])
            ]
            if not engaged:
                raise RuntimeError(f"crease z={axial:.6g} mm is engaged at no stored span")
            taus = [
                tau
                for span in engaged
                for j, side in enumerate(self.sides_at(span))
                if (tau := self._crease_tau(side, j, axial)) is not None
            ]
            node = round(self.side_intervals * 0.5 * (min(taus) + max(taus)))
            anchors.extend(
                _CreaseAnchor(j, axial, node, (low, high), ramp_in, ramp_out) for j in range(2)
            )
        nodes: dict[float, int] = {}
        previous = 0
        ordered_axial = sorted({a.axial_mm for a in anchors})
        for k, axial in enumerate(ordered_axial):
            node = next(a.node for a in anchors if a.axial_mm == axial)
            nodes[axial] = previous = min(
                max(node, previous + 1), self.side_intervals - (len(ordered_axial) - k)
            )
        self.anchors = sorted(
            (
                _CreaseAnchor(a.side, a.axial_mm, nodes[a.axial_mm], a.exists, a.ramp_in, a.ramp_out)
                for a in anchors
            ),
            key=lambda a: (a.side, a.axial_mm),
        )
        windows: list[_D36Window] = []
        for band in self.bands:
            for j in range(2):
                intervals: list[list[float]] = []
                for span in band["members"]:
                    defect = self.criterion(span)[j]["defect"]
                    if not defect.any():
                        continue
                    knots_t, knots_tau = self._warp_knots(span, j)
                    edges = np.flatnonzero(np.diff(np.concatenate([[0], defect.astype(int), [0]])))
                    for a, b in zip(edges[::2], edges[1::2] - 1):
                        ends = np.interp(self.dense_tau[[a, b]], knots_tau, knots_t)
                        intervals.append([float(ends[0]), float(ends[1])])
                groups: list[list[float]] = []
                for interval in sorted(intervals):
                    if groups and interval[0] <= groups[-1][1] + 1.0 / self.side_intervals:
                        groups[-1][1] = max(groups[-1][1], interval[1])
                    else:
                        groups.append(list(interval))
                mine = [self._window(band, j, *group) for group in groups]
                k = 0
                while k < len(mine) - 1:
                    if mine[k + 1].start_node <= mine[k].end_node + 1:
                        groups[k : k + 2] = [[groups[k][0], groups[k + 1][1]]]
                        mine[k : k + 2] = [self._window(band, j, *groups[k])]
                        k = max(k - 1, 0)
                    else:
                        k += 1
                windows.extend(mine)
        self.windows = windows

    def _window(self, band: dict[str, Any], j: int, t_min: float, t_max: float) -> _D36Window:
        """Fixed node window holding the flagged range [t_min, t_max] over the zone; its margin is
        the smallest that keeps the bridge's secant within SIDE_BRIDGE_ANGLE_DEG of the strand at
        every zone span (033's rule), and it reaches the TE when the flagged range does."""
        m = self.side_intervals
        anchor_nodes = {a.node for a in self.anchors if a.side == j}
        limit = math.radians(SIDE_BRIDGE_ANGLE_DEG)
        overshoot = max(self.criterion(span)[j]["overshoot_mm"] for span in band["members"])
        for margin in range(2, m):
            start = math.floor(m * t_min) - margin
            while start in anchor_nodes:
                start -= 1
            if start < 1:
                raise RuntimeError("a D36 bridge window reaches the LE")
            end = min(math.ceil(m * t_max) + margin, m)
            while end in anchor_nodes:
                end += 1
            worst = 0.0
            shortest = math.inf
            for span in band["members"]:
                side = self.sides_at(span)[j]
                s1, n1, m1, _ = self._edge_data(span, j, start)
                if end == m:
                    s2, n2 = side.coordinates(side.te_point)
                    secant = (n2 - n1) / (s2 - s1)
                    angle = abs(math.atan(secant) - math.atan(m1))
                else:
                    s2, n2, m2, _ = self._edge_data(span, j, end)
                    secant = (n2 - n1) / (s2 - s1)
                    angle = max(
                        abs(math.atan(secant) - math.atan(m1)),
                        abs(math.atan(secant) - math.atan(m2)),
                    )
                worst = max(worst, angle)
                shortest = min(shortest, s2 - s1)
            if worst <= limit:
                return _D36Window(
                    j,
                    band["band"],
                    band["plateau"],
                    start,
                    end,
                    end == m and overshoot > D36_TE_FADE * shortest,
                )
        raise RuntimeError("no D36 bridge window keeps its secant within the strand angle")

    def _edge_data(self, span: float, j: int, node: int) -> tuple[float, float, float, float]:
        """(s, n, dn/ds, d2n/ds2) of the authority at a node: central differences in the face
        chord parameter over a quarter of the node spacing (independent of the warp)."""
        side = self.sides_at(span)[j]
        knots_t, knots_tau = self._warp_knots(span, j)
        m = self.side_intervals
        tau = np.interp(np.array([node - 1, node, node + 1]) / m, knots_t, knots_tau)
        chords = self._chords(j, tau)
        step = 0.125 * (chords[2] - chords[0])
        (s0, n0), (s1, n1), (s2, n2) = (
            side.coordinates(side.point(float(chords[1] + k * step))) for k in (-1, 0, 1)
        )
        s_t, n_t = (s2 - s0) / (2.0 * step), (n2 - n0) / (2.0 * step)
        s_tt, n_tt = (s2 - 2.0 * s1 + s0) / step**2, (n2 - 2.0 * n1 + n0) / step**2
        return s1, n1, n_t / s_t, (n_tt * s_t - n_t * s_tt) / s_t**3

    def side_points(self, span: float, j: int, refinement: int = 1) -> np.ndarray:
        """Side j LE -> TE (mm) at `refinement` times the stored node count."""
        side = self.sides_at(span)[j]
        count = self.side_intervals * refinement
        knots_t, knots_tau = self._warp_knots(span, j)
        tau = np.interp(np.arange(count + 1, dtype=float) / count, knots_t, knots_tau)
        chords = self._chords(j, tau)
        chords[0], chords[-1] = self.faces[j].chord_le, self.faces[j].chord_te
        points = np.asarray([side.point(float(chord)) for chord in chords])
        clustering = _cosine_clustering(tau)
        for window in (w for w in self.windows if w.side == j):
            weight = window.weight(span)
            if weight > 0.0:
                points = self._bridge(span, j, window, weight, clustering, refinement, points)
        points[0], points[-1] = side.le_point, side.te_point
        return points

    def _bridge(
        self,
        span: float,
        j: int,
        window: _D36Window,
        weight: float,
        clustering: np.ndarray,
        refinement: int,
        points: np.ndarray,
    ) -> np.ndarray:
        side = self.sides_at(span)[j]
        start = window.start_node * refinement
        end = window.end_node * refinement
        s1, n1, m1, k1 = self._edge_data(span, j, window.start_node)
        te_ending = window.end_node == self.side_intervals
        if te_ending:
            s2, n2 = side.coordinates(side.te_point)
        else:
            s2, n2, m2, k2 = self._edge_data(span, j, window.end_node)
        length = s2 - s1
        a1, b1 = m1 * length, k1 * length**2
        remainder = n2 - n1 - a1 - 0.5 * b1
        if te_ending and window.cut_back:
            # C2 at the window start; TE tangent 2 d - m, 033's convex cut-back

            def base(u: Any) -> Any:
                return n1 + a1 * u + 0.5 * b1 * u**2 + remainder * (2.0 * u**3 - u**4)

            def envelope(u: Any) -> Any:
                return u**3 * (1.0 - u)

            powers = 0
        elif te_ending:

            def base(u: Any) -> Any:
                return n1 + a1 * u + 0.5 * b1 * u**2 + remainder * u**3

            def envelope(u: Any) -> Any:
                return u**3 * (1.0 - u)

            powers = D36_BRIDGE_DEGREE - 3
        else:
            a2, b2 = m2 * length, k2 * length**2

            def base(u: Any) -> Any:
                u3, u4, u5 = u**3, u**4, u**5
                return (
                    n1 * (1 - 10 * u3 + 15 * u4 - 6 * u5)
                    + a1 * (u - 6 * u3 + 8 * u4 - 3 * u5)
                    + b1 * (0.5 * u**2 - 1.5 * u3 + 1.5 * u4 - 0.5 * u5)
                    + n2 * (10 * u3 - 15 * u4 + 6 * u5)
                    + a2 * (-4 * u3 + 7 * u4 - 3 * u5)
                    + b2 * (0.5 * u3 - u4 + 0.5 * u5)
                )

            def envelope(u: Any) -> Any:
                return u**3 * (1.0 - u) ** 3

            powers = D36_BRIDGE_DEGREE - 5
        coefficients = np.zeros(0)
        if powers > 0:
            data = np.asarray(
                [side.coordinates(p) for p in points[start + refinement : end : refinement]]
            )
            x = (data[:, 0] - s1) / length
            root = np.sqrt(
                [_smoothstep((1.0 - value) / D36_TE_FADE) if te_ending else 1.0 for value in x]
            )
            design = np.column_stack([envelope(x) * x**k for k in range(powers)])
            coefficients = np.linalg.lstsq(
                design * root[:, None], (data[:, 1] - base(x)) * root, rcond=None
            )[0]

        def shape(s: Any) -> Any:
            u = (s - s1) / length
            return base(u) + envelope(u) * sum(c * u**k for k, c in enumerate(coefficients))

        c1, c2 = clustering[start], clustering[end]
        z0, cu, nu = side.origin[0], side.chord_unit[0], side.normal_unit[0]

        def axial(s: float, axial_mm: float) -> float:
            return z0 + s * cu + float(shape(s)) * nu - axial_mm

        knots = [(start, s1)]
        for anchor in (a for a in self.anchors if a.side == j):
            if not window.start_node < anchor.node < window.end_node:
                continue
            node = anchor.node * refinement
            value = s1 + (s2 - s1) * (clustering[node] - c1) / (c2 - c1)
            sigma = anchor.engagement(span)
            if sigma > 0.0:
                crossing = _bracketed_root(
                    lambda s, axial_mm=anchor.axial_mm: axial(s, axial_mm),
                    s1,
                    s2,
                    endpoint_tolerance=0.0,
                    what="bridge crease crossing",
                )
                value = (1.0 - sigma) * value + sigma * crossing
            knots.append((node, value))
        knots.append((end, s2))
        if any(b[1] <= a[1] for a, b in itertools.pairwise(knots)):
            raise RuntimeError(f"bridge crease crossings out of order on side {j} at {span:.12g}")
        nodes = np.arange(start + 1, end)
        s_values = np.empty(len(nodes))
        for (na, sa), (nb, sb) in itertools.pairwise(knots):
            mask = (nodes > na) & (nodes <= nb)
            s_values[mask] = sa + (sb - sa) * (
                (clustering[nodes[mask]] - clustering[na]) / (clustering[nb] - clustering[na])
            )
        out = points.copy()
        for s_b, node in zip(s_values, nodes):
            s_a, n_a = side.coordinates(points[node])
            out[node] = side.from_coordinates(
                (1.0 - weight) * s_a + weight * s_b,
                (1.0 - weight) * n_a + weight * float(shape(s_b)),
            )
        return out

    def section_mm(self, span: float, refinement: int = 1) -> np.ndarray:
        """Section TE -> LE -> TE (mm): side A (lower mean theta) reversed, then side B."""
        side_a, side_b = (self.side_points(span, j, refinement) for j in self.order)
        return np.vstack([side_a[::-1], side_b[1:]])

    def evaluate(self, span: float) -> np.ndarray:
        key = round(float(span), 15)
        if key not in self._sections:
            section = self.section_mm(key)
            half = (len(section) - 1) // 2
            for j, side_points in zip(self.order, (section[: half + 1][::-1], section[half:])):
                s = np.asarray([self.sides_at(key)[j].coordinates(p)[0] for p in side_points])
                if np.any(np.diff(s) <= 0.0):
                    raise RuntimeError(f"D36 section folds back along the chord at span {key:.12g}")
            self._sections[key] = section * MM_TO_M
        return self._sections[key]

    def deviation_mm(self, span: float) -> float:
        """Largest distance of an authority dense sample to the regularized sides."""
        worst = 0.0
        for j in range(2):
            if any(w.side == j and w.weight(span) > 0.0 for w in self.windows):
                regularized = self.side_points(span, j, D36_REFERENCE_REFINEMENT)
                dense = self.criterion(span)[j]["dense"]
                worst = max(worst, float(_polyline_distances_mm(dense, regularized).max()))
        return worst


def _polyline_distances_mm(points: np.ndarray, polyline: np.ndarray) -> np.ndarray:
    start = polyline[:-1]
    segment = polyline[1:] - start
    length2 = np.maximum(np.einsum("ij,ij->i", segment, segment), 1.0e-300)
    distances = np.empty(len(points))
    for index, point in enumerate(points):
        t = np.clip(np.einsum("ij,ij->i", point - start, segment) / length2, 0.0, 1.0)
        distances[index] = np.linalg.norm(start + t[:, None] * segment - point, axis=1).min()
    return distances


def _section_chart_mm(section: dict[str, Any]) -> np.ndarray:
    points = np.asarray(
        [[point["x"], point["y"], point["z"]] for point in section["points_m"]],
        dtype=float,
    )
    radius = np.hypot(points[:, 0], points[:, 1])
    theta = np.unwrap(np.arctan2(points[:, 1], points[:, 0]))
    return np.column_stack([points[:, 2], radius * theta]) / MM_TO_M


def _self_intersections(polygon: np.ndarray) -> int:
    """Pairs of non-adjacent edges of a closed polygon that touch or cross."""
    start = polygon
    end = np.roll(polygon, -1, axis=0)
    count = len(polygon)
    if count < 4:
        return 0
    low = np.minimum(start, end)
    high = np.maximum(start, end)
    # Every pair of edges whose x extents overlap, once: sorted by their lower x, an edge pairs with
    # the later edges whose lower x is at most its upper x.
    order = np.argsort(low[:, 0], kind="stable")
    stop = np.searchsorted(low[order, 0], high[order, 0], side="right")
    begin = np.arange(1, count + 1)
    length = np.maximum(stop - begin, 0)
    first = np.repeat(np.arange(count), length)
    second = np.arange(int(length.sum())) - np.repeat(np.cumsum(length) - length - begin, length)
    index = np.minimum(order[first], order[second])
    candidates = np.maximum(order[first], order[second])
    keep = (candidates >= index + 2) & ~((index == 0) & (candidates == count - 1))
    keep &= np.all((low[candidates] <= high[index]) & (high[candidates] >= low[index]), axis=1)
    index, candidates = index[keep], candidates[keep]
    p, r = start[index], end[index] - start[index]
    q, w = start[candidates], end[candidates] - start[candidates]
    denominator = r[:, 0] * w[:, 1] - r[:, 1] * w[:, 0]
    qp = q - p
    cross_r = qp[:, 0] * r[:, 1] - qp[:, 1] * r[:, 0]
    parallel = np.abs(denominator) <= 1.0e-300
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (qp[:, 0] * w[:, 1] - qp[:, 1] * w[:, 0]) / denominator
        u = cross_r / denominator
    crossing = ~parallel & (t >= 0.0) & (t <= 1.0) & (u >= 0.0) & (u <= 1.0)
    collinear = parallel & (np.abs(cross_r) <= 1.0e-300)
    return int(crossing.sum() + collinear.sum())


def check_blade_sections(spec: dict[str, Any]) -> list[str]:
    """Fail-closed section audit; returns one message per violation (empty when clean).

    In the blade-to-blade chart (axial z, r*theta) every stored section must be a simple
    polygon (closed across its TE gap), and the turning against its orientation accumulated
    within any arclength window of SECTION_REENTRANT_WINDOW_CHORD times the axial chord must stay
    within SECTION_REENTRANT_LIMIT_DEG outside a declared TE closure: a notch or a fold that
    doubles back reverses direction there however finely it is sampled, while a smooth concave
    side turns about a degree per window.  Its TE gap must match the span interpolation of its
    neighbours within SECTION_TE_GAP_TOLERANCE_MM plus SECTION_TE_GAP_RELATIVE times the
    neighbours' gap.
    """
    sections = spec["blade"]["sections"]
    messages: list[str] = []
    gaps: list[float] = []
    for section in sections:
        label = f"{spec['name']} span {float(section['span_fraction']):.6g}"
        chart = _section_chart_mm(section)
        last = len(chart) - 1
        gap = float(np.linalg.norm(chart[0] - chart[last]))
        gaps.append(gap)
        polygon = chart[:-1] if gap <= 1.0e-9 else chart
        keep = np.linalg.norm(np.roll(polygon, -1, axis=0) - polygon, axis=1) > 1.0e-12
        polygon_index = np.flatnonzero(keep)
        polygon = polygon[keep]
        crossings = _self_intersections(polygon)
        if crossings:
            messages.append(f"{label}: not a simple polygon ({crossings} edge contacts)")
        x, y = polygon[:, 0], polygon[:, 1]
        orientation = math.copysign(
            1.0, float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
        )
        incoming = polygon - np.roll(polygon, 1, axis=0)
        outgoing = np.roll(polygon, -1, axis=0) - polygon
        turn = orientation * np.degrees(
            np.arctan2(
                incoming[:, 0] * outgoing[:, 1] - incoming[:, 1] * outgoing[:, 0],
                np.einsum("ij,ij->i", incoming, outgoing),
            )
        )
        if gap > 1.0e-9:
            turn[np.isin(polygon_index, [0, last])] = 0.0
        against = np.minimum(turn, 0.0)
        edge = np.linalg.norm(outgoing, axis=1)
        position = np.concatenate([[0.0], np.cumsum(edge)])
        perimeter = position[-1]
        window = SECTION_REENTRANT_WINDOW_CHORD * float(np.ptp(chart[:, 0]))
        doubled_position = np.concatenate([position[:-1], position[:-1] + perimeter])
        doubled_against = np.concatenate([against, against])
        prefix = np.concatenate([[0.0], np.cumsum(doubled_against)])
        ends = np.searchsorted(doubled_position, position[:-1] + window, side="right")
        accumulated = prefix[ends] - prefix[np.arange(len(against))]
        worst = int(np.argmin(accumulated))
        if accumulated[worst] < -SECTION_REENTRANT_LIMIT_DEG:
            messages.append(
                f"{label}: turns {-accumulated[worst]:.1f} deg against its orientation within "
                f"{window:.4g} mm from vertex {int(polygon_index[worst])} (limit "
                f"{SECTION_REENTRANT_LIMIT_DEG:g} deg)"
            )
    spans = np.asarray([float(section["span_fraction"]) for section in sections])
    for index, gap in enumerate(gaps):
        if len(gaps) == 1:
            break
        if index == 0:
            expected, neighbours = gaps[1], [gaps[1]]
        elif index == len(gaps) - 1:
            expected, neighbours = gaps[-2], [gaps[-2]]
        else:
            weight = (spans[index] - spans[index - 1]) / (spans[index + 1] - spans[index - 1])
            expected = (1.0 - weight) * gaps[index - 1] + weight * gaps[index + 1]
            neighbours = [gaps[index - 1], gaps[index + 1]]
        tolerance = SECTION_TE_GAP_TOLERANCE_MM + SECTION_TE_GAP_RELATIVE * max(neighbours)
        if abs(gap - expected) > tolerance:
            messages.append(
                f"{spec['name']} span {spans[index]:.6g}: TE gap {gap:.6g} mm, neighbours "
                f"give {expected:.6g} mm (tolerance {tolerance:.6g} mm)"
            )
    return messages


def _clearance(kind: str | None, gap_m: float = 0.0) -> dict[str, Any]:
    if kind is None:
        return {"kind": "none"}
    return {"kind": kind, "gap_m": float(gap_m)}


def _raw_spec(
    *,
    name: str,
    blade_count: int,
    rotating: bool,
    omega_rad_s: float | None,
    inlet_m: float,
    outlet_m: float,
    hub: dict[str, Any],
    shroud: dict[str, Any],
    sections: list[dict[str, Any]],
    clearance: dict[str, Any],
    sources: list[dict[str, str]],
    branch_id: str,
    authority: str,
    input_length_unit: str,
    input_scale_to_m: float,
    extraction_wall_s: float,
    representation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "semantic_sha256": "",
        "name": name,
        "axis": {
            "origin_m": {"x": 0.0, "y": 0.0, "z": 0.0},
            "unit": {"x": 0.0, "y": 0.0, "z": 1.0},
        },
        "blade_count": int(blade_count),
        "rotating": bool(rotating),
        "omega_rad_s": omega_rad_s,
        "inlet_m": float(inlet_m),
        "outlet_m": float(outlet_m),
        "hub": hub,
        "shroud": shroud,
        "blade": {
            "representation": representation
            or {
                "kind": "sampled_cubic_loft",
                "u_interpolation": "cubic_hermite",
                "span_interpolation": "cubic_hermite",
            },
            "sections": sections,
        },
        "clearance": clearance,
        "units": {
            "length": "m",
            "angle": "rad",
            "angular_velocity": "rad_s",
        },
        "provenance": {
            "sources": sources,
            "branch_id": branch_id,
            "authority": authority,
            "extractor_version": EXTRACTOR_VERSION,
            "schema_version": SCHEMA_VERSION,
            "input_length_unit": input_length_unit,
            "input_scale_to_m": float(input_scale_to_m),
            "telemetry": {
                "python_ocp_extraction_wall_s": float(extraction_wall_s),
                "rust_surface_evaluation_us_per_point": 0.0,
                "evaluated_points": 1,
            },
        },
    }


def _seal_with_telemetry(raw: dict[str, Any]) -> dict[str, Any]:
    violations = check_blade_sections(raw)
    if violations:
        raise ValueError("blade section check failed: " + "; ".join(violations))
    provisional = json.loads(
        seal_blade_row_spec(json.dumps(raw, sort_keys=True, separators=(",", ":")))
    )
    sections = provisional["blade"]["sections"]
    spans = np.asarray(
        [section["span_fraction"] for section in sections], dtype=np.float64
    )
    u = np.linspace(0.0, 1.0, 257, dtype=np.float64)
    us_per_point, evaluated_points = benchmark_blade_surface(
        json.dumps(provisional, sort_keys=True, separators=(",", ":")),
        spans,
        u,
        3,
    )
    raw["provenance"]["telemetry"].update(
        rust_surface_evaluation_us_per_point=float(us_per_point),
        evaluated_points=int(evaluated_points),
    )
    candidate = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    sealed = json.loads(seal_blade_row_spec(candidate))
    emitted = json.dumps(sealed, sort_keys=True, separators=(",", ":"))
    sealed["semantic_sha256"] = blade_row_semantic_sha256(emitted)
    emitted = json.dumps(sealed, sort_keys=True, separators=(",", ":"))
    validate_blade_row_spec(emitted)
    return sealed


def _flowpath_csv(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    rows = _read_csv(path)
    hub = [
        (float(row["z_mm"]), float(row["r_mm"]))
        for row in rows
        if row["curve"] == "hub"
    ]
    shroud = [
        (float(row["z_mm"]), float(row["r_mm"]))
        for row in rows
        if row["curve"] in {"casing", "shroud"}
    ]
    return _meridional_curve(hub), _meridional_curve(shroud)


def _extend_curve(
    curve: dict[str, Any], inlet_mm: float, outlet_mm: float
) -> dict[str, Any]:
    axial, radius = _curve_arrays(curve)
    points = list(zip(axial, radius, strict=True))
    if inlet_mm < axial[0]:
        points.insert(0, (inlet_mm, radius[0]))
    if outlet_mm > axial[-1]:
        points.append((outlet_mm, radius[-1]))
    return _meridional_curve(points)


def _lsrr_metadata() -> dict[str, Any]:
    baseline = _read_csv(LSRR_CANONICAL / "geometry_baseline_volume_i.csv")
    with (LSRR_DATA / "operating_case.json").open(encoding="utf-8") as stream:
        operating = json.load(stream)
    airfoil = _read_csv(LSRR_DATA / "airfoil_sections.csv")
    long_to_short = {"stator_1": "S1", "rotor_1": "R1", "stator_2": "S2"}
    radii: dict[tuple[str, float], float] = {}
    labels = {"hub": 0.02, "midspan": 0.50, "tip": 0.98}
    for row in airfoil:
        radii[(long_to_short[row["row"]], labels[row["span_label"]])] = float(
            row["radius_in"]
        )
    chords = {
        row: max(
            float(record["canonical_x_in"])
            for record in baseline
            if record["row"] == row and float(record["span_fraction"]) == 0.5
        )
        for row in ("S1", "R1", "S2")
    }
    leading_edges = {
        "S1": 0.0,
        "R1": chords["S1"] + float(operating["stator1_rotor_gap_in"]),
        "S2": chords["S1"]
        + float(operating["stator1_rotor_gap_in"])
        + chords["R1"]
        + float(operating["rotor_stator2_gap_in"]),
    }
    return {
        "operating": operating,
        "radii": radii,
        "chords": chords,
        "leading_edges": leading_edges,
    }


def _extract_lsrr(row: str) -> dict[str, Any]:
    started = time.perf_counter()
    metadata = _lsrr_metadata()
    operating = metadata["operating"]
    hub_radius_in = float(operating["annulus"]["hub_radius_in"])
    casing_radius_in = float(operating["annulus"]["casing_radius_in"])
    tip_radius_in = (
        casing_radius_in - float(operating["rotor_tip_clearance_in"])
        if row == "R1"
        else casing_radius_in
    )
    leading_edge_in = metadata["leading_edges"][row]
    trailing_edge_in = leading_edge_in + metadata["chords"][row]
    inlet_mm = leading_edge_in * 25.4
    outlet_mm = trailing_edge_in * 25.4
    hub = _constant_curve(inlet_mm, outlet_mm, hub_radius_in * 25.4)
    shroud = _constant_curve(inlet_mm, outlet_mm, casing_radius_in * 25.4)
    step = LSRR_MASTERS / f"master-{row}.step"
    representation: dict[str, Any] | None = None
    if row == "S1":
        spans = np.asarray([0.0, 0.02, 0.50, 0.98, 1.0], dtype=float)
        evaluate_points, selected_component_index, candidate_component_count = (
            _lsrr_step_surface_evaluator(
                step, hub, shroud, LSRR_SECTION_POINTS
            )
        )
        stored_sections = [
            _section_from_points(evaluate_points(float(span)), float(span))
            for span in spans
        ]
        representation = _span_polynomial_representation(
            stored_sections, evaluate_points, degree=7
        )
        endpoint_authority = (
            "hub and tip endpoint anchors are STEP-derived; 2%, 50%, and 98% "
            "anchors are Volume-I station-aligned STEP sections"
        )
    else:
        spans = np.asarray(
            [
                0.0,
                (metadata["radii"][(row, 0.02)] - hub_radius_in)
                / (tip_radius_in - hub_radius_in),
                (metadata["radii"][(row, 0.50)] - hub_radius_in)
                / (tip_radius_in - hub_radius_in),
                (metadata["radii"][(row, 0.98)] - hub_radius_in)
                / (tip_radius_in - hub_radius_in),
                1.0,
            ],
            dtype=float,
        )
        tip_gap_mm = (
            float(operating["rotor_tip_clearance_in"]) * 25.4
            if row == "R1"
            else 0.0
        )
        extracted = _extract_step_sections(
            step,
            hub,
            shroud,
            spans,
            point_count=LSRR_SECTION_POINTS,
            tip_gap_mm=tip_gap_mm,
        )
        stored_sections = extracted.sections
        selected_component_index = extracted.selected_component_index
        candidate_component_count = extracted.candidate_component_count
        endpoint_authority = "hub and tip endpoint anchors are STEP-derived"
    tip_gap_mm = (
        float(operating["rotor_tip_clearance_in"]) * 25.4 if row == "R1" else 0.0
    )
    elapsed = time.perf_counter() - started
    counts = dict(zip(("S1", "R1", "S2"), operating["blade_counts"], strict=True))
    rotating = row == "R1"
    raw = _raw_spec(
        name=f"lsrr-{row.lower()}",
        blade_count=int(counts[row]),
        rotating=rotating,
        omega_rad_s=(
            float(operating["shaft_speed_rpm"]) * 2.0 * math.pi / 60.0
            if rotating
            else None
        ),
        inlet_m=inlet_mm * MM_TO_M,
        outlet_m=outlet_mm * MM_TO_M,
        hub=hub,
        shroud=shroud,
        sections=stored_sections,
        clearance=(
            _clearance("tip", tip_gap_mm * MM_TO_M)
            if row == "R1"
            else _clearance(None)
        ),
        sources=_sources(
            [
                (
                    LSRR_CANONICAL / "geometry_baseline_volume_i.csv",
                    "Volume-I canonical coordinates",
                ),
                (LSRR_DATA / "airfoil_sections.csv", "section radii and counts"),
                (LSRR_DATA / "meridional_geometry.csv", "annulus authority"),
                (LSRR_DATA / "operating_case.json", "row counts and placement"),
                (step, "authoritative baseline-volume-i master blade STEP"),
            ]
        ),
        branch_id="baseline-volume-i",
        authority=(
            "LSRR Volume-I canonical tables and baseline-volume-i master "
            f"{row} STEP; selected component {selected_component_index}/"
            f"{candidate_component_count}; {endpoint_authority}"
        ),
        input_length_unit="in_and_mm",
        input_scale_to_m=IN_TO_M,
        extraction_wall_s=elapsed,
        representation=representation,
    )
    return _seal_with_telemetry(raw)


def _extract_rotor37() -> dict[str, Any]:
    started = time.perf_counter()
    source = REPO_ROOT / "designs/rotor-37/sources"
    step = source / "rotor.step"
    flowpath = source / "rotor37-flowpath.csv"
    sections = source / "rotor37-sections.csv"
    inlet_mm, outlet_mm = -41.9, 106.7
    hub, shroud = _flowpath_csv(flowpath)
    hub = _extend_curve(hub, inlet_mm, outlet_mm)
    shroud = _extend_curve(shroud, inlet_mm, outlet_mm)
    gap_mm = 0.356
    source_cuts = sorted({int(row["cut"]) for row in _read_csv(sections)})
    if source_cuts != list(range(21)):
        raise ValueError("Rotor 37 authority must contain cuts 0 through 20")
    (
        evaluate_points,
        selected_component_index,
        candidate_component_count,
        source_span_bounds,
    ) = _rotor37_surface_evaluator(
        step, ROTOR37_SECTION_POINTS, hub, shroud, gap_mm
    )
    source_width = source_span_bounds[1] - source_span_bounds[0]
    anchor_spans = np.asarray(
        [0.0]
        + [
            (cut / 20.0 - source_span_bounds[0]) / source_width
            for cut in range(1, 20)
        ]
        + [1.0],
        dtype=float,
    )
    stored_sections = [
        _section_from_points(evaluate_points(float(span)), float(span))
        for span in anchor_spans
    ]
    representation = _span_polynomial_representation(
        stored_sections, evaluate_points, degree=3
    )
    elapsed = time.perf_counter() - started
    raw = _raw_spec(
        name="rotor-37-rotor",
        blade_count=36,
        rotating=True,
        omega_rad_s=17188.7 * 2.0 * math.pi / 60.0,
        inlet_m=inlet_mm * MM_TO_M,
        outlet_m=outlet_mm * MM_TO_M,
        hub=hub,
        shroud=shroud,
        sections=stored_sections,
        clearance=_clearance("tip", gap_mm * MM_TO_M),
        sources=_sources(
            [
                (step, "authoritative placed rotor STEP"),
                (flowpath, "authoritative hub/casing table"),
                (sections, "authoritative 21-cut blade table"),
            ]
        ),
        branch_id="nasa-rotor-37-supplied",
        authority=(
            "NASA Rotor 37 supplied tensor-cubic CAD and all 21 MERIDL source "
            f"cuts mapped to canonical span 0..1; one of {candidate_component_count} "
            f"blades selected at component {selected_component_index}; physical "
            f"source-parameter bounds {source_span_bounds[0]:.15g}.."
            f"{source_span_bounds[1]:.15g}"
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=elapsed,
        representation=representation,
    )
    return _seal_with_telemetry(raw)


def _stage35_sections(row: str, hub: dict[str, Any], shroud: dict[str, Any]) -> _D36Sections:
    """The declared Stage 35 construction (extraction and the D36 audit build the same one)."""
    rotor = row == "rotor"
    table_sections = 12 if rotor else 10
    return _D36Sections(
        REPO_ROOT / f"designs/stage-35/sources/{row}.step",
        hub,
        shroud,
        (STAGE35_SECTION_POINTS - 1) // 2,
        1.0 / (table_sections - 1),
        tip_gap_mm=0.400 if rotor else 0.0,
        hub_gap_mm=0.0 if rotor else 0.762,
    )


def _extract_stage35(row: str) -> dict[str, Any]:
    started = time.perf_counter()
    source = REPO_ROOT / "designs/stage-35/sources"
    step = source / f"{row}.step"
    flowpath = source / "stage35-flowpath.csv"
    section_table = source / f"{row}35-sections.csv"
    hub, shroud = _flowpath_csv(flowpath)
    if row == "rotor":
        count = 36
        inlet_mm, outlet_mm = -25.0, 43.75
        tip_gap_mm, hub_gap_mm = 0.400, 0.0
        rotating = True
    else:
        count = 46
        inlet_mm, outlet_mm = 43.75, 110.0
        tip_gap_mm, hub_gap_mm = 0.0, 0.762
        rotating = False
    model = _stage35_sections(row, hub, shroud)
    spans = model.stored_spans
    stored_sections = [
        _section_from_points(model.evaluate(span), span) for span in spans
    ]
    representation = _span_polynomial_representation(
        stored_sections, model.evaluate, degree=STAGE35_SPAN_DEGREE
    )
    deviations = {span: model.deviation_mm(span) for span in sorted(model._sections)}
    moved = [span for span, deviation in deviations.items() if deviation >= 1.0e-4]
    worst = max(deviations.items(), key=lambda item: item[1], default=(0.0, 0.0))
    creases = ", ".join(
        f"{axial:g} mm on node {next(a.node for a in model.anchors if a.axial_mm == axial)}"
        + (
            ""
            if (low, high) == (0.0, 1.0)
            else f" for spans [{low:.6f}, {high:.6f}]"
        )
        for axial, (low, high) in model.crease_ranges.items()
    )
    zones = "; ".join(
        f"[{band['band'][0]:.6f}, {band['band'][1]:.6f}] full weight "
        f"[{band['plateau'][0]:.6f}, {band['plateau'][1]:.6f}]"
        for band in model.bands
    )
    windows = ", ".join(
        f"side {window.side} nodes {window.start_node}-{window.end_node}"
        + (" cut back" if window.cut_back else "")
        for window in model.windows
    )
    stored_moved = ", ".join(
        f"{span:.6f} ({deviations[round(span, 15)]:.4f} mm)"
        for span in spans
        if deviations[round(span, 15)] >= 1.0e-4
    )
    regularization = (
        "D36 declared regularization in the zones where a side folds back along the chord or "
        f"kinks more than {SIDE_KINK_ANGLE_DEG:g} deg from its +-0.25 %-chord secant "
        f"({SIDE_DENSE_POINTS} cosine samples per side, {D36_SCAN_INTERVALS} scan intervals, "
        f"bisected): {zones}; each side's flagged node groups bridged by a C2 graph on the stream "
        f"surface (least squares on the authority nodes, degree {D36_BRIDGE_DEGREE}, the last "
        f"{D36_TE_FADE:.0%} of a TE-ending window faded out; where the side passes the TE station "
        "by more than that at a zone span, cut back to the TE point by the C2 quartic with the "
        "convex TE tangent; TE on the TE edge; window secant within "
        f"{SIDE_BRIDGE_ANGLE_DEG:g} deg of the strand): {windows}; weight by smoothstep from "
        "each zone edge to its fold span; authority-to-section deviation at "
        f"{len(moved)} of the {len(deviations)} spans evaluated, at stored spans "
        f"{stored_moved}; largest {worst[1]:.4f} mm at span {worst[0]:.6f}"
        if model.bands
        else "no span meets D36's regularization criterion"
    )
    elapsed = time.perf_counter() - started
    raw = _raw_spec(
        name=f"stage-35-{row}",
        blade_count=count,
        rotating=rotating,
        omega_rad_s=17188.7 * 2.0 * math.pi / 60.0 if rotating else None,
        inlet_m=inlet_mm * MM_TO_M,
        outlet_m=outlet_mm * MM_TO_M,
        hub=hub,
        shroud=shroud,
        sections=stored_sections,
        clearance=(
            _clearance("tip", tip_gap_mm * MM_TO_M)
            if row == "rotor"
            else _clearance("hub", hub_gap_mm * MM_TO_M)
        ),
        sources=_sources(
            [
                (step, f"authoritative placed {row} STEP"),
                (flowpath, "authoritative stage hub/casing table"),
                (section_table, f"authoritative {row} blade-element table"),
            ]
        ),
        branch_id="nasa-stage-35-supplied",
        authority=(
            f"NASA Stage 35 supplied {row} CAD/tables; one of "
            f"{model.candidate_component_count} components selected at "
            f"index {model.selected_component_index}; sections on the two side faces between "
            "their shared LE and TE edges, on the spec stream surfaces with the clearances; "
            f"{model.side_intervals} node intervals per side, cosine-clustered in the face chord "
            f"parameter, every stream-surface crease crossing on a fixed node of both sides "
            f"({creases}; {D36_CLUSTER_NODES} nodes either side at "
            f"{D36_CLUSTER_SPACING:.4g} spacing); stored sections at spans k/"
            f"{round(1.0 / model.max_span_interval)} and at the zone edges, fold spans and crease "
            f"entries/exits; {regularization}"
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=elapsed,
        representation=representation,
    )
    return _seal_with_telemetry(raw)


def _ls89_section(point_count: int) -> list[dict[str, Any]]:
    profile = _read_commented_csv(
        REPO_ROOT / "designs/ls-89/sources/ls89-profile.csv"
    )
    sides: dict[str, np.ndarray] = {}
    for name in ("pressure", "suction"):
        points = np.asarray(
            [
                [float(row["x_mm"]), float(row["y_mm"])]
                for row in profile
                if row["side"] == name
            ],
            dtype=float,
        )
        if len(points) < 2:
            raise ValueError(f"LS-89 profile has no {name} side")
        sides[name] = points
    side_count = (point_count + 1) // 2

    def resample_2d(points: np.ndarray) -> np.ndarray:
        points3 = np.column_stack([points, np.zeros(len(points))])
        return _resample_polyline(points3, side_count)[:, :2]

    pressure = resample_2d(sides["pressure"])[::-1]
    suction = resample_2d(sides["suction"])
    profile_mm = np.vstack([pressure, suction[1:]])
    u = np.linspace(0.0, 1.0, point_count)
    output: list[dict[str, Any]] = []
    for span, radius_m in ((0.0, 1.0), (1.0, 1.1)):
        axial_m = profile_mm[:, 0] * MM_TO_M
        theta = profile_mm[:, 1] * MM_TO_M / radius_m
        points_m = np.column_stack(
            [
                radius_m * np.cos(theta),
                radius_m * np.sin(theta),
                axial_m,
            ]
        )
        output.append(
            {
                "span_fraction": span,
                "u": [float(value) for value in u],
                "points_m": [_point_dict(point) for point in points_m],
                "leading_edge_index": side_count - 1,
                "trailing_edge_indices": [0, point_count - 1],
            }
        )
    return output


def _extract_ls89() -> dict[str, Any]:
    started = time.perf_counter()
    source = REPO_ROOT / "designs/ls-89/sources"
    profile = source / "ls89-profile.csv"
    step = source / "ls89-vane.step"
    sections = _ls89_section(STANDARD_SECTION_POINTS)
    inlet_m, outlet_m = -0.055, 0.053
    hub = {
        "interpolation": "linear",
        "points": [
            {"axial_m": inlet_m, "radius_m": 1.0},
            {"axial_m": outlet_m, "radius_m": 1.0},
        ],
    }
    shroud = {
        "interpolation": "linear",
        "points": [
            {"axial_m": inlet_m, "radius_m": 1.1},
            {"axial_m": outlet_m, "radius_m": 1.1},
        ],
    }
    elapsed = time.perf_counter() - started
    raw = _raw_spec(
        name="ls-89-vane",
        blade_count=5,
        rotating=False,
        omega_rad_s=None,
        inlet_m=inlet_m,
        outlet_m=outlet_m,
        hub=hub,
        shroud=shroud,
        sections=sections,
        clearance=_clearance(None),
        sources=_sources(
            [
                (profile, "authoritative VKI profile table"),
                (step, "authoritative straight-extruded vane STEP"),
            ]
        ),
        branch_id="vki-tn-174-table-1",
        authority=(
            "VKI LS-89 Table 1 profile, embedded on radii 1.0..1.1 m with "
            "source pitchwise distance preserved as cylindrical arc length"
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=elapsed,
    )
    return _seal_with_telemetry(raw)


def _babyjet_t1_surface_evaluator(point_count: int) -> Any:
    """Candidate-A formula with fixed nose/taper/LE/TE correspondence."""
    anchors = (
        (0.0, 0.145292477100192, -0.20655815918808229),
        (0.5, 0.286314572745407, -0.39148941149286026),
        (1.0, 0.55094816793897994, -0.83689481181461522),
    )
    side_intervals = (point_count - 1) // 2
    nose_intervals = side_intervals // 4
    taper_intervals = side_intervals - nose_intervals
    cache: dict[float, np.ndarray] = {}

    def parameters(span: float) -> tuple[float, float, float]:
        interval = 0 if span <= 0.5 else 1
        first, second = anchors[interval], anchors[interval + 1]
        fraction = (span - first[0]) / (second[0] - first[0])
        return (
            20.0 + 30.0 * span,
            first[1] + fraction * (second[1] - first[1]),
            first[2] + fraction * (second[2] - first[2]),
        )

    def arc_primitive(slope: float) -> float:
        return 0.5 * (
            slope * math.sqrt(1.0 + slope * slope) + math.asinh(slope)
        )

    def camber_arclength(x: float, m0: float, m1: float) -> float:
        gradient = (m1 - m0) / 30.0
        return (
            arc_primitive(m0 + gradient * x) - arc_primitive(m0)
        ) / gradient

    def evaluate(span_fraction: float) -> np.ndarray:
        key = round(float(span_fraction), 15)
        if key in cache:
            return cache[key]
        radius, m0, m1 = parameters(key)
        length = camber_arclength(30.0, m0, m1)

        def axial_at_arclength(s: float) -> float:
            x = 30.0 * s / length
            for _ in range(12):
                slope = m0 + (m1 - m0) * x / 30.0
                x -= (
                    camber_arclength(x, m0, m1) - s
                ) / math.sqrt(1.0 + slope * slope)
            return x

        def point(s: float, normal_offset: float) -> list[float]:
            x = axial_at_arclength(s)
            slope = m0 + (m1 - m0) * x / 30.0
            normal_scale = normal_offset / math.sqrt(1.0 + slope * slope)
            axial = 1.0 + x - slope * normal_scale
            arc = m0 * x + (m1 - m0) * x * x / 60.0 + normal_scale
            theta = arc / radius
            return [
                radius * math.cos(theta) * MM_TO_M,
                radius * math.sin(theta) * MM_TO_M,
                axial * MM_TO_M,
            ]

        sides: list[np.ndarray] = []
        for sign in (-1.0, 1.0):
            values: list[list[float]] = []
            for index in range(nose_intervals + 1):
                fraction = index / nose_intervals
                angle = 0.5 * math.pi * fraction
                s = 1.1 * (1.0 - math.cos(angle))
                values.append(point(s, sign * 1.1 * math.sin(angle)))
            for index in range(1, taper_intervals + 1):
                fraction = index / taper_intervals
                s = 1.1 + (length - 1.1) * fraction
                half_thickness = 0.5 * (2.2 + (0.8 - 2.2) * fraction)
                values.append(point(s, sign * half_thickness))
            sides.append(np.asarray(values))
        points = np.vstack([sides[0][::-1], sides[1][1:]])
        cache[key] = points
        return points

    return evaluate


def _extract_babyjet_t1() -> dict[str, Any]:
    started = time.perf_counter()
    step = (
        REPO_ROOT
        / "results/build123d/babyjet-t1/parts/turbine-rotor/handoff/"
        "babyjet-t1-turbine-rotor.step"
    )
    contract = (
        REPO_ROOT / "designs/babyjet-t1/parts/turbine-rotor/contract.yaml"
    )
    inlet_mm, outlet_mm = 0.0, 32.0
    hub = _constant_curve(inlet_mm, outlet_mm, 20.0)
    shroud = _constant_curve(inlet_mm, outlet_mm, 53.0)
    gap_mm = 3.0
    anchor_spans = (0.0, 0.5, 1.0)
    evaluate_points = _babyjet_t1_surface_evaluator(BABYJET_SECTION_POINTS)
    stored_sections = [
        _section_from_points(evaluate_points(span), span) for span in anchor_spans
    ]
    representation = _span_polynomial_representation(
        stored_sections, evaluate_points, degree=7
    )
    _, selected_component_index, candidate_component_count = _selected_blade(
        _read_step(step)
    )
    elapsed = time.perf_counter() - started
    raw = _raw_spec(
        name="babyjet-t1-turbine-rotor",
        blade_count=10,
        rotating=True,
        omega_rad_s=None,
        inlet_m=inlet_mm * MM_TO_M,
        outlet_m=outlet_mm * MM_TO_M,
        hub=hub,
        shroud=shroud,
        sections=stored_sections,
        clearance=_clearance("tip", gap_mm * MM_TO_M),
        sources=_sources(
            [
                (step, "authoritative accepted rotor handoff STEP"),
                (contract, "authoritative Candidate-A geometry contract"),
            ]
        ),
        branch_id="babyjet-t1-candidate-a-blockout",
        authority=(
            "BabyJet-T1 Candidate-A formula at r=20, 35, and 50 mm; accepted "
            f"STEP verifies one of {candidate_component_count} blades selected "
            f"at component {selected_component_index}"
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=elapsed,
        representation=representation,
    )
    return _seal_with_telemetry(raw)


def _plate_loop(
    centre_mm: tuple[float, float],
    chord_mm: float,
    thickness_mm: float,
    chord_dir: tuple[float, float],
    points_per_side: int,
) -> tuple[np.ndarray, int]:
    """A plate's (y, z) rectangle at theta 0, closed at its TE anchor.

    The loop runs TE -> lower-theta side -> LE -> upper side -> TE. Each square
    edge is anchored at its extreme corner along the axis; on an axial plate both
    corners tie and the lower-theta corner wins (a face-midpoint anchor stalls the
    probe solves). Each segment is cosine-clustered toward its vertices.
    """
    d = np.asarray(chord_dir, dtype=np.float64)
    d = d / np.linalg.norm(d)
    if d[1] <= 0.0:
        raise ValueError("plate chord direction must point downstream (+z)")
    n = np.array([d[1], -d[0]])
    c = np.asarray(centre_mm, dtype=np.float64)
    corner = {
        (s, k): c + s * 0.5 * chord_mm * d + k * 0.5 * thickness_mm * n
        for s in (-1, 1)
        for k in (-1, 1)
    }

    def anchor(s: int) -> np.ndarray:
        k = max((-1, 1), key=lambda k: (round(s * corner[(s, k)][1], 12), -k))
        return corner[(s, k)]

    te, le = anchor(1), anchor(-1)

    def chain(points: list[np.ndarray]) -> np.ndarray:
        out = [points[0]]
        for q in points[1:]:
            if not np.allclose(q, out[-1], atol=1e-12):
                out.append(q)
        return np.asarray(out)

    def sample(poly: np.ndarray, count: int) -> np.ndarray:
        lengths = np.linalg.norm(np.diff(poly, axis=0), axis=1)
        share = np.maximum(1, np.round(count * lengths / lengths.sum()).astype(int))
        share[np.argmax(share)] += count - share.sum()
        out = [poly[0]]
        for (a, b), m in zip(zip(poly[:-1], poly[1:]), share):
            t = 0.5 * (1.0 - np.cos(np.pi * np.arange(1, m + 1) / m))
            out.extend(a + np.outer(t, b - a))
        return np.asarray(out)

    side_a = sample(chain([te, corner[(1, -1)], corner[(-1, -1)], le]), points_per_side)
    side_b = sample(chain([le, corner[(-1, 1)], corner[(1, 1)], te]), points_per_side)
    side_a[-1] = le
    side_b[0] = le
    side_b[-1] = te
    return np.vstack([side_a, side_b[1:]]), points_per_side


def _hermite_span(values: np.ndarray, spans: np.ndarray, s: float) -> np.ndarray:
    """`BladeSurface::cubic` over the first axis of `values` at span fraction `s`."""
    n = len(spans)
    upper = int(np.searchsorted(spans, s, side="right"))
    lower = min(max(upper - 1, 0), n - 2)
    h = spans[lower + 1] - spans[lower]
    t = (s - spans[lower]) / h

    def slope(i: int) -> np.ndarray:
        if i == 0:
            return (values[1] - values[0]) / (spans[1] - spans[0])
        if i == n - 1:
            return (values[i] - values[i - 1]) / (spans[i] - spans[i - 1])
        return (values[i + 1] - values[i - 1]) / (spans[i + 1] - spans[i - 1])

    t2, t3 = t * t, t * t * t
    return (
        (2 * t3 - 3 * t2 + 1) * values[lower]
        + (t3 - 2 * t2 + t) * h * slope(lower)
        + (-2 * t3 + 3 * t2) * values[lower + 1]
        + (t3 - t2) * h * slope(lower + 1)
    )


def plate_loft_error_m(
    loop_yz_m: np.ndarray, root_m: float, tip_m: float, spans: int, samples: int = PLATE_ERROR_SAMPLES
) -> float:
    """Largest distance (m) of a plate's `sampled_cubic_loft` from its plate.

    The loft interpolates each u line in (axial, radius, theta); a plate's u line
    keeps (y, z) and theta = asin(y / r), so between stored spans y leaves the
    plate by O(h^2). Measured in the (y, z) plane against the plate's rectangle.
    """
    stored = np.linspace(0.0, 1.0, spans)
    radii = np.linspace(root_m, tip_m, spans)
    theta = np.arcsin(loop_yz_m[:, 0][None, :] / radii[:, None])
    direction = np.diff(loop_yz_m, axis=0)
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    previous = np.roll(direction, 1, axis=0)
    turn = (
        np.abs(previous[:, 0] * direction[:, 1] - previous[:, 1] * direction[:, 0]) > 1e-9
    ) | ((previous * direction).sum(1) < 0)
    vertices = loop_yz_m[:-1][turn]
    if len(vertices) != 4:
        raise ValueError(f"plate loop has {len(vertices)} vertices, expected 4")
    rect = np.vstack([vertices, vertices[:1]])
    worst = 0.0
    for s in np.linspace(0.0, 1.0, samples):
        r = _hermite_span(radii, stored, s)
        th = _hermite_span(theta, stored, s)
        q = np.column_stack([r * np.sin(th), loop_yz_m[:, 1]])
        best = np.full(len(q), np.inf)
        for a, b in zip(rect[:-1], rect[1:]):
            ab = b - a
            t = np.clip(((q - a) @ ab) / (ab @ ab), 0.0, 1.0)
            best = np.minimum(best, np.linalg.norm(q - (a + t[:, None] * ab), axis=1))
        worst = max(worst, float(best.max()))
    return worst


def plate_span_count(loop_yz_m: np.ndarray, root_m: float, tip_m: float) -> tuple[int, float]:
    """The fewest of `PLATE_SPAN_COUNTS` whose modeled loft error is under the bound."""
    error = math.inf
    for spans in PLATE_SPAN_COUNTS:
        error = plate_loft_error_m(loop_yz_m, root_m, tip_m, spans)
        if error < PLATE_LOFT_ERROR_M:
            return spans, error
    raise ValueError(
        f"plate loft error {error * 1e6:.3f} um at {PLATE_SPAN_COUNTS[-1]} spans "
        f"exceeds {PLATE_LOFT_ERROR_M * 1e6} um"
    )


@dataclass(frozen=True)
class PlateRow:
    """`plate/1`: a straight, untwisted plate extruded radially, in mm."""

    name: str
    blade_count: int
    centre_mm: tuple[float, float]
    chord_mm: float
    thickness_mm: float
    chord_dir: tuple[float, float]
    hub_mm: tuple[tuple[float, float], ...]
    shroud_mm: tuple[tuple[float, float], ...]
    inlet_mm: float
    outlet_mm: float
    tip_gap_mm: float
    rotating: bool
    omega_rad_s: float | None
    sources: tuple[tuple[str, str], ...]
    authority: str


def plate_row_spec(row: PlateRow, points_per_side: int = PLATE_POINTS_PER_SIDE) -> dict[str, Any]:
    """A sealed `plate/1` BladeRowSpec stored at the span rule's count.

    Every stored section is the same (y, z) rectangle at its own radius with
    linear u-interpolation, so the span Newton lands each wall node on a plate
    face; the span count is the fewest of `PLATE_SPAN_COUNTS` whose modeled loft
    error stays under `PLATE_LOFT_ERROR_M`.
    """
    started = time.perf_counter()
    loop_mm, le_index = _plate_loop(
        row.centre_mm, row.chord_mm, row.thickness_mm, row.chord_dir, points_per_side
    )
    hz, hr = np.asarray(row.hub_mm, dtype=np.float64).T
    sz, sr = np.asarray(row.shroud_mm, dtype=np.float64).T
    r_hub = np.interp(loop_mm[:, 1], hz, hr)
    r_tip = np.interp(loop_mm[:, 1], sz, sr) - row.tip_gap_mm
    if np.ptp(r_hub) > 1e-12 or np.ptp(r_tip) > 1e-12:
        raise ValueError(f"{row.name}: plate/1 needs cylindrical endwalls over the blade")
    root_m = round(float(r_hub[0]) * MM_TO_M, 12)
    tip_m = round(float(r_tip[0]) * MM_TO_M, 12)
    y_m = loop_mm[:, 0] * MM_TO_M
    z_m = loop_mm[:, 1] * MM_TO_M
    if np.any(np.abs(y_m) >= root_m):
        raise ValueError(f"{row.name}: the plate does not cross its root radius")
    spans, loft_error_m = plate_span_count(np.column_stack([y_m, z_m]), root_m, tip_m)
    u = [float(value) for value in np.linspace(0.0, 1.0, len(loop_mm))]
    sections = []
    for v in np.linspace(0.0, 1.0, spans):
        r = root_m + v * (tip_m - root_m)
        x_m = np.sqrt(r * r - y_m**2)
        sections.append(
            {
                "span_fraction": float(v),
                "u": u,
                "points_m": [
                    {"x": float(a), "y": float(b), "z": float(c)}
                    for a, b, c in zip(x_m, y_m, z_m)
                ],
                "leading_edge_index": int(le_index),
                "trailing_edge_indices": [0, len(loop_mm) - 1],
            }
        )
    raw = _raw_spec(
        name=row.name,
        blade_count=row.blade_count,
        rotating=row.rotating,
        omega_rad_s=row.omega_rad_s,
        inlet_m=row.inlet_mm * MM_TO_M,
        outlet_m=row.outlet_mm * MM_TO_M,
        hub=_meridional_curve(row.hub_mm),
        shroud=_meridional_curve(row.shroud_mm),
        sections=sections,
        clearance=(
            _clearance("tip", row.tip_gap_mm * MM_TO_M)
            if row.tip_gap_mm > 0.0
            else _clearance(None)
        ),
        sources=_sources((REPO_ROOT / path, role) for path, role in row.sources),
        branch_id=PLATE_BRANCH_ID,
        authority=(
            f"{row.authority} plate/1 stores {spans} spans (modeled loft error "
            f"{loft_error_m * 1e6:.3f} um < {PLATE_LOFT_ERROR_M * 1e6} um)."
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=time.perf_counter() - started,
        representation={
            "kind": "sampled_cubic_loft",
            "u_interpolation": "linear",
            "span_interpolation": "cubic_hermite",
        },
    )
    return _seal_with_telemetry(raw)


BABYJET_HUB_MM = ((-60.0, 20.0), (25.0, 20.0), (35.0, 22.0), (60.0, 22.0), (80.0, 18.0), (120.0, 18.0))
BABYJET_SHROUD_MM = ((-60.0, 53.0), (120.0, 53.0))
BABYJET_CLOSURES = (
    "Declared annular closures (not in the CAD fluid body): hub cylinder r 20 extended upstream "
    "of the hub nose (z -5) to the inlet z -60; the shaft cavity z 25..35 bridged by a straight "
    "hub line r 20 -> 22; the carrier r 22 continued to z 60 and a ramp r 22 -> 18 over z 60..80 "
    "onto the motor (r 18), extended past its rear face (z 89) to the outlet z 120."
)
BABYJET_T1_HUB_MM = ((-64.0, 20.0), (75.0, 20.0), (95.0, 18.0), (126.0, 18.0))
BABYJET_T1_SHROUD_MM = ((-64.0, 53.0), (126.0, 53.0))

PLATE_ROWS = {
    "babyjet/rotor": PlateRow(
        name="babyjet-rotor",
        blade_count=6,
        centre_mm=(0.0, 10.0),
        chord_mm=24.0,
        thickness_mm=4.0,
        chord_dir=(-1.0, 1.0),
        hub_mm=BABYJET_HUB_MM,
        shroud_mm=BABYJET_SHROUD_MM,
        inlet_mm=-60.0,
        outlet_mm=27.45,
        tip_gap_mm=3.0,
        rotating=True,
        omega_rad_s=1500.0 * 2.0 * math.pi / 60.0,
        sources=(
            (
                "designs/babyjet/assembly.yaml",
                "stated rotor dimensions (parts.rotor.intent; parameters rotorChord, "
                "rotorTrueThickness, rotorPitch, rotorTipDiameter, rotorHubDiameter, ductBore)",
            ),
            ("designs/babyjet/parts/rotor/contract.yaml", "rotor part contract"),
            (
                "results/build123d/babyjet/export/bodies/rotor.step",
                "placed rotor STEP (fidelity check only)",
            ),
        ),
        authority=(
            "plate/1 from BabyJet's stated rotor dimensions: six flat untwisted plates at theta "
            "0..300 deg, seed rectangle chord 24 mm along (e_z - e_theta)/sqrt2 and true normal "
            "thickness 4 mm centred at z 10 mm, extruded radially, tip trimmed at r 50 mm (3 mm "
            "gap to the r 53 mm bore); square LE and TE, anchored at their extreme corners; hub "
            f"r 20 mm. {BABYJET_CLOSURES}"
        ),
    ),
    "babyjet/stator": PlateRow(
        name="babyjet-stator",
        blade_count=6,
        centre_mm=(0.0, 45.0),
        chord_mm=20.0,
        thickness_mm=4.0,
        chord_dir=(0.0, 1.0),
        hub_mm=BABYJET_HUB_MM,
        shroud_mm=BABYJET_SHROUD_MM,
        inlet_mm=27.45,
        outlet_mm=120.0,
        tip_gap_mm=0.0,
        rotating=False,
        omega_rad_s=None,
        sources=(
            (
                "designs/babyjet/assembly.yaml",
                "stated stator dimensions (parts.stator_duct.intent; parameters statorChord, "
                "statorThickness, statorVaneCount, ductBore)",
            ),
            ("designs/babyjet/parts/stator-duct/contract.yaml", "stator-duct part contract"),
            (
                "results/build123d/babyjet/export/bodies/stator_duct.step",
                "placed stator-duct STEP (fidelity check only)",
            ),
        ),
        authority=(
            "plate/1 from BabyJet's stated stator dimensions: six straight uncambered radial "
            "vane plates at theta 0..300 deg, axial chord 20 mm over z 35..55, tangential "
            "thickness 4 mm, fused to the carrier r 22 and the bore r 53 (no clearance); square "
            f"LE and TE, anchored at their lower-theta corners. {BABYJET_CLOSURES}"
        ),
    ),
    "babyjet-t1/supports": PlateRow(
        name="babyjet-t1-supports",
        blade_count=4,
        centre_mm=(0.0, 60.0),
        chord_mm=20.0,
        thickness_mm=2.0,
        chord_dir=(0.0, 1.0),
        hub_mm=BABYJET_T1_HUB_MM,
        shroud_mm=BABYJET_T1_SHROUD_MM,
        inlet_mm=41.0,
        outlet_mm=126.0,
        tip_gap_mm=0.0,
        rotating=False,
        omega_rad_s=None,
        sources=(
            (
                "designs/babyjet-t1/assembly.yaml",
                "stated support dimensions (parts.exit_support_duct.intent)",
            ),
            (
                "designs/babyjet-t1/parts/exit-support-duct/contract.yaml",
                "exit-support-duct part contract",
            ),
            (
                "results/build123d/babyjet-t1/parts/exit-support-duct/handoff/"
                "babyjet-t1-exit-support-duct.step",
                "accepted exit-support-duct STEP (fidelity check only)",
            ),
        ),
        authority=(
            "plate/1 from BabyJet-T1's stated supports: exactly four structural radial plates "
            "at theta 0, 90, 180, 270 deg, z 50..70 (20 mm axial chord), 2 mm tangential "
            "thickness, r 20..53 (fused to the carrier ring OD 40 and the bore; no clearance); "
            "square LE and TE, anchored at their lower-theta corners. Declared annular "
            "closures: hub r 20 (the rotor hub, the carrier ring OD 40) continued over the "
            "rotor-support cavity (shaft r 3, z 32..50) and to z 75; a ramp r 20 -> 18 over z "
            "75..95 onto the load machine (r 18), extended past its rear face (z 104) to OUT z 126."
        ),
    ),
}


def _babyjet_t1_nozzle_evaluator(point_count: int) -> Any:
    """Candidate-A nozzle formula; the r 50 parameters hold to the bore r 53."""
    r_hub, r_tip = 20.0, 53.0
    anchors = (
        (20.0, 0.0, 0.42887292035353897),
        (35.0, 0.0, 0.82173959203874347),
        (50.0, 0.0, 1.5883802197614756),
    )
    z_le, axial_chord, r_le, t_max, t_te = -47.0, 30.0, 0.9, 1.8, 0.7
    side_intervals = (point_count - 1) // 2
    nose_intervals = side_intervals // 4
    taper_intervals = side_intervals - nose_intervals
    cache: dict[float, np.ndarray] = {}

    def parameters(radius: float) -> tuple[float, float]:
        if radius >= 50.0:
            return anchors[2][1], anchors[2][2]
        k = 0 if radius <= 35.0 else 1
        (ra, a0, a1), (rb, b0, b1) = anchors[k], anchors[k + 1]
        f = (radius - ra) / (rb - ra)
        return a0 + f * (b0 - a0), a1 + f * (b1 - a1)

    def arc_primitive(slope: float) -> float:
        return 0.5 * (slope * math.sqrt(1.0 + slope * slope) + math.asinh(slope))

    def evaluate(span: float) -> np.ndarray:
        key = round(float(span), 15)
        if key in cache:
            return cache[key]
        radius = r_hub + (r_tip - r_hub) * key
        m0, m1 = parameters(radius)
        gradient = (m1 - m0) / axial_chord

        def camber_arclength(x: float) -> float:
            if abs(gradient) < 1e-15:
                return x * math.sqrt(1 + m0 * m0)
            return (arc_primitive(m0 + gradient * x) - arc_primitive(m0)) / gradient

        length = camber_arclength(axial_chord)

        def axial_at_arclength(s: float) -> float:
            x = axial_chord * s / length
            for _ in range(12):
                slope = m0 + gradient * x
                x -= (camber_arclength(x) - s) / math.sqrt(1.0 + slope * slope)
            return x

        def point(s: float, normal_offset: float) -> list[float]:
            x = axial_at_arclength(s)
            slope = m0 + gradient * x
            normal_scale = normal_offset / math.sqrt(1.0 + slope * slope)
            axial = z_le + x - slope * normal_scale
            arc = m0 * x + (m1 - m0) * x * x / (2 * axial_chord) + normal_scale
            theta = arc / radius
            return [
                radius * math.cos(theta) * MM_TO_M,
                radius * math.sin(theta) * MM_TO_M,
                axial * MM_TO_M,
            ]

        sides = []
        for sign in (-1.0, 1.0):
            values = []
            for index in range(nose_intervals + 1):
                angle = 0.5 * math.pi * index / nose_intervals
                values.append(
                    point(r_le * (1.0 - math.cos(angle)), sign * r_le * math.sin(angle))
                )
            for index in range(1, taper_intervals + 1):
                fraction = index / taper_intervals
                s = r_le + (length - r_le) * fraction
                values.append(point(s, sign * 0.5 * (t_max + (t_te - t_max) * fraction)))
            sides.append(np.asarray(values))
        points = np.vstack([sides[0][::-1], sides[1][1:]])
        cache[key] = points
        return points

    return evaluate


def _extract_babyjet_t1_nozzle() -> dict[str, Any]:
    started = time.perf_counter()
    r_hub, r_tip = 20.0, 53.0
    evaluate = _babyjet_t1_nozzle_evaluator(BABYJET_SECTION_POINTS)
    breaks = (0.0, (35.0 - r_hub) / (r_tip - r_hub), (50.0 - r_hub) / (r_tip - r_hub), 1.0)
    stored = [_section_from_points(evaluate(v), v) for v in breaks]
    representation = _span_polynomial_representation(stored, evaluate, degree=7)
    raw = _raw_spec(
        name="babyjet-t1-nozzle",
        blade_count=9,
        rotating=False,
        omega_rad_s=None,
        inlet_m=-64.0 * MM_TO_M,
        outlet_m=-8.0 * MM_TO_M,
        hub=_meridional_curve(BABYJET_T1_HUB_MM),
        shroud=_meridional_curve(BABYJET_T1_SHROUD_MM),
        sections=stored,
        clearance=_clearance(None),
        sources=_sources(
            [
                (
                    REPO_ROOT / "designs/babyjet-t1/assembly.yaml",
                    "authoritative Candidate-A nozzle formula (parts.inlet_nozzle_duct.intent)",
                ),
                (
                    REPO_ROOT / "designs/babyjet-t1/parts/inlet-nozzle-duct/contract.yaml",
                    "inlet-nozzle-duct part contract",
                ),
                (
                    REPO_ROOT
                    / "results/build123d/babyjet-t1/parts/inlet-nozzle-duct/handoff/"
                    "babyjet-t1-inlet-nozzle-duct.step",
                    "accepted nozzle handoff STEP (fidelity check only)",
                ),
            ]
        ),
        branch_id="babyjet-t1-candidate-a-nozzle",
        authority=(
            "BabyJet-T1 Candidate-A nozzle formula at r=20, 35 and 50 mm (the r 50 parameters "
            "unchanged to the bore r 53), nine vanes, meanline LE z -47, axial chord 30, rLE 0.9, "
            "tmax 1.8, flat tTE 0.7 mm; span polynomial degree 7 between the r 20/35/50/53 "
            "sections. Declared annular closure: the local hub r 20 (z -48..-16) extended over "
            "the row's stations; the upstream and inter-row central cavities of the CAD fluid "
            "body are not meshed."
        ),
        input_length_unit="mm",
        input_scale_to_m=MM_TO_M,
        extraction_wall_s=time.perf_counter() - started,
        representation=representation,
    )
    return _seal_with_telemetry(raw)


def extract_case(case: str) -> dict[str, Any]:
    if case in PLATE_ROWS:
        return plate_row_spec(PLATE_ROWS[case])
    if case == "babyjet-t1/nozzle":
        return _extract_babyjet_t1_nozzle()
    if case == "lsrr/s1":
        return _extract_lsrr("S1")
    if case == "lsrr/r1":
        return _extract_lsrr("R1")
    if case == "lsrr/s2":
        return _extract_lsrr("S2")
    if case == "ls-89/vane":
        return _extract_ls89()
    if case == "rotor-37/rotor":
        return _extract_rotor37()
    if case == "stage-35/rotor":
        return _extract_stage35("rotor")
    if case == "stage-35/stator":
        return _extract_stage35("stator")
    if case == "babyjet-t1/rotor":
        return _extract_babyjet_t1()
    raise KeyError(f"unknown OpenGrid geometry case {case!r}")


def write_spec(spec: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            spec,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )


def extract_cases(cases: Sequence[str], output_root: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for case in cases:
        started = time.perf_counter()
        spec = extract_case(case)
        path = output_root / CASE_PATHS[case]
        write_spec(spec, path)
        summary[case] = {
            "path": str(path),
            "semantic_sha256": spec["semantic_sha256"],
            "sections": len(spec["blade"]["sections"]),
            "points_per_section": len(spec["blade"]["sections"][0]["points_m"]),
            "python_ocp_extraction_wall_s": spec["provenance"]["telemetry"][
                "python_ocp_extraction_wall_s"
            ],
            "rust_surface_evaluation_us_per_point": spec["provenance"]["telemetry"][
                "rust_surface_evaluation_us_per_point"
            ],
            "command_wall_s": time.perf_counter() - started,
        }
    return summary


def write_schema(path: Path) -> None:
    schema = json.loads(blade_row_spec_schema_json())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def compare_repeat_specs(first: Path, second: Path) -> dict[str, Any]:
    first_text = first.read_text(encoding="utf-8")
    second_text = second.read_text(encoding="utf-8")
    first_spec = json.loads(first_text)
    second_spec = json.loads(second_text)
    first_normalized = bytes(
        canonical_blade_row_spec_without_telemetry(first_text)
    )
    second_normalized = bytes(
        canonical_blade_row_spec_without_telemetry(second_text)
    )
    return {
        "semantic_sha256": first_spec["semantic_sha256"],
        "semantic_hash_equal": (
            first_spec["semantic_sha256"] == second_spec["semantic_sha256"]
        ),
        "canonical_without_telemetry_sha256": hashlib.sha256(
            first_normalized
        ).hexdigest(),
        "canonical_without_telemetry_equal": first_normalized == second_normalized,
    }


def _polygon_wire(points_mm: np.ndarray) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.gp import gp_Pnt

    polygon = BRepBuilderAPI_MakePolygon()
    closed = float(np.linalg.norm(points_mm[0] - points_mm[-1])) <= 1.0e-7
    values = points_mm[:-1] if closed else points_mm
    for point in values:
        polygon.Add(gp_Pnt(*(float(value) for value in point)))
    if closed:
        polygon.Close()
    if not polygon.IsDone():
        raise RuntimeError("OpenCascade could not build candidate section wire")
    return polygon.Wire()


def _interpolated_section_wire(points_mm: np.ndarray, leading_edge_index: int) -> Any:
    """OCP audit curve through the Rust-evaluated common-u section knots."""
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeWire,
    )
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.gp import gp_Pnt

    builder = BRepBuilderAPI_MakeWire()

    def add_curve(side: np.ndarray) -> None:
        values = TColgp_HArray1OfPnt(1, len(side))
        for index, point in enumerate(side, 1):
            values.SetValue(index, gp_Pnt(*(float(value) for value in point)))
        interpolation = GeomAPI_Interpolate(values, False, 1.0e-9)
        interpolation.Perform()
        if not interpolation.IsDone():
            raise RuntimeError("OpenCascade could not interpolate candidate section")
        builder.Add(BRepBuilderAPI_MakeEdge(interpolation.Curve()).Edge())

    add_curve(points_mm[: leading_edge_index + 1])
    add_curve(points_mm[leading_edge_index:])
    if float(np.linalg.norm(points_mm[0] - points_mm[-1])) > 1.0e-7:
        end, start = points_mm[-1], points_mm[0]
        theta_end = math.atan2(end[1], end[0])
        theta_start = math.atan2(start[1], start[0])
        while theta_start - theta_end > math.pi:
            theta_start -= 2.0 * math.pi
        while theta_start - theta_end < -math.pi:
            theta_start += 2.0 * math.pi
        fraction = np.linspace(0.0, 1.0, 33)
        radius = (
            np.hypot(end[0], end[1]) * (1.0 - fraction)
            + np.hypot(start[0], start[1]) * fraction
        )
        theta = theta_end * (1.0 - fraction) + theta_start * fraction
        closure = np.column_stack(
            [
                radius * np.cos(theta),
                radius * np.sin(theta),
                end[2] * (1.0 - fraction) + start[2] * fraction,
            ]
        )
        add_curve(closure)
    if not builder.IsDone():
        raise RuntimeError("OpenCascade could not join candidate section sides")
    return builder.Wire()


def _point_shape_distances_mm(points_mm: np.ndarray, shape: Any) -> np.ndarray:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    distances = np.empty(len(points_mm), dtype=float)
    for index, point in enumerate(points_mm):
        vertex = BRepBuilderAPI_MakeVertex(
            gp_Pnt(*(float(value) for value in point))
        ).Vertex()
        extrema = BRepExtrema_DistShapeShape(vertex, shape)
        if not extrema.IsDone():
            extrema.Perform()
        if not extrema.IsDone():
            raise RuntimeError("OpenCascade direct point/shape distance failed")
        distances[index] = extrema.Value()
    return distances


def _point_face_projection_distances_mm(
    points_mm: np.ndarray, faces: Sequence[Any]
) -> np.ndarray:
    """Direct OpenCascade projection to bounded authoritative face surfaces."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt

    prepared = [
        (BRep_Tool.Surface_s(face), BRepTools.UVBounds_s(face)) for face in faces
    ]
    distances = np.empty(len(points_mm), dtype=float)
    for index, point in enumerate(points_mm):
        query = gp_Pnt(*(float(value) for value in point))
        best = math.inf
        for surface, (u_min, u_max, v_min, v_max) in prepared:
            projection = GeomAPI_ProjectPointOnSurf(
                query,
                surface,
                u_min,
                u_max,
                v_min,
                v_max,
                1.0e-10,
            )
            if projection.NbPoints() > 0:
                best = min(best, float(projection.LowerDistance()))
        if not math.isfinite(best):
            raise RuntimeError("OpenCascade direct point/surface projection failed")
        distances[index] = best
    return distances


def _distance_summary_m(distances_mm: Sequence[float]) -> dict[str, float]:
    values = np.asarray(distances_mm, dtype=float) * MM_TO_M
    return {
        "p50_m": float(np.percentile(values, 50)),
        "p95_m": float(np.percentile(values, 95)),
        "max_m": float(values.max(initial=0.0)),
    }


def _lsrr_profile_wire(
    radius_in: float,
    leading_edge_in: float,
    records: Sequence[dict[str, float]],
) -> Any:
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeWire,
    )
    from OCP.BRepLib import BRepLib
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.Geom2dAPI import Geom2dAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt2d
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Pnt2d

    surface = Geom_CylindricalSurface(
        gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)),
        radius_in * 25.4,
    )

    def edge(values: Sequence[dict[str, float]], field: str) -> Any:
        points = TColgp_HArray1OfPnt2d(1, len(values))
        for index, record in enumerate(values, 1):
            points.SetValue(
                index,
                gp_Pnt2d(
                    float(record[field]) / radius_in,
                    (leading_edge_in + float(record["x_in"])) * 25.4,
                ),
            )
        interpolation = Geom2dAPI_Interpolate(points, False, 1.0e-7)
        interpolation.Perform()
        if not interpolation.IsDone():
            raise RuntimeError("OpenCascade failed to rebuild LSRR source curve")
        result = BRepBuilderAPI_MakeEdge(interpolation.Curve(), surface).Edge()
        BRepLib.BuildCurve3d_s(result)
        return result

    lower = edge(records, "yl_in")
    upper = edge(list(reversed(records)), "yu_in")
    builder = BRepBuilderAPI_MakeWire()
    builder.Add(lower)
    builder.Add(upper)
    if not builder.IsDone():
        raise RuntimeError("OpenCascade failed to close LSRR source wire")
    wire = builder.Wire()
    BRepLib.BuildCurves3d_s(wire)
    return wire


def _lsrr_five_profiles(
    row: str,
) -> list[tuple[float, list[dict[str, float]], float]]:
    metadata = _lsrr_metadata()
    baseline = _read_csv(LSRR_CANONICAL / "geometry_baseline_volume_i.csv")
    measured: dict[float, list[dict[str, float]]] = {}
    for span in (0.02, 0.50, 0.98):
        values = [
            {
                "x_in": float(record["canonical_x_in"]),
                "yl_in": float(record["canonical_yl_in"]),
                "yu_in": float(record["canonical_yu_in"]),
            }
            for record in baseline
            if record["row"] == row
            and float(record["span_fraction"]) == span
        ]
        if len(values) != 53:
            raise ValueError(f"{row} {span}: expected 53 Volume-I records")
        measured[span] = values
    operating = metadata["operating"]
    hub = float(operating["annulus"]["hub_radius_in"])
    tip = (
        float(operating["annulus"]["casing_radius_in"])
        - float(operating["rotor_tip_clearance_in"])
        if row == "R1"
        else float(operating["annulus"]["casing_radius_in"])
    )
    radii = metadata["radii"]

    def interpolate(
        first_span: float, second_span: float, target_radius: float
    ) -> list[dict[str, float]]:
        first_radius = radii[(row, first_span)]
        second_radius = radii[(row, second_span)]
        weight = (target_radius - first_radius) / (second_radius - first_radius)
        return [
            {
                field: first[field] + weight * (second[field] - first[field])
                for field in ("x_in", "yl_in", "yu_in")
            }
            for first, second in zip(
                measured[first_span], measured[second_span], strict=True
            )
        ]

    return [
        (hub, interpolate(0.02, 0.50, hub), 0.0),
        (
            radii[(row, 0.02)],
            measured[0.02],
            (radii[(row, 0.02)] - hub) / (tip - hub),
        ),
        (
            radii[(row, 0.50)],
            measured[0.50],
            (radii[(row, 0.50)] - hub) / (tip - hub),
        ),
        (
            radii[(row, 0.98)],
            measured[0.98],
            (radii[(row, 0.98)] - hub) / (tip - hub),
        ),
        (tip, interpolate(0.50, 0.98, tip), 1.0),
    ]


def verify_lsrr_source_fidelity(cases_root: Path | None = None) -> dict[str, Any]:
    """Direct OCP point/curve audit at all five Volume-I radial stations."""
    root = cases_root or OPENGRID_ROOT / "cases"
    rows: dict[str, Any] = {}
    all_source_to_surface: list[float] = []
    all_surface_to_source: list[float] = []
    for row in ("S1", "R1", "S2"):
        path = root / f"lsrr/{row.lower()}.json"
        text = path.read_text(encoding="utf-8")
        spec = json.loads(text)
        leading_edge_in = _lsrr_metadata()["leading_edges"][row]
        station_reports: list[dict[str, Any]] = []
        for radius_in, records, span in _lsrr_five_profiles(row):
            source_wire = _lsrr_profile_wire(radius_in, leading_edge_in, records)
            section = min(
                spec["blade"]["sections"],
                key=lambda value: abs(value["span_fraction"] - span),
            )
            if abs(section["span_fraction"] - span) > 1.0e-12:
                raise AssertionError(f"{row}: missing source span {span}")
            u = np.asarray(section["u"], dtype=np.float64)
            evaluated_mm = (
                np.asarray(evaluate_blade_surface(text, span, u), dtype=float)
                / MM_TO_M
            )
            candidate_wire = _interpolated_section_wire(
                evaluated_mm, section["leading_edge_index"]
            )
            source_points_mm: list[list[float]] = []
            for record in records:
                axial = (leading_edge_in + record["x_in"]) * 25.4
                for field in ("yl_in", "yu_in"):
                    theta = record[field] / radius_in
                    source_points_mm.append(
                        [
                            radius_in * 25.4 * math.cos(theta),
                            radius_in * 25.4 * math.sin(theta),
                            axial,
                        ]
                    )
            source_points = np.asarray(source_points_mm)
            source_to_surface = _point_shape_distances_mm(
                source_points, candidate_wire
            )
            surface_to_source = _point_shape_distances_mm(
                evaluated_mm, source_wire
            )
            all_source_to_surface.extend(source_to_surface)
            all_surface_to_source.extend(surface_to_source)
            source_le = source_points[0]
            source_te = source_points[-2]
            candidate_le = evaluated_mm[section["leading_edge_index"]]
            candidate_te = 0.5 * (
                evaluated_mm[section["trailing_edge_indices"][0]]
                + evaluated_mm[section["trailing_edge_indices"][1]]
            )
            station_reports.append(
                {
                    "radius_in": radius_in,
                    "span_fraction": span,
                    "source_to_surface": _distance_summary_m(source_to_surface),
                    "surface_to_source": _distance_summary_m(surface_to_source),
                    "leading_edge_identity_m": float(
                        np.linalg.norm(candidate_le - source_le) * MM_TO_M
                    ),
                    "trailing_edge_identity_m": float(
                        np.linalg.norm(candidate_te - source_te) * MM_TO_M
                    ),
                }
            )
        rows[row] = {"stations": station_reports}
    report = {
        "threshold_m": 1.0e-6,
        "source_to_surface": _distance_summary_m(all_source_to_surface),
        "surface_to_source": _distance_summary_m(all_surface_to_source),
        "rows": rows,
    }
    report["passed"] = (
        report["source_to_surface"]["max_m"] <= report["threshold_m"]
        and report["surface_to_source"]["max_m"] <= report["threshold_m"]
        and max(
            station[identity]
            for row in rows.values()
            for station in row["stations"]
            for identity in (
                "leading_edge_identity_m",
                "trailing_edge_identity_m",
            )
        )
        <= report["threshold_m"]
    )
    return report


def _rotor37_stream_surface(faces: Sequence[Any], span_fraction: float) -> Any:
    """Revolve the meridional projection of an authoritative tensor-spline cut."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.BRepTools import BRepTools
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    surface = BRep_Tool.Surface_s(faces[0])
    _, _, v_min, v_max = BRepTools.UVBounds_s(faces[0])
    sample_count = 257
    values = TColgp_HArray1OfPnt(1, sample_count)
    for index in range(sample_count):
        parameter = v_min + (v_max - v_min) * index / (sample_count - 1)
        point = surface.Value(float(span_fraction), float(parameter))
        values.SetValue(
            index + 1,
            gp_Pnt(math.hypot(point.X(), point.Y()), 0.0, point.Z()),
        )
    interpolation = GeomAPI_Interpolate(values, False, 1.0e-8)
    interpolation.Perform()
    if not interpolation.IsDone():
        raise RuntimeError("OpenCascade could not build Rotor 37 stream meridian")
    edge = BRepBuilderAPI_MakeEdge(interpolation.Curve()).Edge()
    return BRepPrimAPI_MakeRevol(
        edge,
        gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)),
        2.0 * math.pi,
        True,
    ).Shape()


def _rotor37_reference_loop(
    faces: Sequence[Any], span_fraction: float
) -> np.ndarray:
    """Sample the exact selected-face iso-span curves through OpenCascade."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    pieces = [
        _edge_points(
            BRepBuilderAPI_MakeEdge(
                BRep_Tool.Surface_s(face).UIso(float(span_fraction))
            ).Edge(),
            deflection_mm=5.0e-6,
        )
        for face in faces
    ]
    return _chain_edges(pieces)


def _qt_case_geometry(
    case: str, spec: dict[str, Any]
) -> tuple[Path, float, float, Any]:
    if case == "lsrr/s1":
        return LSRR_MASTERS / "master-S1.step", 0.0, 0.0, lambda span: span
    if case == "rotor-37/rotor":
        return (
            REPO_ROOT / "designs/rotor-37/sources/rotor.step",
            float(spec["clearance"]["gap_m"]) / MM_TO_M,
            0.0,
            lambda span: span,
        )
    if case == "babyjet-t1/rotor":
        return (
            REPO_ROOT
            / "results/build123d/babyjet-t1/parts/turbine-rotor/handoff/"
            "babyjet-t1-turbine-rotor.step",
            float(spec["clearance"]["gap_m"]) / MM_TO_M,
            0.0,
            lambda span: span,
        )
    if case in ("stage-35/rotor", "stage-35/stator"):
        gap_mm = float(spec["clearance"]["gap_m"]) / MM_TO_M
        tip = spec["clearance"]["kind"] == "tip"
        return (
            REPO_ROOT / f"designs/stage-35/sources/{case.split('/')[1]}.step",
            gap_mm if tip else 0.0,
            0.0 if tip else gap_mm,
            lambda span: span,
        )
    raise KeyError(case)


def _side_face_reference_loop(
    faces: Sequence[_SideFace],
    le_edge: Any,
    te_edge: Any,
    span_fraction: float,
    radius: Any,
) -> np.ndarray:
    """Unregularized on-surface section of both side faces (TE -> LE -> TE), for spans where
    OpenCascade's boolean section of the trimmed faces is open."""
    le_point = _edge_on_stream_surface(le_edge, span_fraction, radius)
    te_point = _edge_on_stream_surface(te_edge, span_fraction, radius)
    clustering = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, SIDE_DENSE_POINTS)))
    sides = []
    for face in faces:
        chords = face.chord_le + clustering * (face.chord_te - face.chord_le)
        interior = [
            face.on_stream_surface(float(chord), span_fraction, radius)
            for chord in chords[1:-1]
        ]
        sides.append(np.vstack([le_point, *interior, te_point]))
    return np.vstack([sides[0][::-1], sides[1][1:]])


def verify_qt6_fidelity(
    case: str, cases_root: Path | None = None
) -> dict[str, Any]:
    """Audit 49 Rust-evaluated sections with direct OCP projection/distance.

    `passed` is the strict verdict (both directions within 1e-6 m of the authority at every audit
    span), except for the two-face Stage 35 rows, where D36 (ARCHITECTURE.md §10) applies: strict outside the
    declared zones, and inside them both directions within 1e-6 m of the regularized reference,
    built independently at each audit span from the authority faces (`_stage35_sections`,
    D36_REFERENCE_REFINEMENT times the spec's chordwise nodes).  Zones come from the authority
    criterion only.  `strict_passed` is always the strict all-span verdict."""
    root = cases_root or OPENGRID_ROOT / "cases"
    path = root / CASE_PATHS[case]
    text = path.read_text(encoding="utf-8")
    spec = json.loads(text)
    step, tip_gap_mm, hub_gap_mm, physical_span = _qt_case_geometry(case, spec)
    shape = _read_step(step)
    faces, component_index, component_count = _selected_blade(shape)
    blade = _compound(faces)
    if case == "rotor-37/rotor":
        source_span_bounds = _rotor37_source_span_bounds(
            faces, spec["hub"], spec["shroud"], tip_gap_mm
        )
        physical_span = lambda span: source_span_bounds[0] + span * (
            source_span_bounds[1] - source_span_bounds[0]
        )
    d36 = case in TWO_FACE_CASES
    if d36:
        side_faces, le_edge, te_edge, _, _ = _two_side_faces(shape)
        stream_radius = _stream_radius_function(
            spec["hub"], spec["shroud"], tip_gap_mm=tip_gap_mm, hub_gap_mm=hub_gap_mm
        )
        model = _stage35_sections(case.split("/")[1], spec["hub"], spec["shroud"])
    fallback_spans: list[float] = []
    newton_spans: list[float] = []
    newton_off_face_mm = 0.0
    node_to_surface_all: list[float] = []
    surface_to_curve_all: list[float] = []
    spans: list[dict[str, Any]] = []
    sections = spec["blade"]["sections"]
    anchor_spans = [float(section["span_fraction"]) for section in sections]
    audit_spans, minimum_anchor_distance = _audit_span_fractions(anchor_spans)
    knot_u = np.asarray(sections[0]["u"], dtype=np.float64)
    leading_edge_index = int(sections[0]["leading_edge_index"])
    audit_indices = np.linspace(0, len(knot_u) - 1, 257, dtype=np.int64)
    audit_u = knot_u[audit_indices]
    for span in audit_spans:
        evaluated_nodes_mm = (
            np.asarray(evaluate_blade_surface(text, span, audit_u), dtype=float)
            / MM_TO_M
        )
        node_to_surface = _point_face_projection_distances_mm(
            evaluated_nodes_mm, faces
        )
        curve_knots_mm = (
            np.asarray(evaluate_blade_surface(text, span, knot_u), dtype=float)
            / MM_TO_M
        )
        candidate_wire = _interpolated_section_wire(
            curve_knots_mm, leading_edge_index
        )
        if case == "rotor-37/rotor":
            authority_span = float(physical_span(span))
            _rotor37_stream_surface(faces, authority_span)
            reference_loop = _rotor37_reference_loop(faces, authority_span)
        else:
            stream = _stream_surface(
                spec["hub"],
                spec["shroud"],
                float(physical_span(span)),
                tip_gap_mm=tip_gap_mm,
                hub_gap_mm=hub_gap_mm,
            )
            deflection = 2.0e-5 if case == "lsrr/s1" else SECTION_DEFLECTION_MM
            try:
                reference_loop, _ = _exact_section_loop(
                    blade, stream, deflection_mm=deflection
                )
            except RuntimeError:
                try:
                    reference_loop, _ = _exact_section_loop(
                        blade, stream, deflection_mm=deflection, sample_on_blade_faces=True
                    )
                    fallback_spans.append(span)
                except RuntimeError:
                    if not d36:
                        raise
                    reference_loop = _side_face_reference_loop(
                        side_faces, le_edge, te_edge, float(physical_span(span)), stream_radius
                    )
                    sampled = reference_loop[::8]
                    off_face = np.minimum(
                        _point_shape_distances_mm(sampled, faces[0]),
                        _point_shape_distances_mm(sampled, faces[1]),
                    )
                    newton_spans.append(span)
                    newton_off_face_mm = max(newton_off_face_mm, float(off_face.max()))
        surface_to_curve = _point_shape_distances_mm(
            reference_loop, candidate_wire
        )
        chord_mm = float(np.ptp(curve_knots_mm[:, 2]))
        zone_fields: dict[str, Any] = {}
        if d36:
            criterion = model.criterion(span)
            zone = model.zone(span)
            zone_fields = {
                "d36_zone": zone is not None,
                "authority_criterion": model.criterion_holds(span),
                "authority_fold_m": max(side["fold_mm"] for side in criterion) * MM_TO_M,
                "authority_kink_deg": max(side["kink_max_deg"] for side in criterion),
                "regularization_weight": max(
                    (window.weight(span) for window in model.windows), default=0.0
                ),
            }
            if zone is not None:
                reference = model.section_mm(span, D36_REFERENCE_REFINEMENT)
                zone_fields["node_to_reference_max_m"] = float(
                    _polyline_distances_mm(evaluated_nodes_mm, reference).max() * MM_TO_M
                )
                zone_fields["reference_to_curve_max_m"] = float(
                    _point_shape_distances_mm(reference, candidate_wire).max() * MM_TO_M
                )
        node_to_surface_all.extend(node_to_surface)
        surface_to_curve_all.extend(surface_to_curve)
        spans.append(
            {
                "span_fraction": span,
                "physical_span_fraction": float(physical_span(span)),
                "node_to_surface_max_m": float(
                    node_to_surface.max(initial=0.0) * MM_TO_M
                ),
                "surface_to_curve_max_m": float(
                    surface_to_curve.max(initial=0.0) * MM_TO_M
                ),
                "chordal_deviation_m": float(
                    surface_to_curve.max(initial=0.0) * MM_TO_M
                ),
                "local_chord_m": chord_mm * MM_TO_M,
                "chordal_limit_m": 0.001 * chord_mm * MM_TO_M,
                **zone_fields,
            }
        )
    report = {
        "case": case,
        "step": _repo_path(step),
        "selected_component_index": component_index,
        "candidate_component_count": component_count,
        "span_count": len(spans),
        "stored_anchor_count": len(anchor_spans),
        "audit_span_count": len(audit_spans),
        "minimum_anchor_distance": minimum_anchor_distance,
        "all_audit_spans_non_knot": minimum_anchor_distance >= 1.0e-6,
        "audit_span_fractions": audit_spans,
        "evaluated_nodes_per_span": 257,
        "curve_knots_per_span": len(knot_u),
        "threshold_m": 1.0e-6,
        "node_to_surface": _distance_summary_m(node_to_surface_all),
        "surface_to_curve": _distance_summary_m(surface_to_curve_all),
        "chordal_deviation_max_m": max(
            span["chordal_deviation_m"] for span in spans
        ),
        "spans": spans,
    }
    grid_valid = (
        report["stored_anchor_count"] < report["audit_span_count"]
        and report["audit_span_count"] == report["span_count"] == 49
        and report["all_audit_spans_non_knot"]
    )
    threshold = report["threshold_m"]

    def strict(span: dict[str, Any]) -> bool:
        return (
            span["node_to_surface_max_m"] <= threshold
            and span["surface_to_curve_max_m"] <= threshold
            and span["chordal_deviation_m"] <= span["chordal_limit_m"]
        )

    report["strict_passed"] = grid_valid and all(strict(span) for span in spans)
    report["passed"] = report["strict_passed"]
    report["verdict_rule"] = "strict"
    if fallback_spans:
        report["reference_pcurve_fallback_spans"] = fallback_spans
    if newton_spans:
        report["reference_side_face_spans"] = newton_spans
        report["reference_side_face_off_trimmed_face_max_m"] = newton_off_face_mm * MM_TO_M
    if d36:
        outside = [span for span in spans if not span["d36_zone"]]
        inside = [span for span in spans if span["d36_zone"]]

        def matched(span: dict[str, Any]) -> bool:
            return (
                span["node_to_reference_max_m"] <= threshold
                and span["reference_to_curve_max_m"] <= threshold
                and span["reference_to_curve_max_m"] <= span["chordal_limit_m"]
            )

        report["d36"] = {
            "zones": [
                {"spans": list(band["band"]), "full_weight": list(band["plateau"])}
                for band in model.bands
            ],
            "reference_refinement": D36_REFERENCE_REFINEMENT,
            "outside": {
                "span_count": len(outside),
                "node_to_surface_max_m": max(
                    (span["node_to_surface_max_m"] for span in outside), default=0.0
                ),
                "surface_to_curve_max_m": max(
                    (span["surface_to_curve_max_m"] for span in outside), default=0.0
                ),
                "passed": all(strict(span) for span in outside),
            },
            "inside": {
                "span_count": len(inside),
                "node_to_reference_max_m": max(
                    (span["node_to_reference_max_m"] for span in inside), default=0.0
                ),
                "reference_to_curve_max_m": max(
                    (span["reference_to_curve_max_m"] for span in inside), default=0.0
                ),
                "strict_node_to_surface_max_m": max(
                    (span["node_to_surface_max_m"] for span in inside), default=0.0
                ),
                "strict_surface_to_curve_max_m": max(
                    (span["surface_to_curve_max_m"] for span in inside), default=0.0
                ),
                "passed": all(matched(span) for span in inside),
            },
        }
        report["verdict_rule"] = "D36"
        report["passed"] = (
            grid_valid
            and report["d36"]["outside"]["passed"]
            and report["d36"]["inside"]["passed"]
        )
    return report


def _selected_cases(value: str) -> list[str]:
    if value == "all":
        return list(CASE_PATHS)
    if value not in CASE_PATHS:
        raise ValueError(f"unknown case {value}; choose all or {sorted(CASE_PATHS)}")
    return [value]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    extract = subparsers.add_parser("extract", help="extract and seal case specs")
    extract.add_argument("--case", default="all")
    extract.add_argument("--output-root", type=Path, default=OPENGRID_ROOT / "cases")
    schema = subparsers.add_parser("schema", help="write the Rust-generated schema")
    schema.add_argument(
        "--output",
        type=Path,
        default=OPENGRID_ROOT / "schemas/BladeRowSpec.json",
    )
    arguments = parser.parse_args(argv)
    if arguments.command == "schema":
        write_schema(arguments.output)
        print(json.dumps({"schema": str(arguments.output)}, indent=2))
        return 0
    cases = _selected_cases(arguments.case)
    summary = extract_cases(cases, arguments.output_root)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
