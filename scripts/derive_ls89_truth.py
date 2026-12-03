#!/usr/bin/env python3
"""Derive the VKI LS89 evaluator geometry from TN 174's pinned OCR table.

Usage: python scripts/derive_ls89_truth.py <out-case-dir>

Only the explicitly damaged OCR fields are repaired. The manufacturing points
are interpolated, never fitted or smoothed. S in Table 1 is cumulative polygon
length (not spline arc length). Every geometric check reopens the written STEP.

TN 174's list of symbols calls 0.0105 c a trailing-edge *radius*; the check compares the
measured cap radius with it, and the profile is never adjusted to meet a check.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import shutil
import sys
from pathlib import Path

import numpy as np
from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_NurbsConvert,
    BRepBuilderAPI_Transform,
)
from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_NoError, BRepCheck_Shell
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.Geom import Geom_Plane
from OCP.GeomAbs import GeomAbs_BSplineSurface
from OCP.GeomAPI import GeomAPI_IntCS, GeomAPI_Interpolate, GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Ax1, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopoDS import TopoDS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from opencad.geomcheck import brep

SOURCE = ROOT / "truth/cases/ls-89/truth/raw/VKI-TN-174-text.txt"
SOURCE_SHA256 = "94a5da6054975239df09e3254ac405c9560ab2a7ddf201b78aaf6c30825d2fad"
CITATION = "Arts, Lambert de Rouvroit & Rutherford (1990), VKI Technical Note 174, Table 1"
CHORD_MM = 67.647
SPAN_MM = 100.0
PITCH_MM = 57.500  # 0.850 * c = 57.49995 mm, rounded as requested
THROAT_RATIO = 0.2207
TE_RADIUS_RATIO = 0.0105
FIELDS = ("x_mm", "y_mm", "s_mm", "s_over_side", "s_over_c")

# Context is unique in Table 1. NaN fields are reconstructed from redundancy
# after parsing, rather than substituting an assumed coordinate or ratio.
# side, x, field, original context, replacement context, damaged token
OCR_PATCHES = (
    ("suction", 3.339, "layout", "0.117 . 3.339", "0.117 3.339", "."),
    ("pressure", 8.903, "layout", "0.197 , 0.190", "0.197 0.190", ","),
    ("suction", 10.572, "layout", "0.236 . 10.572", "0.236 10.572", "."),
    ("pressure", 13.911, "s_over_side", "~OO", "nan", "~OO"),
    ("pressure", 14.467, "y_mm", "-13·956", "-13.956", "-13·956"),
    ("pressure", 15.580, "y_mm", "-1 5.058", "-15.058", "-1 5.058"),
    ("pressure", 18.177, "layout", "0.394,", "0.394", ","),
    ("pressure", 22.629, "y_mm", "-23.<W6", "nan", "-23.<W6"),
    ("pressure", 26.153, "s_over_side", "0 . .607", "0.607", "0 . .607"),
    ("pressure", 31.903, "s_over_side", "0.8 1", "nan", "0.8 1"),
    ("suction", 34.685, "s_over_c", '1."119', "1.119", '1."119'),
    ("suction", 36.169, "y_mm", "-48.17?", "nan", "-48.17?"),
    ("suction", 36.898, "s_mm", "85:887", "85.887", "85:887"),
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_table1(text: str) -> tuple[dict, list, dict]:
    block = text.split("x y S s/sSS SIC X Y S SIS PS SIC mm mm mm mm mm mm", 1)[1]
    block = block.split("Table 1 Manufacturing coordinates", 1)[0]
    for _, _, _, old, new, _ in OCR_PATCHES:
        if block.count(old) != 1:
            raise ValueError(f"Expected exactly one OCR fragment: {old!r}")
        block = block.replace(old, new)
    sides = {"suction": [], "pressure": []}
    swaps = []
    for line in block.splitlines():
        if not re.match(r"^\s*\|?\s*(?:-?\d|nan)", line):
            continue
        tokens = line.replace("|", " ").split()
        values = [float(token) for token in tokens]
        if len(values) % 5:
            raise ValueError(f"Incomplete Table 1 row: {line}")
        for offset in range(0, len(values), 5):
            side = ("suction", "pressure")[(offset // 5) % 2]
            row = dict(zip(FIELDS, values[offset : offset + 5]))
            row["row"] = len(sides[side]) + 1
            if row["x_mm"] < 0 or math.isnan(row["x_mm"]):
                raw = " ".join(tokens[offset : offset + 2])
                # Preserve the damaged original in the swapped-row audit too.
                raw = raw.replace("nan", "-23.<W6")
                row["x_mm"], row["y_mm"] = row["y_mm"], row["x_mm"]
                swaps.append((side, row["row"], raw))
            sides[side].append(row)
    if {s: len(rows) for s, rows in sides.items()} != {"suction": 206, "pressure": 199}:
        raise ValueError("Unexpected Table 1 row counts")

    predictions = {}
    for side, rows in sides.items():
        for i, row in enumerate(rows):
            if math.isnan(row["y_mm"]):
                previous, following = rows[i - 1], rows[i + 1]
                ds = row["s_mm"] - previous["s_mm"]
                dx = row["x_mm"] - previous["x_mm"]
                sign = math.copysign(1, following["y_mm"] - previous["y_mm"])
                predicted = previous["y_mm"] + sign * math.sqrt(ds * ds - dx * dx)
                row["y_mm"] = round(predicted, 3)
                predictions[side, row["row"]] = predicted
            if math.isnan(row["s_over_side"]):
                row["s_over_side"] = round(row["s_mm"] / rows[-1]["s_mm"], 3)
        xy = np.array([[r["x_mm"], r["y_mm"]] for r in rows])
        cumulative = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
        for i, (row, length) in enumerate(zip(rows, cumulative)):
            row["recomputed_s_mm"] = float(length)
            row["s_residual_mm"] = float(length - row["s_mm"])
            row["delta_s_residual_mm"] = row["s_residual_mm"] - rows[i - 1]["s_residual_mm"] if i else 0.0
        if not np.all(np.diff([r["s_mm"] for r in rows]) > 0):
            raise ValueError(f"Nonmonotone S on {side}")
        if max(abs(r["s_residual_mm"]) for r in rows) > 0.01:
            raise ValueError(f"Cumulative S check failed on {side}")
        for row in rows:
            if abs(row["s_over_c"] - row["s_mm"] / CHORD_MM) > 0.00051:
                raise ValueError(f"S/c redundancy failed: {side} row {row['row']}")
            # Both the numerator S and side-total denominator are rounded to
            # .001 mm as well as the displayed ratio being rounded to .001.
            ratio_tolerance = 0.0005 + 0.0005 * (1 + row["s_over_side"]) / (rows[-1]["s_mm"] - 0.0005)
            if abs(row["s_over_side"] - row["s_mm"] / rows[-1]["s_mm"]) > ratio_tolerance:
                raise ValueError(f"S/Sside redundancy failed: {side} row {row['row']}")
        if tuple(xy[0]) != (0.0, 0.0) or tuple(xy[-1]) != (36.461, -52.305):
            raise ValueError(f"Unexpected {side} endpoints")

    repairs = []
    for side, x, field, context, replacement, raw in OCR_PATCHES:
        row = next(r for r in sides[side] if r["x_mm"] == x)
        repaired = row.get(field, "removed stray punctuation")
        residual, units = row["s_residual_mm"], "mm (cumulative S)"
        method = "OCR punctuation/spacing; checked against cumulative S and normalized S"
        if field in ("s_over_side", "s_over_c"):
            divisor = sides[side][-1]["s_mm"] if field == "s_over_side" else CHORD_MM
            residual, units = row[field] - row["s_mm"] / divisor, "dimensionless"
            method = "S/Sside or S/c redundancy, rounded to three decimals"
        repair = {
            "table": 1,
            "side": side,
            "row": row["row"],
            "x_mm": x,
            "field": field,
            "raw": raw,
            "raw_context": context,
            "repaired": repaired,
            "residual": residual,
            "residual_units": units,
            "delta_s_residual_mm": row["delta_s_residual_mm"],
            "method": method,
        }
        if (side, row["row"]) in predictions:
            repair["method"] = "y_previous + sign(Delta y)*sqrt(Delta S^2 - Delta x^2); round to 0.001 mm"
            repair["unrounded_y_from_previous_mm"] = predictions[side, row["row"]]
        repairs.append(repair)
    for side, number, raw in swaps:
        row = sides[side][number - 1]
        repairs.append(
            {
                "table": 1,
                "side": side,
                "row": number,
                "x_mm": row["x_mm"],
                "field": "x_mm,y_mm",
                "raw": raw,
                "repaired": [row["x_mm"], row["y_mm"]],
                "residual": row["s_residual_mm"],
                "residual_units": "mm (cumulative S)",
                "delta_s_residual_mm": row["delta_s_residual_mm"],
                "method": "restore x,y order using axial spacing and cumulative S",
            }
        )
    repairs.sort(key=lambda r: (r["side"], r["row"], r["field"]))
    checks = {}
    for side, rows in sides.items():
        checks[side] = {
            "count": len(rows),
            "printed_length_mm": rows[-1]["s_mm"],
            "recomputed_length_mm": rows[-1]["recomputed_s_mm"],
            "max_abs_s_residual_mm": max(abs(r["s_residual_mm"]) for r in rows),
            "max_abs_delta_s_residual_mm": max(abs(r["delta_s_residual_mm"]) for r in rows),
            "max_abs_s_over_c_residual": max(abs(r["s_over_c"] - r["s_mm"] / CHORD_MM) for r in rows),
            "rows": rows,
        }
    return sides, repairs, checks


def parse_instruments(text: str) -> tuple[dict, list]:
    groups, notes = {}, []
    for table, start, end, count, suction_count in (
        (2, "Table 1 Manufacturing coordinates", "Table 2 Position", 27, 20),
        (3, "Table 2 Position", "Table 3 Position", 45, 27),
    ):
        block = text.split(start, 1)[1].split(end, 1)[0]
        raw = next(line for line in block.splitlines() if line.startswith("1 "))
        raw = re.sub(r"\b[oO]\.", "0.000", raw)
        notes.append(
            {
                "table": table,
                "row": 1,
                "raw": "o. o. o. o." if table == 2 else "O. O. O. O.",
                "repaired": [0.0] * 4,
                "residual": 0.0,
                "residual_units": "mm",
                "method": "origin shared with Table 1",
            }
        )
        if table == 2:
            raw = raw.replace("1.278jO.966", "1.278")
            notes.append(
                {
                    "table": 2,
                    "row": 20,
                    "raw": "1.278jO.966",
                    "repaired": [1.278, 0.966],
                    "residual": [1.278 - 86.463 / CHORD_MM, 0.966 - 65.349 / CHORD_MM],
                    "residual_units": "dimensionless",
                    "method": "dual suction/pressure S/c at shared TE; use suction S for tap 20",
                }
            )
        else:
            raw = raw.replace("25. 101", "25.101")
            notes.append(
                {
                    "table": 3,
                    "row": 38,
                    "raw": "25. 101",
                    "repaired": 25.101,
                    "residual": 25.101 / CHORD_MM - 0.371,
                    "residual_units": "dimensionless (S/c)",
                    "method": "join split S token; checked against printed S/c",
                }
            )
        tokens = raw.split()
        if len(tokens) != count * 5:
            raise ValueError(f"Table {table}: expected {count} complete rows")
        positions = []
        for i in range(count):
            number, x, y, s, ratio = tokens[5 * i : 5 * i + 5]
            if int(number) != i + 1:
                raise ValueError(f"Table {table}: wrong row number {number}")
            positions.append(
                {
                    "row": i + 1,
                    "side": "suction" if i < suction_count else "pressure",
                    "x_mm": float(x),
                    "y_mm": float(y),
                    "s_mm": float(s),
                    "printed_s_over_c": float(ratio),
                    "s_over_c_residual": float(ratio) - float(s) / CHORD_MM,
                }
            )
        groups[f"table{table}"] = positions
    notes.append(
        {
            "table": 3,
            "row": 11,
            "raw": "29.849 0.445",
            "repaired": 0.441,
            "residual": 0.441 - 29.849 / CHORD_MM,
            "residual_units": "dimensionless (S/c)",
            "method": "redundancy identifies inconsistent printed S/c; original retained in instrument audit; coordinates unchanged",
        }
    )
    return groups, notes


def profile_loop(sides: dict) -> np.ndarray:
    # Both sides include LE and TE; each appears only once in the closed curve.
    rows = sides["suction"] + list(reversed(sides["pressure"][1:-1]))
    return np.array([[r["x_mm"], r["y_mm"]] for r in rows])


def build_vane(loop: np.ndarray):
    points = TColgp_HArray1OfPnt(1, len(loop))
    for i, (x, y) in enumerate(loop, 1):
        points.SetValue(i, gp_Pnt(float(x), float(y), 0.0))
    interpolator = GeomAPI_Interpolate(points, True, 1e-9)
    interpolator.Perform()
    if not interpolator.IsDone():
        raise RuntimeError("Periodic interpolation failed")
    edge = BRepBuilderAPI_MakeEdge(interpolator.Curve()).Edge()
    wire = BRepBuilderAPI_MakeWire(edge).Wire()
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    prism = BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, SPAN_MM)).Shape()
    # Exact basis conversion (no approximation/refit) exposes the knot spans to
    # downstream OpenCascade volume integration, including brep.analyze_step.
    return BRepBuilderAPI_NurbsConvert(prism, True).Shape()


def write_step(shape, path: Path) -> None:
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
        raise RuntimeError("STEP transfer failed")
    # Fixed metadata makes repeat runs byte-identical; this is not an access date.
    header = APIHeaderSection_MakeHeader(writer.Model())
    header.SetName(TCollection_HAsciiString("ls89-vane.step"))
    header.SetTimeStamp(TCollection_HAsciiString("1990-01-01T00:00:00"))
    header.SetAuthorValue(1, TCollection_HAsciiString("VKI TN 174; derive_ls89_truth.py"))
    header.SetOrganizationValue(1, TCollection_HAsciiString("opencad"))
    header.Apply(writer.Model())
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("STEP write failed")


def write_stl(step: Path, path: Path) -> None:
    shape = brep.read_step(step)
    BRepMesh_IncrementalMesh(shape, 0.005, False, 0.05, False)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    if not writer.Write(shape, str(path)):
        raise RuntimeError("STL write failed")


def distance(shape1, shape2):
    result = BRepExtrema_DistShapeShape(shape1, shape2)
    result.Perform()
    if not result.IsDone() or not result.NbSolution():
        raise RuntimeError("OpenCascade distance calculation failed")
    return result


def point_distance(curve, x: float, y: float):
    projection = GeomAPI_ProjectPointOnCurve(gp_Pnt(x, y, SPAN_MM / 2), curve)
    if not projection.NbPoints():
        raise RuntimeError("OpenCascade point projection failed")
    return projection


def xyz(point) -> list[float]:
    return [point.X(), point.Y(), point.Z()]


def measure_step(step: Path, sides: dict, loop: np.ndarray, instruments: dict) -> dict:
    # Nothing below receives or reuses the construction curve or in-memory solid.
    shape = brep.read_step(step)
    # Independent Gauss-Kronrod measurement on the written NURBS STEP. The
    # export's exact NURBS conversion exposes all spans to this integrator and
    # to the repository's standard VolumeProperties integrator. Check both.
    props = GProp_GProps()
    integration_error = BRepGProp.VolumePropertiesGK_s(shape, props, 1e-9, True, True, True, True)
    if integration_error < 0:
        raise RuntimeError("OpenCascade Gauss-Kronrod volume integration failed")
    standard_props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, standard_props, 1e-7)
    surface_props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, surface_props, 1e-9)
    bbox_min, bbox_max = brep.bbox(shape)
    faces = [TopoDS.Face(f) for f in brep._explore(shape, TopAbs_FACE)]
    analysis = {
        "solids": len(brep.solids(shape)),
        "valid": BRepCheck_Analyzer(shape).IsValid(),
        "faces": len(faces),
        "bbox_min": bbox_min,
        "bbox_max": bbox_max,
        "bbox_size": [b - a for a, b in zip(bbox_min, bbox_max)],
        "volume": props.Mass(),
        "center_of_mass": xyz(props.CentreOfMass()),
        "surface_area": surface_props.Mass(),
        "volume_integration": "OpenCascade VolumePropertiesGK on reimported STEP; IsUseSpan=True",
        "volume_integration_relative_error_estimate": integration_error,
        "standard_volume_mm3": standard_props.Mass(),
        "standard_vs_gk_volume_relative_error": abs(standard_props.Mass() / props.Mass() - 1),
    }
    shells = brep._explore(shape, TopAbs_SHELL)
    analysis["closed"] = bool(shells) and all(
        BRepCheck_Shell(TopoDS.Shell(s)).Closed() == BRepCheck_NoError for s in shells
    )
    # Extract the exact planar isocurve of the STEP's ruled NURBS surface after
    # verifying its two V pole rows describe the same curve, translated in z.
    # A generic Section call can approximate otherwise exact intersections.
    lateral = [
        f
        for f in faces
        if BRepAdaptor_Surface(f).GetType() == GeomAbs_BSplineSurface
        and BRepAdaptor_Surface(f).UDegree() == 3
        and BRepAdaptor_Surface(f).VDegree() == 1
    ]
    if len(lateral) != 1:
        raise RuntimeError("Expected one cubic-by-linear ruled NURBS surface in written STEP")
    adaptor = BRepAdaptor_Surface(lateral[0])
    surface = BRep_Tool.Surface_s(lateral[0])
    if surface.NbVPoles() != 2:
        raise RuntimeError("Expected two pole rows along the straight extrusion")
    for i in range(1, surface.NbUPoles() + 1):
        a, b = surface.Pole(i, 1), surface.Pole(i, 2)
        if max(abs(a.X() - b.X()), abs(a.Y() - b.Y()), abs(abs(a.Z() - b.Z()) - SPAN_MM)) > 1e-8:
            raise RuntimeError("STEP extrusion pole rows do not differ by a pure 100 mm z translation")
    u0, v0 = adaptor.FirstUParameter(), adaptor.FirstVParameter()
    v_end = adaptor.LastVParameter()
    z_start, z_end = adaptor.Value(u0, v0).Z(), adaptor.Value(u0, v_end).Z()
    section_v = v0 + (SPAN_MM / 2 - z_start) * (v_end - v0) / (z_end - z_start)
    if not adaptor.FirstVParameter() < section_v < adaptor.LastVParameter():
        raise RuntimeError("STEP extrusion does not contain requested midspan")
    exact_curve = surface.VIso(section_v)
    edge = BRepBuilderAPI_MakeEdge(exact_curve).Edge()
    section = edge
    if any(abs(exact_curve.Pole(i).Z() - SPAN_MM / 2) > 1e-8 for i in range(1, exact_curve.NbPoles() + 1)):
        raise RuntimeError("STEP-derived section is not planar at z=50")
    curve = BRepAdaptor_Curve(edge)
    spline = curve.BSpline()
    p0, p1, v0, v1 = gp_Pnt(), gp_Pnt(), gp_Vec(), gp_Vec()
    curve.D1(curve.FirstParameter(), p0, v0)
    curve.D1(curve.LastParameter(), p1, v1)
    internal_c = min(spline.Degree() - spline.Multiplicity(i) for i in range(2, spline.NbKnots()))
    continuity = {
        "degree": spline.Degree(),
        "periodic": spline.IsPeriodic(),
        "internal_min_continuity_order": internal_c,
        "seam_position_gap_mm": p0.Distance(p1),
        "seam_derivative_gap": v0.Subtracted(v1).Magnitude(),
        "seam_tangent_angle_deg": math.degrees(v0.Angle(v1)),
        "edge_closed": BRep_Tool.IsClosed_s(edge),
    }
    continuity["at_least_c1"] = bool(
        internal_c >= 1
        and continuity["edge_closed"]
        and continuity["seam_position_gap_mm"] < 1e-7
        and continuity["seam_derivative_gap"] < 1e-7
    )
    wire = BRepBuilderAPI_MakeWire(edge).Wire()
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    area_props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, area_props, 1e-9)
    area = abs(area_props.Mass())
    polygon_area = (
        abs(float(np.dot(loop[:, 0], np.roll(loop[:, 1], -1)) - np.dot(loop[:, 1], np.roll(loop[:, 0], -1)))) / 2
    )

    projected_le = point_distance(exact_curve, 0.0, 0.0).NearestPoint()
    projected_te = point_distance(exact_curve, 36.461, -52.305).NearestPoint()
    dx, dy = projected_te.X() - projected_le.X(), projected_te.Y() - projected_le.Y()
    angle = math.atan2(dy, dx)
    rotation = gp_Trsf()
    rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), -angle)
    aligned = BRepBuilderAPI_Transform(section, rotation, True).Shape()
    lo, hi = brep.bbox(aligned)

    table1_distances = []
    for side, rows in sides.items():
        for row in rows:
            result = point_distance(exact_curve, row["x_mm"], row["y_mm"])
            table1_distances.append({"side": side, "row": row["row"], "distance_mm": result.LowerDistance()})
    for positions in instruments.values():
        for row in positions:
            result = point_distance(exact_curve, row["x_mm"], row["y_mm"])
            row["distance_mm"] = result.LowerDistance()
            row["closest_point_mm"] = xyz(result.NearestPoint())

    # Diagnostic circumcircle through three widely separated cap landmarks,
    # each projected onto the written section. This does NOT alter the geometry.
    cap_landmarks = [(36.985, -51.637), (36.268, -52.344), (35.560, -51.829)]
    cap = np.array([xyz(point_distance(exact_curve, x, y).NearestPoint())[:2] for x, y in cap_landmarks])
    center = np.linalg.solve(2 * (cap[1:] - cap[0]), np.sum(cap[1:] ** 2, axis=1) - np.sum(cap[0] ** 2))
    radius = float(np.linalg.norm(cap[0] - center))
    # Radial discrepancy on all tabulated points of the rounded cap bounds the
    # usefulness of this measurement on a rounded, non-exactly-circular profile.
    cap_rows = sides["suction"][-7:] + sides["pressure"][-7:-1]
    cap_projected = np.array(
        [xyz(point_distance(exact_curve, r["x_mm"], r["y_mm"]).NearestPoint())[:2] for r in cap_rows]
    )
    max_radial_residual = float(np.max(np.abs(np.linalg.norm(cap_projected - center, axis=1) - radius)))

    # Also measure an actual profile width, without treating the cap as a circle:
    # intersect the imported curve with a plane through that measured center,
    # normal to the chord. The section intersections give the transverse width.
    width_plane = Geom_Plane(gp_Pln(gp_Pnt(float(center[0]), float(center[1]), SPAN_MM / 2), gp_Dir(dx, dy, 0)))
    intersections = GeomAPI_IntCS(exact_curve, width_plane)
    if not intersections.IsDone() or intersections.NbPoints() != 2:
        raise RuntimeError("Expected two intersections across the trailing-edge cap")
    width_points = [intersections.Point(i) for i in (1, 2)]
    thickness = width_points[0].Distance(width_points[1])

    translation = gp_Trsf()
    translation.SetTranslation(gp_Vec(0, PITCH_MM, 0))
    neighbour = BRepBuilderAPI_Transform(section, translation, True).Shape()
    throat_result = distance(section, neighbour)
    throat = throat_result.Value()
    result = {
        "step": analysis,
        "midspan": {
            "z_mm": SPAN_MM / 2,
            "edges": 1,
            "section_method": "exact VIso at z=50 of reimported ruled NURBS; both pole rows verified as a pure spanwise translation",
            "continuity": continuity,
            "area_mm2": area,
            "table1_polygon_area_mm2": polygon_area,
            "expected_polygon_volume_mm3": polygon_area * SPAN_MM,
            "volume_relative_error": abs(analysis["volume"] / (polygon_area * SPAN_MM) - 1),
            "volume_vs_section_relative_error": abs(analysis["volume"] / (area * SPAN_MM) - 1),
            "chord_extent_mm": hi[0] - lo[0],
            "chord_projection_min_max_mm": [lo[0], hi[0]],
            "chord_definition": "extent of STEP midspan section along projected Table 1 LE-to-TE direction",
            "le_to_te_distance_mm": projected_le.Distance(projected_te),
            "signed_stagger_deg": math.degrees(angle),
            "stagger_deg": abs(math.degrees(angle)),
            "leading_edge_mm": xyz(projected_le),
            "trailing_edge_mm": xyz(projected_te),
            "table1_max_distance_mm": max(r["distance_mm"] for r in table1_distances),
            "table1_point_distances": table1_distances,
            "table2_max_distance_mm": max(r["distance_mm"] for r in instruments["table2"]),
            "table3_max_distance_mm": max(r["distance_mm"] for r in instruments["table3"]),
            "instruments": instruments,
        },
        "trailing_edge": {
            "measurement": "circumcircle of three cap landmarks projected onto STEP midspan; diameter = 2*radius",
            "landmarks_mm": cap.tolist(),
            "circumcenter_mm": center.tolist(),
            "radius_mm": radius,
            "diameter_mm": 2 * radius,
            "radius_over_c": radius / CHORD_MM,
            "diameter_over_c": 2 * radius / CHORD_MM,
            "thickness_mm": thickness,
            "thickness_over_c": thickness / CHORD_MM,
            "thickness_definition": "actual STEP profile width normal to LE-to-TE direction through measured cap circumcenter",
            "thickness_intersections_mm": [xyz(p) for p in width_points],
            "max_tabulated_cap_radial_residual_mm": max_radial_residual,
            "source_radius_mm": TE_RADIUS_RATIO * CHORD_MM,
            "source_radius_over_c": TE_RADIUS_RATIO,
            "source_note": "TN 174 List of symbols identifies leading-edge and trailing-edge radius; 0.0105*c is not diameter/thickness",
        },
        "throat": {
            "measurement": "OpenCascade minimum edge-to-edge distance of STEP midspan and its +y pitch translation",
            "pitch_mm": PITCH_MM,
            "unrounded_0_850_c_mm": 0.850 * CHORD_MM,
            "distance_mm": throat,
            "over_c": throat / CHORD_MM,
            "source_over_c": THROAT_RATIO,
            "source_mm": THROAT_RATIO * CHORD_MM,
            "difference_mm": throat - THROAT_RATIO * CHORD_MM,
            "on_vane_mm": xyz(throat_result.PointOnShape1(1)),
            "on_neighbour_mm": xyz(throat_result.PointOnShape2(1)),
            "forced": False,
        },
    }
    m = result["midspan"]
    checks = {
        "one_valid_closed_solid": analysis["solids"] == 1 and analysis["valid"] and analysis["closed"],
        "span_0_to_100_mm": abs(analysis["bbox_min"][2]) < 1e-6 and abs(analysis["bbox_max"][2] - SPAN_MM) < 1e-6,
        "closed_profile_at_least_c1": continuity["at_least_c1"],
        "volume_within_0_2_percent": m["volume_relative_error"] <= 0.002,
        "standard_and_gk_volume_agree": analysis["standard_vs_gk_volume_relative_error"] <= 1e-8,
        "chord_67_647_plus_minus_0_2_mm": abs(m["chord_extent_mm"] - CHORD_MM) <= 0.2,
        "stagger_55_plus_minus_0_3_deg": abs(m["stagger_deg"] - 55.0) <= 0.3,
        "table1_points_within_0_01_mm": m["table1_max_distance_mm"] <= 0.01,
        "table2_taps_within_0_02_mm": m["table2_max_distance_mm"] <= 0.02,
        "table3_films_within_0_02_mm": m["table3_max_distance_mm"] <= 0.02,
        "source_te_radius_0_0105c_plus_minus_0_001c": abs(radius / CHORD_MM - TE_RADIUS_RATIO) <= 0.001,
    }
    result["acceptance"] = {
        "checks": {k: bool(v) for k, v in checks.items()},
        "all_requested_checks_pass": all(checks.values()),
        "failed_checks": [k for k, passed in checks.items() if not passed],
        "trailing_edge_note": "TN 174 gives 0.0105 c as the trailing-edge radius (its list of symbols); the profile width there is about 0.021 c.",
    }
    return result


def write_csv(path: Path, sides: dict, repairs: list, instrument_notes: list) -> None:
    output = io.StringIO(newline="")
    output.write(f"# Source: {CITATION}; x,y,S in mm.\n")
    output.write(f"# Pinned OCR: truth/raw/{SOURCE.name}; sha256={SOURCE_SHA256}\n")
    output.write("# Frame: x axial, y pitchwise, z spanwise; LE=(0,0), TE=(36.461,-52.305); span=100 mm.\n")
    output.write("# S is cumulative polygon distance from LE on each side, not spline arc length.\n")
    output.write(
        "# Curve: periodic interpolating cubic B-spline, C1 at closure, C2 internally; duplicate LE/TE merged.\n"
    )
    output.write("# Source 0.0105c denotes TE radius; its diameter is about 0.021c. No geometry adjustment made.\n")
    for repair in repairs:
        output.write("# repair " + json.dumps(repair, sort_keys=True) + "\n")
    for note in instrument_notes:
        output.write("# instrumentation_note " + json.dumps(note, sort_keys=True) + "\n")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["side", "x_mm", "y_mm", "s_mm"])
    for side, rows in sides.items():
        for row in rows:
            writer.writerow([side] + [f"{row[field]:.3f}" for field in FIELDS[:3]])
    path.write_text(output.getvalue(), encoding="utf-8")


def derive(out_case_dir: Path) -> dict:
    if sha256(SOURCE) != SOURCE_SHA256:
        raise ValueError("Pinned OCR hash changed; review the table parser before regenerating truth")
    text = SOURCE.read_text(encoding="utf-8")
    sides, repairs, table_checks = parse_table1(text)
    instruments, instrument_notes = parse_instruments(text)
    for repair in repairs + instrument_notes:
        print("REPAIR", json.dumps(repair, sort_keys=True))
    truth, inputs = out_case_dir / "truth", out_case_dir / "inputs"
    truth.mkdir(parents=True, exist_ok=True)
    inputs.mkdir(parents=True, exist_ok=True)
    csv_path, step_path, stl_path = (truth / f"ls89-{name}" for name in ("profile.csv", "vane.step", "vane.stl"))
    write_csv(csv_path, sides, repairs, instrument_notes)
    loop = profile_loop(sides)
    write_step(build_vane(loop), step_path)
    write_stl(step_path, stl_path)
    checks = measure_step(step_path, sides, loop, instruments)
    checks.update(
        {
            "source": {"citation": CITATION, "path": f"truth/raw/{SOURCE.name}", "sha256": SOURCE_SHA256},
            "units": "mm; area mm2; volume mm3; angles degrees",
            "construction": {
                "method": "OpenCascade GeomAPI_Interpolate periodic cubic through every point; straight +z extrusion; exact NURBS basis conversion for export (no refit)",
                "unique_profile_points": len(loop),
                "interpolation_tolerance_mm": 1e-9,
                "span_mm": SPAN_MM,
                "stl_linear_deflection_mm": 0.005,
                "stl_angular_deflection_rad": 0.05,
            },
            "table1_redundancy": table_checks,
            "repairs": repairs,
            "instrumentation_notes": instrument_notes,
        }
    )
    checks["acceptance"]["checks"]["table1_cumulative_s_within_0_01_mm"] = all(
        item["max_abs_s_residual_mm"] <= 0.01 for item in table_checks.values()
    )
    for path in (csv_path, step_path):
        shutil.copyfile(path, inputs / path.name)
        if path.read_bytes() != (inputs / path.name).read_bytes():
            raise RuntimeError(f"Input copy differs: {path.name}")
    checks["files"] = {
        str(path.relative_to(out_case_dir)): {"sha256": sha256(path), "bytes": path.stat().st_size}
        for path in (csv_path, step_path, stl_path, inputs / csv_path.name, inputs / step_path.name)
    }
    checks["acceptance"]["checks"]["input_copies_byte_identical"] = True
    (truth / "geometry-checks.json").write_text(json.dumps(checks, indent=2, sort_keys=True, allow_nan=False) + "\n")
    m = checks["midspan"]
    summary = {
        "step": checks["step"],
        "midspan": {k: v for k, v in m.items() if k not in ("table1_point_distances", "instruments")},
        "table1_redundancy": {s: {k: v for k, v in r.items() if k != "rows"} for s, r in table_checks.items()},
        "trailing_edge": checks["trailing_edge"],
        "throat": checks["throat"],
        "acceptance": checks["acceptance"],
    }
    print(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False))
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_case_dir", type=Path)
    args = parser.parse_args()
    checks = derive(args.out_case_dir)
    # A generated reference is useful even when a contradictory requested check
    # fails. Return nonzero so automation cannot mistake it for full acceptance.
    if not checks["acceptance"]["all_requested_checks_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
