"""One sector of an N-fold cyclic body (a blisk) for CalculiX's *CYCLIC SYMMETRY MODEL: the body cut by two half-planes one pitch
apart about its rotating joint's axis, at the angle where a half-plane crosses the least material (between the blades). The
labelled B-rep faces follow the cut through the boolean's history, so a boundary keeps its label on the sector's pieces of it; the
two cut faces are labelled CYCLIC_LEFT (angle a) and CYCLIC_RIGHT (a + pitch), and the right face's mesh is the left one's rotated
by one pitch (gmsh periodic meshing)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

CYCLIC_LEFT, CYCLIC_RIGHT = "_cyclicLeft", "_cyclicRight"
PHASES = 24  # candidate cut angles per pitch


def basis(ax: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit vectors u, v with (u, v, ax) right-handed: angles about ax run from u towards v."""
    ax = np.asarray(ax, float) / np.linalg.norm(ax)
    u = np.cross(ax, [1.0, 0.0, 0.0]) if abs(ax[0]) < 0.9 else np.cross(ax, [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    return u, np.cross(ax, u)


def rotation(o: np.ndarray, ax: np.ndarray, angle: float) -> np.ndarray:
    """4 x 4 affine rotation by `angle` (rad, right-handed) about the line through o along ax."""
    k = np.asarray(ax, float) / np.linalg.norm(ax)
    kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    r = np.eye(3) + math.sin(angle) * kx + (1 - math.cos(angle)) * kx @ kx
    out = np.eye(4)
    out[:3, :3], out[:3, 3] = r, np.asarray(o, float) - r @ np.asarray(o, float)
    return out


def into_sector(p: np.ndarray, o: np.ndarray, ax: np.ndarray, a: float, pitch: float) -> np.ndarray:
    """The point rotated by whole pitches into the sector [a, a + pitch] (its value there is the same by symmetry)."""
    u, v = basis(ax)
    w = np.asarray(p, float) - o
    th = math.atan2(float(w @ v), float(w @ u))
    k = math.floor((th - a) / pitch)
    return (rotation(o, ax, -k * pitch) @ np.append(p, 1.0))[:3]


def _props(face: Any) -> tuple[np.ndarray, float]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, g)
    c = g.CentreOfMass()
    return np.array([c.X(), c.Y(), c.Z()]), float(g.Mass())


def _faces(shape: Any) -> list[Any]:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out, exp = [], TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        out.append(TopoDS.Face_s(exp.Current()))
        exp.Next()
    return out


def _pnt(p: np.ndarray) -> Any:
    from OCP.gp import gp_Pnt

    return gp_Pnt(*(float(x) for x in p))


def _extent(shape: Any, o: np.ndarray, ax: np.ndarray) -> tuple[float, float, float]:
    """Axial span (t0, t1) and largest radius of the shape's bounding-box corners about the axis (a safe over-estimate)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    p, q = box.CornerMin(), box.CornerMax()
    lo, hi = np.array([p.X(), p.Y(), p.Z()]), np.array([q.X(), q.Y(), q.Z()])
    c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) - o
    t = c @ ax
    r = np.linalg.norm(c - np.outer(t, ax), axis=1)
    return float(t.min()), float(t.max()), float(r.max())


def _half_plane(o, ax, e, t0, t1, r) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon

    pts = [o + t0 * ax, o + t0 * ax + r * e, o + t1 * ax + r * e, o + t1 * ax]
    poly = BRepBuilderAPI_MakePolygon(*(_pnt(p) for p in pts), True)
    return BRepBuilderAPI_MakeFace(poly.Wire(), True).Face()


def _wedge(o, ax, ea, eb, t0, t1, r) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    p0 = o + t0 * ax
    poly = BRepBuilderAPI_MakePolygon(_pnt(p0), _pnt(p0 + r * ea), _pnt(p0 + r * eb), True)
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(poly.Wire(), True).Face(), gp_Vec(*(float(x) for x in (t1 - t0) * ax))).Shape()


def _common(a: Any, b: Any) -> Any:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    op = BRepAlgoAPI_Common(a, b)
    op.Build()
    if not op.IsDone():
        raise RuntimeError("the sector boolean failed")
    return op


def cut(step: Path, out: Path, n: int, o: np.ndarray, ax: np.ndarray, labels: dict[str, list[dict[str, Any]]],
        phase_deg: float | None = None) -> dict[str, Any]:
    """Write the sector of the body in `step` to `out`. labels: label -> B-rep face rows (centroid, area) of the whole body.
    Returns the sector's label -> face rows (with CYCLIC_LEFT and CYCLIC_RIGHT), the cut angle a (rad, from basis u), the
    pitch and the cut area of one face."""
    from opencad.geomcheck.brep import read_step

    if n < 3:
        raise ValueError(f"cyclic_sectors must be at least 3, got {n}")
    o, ax = np.asarray(o, float), np.asarray(ax, float) / np.linalg.norm(ax)
    shape = read_step(step)
    u, v = basis(ax)
    pitch = 2 * math.pi / n
    t0, t1, rmax = _extent(shape, o, ax)
    t0, t1, r = t0 - 5.0, t1 + 5.0, 2.0 * rmax + 10.0

    def e(th: float) -> np.ndarray:
        return math.cos(th) * u + math.sin(th) * v

    def cut_area(th: float) -> float:
        return sum(_props(f)[1] for f in _faces(_common(shape, _half_plane(o, ax, e(th), t0, t1, r)).Shape()))

    if phase_deg is None:
        areas = sorted((cut_area(k * pitch / PHASES), k * pitch / PHASES) for k in range(PHASES))
        base = areas[0][1]
        candidates = [base + math.radians(off) for off in (0.0, 0.25, -0.25, 0.5, -0.5, 1.0, -1.0)]
        candidates += [th for _, th in areas[1:]]
    else:
        candidates = [math.radians(phase_deg)]

    full = [(f, *_props(f)) for f in _faces(shape)]
    scale = float(np.linalg.norm([t1 - t0, 2 * rmax]))
    last_err = "no candidate cut angle succeeded"
    for a in candidates:
        b = a + pitch
        op = _common(shape, _wedge(o, ax, e(a), e(b), t0, t1, r))
        sector = op.Shape()
        rows: dict[str, list[dict[str, Any]]] = {}
        fid = 0
        for lab, lrows in labels.items():
            for row in lrows:
                c0, a0 = np.asarray(row["centroid"], float), float(row["area"])
                src = next((f for f, c, ar in full if np.linalg.norm(c - c0) <= 1e-4 * scale + 1e-6 and abs(ar - a0) <= 1e-3 * max(a0, 1e-9)), None)
                if src is None:
                    raise RuntimeError(f"boundary {lab}: face at {c0.tolist()} is not on {step.name}")
                if op.IsDeleted(src):
                    continue
                for p in list(op.Modified(src)) or [src]:
                    c, ar = _props(p)
                    rows.setdefault(lab, []).append({"id": fid, "centroid": c.tolist(), "area": ar})
                    fid += 1
        for lab, th in ((CYCLIC_LEFT, a), (CYCLIC_RIGHT, b)):
            nrm = np.cross(ax, e(th))
            for f in _faces(sector):
                c, ar = _props(f)
                w = c - o
                radial = w - (w @ ax) * ax
                if abs(w @ nrm) <= 1e-6 * scale and radial @ e(th) > 0 and _planar_normal(f, nrm):
                    rows.setdefault(lab, []).append({"id": fid, "centroid": c.tolist(), "area": ar})
                    fid += 1
        if rows.get(CYCLIC_LEFT) and len(rows.get(CYCLIC_LEFT, [])) == len(rows.get(CYCLIC_RIGHT, [])):
            _write(sector, out)
            return {"labels": rows, "angle": a, "pitch": pitch, "cut_area_mm2": sum(x["area"] for x in rows[CYCLIC_LEFT]), "basis": (u, v)}
        last_err = f"the sector's cut faces do not pair: {len(rows.get(CYCLIC_LEFT, []))} left, {len(rows.get(CYCLIC_RIGHT, []))} right"
    raise RuntimeError(last_err)


def _planar_normal(face: Any, nrm: np.ndarray) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane

    s = BRepAdaptor_Surface(face)
    if s.GetType() != GeomAbs_Plane:
        return False
    d = s.Plane().Axis().Direction()
    return abs(abs(float(np.dot([d.X(), d.Y(), d.Z()], nrm))) - 1.0) < 1e-6


def _write(shape: Any, path: Path) -> None:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    path.parent.mkdir(parents=True, exist_ok=True)
    w = STEPControl_Writer()
    w.Transfer(shape, STEPControl_AsIs)
    if w.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"STEP write failed for {path}")


def periodic_mismatch(mesh: Any, body: str, rot: np.ndarray) -> float:
    """Largest distance (mm) from a left cut-face node rotated by one pitch to the nearest right cut-face node (0 for matching meshes)."""
    from scipy.spatial import cKDTree

    left = mesh.coords(mesh.face_nodes[f"{body}:{CYCLIC_LEFT}"])
    right = mesh.coords(mesh.face_nodes[f"{body}:{CYCLIC_RIGHT}"])
    moved = left @ rot[:3, :3].T + rot[:3, 3]
    return float(cKDTree(right).query(moved)[0].max())


def full_wheel(per_nd: dict[int, list[float]], n: int) -> list[float]:
    """Frequencies of the whole wheel, ascending: a nodal diameter between 0 and n/2 is a pair of degenerate modes."""
    out: list[float] = []
    for nd, fs in per_nd.items():
        out += fs * (1 if nd == 0 or 2 * nd == n else 2)
    return sorted(out)
