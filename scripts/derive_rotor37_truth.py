#!/usr/bin/env python3
"""Derive NASA Rotor 37 evaluator solids from the published MERIDL table.

Usage: python scripts/derive_rotor37_truth.py <out-case-dir>

OpenCascade geometry, millimetres, machine axis +z, hub blade LE at z=0.
The MERIDL rows are NOT constant-radius cuts: their full (z,r,theta) is
retained. Two tensor cubic interpolants loft through the 21 closed sections.
Root/tip extensions are trimmed by the flowpath. No fillet is invented.
This intentionally standalone evaluator derivation does not run the pipeline.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import re
import shutil
from pathlib import Path

import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFill import BRepFill
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
from OCP.Geom import Geom_BSplineCurve, Geom_BSplineSurface, Geom_CylindricalSurface, Geom_SurfaceOfRevolution
from OCP.GeomAbs import GeomAbs_SurfaceOfRevolution
from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.TopTools import TopTools_HSequenceOfShape, TopTools_ListOfShape
from scipy.integrate import quad
from scipy.interpolate import CubicSpline, RectBivariateSpline, make_interp_spline
from scipy.optimize import brentq, minimize_scalar

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "truth/cases/rotor-37/truth/raw/rotor37-exp/Rotor37_exp/Rotor37 Geometry.txt"
CLEARANCE = 0.356
INNER = 150.0
FRONT, REAR = -2.46, 45.21
ZMIN, ZMAX = -60.0, 130.0
AXIS = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))


def log(message):
    print(message, flush=True)


def load_source(path=SOURCE):
    numbers = []
    for line in path.read_text().splitlines():
        try:
            row = [float(x) for x in line.split()]
        except ValueError:
            continue
        numbers.extend(row)
    nh, nt = map(int, numbers[:2])
    at = 2
    hub = np.array(numbers[at : at + 2 * nh]).reshape(2, nh).T * 25.4
    at += 2 * nh
    casing = np.array(numbers[at : at + 2 * nt]).reshape(2, nt).T * 25.4
    at += 2 * nt
    nblade, ncut, npoint = map(int, numbers[at : at + 3])
    data = np.array(numbers[at + 3 :]).reshape(4, ncut, npoint)
    assert (nblade, ncut, npoint) == (36, 21, 61)
    data[:2] *= 25.4
    shift = float(data[0, 0, 0])
    data[0] -= shift
    hub[:, 0] -= shift
    casing[:, 0] -= shift
    # The scalar MERIDL format does not specify handedness. Mirror its angle
    # into RHS CAD theta to match the rig's CCW rotation viewed upstream
    # (Suder TM107310, printed p79): +omega_z with downstream +z.
    data[2:] *= -1
    return hub, casing, data, shift


def occ_array(values, cls):
    a = cls(1, len(values))
    for i, x in enumerate(values, 1):
        a.SetValue(i, x.item() if isinstance(x, np.generic) else x)
    return a


def knots(spline):
    k, m = np.unique(spline.t, return_counts=True)
    return occ_array(k, TColStd_Array1OfReal), occ_array(m, TColStd_Array1OfInteger)


def occ_curve(spline):
    p = TColgp_Array1OfPnt(1, len(spline.c))
    for i, xyz in enumerate(spline.c, 1):
        p.SetValue(i, gp_Pnt(*xyz))
    k, m = knots(spline)
    return Geom_BSplineCurve(p, k, m, spline.k)


class FlowCurve:
    """Exact piecewise cubic r(z); constants beyond published endpoints."""

    def __init__(self, table):
        self.table = table
        self.spline = CubicSpline(table[:, 0], table[:, 1])

    def __call__(self, z):
        return self.spline(np.clip(z, *self.table[[0, -1], 0]))

    def edge(self, a, b, delta=0):
        # Construct from the SAME global spline before trimming. Adjacent rings
        # consequently meet on exactly the same meridian at either joint.
        xyz = np.column_stack((self.table[:, 1] + delta, np.zeros(len(self.table)), self.table[:, 0]))
        c = occ_curve(make_interp_spline(self.table[:, 0], xyz))
        return BRepBuilderAPI_MakeEdge(c, a, b).Edge()

    def edges(self, a, b, delta=0):
        first, last = self.table[[0, -1], 0]
        out = []
        if a < first:
            out.append(line((self(a) + delta, 0, a), (self(a) + delta, 0, min(b, first))))
        lo, hi = max(a, first), min(b, last)
        if lo < hi:
            out.append(self.edge(lo, hi, delta))
        if b > last:
            out.append(line((self(b) + delta, 0, max(a, last)), (self(b) + delta, 0, b)))
        return out


def line(a, b):
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*a), gp_Pnt(*b)).Edge()


def ring(flow, a, b, *, inner=INNER, offset=0, wall=None):
    """Revolve an annular meridian; wall gives a constant radial thickness."""
    w = BRepBuilderAPI_MakeWire()
    outer_delta = offset if wall is None else wall
    for e in flow.edges(a, b, outer_delta):
        w.Add(e)
    ri_a = inner if wall is None else float(flow(a))
    ri_b = inner if wall is None else float(flow(b))
    w.Add(line((flow(b) + outer_delta, 0, b), (ri_b, 0, b)))
    if wall is None:
        w.Add(line((inner, 0, b), (inner, 0, a)))
    else:
        for e in reversed(flow.edges(a, b)):
            w.Add(TopoDS.Edge_s(e.Reversed()))
    w.Add(line((ri_a, 0, a), (flow(a) + outer_delta, 0, a)))
    face = BRepBuilderAPI_MakeFace(w.Wire(), True).Face()
    shape = BRepPrimAPI_MakeRevol(face, AXIS, 2 * math.pi).Shape()
    assert BRepCheck_Analyzer(shape).IsValid(), "invalid revolved ring"
    return shape


def entities(shape, kind):
    exp = TopExp_Explorer(shape, kind)
    while exp.More():
        yield exp.Current()
        exp.Next()


def volume(shape):
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p, 1e-8, False, False)
    return p.Mass()


def boolean(cls, a, b):
    op = cls(a, b)
    op.SetRunParallel(False)
    op.Build()
    assert op.IsDone(), cls.__name__
    shape = op.Shape()
    assert BRepCheck_Analyzer(shape).IsValid(), f"invalid {cls.__name__}"
    return shape


def blade_loft(data):
    # Common parameters on both surfaces guarantee identical LE and TE seams.
    # Span extrapolation is only 2%: root cap is within the hub and tip cap
    # outside the casing. All 21 original rows remain interpolated exactly.
    u0 = np.linspace(0, 1, data.shape[1])
    u = np.r_[-0.02, u0, 1.02]
    ext = CubicSpline(u0, data, axis=1)(u)
    xyz = []
    for side in (2, 3):
        xyz.append(np.stack((ext[1] * np.cos(ext[side]), ext[1] * np.sin(ext[side]), ext[0]), axis=-1))
    ds = np.mean([np.linalg.norm(np.diff(p, axis=1), axis=2).mean(axis=0) for p in xyz], axis=0)
    v = np.r_[0, np.cumsum(ds)]
    v /= v[-1]
    surfaces = []
    for points in xyz:
        sv = make_interp_spline(v, points, axis=1)
        # scipy places the interpolation axis first in its coefficient array.
        su = make_interp_spline(u, np.moveaxis(sv.c, 0, 1), axis=0)
        poles = TColgp_Array2OfPnt(1, su.c.shape[0], 1, su.c.shape[1])
        for i in range(su.c.shape[0]):
            for j in range(su.c.shape[1]):
                poles.SetValue(i + 1, j + 1, gp_Pnt(*su.c[i, j]))
        ku, mu = knots(su)
        kv, mv = knots(sv)
        surfaces.append(Geom_BSplineSurface(poles, ku, kv, mu, mv, 3, 3))
    sewing = BRepBuilderAPI_Sewing(1e-6)
    for surface in surfaces:
        sewing.Add(BRepBuilderAPI_MakeFace(surface, 1e-7).Face())
    for end in (u[0], u[-1]):
        edges = [BRepBuilderAPI_MakeEdge(s.UIso(float(end))).Edge() for s in surfaces]
        sewing.Add(BRepFill.Face_s(*edges))
    sewing.Perform()
    shell = TopoDS.Shell_s(sewing.SewedShape())
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    BRepLib.OrientClosedSolid_s(solid)
    assert BRepCheck_Analyzer(solid).IsValid(), "invalid blade loft"
    assert BRep_Tool.IsClosed_s(shell), "open blade loft"
    log(f"Blade loft: {volume(solid):.6f} mm3")
    return solid


def patterned_fuse(hub, blade):
    tools = TopTools_ListOfShape()
    for k in range(36):
        t = gp_Trsf()
        t.SetRotation(AXIS, k * 2 * math.pi / 36)
        tools.Append(BRepBuilderAPI_Transform(blade, t, True).Shape())
    args = TopTools_ListOfShape()
    args.Append(hub)
    op = BRepAlgoAPI_Fuse()
    op.SetArguments(args)
    op.SetTools(tools)
    op.SetRunParallel(False)
    op.Build()
    assert op.IsDone()
    result = op.Shape()
    assert BRepCheck_Analyzer(result).IsValid()
    assert len(list(entities(result, TopAbs_SOLID))) == 1
    return result


def write_step(shape, path):
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPControl_Writer()
    transfer = w.Transfer(shape, STEPControl_AsIs)
    status = w.Write(str(path))
    if transfer != IFSelect_RetDone or status != IFSelect_RetDone:
        raise RuntimeError(f"STEP export failed: {path}")
    # STEP's wall-clock timestamp is not geometry; pin it for reproducibility.
    text = path.read_text()
    text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", "1970-01-01T00:00:00", text)
    path.write_text(text)


def read_step(path):
    r = STEPControl_Reader()
    if r.ReadFile(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"STEP import failed: {path}")
    r.TransferRoots()
    return r.OneShape()


def write_stl(shape, path):
    BRepMesh_IncrementalMesh(shape, 0.02, False, 0.12, False)
    w = StlAPI_Writer()
    w.ASCIIMode = False
    if not w.Write(shape, str(path)):
        raise RuntimeError(f"STL export failed: {path}")


def csv_files(truth, hub, casing, data):
    with (truth / "rotor37-sections.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["cut", "i", "z_mm", "r_mm", "theta1_rad", "theta2_rad"])
        for cut in range(data.shape[1]):
            for i in range(data.shape[2]):
                w.writerow([cut, i, *[f"{v:.10f}" for v in data[:, cut, i]]])
    with (truth / "rotor37-flowpath.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["curve", "z_mm", "r_mm"])
        for label, table in (("hub", hub), ("casing", casing)):
            for z, r in table:
                w.writerow([label, f"{z:.10f}", f"{r:.10f}"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out_case_dir", type=Path)
    p.add_argument("--verify-only", action="store_true", help="re-read existing STEPs without rebuilding")
    a = p.parse_args()
    truth, inputs = a.out_case_dir / "truth", a.out_case_dir / "inputs"
    truth.mkdir(parents=True, exist_ok=True)
    inputs.mkdir(parents=True, exist_ok=True)
    h, c, data, shift = load_source()
    if a.verify_only:
        report = verify(truth, data, h, c, shift)
        (truth / "geometry-checks.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        log(json.dumps(report["acceptance"], indent=2))
        return
    hub, casing = FlowCurve(h), FlowCurve(c)
    csv_files(truth, h, c, data)
    log("Building hub and casing rings")
    rotating_hub = ring(hub, FRONT, REAR)
    shapes = {
        "hub_front": ring(hub, ZMIN, FRONT),
        "hub_rear": ring(hub, REAR, ZMAX),
        "casing": ring(casing, ZMIN, ZMAX, wall=10),
    }
    blade = blade_loft(data)
    log("Trimming blade along the casing meridian")
    blade = boolean(BRepAlgoAPI_Common, blade, ring(casing, ZMIN, ZMAX, inner=0, offset=-CLEARANCE))
    log("Fusing 36 blades into hub")
    shapes["rotor"] = patterned_fuse(rotating_hub, blade)
    for name, shape in shapes.items():
        log(f"Writing {name}: {volume(shape):.6f} mm3")
        write_step(shape, truth / f"{name}.step")
        write_stl(shape, truth / f"{name}.stl")
    for name in (
        "rotor.step",
        "hub_front.step",
        "hub_rear.step",
        "casing.step",
        "rotor37-sections.csv",
        "rotor37-flowpath.csv",
    ):
        shutil.copyfile(truth / name, inputs / name)
    log("Re-reading exported STEPs for independent verification")
    report = verify(truth, data, h, c, shift)
    (truth / "geometry-checks.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    log(json.dumps(report["acceptance"], indent=2))


def compound(items):
    b = BRep_Builder()
    s = TopoDS_Compound()
    b.MakeCompound(s)
    for item in items:
        b.Add(s, item)
    return s


def xyz(z, r, theta):
    return np.array([r * np.cos(theta), r * np.sin(theta), z])


def distance(a, b):
    d = BRepExtrema_DistShapeShape(a, b)
    assert d.IsDone()
    return d.Value()


def point_shape(point):
    return BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()


def point_distance(point, shape):
    return distance(point_shape(point), shape)


def section(shape, z):
    op = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)))
    assert op.IsDone()
    return op.Shape()


def edge_points(shape, count=401):
    points = []
    for edge in entities(shape, TopAbs_EDGE):
        c = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
        for t in np.linspace(c.FirstParameter(), c.LastParameter(), count):
            p = c.Value(float(t))
            points.append([p.X(), p.Y(), p.Z()])
    return np.array(points)


def vertices(shape):
    return np.array([BRep_Tool.Pnt_s(TopoDS.Vertex_s(v)).Coord() for v in entities(shape, TopAbs_VERTEX)])


def section_metrics(p1, p2):
    # Correspondence-independent, equal chord-coordinate normal thickness.
    # The projection plane contains the 3D endpoint chord and the local
    # circumferential tangent; positive stagger is relative to downstream +z.
    both = np.concatenate((p1, p2))
    le = both[np.argmin(both[:, 2])]
    te = both[np.argmax(both[:, 2])]
    chord_vector = te - le
    chord = np.linalg.norm(chord_vector)
    along = chord_vector / chord
    theta = (math.atan2(le[1], le[0]) + math.atan2(te[1], te[0])) / 2
    n = np.array([-math.sin(theta), math.cos(theta), 0])
    n -= np.dot(n, along) * along
    n /= np.linalg.norm(n)
    funcs = []
    ranges = []
    for points in (p1, p2):
        q = (points - le) @ along
        height = (points - le) @ n
        order = np.argsort(q)
        q, indices = np.unique(q[order], return_index=True)
        height = height[order][indices]
        funcs.append(CubicSpline(q, height))
        ranges.append((q[0], q[-1]))
    lo, hi = max(r[0] for r in ranges), min(r[1] for r in ranges)
    xs = np.linspace(lo, hi, 4001)
    ts = np.abs(funcs[0](xs) - funcs[1](xs))
    i = int(np.argmax(ts))
    res = minimize_scalar(
        lambda x: -abs(float(funcs[0](x) - funcs[1](x))),
        bounds=(xs[max(0, i - 1)], xs[min(len(xs) - 1, i + 1)]),
        method="bounded",
    )
    return {
        "chord_mm": float(chord),
        "stagger_deg": float(np.degrees(np.arccos(chord_vector[2] / chord))),
        "maximum_normal_thickness_mm": float(-res.fun),
        "thickness_maximum_x_over_chord": float(res.x / chord),
        "leading_edge_radius_mm": float(np.linalg.norm(le[:2])),
    }


def independent_quadrature(data, hub, casing, order):
    """Cylindrical change-of-variables integral; no OCC or CAD interpolant."""
    s, t = np.arange(21), np.arange(61)
    fs = [RectBivariateSpline(s, t, d) for d in data]
    z, r, t1, t2 = fs
    xg, wg = np.polynomial.legendre.leggauss(order)
    total = 0.0
    for ti in range(60):
        for q, wt in zip((xg + 1) / 2 + ti, wg / 2):

            def clearance(sv, q=q):
                return float(casing(z.ev(sv, q)) - CLEARANCE - r.ev(sv, q))

            top = brentq(clearance, 19, 20, xtol=1e-12)

            def lower(sv, q=q):
                return float(r.ev(sv, q) - hub(z.ev(sv, q)))

            bottom = brentq(lower, 0, 1, xtol=1e-12) if lower(0) < 0 else 0.0
            intervals = np.r_[bottom, np.arange(1, 20), top]
            for a, b in itertools.pairwise(intervals):
                p = (xg + 1) * (b - a) / 2 + a
                jac = abs(z.ev(p, q, dx=1) * r.ev(p, q, dy=1) - z.ev(p, q, dy=1) * r.ev(p, q, dx=1))
                density = r.ev(p, q) * abs(t1.ev(p, q) - t2.ev(p, q)) * jac
                total += float(np.dot(wg, density) * (b - a) / 2 * wt)
    return total


def exported_hub_volume(rotor):
    # The only surface of revolution crossing the entire rotor's axial extent
    # is its hub. Use that STEP surface's own curve for the volume integral.
    candidates = []
    for f in entities(rotor, TopAbs_FACE):
        face = TopoDS.Face_s(f)
        a = BRepAdaptor_Surface(face)
        if a.GetType() == GeomAbs_SurfaceOfRevolution:
            p = vertices(face)
            if p[:, 2].min() < FRONT + 1e-4 and p[:, 2].max() > REAR - 1e-4:
                candidates.append(face)
    assert len(candidates) == 1, f"hub meridian candidates: {len(candidates)}"
    surface = BRep_Tool.Surface_s(candidates[0])
    curve = surface.BasisCurve()
    lo, hi = curve.FirstParameter(), curve.LastParameter()

    def radius(z):
        t = brentq(lambda t: curve.Value(t).Z() - z, lo, hi, xtol=1e-12)
        p = curve.Value(t)
        return math.hypot(p.X(), p.Y())

    value, err = quad(
        lambda z: math.pi * (radius(z) ** 2 - INNER**2), FRONT, REAR, epsabs=1e-5, epsrel=1e-10, limit=200
    )
    return value, err


def verify(truth, data, h, c, shift):
    """Independent observations on reloaded STEP faces, edges and volumes."""
    shapes = {name: read_step(truth / f"{name}.step") for name in ("rotor", "hub_front", "hub_rear", "casing")}
    rotor, casing_shape = shapes["rotor"], shapes["casing"]
    hub, casing = FlowCurve(h), FlowCurve(c)
    checks = {}
    for name, shape in shapes.items():
        solids = list(entities(shape, TopAbs_SOLID))
        shells = list(entities(shape, TopAbs_SHELL))
        checks[name] = {
            "valid": BRepCheck_Analyzer(shape).IsValid(),
            "solids": len(solids),
            "closed_shells": all(BRep_Tool.IsClosed_s(s) for s in shells),
            "volume_mm3": volume(shape),
        }
        log(f"STEP {name}: {checks[name]}")
    # Identify the two blade-zero sides by distances to their middle source
    # points. The topology and geometric domains come exclusively from STEP.
    faces = [TopoDS.Face_s(f) for f in entities(rotor, TopAbs_FACE)]
    sides = []
    for side in (2, 3):
        p = xyz(data[0, 10, 30], data[1, 10, 30], data[side, 10, 30])
        sides.append(min(faces, key=lambda f: point_distance(p, f)))
    assert not sides[0].IsSame(sides[1])
    skin = compound(sides)
    verts = vertices(skin)
    radii = np.linalg.norm(verts[:, :2], axis=1)
    tip_le = verts[np.argmax(radii)]
    hub_le = verts[np.argmin(verts[:, 2])]
    leading = {
        "tip_xyz_mm": tip_le.tolist(),
        "tip_radius_mm": float(np.linalg.norm(tip_le[:2])),
        "hub_xyz_mm": hub_le.tolist(),
        "hub_radius_mm": float(np.linalg.norm(hub_le[:2])),
        "hub_tip_radius_ratio": float(np.linalg.norm(hub_le[:2]) / np.linalg.norm(tip_le[:2])),
        "source_untrimmed_tip_radius_mm": float(data[1, -1, 0]),
        "source_untrimmed_hub_tip_ratio": float(data[1, 0, 0] / data[1, -1, 0]),
        "speed_derived_tip_radius_mm": 454.14 / (17188.7 * 2 * math.pi / 60) * 1000,
    }
    log(f"Leading edge: {leading}")
    # A cylinder above the hub cuts 36 independent airfoil loops. A plane
    # normal to z would instead cut blades connected to the hub ring.
    counting_radius = 220.0
    cylinder = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), counting_radius)
    cut = BRepAlgoAPI_Section(rotor, cylinder).Shape()
    es, ws = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
    for e in entities(cut, TopAbs_EDGE):
        es.Append(e)
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(es, 1e-5, False, ws)
    blade_wires = []
    angles = []
    for i in range(1, ws.Length() + 1):
        wire = ws.Value(i)
        p = GProp_GProps()
        BRepGProp.LinearProperties_s(wire, p)
        center = p.CentreOfMass()
        if math.hypot(center.X(), center.Y()) > 200:
            blade_wires.append(wire)
            angles.append(math.degrees(math.atan2(center.Y(), center.X())) % 360)
    angles.sort()
    pitch = np.diff(np.r_[angles, angles[0] + 360])
    blades = {
        "cylinder_section_radius_mm": counting_radius,
        "count": len(blade_wires),
        "all_contours_closed": all(BRep_Tool.IsClosed_s(w) for w in blade_wires),
        "pitch_min_deg": float(pitch.min()),
        "pitch_max_deg": float(pitch.max()),
    }
    log(f"Blades: {blades}")
    # Tip-face probes at 13 stations; shortest and radial clearance are distinct.
    zmid = float(data[0, -1, 30])
    rmid = float(casing(zmid) - CLEARANCE)
    theta = float(data[2:, -1, 30].mean())
    tip_face = min(faces, key=lambda f: point_distance(xyz(zmid, rmid, theta), f))
    tip_vertices = vertices(tip_face)
    zlo, zhi = tip_vertices[:, 2].min(), tip_vertices[:, 2].max()
    gap_samples = []
    for f in np.linspace(0.01, 0.99, 13):
        z = float(zlo + f * (zhi - zlo))
        pts = edge_points(section(tip_face, z), 7)
        assert len(pts)
        p = pts[len(pts) // 2]
        r = float(np.linalg.norm(p[:2]))
        # Radial intersection with the reloaded casing at this exact (z,theta).
        casing_section = edge_points(section(casing_shape, z), 3)
        casing_r = float(np.linalg.norm(casing_section[:, :2], axis=1).min())
        gap_samples.append(
            {
                "chord_fraction_axial": float(f),
                "z_mm": z,
                "blade_radius_mm": r,
                "casing_radius_mm": casing_r,
                "radial_clearance_mm": casing_r - r,
                "shortest_distance_mm": point_distance(p, casing_shape),
            }
        )
    clearance = {
        "prescribed_radial_clearance_mm": CLEARANCE,
        "global_shortest_distance_mm": distance(rotor, casing_shape),
        "samples": gap_samples,
    }
    log(f"Clearance: minimum shortest {clearance['global_shortest_distance_mm']:.9f} mm")
    # Every original point is checked, including removed tip points; separate
    # physical exclusions from tolerance failures, do not quietly drop them.
    errors, tip_removed, root_rounding = [], [], []
    for cut_i in range(21):
        for i in range(61):
            z, r = data[:2, cut_i, i]
            for side in (2, 3):
                p = xyz(z, r, data[side, cut_i, i])
                d = point_distance(p, sides[side - 2])
                record = {"cut": cut_i, "i": i, "surface": "T1" if side == 2 else "T2", "distance_mm": d}
                if r > casing(z) - CLEARANCE + 1e-6:
                    tip_removed.append(record)
                elif r < hub(z) - 0.0002:
                    root_rounding.append(record)
                else:
                    errors.append(record)
        log(f"Source-point audit: row {cut_i + 1}/21")
    source_points = {
        "checked_count": len(errors),
        "max_error_mm": max(x["distance_mm"] for x in errors),
        "rms_error_mm": float(np.sqrt(np.mean([x["distance_mm"] ** 2 for x in errors]))),
        "worst_point": max(errors, key=lambda x: x["distance_mm"]),
        "tip_clearance_removed_count": len(tip_removed),
        "tip_removed_max_distance_mm": max(x["distance_mm"] for x in tip_removed),
        "outside_hub_count": len(root_rounding),
        "all_point_distances": errors + tip_removed + root_rounding,
    }
    # Intersect exported blade sides with three interpolated meridional span
    # surfaces; unlike fixed cylinders these include the full chord near hub.
    span_spline = CubicSpline(np.arange(21), data, axis=1)
    sections = []
    for f in (0.1, 0.5, 0.9):
        target_r = data[1, 0, 0] + f * (data[1, -1, 0] - data[1, 0, 0])
        s = brentq(lambda s, target_r=target_r: span_spline(s)[1, 0] - target_r, 0, 20)
        row = span_spline(s)
        ts = np.arange(61)
        dense = CubicSpline(ts, row, axis=1)(np.linspace(0, 60, 4001))
        source_xyz = [xyz(dense[0], dense[1], dense[k]).T for k in (2, 3)]
        published = section_metrics(*source_xyz)
        meridian = occ_curve(make_interp_spline(ts, np.column_stack((row[1], np.zeros(61), row[0]))))
        surface = Geom_SurfaceOfRevolution(meridian, AXIS)
        cad_points = []
        for side in sides:
            op = BRepAlgoAPI_Section(side, surface, False)
            op.Approximation(True)
            op.Build()
            assert op.IsDone()
            cad_points.append(edge_points(op.Shape(), 4001))
        measured = section_metrics(*cad_points)
        sections.append(
            {
                "leading_edge_span_fraction": f,
                "source_span_index": s,
                "published": published,
                "step": measured,
                "step_minus_published": {k: measured[k] - published[k] for k in measured},
            }
        )
        log(f"Section {f:.0%}: {sections[-1]}")
    log("Independent cylindrical-volume quadrature")
    q4 = independent_quadrature(data, hub, casing, 4)
    q8 = independent_quadrature(data, hub, casing, 8)
    hub_vol, hub_error = exported_hub_volume(rotor)
    blade_volume = (checks["rotor"]["volume_mm3"] - hub_vol) / 36
    volumes = {
        "step_hub_volume_mm3": hub_vol,
        "hub_integration_error_mm3": hub_error,
        "step_one_blade_inside_flowpath_mm3": blade_volume,
        "independent_quadrature_order4_mm3": q4,
        "independent_quadrature_order8_mm3": q8,
        "quadrature_relative_change": abs(q8 - q4) / q8,
        "relative_error": abs(blade_volume - q8) / q8,
        "all_36_blades_mm3": blade_volume * 36,
        "method": "STEP rotor volume minus hub volume integrated from its STEP revolution surface; compare cylindrical r*dtheta*abs(d(z,r)/d(span,chord)) quadrature of published data, clipped to hub and casing-0.356",
    }
    log(f"Volume: {volumes}")
    joints = []
    for name, z in (("hub_front", FRONT), ("hub_rear", REAR)):
        radii = []
        for body in (rotor, shapes[name]):
            pts = edge_points(section(body, z), 7)
            radii.append(float(np.linalg.norm(pts[:, :2], axis=1).max()))
        joints.append(
            {
                "stationary_body": name,
                "z_mm": z,
                "rotor_outer_radius_mm": radii[0],
                "stationary_outer_radius_mm": radii[1],
                "radius_difference_mm": abs(radii[0] - radii[1]),
                "distance_mm": distance(rotor, shapes[name]),
            }
        )
    overlaps = []
    for a, b in itertools.combinations(shapes, 2):
        log(f"Checking overlap {a}/{b}")
        separation = BRepExtrema_DistShapeShape(shapes[a], shapes[b])
        assert separation.IsDone()
        gap = separation.Value()
        # Positive exact B-rep separation, with no internal solution, proves
        # disjoint solids. Avoid irrelevant intersections of extended,
        # untrimmed blade spline surfaces with the shroud.
        if gap > 1e-6 and not separation.InnerSolution():
            overlap_volume, solids = 0.0, 0
            method = "positive STEP B-rep separation and no internal solution"
        else:
            common = boolean(BRepAlgoAPI_Common, shapes[a], shapes[b])
            overlap_volume = abs(volume(common))
            solids = len(list(entities(common, TopAbs_SOLID)))
            method = "STEP solid Boolean common"
        overlaps.append(
            {
                "bodies": [a, b],
                "volume_mm3": overlap_volume,
                "solid_count": solids,
                "distance_mm": gap,
                "method": method,
            }
        )
    radial_gaps = [x["radial_clearance_mm"] for x in gap_samples]
    source_chord_tip = section_metrics(*[xyz(data[0, -1], data[1, -1], data[k, -1]).T for k in (2, 3)])["chord_mm"]
    report = {
        "source": {
            "file": str(SOURCE.relative_to(ROOT)),
            "sha256": hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
            "format_notes": "MeridlFormatNotes.pdf",
            "blade_count": 36,
            "rows": 21,
            "points_per_row_per_surface": 61,
        },
        "frame_and_units": {
            "length_source_unit": "inch",
            "length_scale_to_mm": 25.4,
            "angle_source_unit": "radian",
            "theta_cad_rad": "-theta_source_rad",
            "cartesian_mapping": "x=r*cos(theta_CAD), y=r*sin(theta_CAD), z=25.4*Z_source-0.2869946",
            "axial_shift_mm": -shift,
            "axis": "+z, downstream",
            "datum": "blade hub leading edge",
            "T1": "suction",
            "T2": "pressure",
            "rotor_omega_z_sign": 1,
            "rotation": "positive right-hand about +z; counterclockwise viewed upstream",
            "angle_evidence": "Raw camber turns ~0.195 rad (11.16 deg), comparable to 10 deg pitch; radians give ~56 mm chord and ~1.28 tip solidity. Interpreting those values as degrees makes an almost axial, implausibly thin section. Raw T1>=T2, convex T1 is suction and concave T2 pressure. Scalar tables cannot determine absolute handedness. Mirroring theta makes pressure T2 face positive theta and matches Suder TM107310 printed p79 rotation direction.",
            "row_geometry": "Meridional span rows, not constant-radius cylinders; all supplied R values retained",
            "hub_row_radial_range_mm": [float(data[1, 0].min()), float(data[1, 0].max())],
            "tip_row_radial_range_mm": [float(data[1, -1].min()), float(data[1, -1].max())],
        },
        "construction": {
            "surface": "two cubic tensor B-spline interpolants through every original section point; common parameters and closed LE/TE seams",
            "span_extension_fraction": 0.02,
            "flowpath": "cubic interpolation of published hub/casing; constant beyond endpoints",
            "rotating_hub_z_mm": [FRONT, REAR],
            "stationary_extent_z_mm": [ZMIN, ZMAX],
            "hub_inner_radius_mm": INNER,
            "casing_radial_wall_mm": 10,
            "tip_radial_clearance_mm": CLEARANCE,
            "hub_fillet_modelled": False,
        },
        "solids": checks,
        "blades": blades,
        "leading_edge": leading,
        "clearance": clearance,
        "source_points": source_points,
        "sections": sections,
        "section_metric_definition": "Meridional rows interpolated at 10/50/90% leading-edge span, not fixed cylinders. Chord is 3D LE-TE distance, stagger acos(delta_z/chord). Maximum thickness is the equal-chord-coordinate separation projected in the chord/circumferential plane.",
        "blade_volume": volumes,
        "joints": joints,
        "body_overlaps": overlaps,
        "published_facts": {
            "design_rpm": 17188.7,
            "tip_speed_m_s": 454.14,
            "tip_solidity_expected": 1.288,
            "tip_solidity_source_3d_chord": source_chord_tip / (2 * math.pi * data[1, -1, 0] / 36),
            "tip_solidity_using_mean_tip_chord_radius": source_chord_tip
            / (2 * math.pi * float(data[1, -1, [0, -1]].mean()) / 36),
            "aspect_ratio_expected": 1.19,
            "aspect_ratio_LE_span_over_midspan_chord": float(
                (data[1, -1, 0] - data[1, 0, 0]) / sections[1]["published"]["chord_mm"]
            ),
            "aspect_ratio_mean_LE_TE_span_over_midspan_chord": float(
                (data[1, -1, [0, -1]] - data[1, 0, [0, -1]]).mean() / sections[1]["published"]["chord_mm"]
            ),
            "aspect_ratio_note": "Mean LE/TE span divided by midspan chord gives about 1.186, consistent with published 1.19; source flowpath contracts significantly along chord.",
            "measurement_station_z_mm": {"1": -41.9, "4": 106.7},
        },
        "acceptance": {
            "valid_closed_single_solids": all(
                x["valid"] and x["solids"] == 1 and x["closed_shells"] for x in checks.values()
            ),
            "36_blades": blades["count"] == 36 and blades["all_contours_closed"],
            "ten_degree_pitch": abs(blades["pitch_min_deg"] - 10) < 1e-6 and abs(blades["pitch_max_deg"] - 10) < 1e-6,
            "tip_le_radius_within_0_5_mm_of_252_3": abs(leading["tip_radius_mm"] - 252.3) <= 0.5,
            "hub_tip_ratio_within_0_01_of_0_70": abs(leading["hub_tip_radius_ratio"] - 0.70) <= 0.01,
            "radial_clearance_within_0_01_mm": all(abs(x - CLEARANCE) <= 0.01 for x in radial_gaps),
            "literal_shortest_clearance_within_0_01_mm": abs(clearance["global_shortest_distance_mm"] - CLEARANCE)
            <= 0.01,
            "retained_source_points_within_0_02_mm": source_points["max_error_mm"] <= 0.02,
            "literal_all_flowpath_source_points_within_0_02_mm": max(x["distance_mm"] for x in errors + tip_removed)
            <= 0.02,
            "blade_volume_within_0_5_percent": volumes["relative_error"] <= 0.005,
            "joints_flush_within_0_001_mm": all(
                x["radius_difference_mm"] < 0.001 and x["distance_mm"] < 0.001 for x in joints
            ),
            "no_body_overlaps": all(x["solid_count"] == 0 and x["volume_mm3"] < 1e-5 for x in overlaps),
        },
        "specification_conflicts": [
            "Published rows vary in radius; flattening them would contradict point preservation. Full meridional coordinates are retained.",
            "Published tip points lie on the casing and must be removed by the requested 0.356 mm trim; literal preservation of all source points inside the original flowpath conflicts with tip clearance.",
            "The required r_tip(z)=r_casing(z)-0.356 specifies radial clearance. On this sloping casing the shortest normal distance is about 0.342 mm, so simultaneous shortest-distance acceptance 0.356+/-0.01 mm is impossible.",
        ],
    }
    files = [
        "rotor.step",
        "hub_front.step",
        "hub_rear.step",
        "casing.step",
        "rotor37-sections.csv",
        "rotor37-flowpath.csv",
    ]
    report["files"] = {
        name: {
            "sha256": hashlib.sha256((truth / name).read_bytes()).hexdigest(),
            "input_copy_identical": (truth / name).read_bytes() == (truth.parent / "inputs" / name).read_bytes(),
        }
        for name in files
    }
    report["acceptance"]["input_copies_identical"] = all(x["input_copy_identical"] for x in report["files"].values())
    report["acceptance"]["all_literal_requirements_pass"] = all(report["acceptance"].values())
    return report


if __name__ == "__main__":
    main()
