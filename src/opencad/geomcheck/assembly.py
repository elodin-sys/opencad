"""Multi-body and interior checks: solid identity, interference and gaps against other solids or hardware envelopes,
wall thickness by inward ray casting, and passage connectivity by voxel flood fill (OpenCascade + trimesh, no Zoo)."""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_BezierSurface, GeomAbs_OffsetSurface, GeomAbs_OtherSurface
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopoDS import TopoDS, TopoDS_Shape

from opencad.geomcheck import brep


# --- solids -----------------------------------------------------------------------------------

def select_solid(shape: TopoDS_Shape, contains: list[float]):
    """The solid of `shape` that contains the point, or None."""
    for s in brep.solids(shape):
        if brep.classify_points(s, [tuple(contains)])[0] == "in":
            return s
    return None


def solid_props(solid) -> dict[str, Any]:
    lo, hi = brep.bbox(solid)
    props = brep.volume_props(solid)
    return {"volume": props["volume"], "surface_area": props["surface_area"], "center_of_mass": props["center_of_mass"],
            "bbox_min": lo, "bbox_max": hi, "bbox_size": [h - l for l, h in zip(lo, hi)]}


# --- hardware envelopes -----------------------------------------------------------------------

def make_box(lo: list[float], hi: list[float]) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(gp_Pnt(*lo), gp_Pnt(*hi)).Shape()


def make_cylinder(point: list[float], direction: list[float], radius: float, length: float) -> TopoDS_Shape:
    d = brep._unit(direction)
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*point), gp_Dir(*d)), radius, length).Shape()


def load_placed(path: Path, translate: list[float] | None = None, scale: float | None = None) -> TopoDS_Shape:
    """A hardware STEP (board, connector, cooler) moved into the part frame."""
    shape = brep.read_step(path)
    if scale and abs(scale - 1.0) > 1e-12:
        t = gp_Trsf()
        t.SetScale(gp_Pnt(0, 0, 0), scale)
        shape = BRepBuilderAPI_Transform(shape, t, True).Shape()
    if translate and any(abs(x) > 1e-12 for x in translate):
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(*translate))
        shape = BRepBuilderAPI_Transform(shape, t, True).Shape()
    return shape


# --- interference and gaps ---------------------------------------------------------------------

def _raw_common_volume(a: TopoDS_Shape, b: TopoDS_Shape) -> float:
    op = BRepAlgoAPI_Common(a, b)
    op.Build()
    if not op.IsDone():
        return float("nan")
    return brep.volume(op.Shape())


def common_volume(a: TopoDS_Shape, b: TopoDS_Shape, *, interference_tol: float = 1e-3) -> float:
    use_mesh, deflection = _mesh_route(a, b)
    if not use_mesh:
        return _raw_common_volume(a, b)
    ma, mb = _mesh(a, deflection), _mesh(b, deflection)
    inter, mesh_common = _mesh_common(ma, mb)
    if not np.isfinite(inter):
        return _raw_common_volume(a, b)
    if inter <= interference_tol or mesh_common is None:
        return float(inter)
    loc = _localized_common_volume(a, b, mesh_common, deflection)
    return float(loc) if np.isfinite(loc) else float(inter)


EXACT_DISTANCE_FACES = 100  # free-form turbomachinery rows can stall B-rep extrema well below 300 faces


def _mesh(shape: TopoDS_Shape, deflection: float) -> trimesh.Trimesh:
    import tempfile

    from OCP.BRepTools import BRepTools

    from opencad.backends.local import write_stl

    with tempfile.TemporaryDirectory(prefix="opencad-dist-") as td:
        last: trimesh.Trimesh | None = None
        for idx, (d, ang) in enumerate(((deflection, 0.2), (max(deflection, 0.02), 0.5), (max(deflection, 0.05), 0.5))):
            if idx > 0:
                BRepTools.Clean_s(shape)
            path = write_stl(shape, Path(td) / f"s-{idx}.stl", deflection=d, angular=ang)
            m = trimesh.load(path, force="mesh")
            last = m
            if getattr(m, "is_watertight", False):
                return m
        return last  # type: ignore[return-value]


DISTANCE_SAMPLES = 2e4  # fixed face-interior sample budget per mesh and direction


def _surface_points(mesh: trimesh.Trimesh, count: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic, bounded coverage of face interiors plus existing tessellation vertices."""
    sampled, face_ids = trimesh.sample.sample_surface(mesh, count, seed=seed)
    sampled_normals = np.asarray(mesh.face_normals)[face_ids]
    vertices = np.asarray(mesh.vertices)
    if len(vertices) > count:
        return sampled, sampled_normals
    vertex_normals = np.asarray(mesh.vertex_normals)
    return np.vstack((sampled, vertices)), np.vstack((sampled_normals, vertex_normals))


def _mesh_distance_with_witness(ma: trimesh.Trimesh, mb: trimesh.Trimesh, deflection: float) -> tuple[float, np.ndarray | None]:
    """Closest approach of two tessellations plus the midpoint of the closest sampled pair."""
    from scipy.spatial import cKDTree

    best = float("inf")
    witness: np.ndarray | None = None
    count = int(DISTANCE_SAMPLES)
    for seed, (src, dst) in enumerate(((ma, mb), (mb, ma))):
        src_points, src_normals = _surface_points(src, count, 2 * seed)
        dst_points, dst_normals = _surface_points(dst, count, 2 * seed + 1)
        d0, indices = cKDTree(dst_points).query(src_points, k=4)
        delta = src_points[:, None, :] - dst_points[indices]
        normal_distance = np.abs(np.einsum("nki,nki->nk", delta, dst_normals[indices]))
        normal_alignment = np.abs(np.einsum("ni,nki->nk", src_normals, dst_normals[indices]))
        tangent_distance = np.sqrt(np.maximum(0.0, d0**2 - normal_distance**2))
        candidates = np.where(
            (normal_alignment >= 0.995) & (tangent_distance <= max(0.1, 5 * deflection)),
            normal_distance,
            d0,
        )
        flat_idx = int(np.argmin(candidates))
        cand_min = float(candidates.ravel()[flat_idx])
        if cand_min < best:
            best = cand_min
            row_i, col_k = divmod(flat_idx, candidates.shape[1])
            witness = 0.5 * (src_points[row_i] + dst_points[indices[row_i, col_k]])
    return best, witness


def _mesh_min_gap(ma: trimesh.Trimesh, mb: trimesh.Trimesh, reach: float) -> float:
    """Distance between two closed tessellations over all their triangles, or inf where it is not under `reach` or not computable."""
    import manifold3d

    def solid(m: trimesh.Trimesh) -> Any:
        return manifold3d.Manifold(manifold3d.Mesh64(np.asarray(m.vertices, np.float64), np.asarray(m.faces, np.uint64)))

    try:
        a, b = solid(ma), solid(mb)
        if a.is_empty() or b.is_empty():
            return float("inf")
        found = float(a.min_gap(b, reach))
    except Exception:
        return float("inf")
    return found if found < reach else float("inf")


SURFACE_SPOTS = 400  # places compared before the tessellation's own figure is kept


def _triangle_pair_gaps(ta: np.ndarray, tb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Distance and closest points of triangle pairs that do not cross: every corner against the other triangle, every edge against every edge."""
    n = len(ta)
    best, pa, pb = np.full(n, np.inf), np.zeros((n, 3)), np.zeros((n, 3))

    def keep(p: np.ndarray, q: np.ndarray) -> None:
        d = np.linalg.norm(p - q, axis=1)
        m = d < best
        best[m], pa[m], pb[m] = d[m], p[m], q[m]

    for k in range(3):
        keep(ta[:, k], trimesh.triangles.closest_point(tb, ta[:, k]))
        keep(trimesh.triangles.closest_point(ta, tb[:, k]), tb[:, k])
    for i in range(3):
        p, u = ta[:, i], ta[:, (i + 1) % 3] - ta[:, i]
        for j in range(3):
            q, v = tb[:, j], tb[:, (j + 1) % 3] - tb[:, j]
            w = p - q
            uu, uv, vv = (np.einsum("ij,ij->i", x, y) for x, y in ((u, u), (u, v), (v, v)))
            uw, vw = np.einsum("ij,ij->i", u, w), np.einsum("ij,ij->i", v, w)
            det = uu * vv - uv * uv
            s = np.clip(np.divide(uv * vw - vv * uw, det, out=np.zeros(n), where=det > 1e-14), 0.0, 1.0)
            t = np.clip(np.divide(uv * s + vw, vv, out=np.zeros(n), where=vv > 1e-14), 0.0, 1.0)
            s = np.clip(np.divide(uv * t - uw, uu, out=np.zeros(n), where=uu > 1e-14), 0.0, 1.0)
            keep(p + s[:, None] * u, q + t[:, None] * v)
    return best, pa, pb


def _close_spots(ma: trimesh.Trimesh, mb: trimesh.Trimesh, below: float) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """Every place where the tessellations stand less than `below` apart, closest first, one per half millimetre."""
    import rtree

    ta, tb = np.asarray(ma.triangles, float), np.asarray(mb.triangles, float)
    alo, ahi, blo, bhi = ta.min(1) - below, ta.max(1) + below, tb.min(1), tb.max(1)
    ka = np.where(np.all((alo <= bhi.max(0)) & (ahi >= blo.min(0)), axis=1))[0]
    kb = np.where(np.all((blo <= ahi.max(0)) & (bhi >= alo.min(0)), axis=1))[0]
    if not len(ka) or not len(kb):
        return []
    props = rtree.index.Property(dimension=3)
    tree = rtree.index.Index(((int(i), (*blo[i], *bhi[i]), None) for i in kb), properties=props)
    found: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    pairs: list[tuple[int, int]] = []

    def flush() -> None:
        if pairs:
            ij = np.asarray(pairs)
            d, p, q = _triangle_pair_gaps(ta[ij[:, 0]], tb[ij[:, 1]])
            m = d < below
            found.append((d[m], p[m], q[m]))
            pairs.clear()

    for i in ka:
        pairs.extend((int(i), int(j)) for j in tree.intersection((*alo[i], *ahi[i])))
        if len(pairs) > 200_000:
            flush()
    flush()
    if not found:
        return []
    d, p, q = (np.concatenate(x) for x in zip(*found, strict=True))
    out: list[tuple[float, np.ndarray, np.ndarray]] = []
    taken: set[tuple[int, int, int]] = set()
    for k in np.argsort(d):
        cell = tuple(int(v) for v in np.floor(p[k] / 0.5))
        if cell not in taken:
            taken.add(cell)  # type: ignore[arg-type]
            out.append((float(d[k]), p[k], q[k]))
    return out


def _faces_near(shape: Any, point: np.ndarray, reach: float) -> Any:
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Builder
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound

    out, builder, count = TopoDS_Compound(), BRep_Builder(), 0
    builder.MakeCompound(out)
    walk = TopExp_Explorer(shape, TopAbs_FACE)
    while walk.More():
        box = Bnd_Box()
        BRepBndLib.Add_s(walk.Current(), box, False)
        lo, hi = box.CornerMin(), box.CornerMax()
        if all(a - reach <= v <= b + reach for a, v, b in zip((lo.X(), lo.Y(), lo.Z()), point, (hi.X(), hi.Y(), hi.Z()), strict=True)):
            builder.Add(out, walk.Current())
            count += 1
        walk.Next()
    return out if count else None


def _surface_gap_at(a: Any, b: Any, pa: np.ndarray, pb: np.ndarray, reach: float) -> float:
    """Distance of the real surfaces at a spot: from the tessellations' closest points, back and forth onto either surface until it settles.
    Both ends lie on the bodies, so the figure is never below the true distance."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    fa, fb = _faces_near(a, pa, reach), _faces_near(b, pb, reach)
    if fa is None or fb is None:
        return float("inf")

    def onto(faces: Any, p: np.ndarray) -> np.ndarray:
        e = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex(), faces)
        if not e.IsDone() or not e.NbSolution():
            raise ValueError("no projection")
        s = e.PointOnShape2(1)
        return np.array([s.X(), s.Y(), s.Z()])

    try:
        on_a, last = onto(fa, pa), float("inf")
        for _ in range(40):
            on_b = onto(fb, on_a)
            on_a = onto(fa, on_b)
            d = float(np.linalg.norm(on_a - on_b))
            if last - d < 1e-6:
                break
            last = d
        return d
    except Exception:
        return float("inf")


def _surface_gap(a: TopoDS_Shape, b: TopoDS_Shape, ma: trimesh.Trimesh, mb: trimesh.Trimesh, gap: float, deflection: float) -> tuple[float, bool]:
    """(gap, settled): the smallest distance of the real surfaces wherever the tessellations come clearly closer than `gap`. One facet cutting
    across a rounded corner stands off its surface by far more than the deflection (0.23 mm at 0.02), so the tessellation only says where to look."""
    best = gap
    for n, (d, pa, pb) in enumerate(_close_spots(ma, mb, gap - 3 * deflection)):
        if best <= d + 2 * deflection:
            break
        if n >= SURFACE_SPOTS:
            return best, False
        best = min(best, _surface_gap_at(a, b, pa, pb, gap + deflection))
    return best, True


def _mesh_distance(ma: trimesh.Trimesh, mb: trimesh.Trimesh, deflection: float) -> float:
    """Closest approach of two tessellations with bounded face-interior sampling and exact candidate refinement."""
    return _mesh_distance_with_witness(ma, mb, deflection)[0]


def fast_bbox(shape: TopoDS_Shape) -> tuple[list[float], list[float]]:
    """Conservative axis-aligned bounding box via BRepBndLib.Add_s (fast on freeform B-spline faces)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    lo, hi = box.CornerMin(), box.CornerMax()
    return [lo.X(), lo.Y(), lo.Z()], [hi.X(), hi.Y(), hi.Z()]


def mesh_distance(a: TopoDS_Shape, b: TopoDS_Shape, deflection: float) -> float:
    return _mesh_distance(_mesh(a, deflection), _mesh(b, deflection), deflection)


def _mesh_common(a: trimesh.Trimesh, b: trimesh.Trimesh) -> tuple[float, trimesh.Trimesh | None]:
    try:
        common = trimesh.boolean.intersection([a, b], engine="manifold", check_volume=False)
    except Exception:
        return float("nan"), None
    return (0.0, None) if common is None else (abs(float(common.volume)), common)


def _localized_common_volume(
    a: TopoDS_Shape,
    b: TopoDS_Shape,
    mesh_common: trimesh.Trimesh,
    deflection: float,
) -> float:
    bounds = np.asarray(mesh_common.bounds, float)
    if bounds.shape != (2, 3) or not np.isfinite(bounds).all():
        return float("nan")
    margin = max(0.1, 5 * deflection)
    box = make_box((bounds[0] - margin).tolist(), (bounds[1] + margin).tolist())
    a_local = BRepAlgoAPI_Common(a, box)
    b_local = BRepAlgoAPI_Common(b, box)
    a_local.Build()
    b_local.Build()
    if not a_local.IsDone() or not b_local.IsDone():
        return float("nan")
    return _raw_common_volume(a_local.Shape(), b_local.Shape())


def _distance_complexity(shape: TopoDS_Shape) -> tuple[int, bool]:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    ex, n, freeform = TopExp_Explorer(shape, TopAbs_FACE), 0, False
    while ex.More():
        n += 1
        surface_type = BRepAdaptor_Surface(TopoDS.Face(ex.Current())).GetType()
        freeform = freeform or surface_type in (
            GeomAbs_BSplineSurface,
            GeomAbs_BezierSurface,
            GeomAbs_OffsetSurface,
            GeomAbs_OtherSurface,
        )
        ex.Next()
    return n, freeform


def _mesh_route(a: TopoDS_Shape, b: TopoDS_Shape) -> tuple[bool, float]:
    a_faces, a_freeform = _distance_complexity(a)
    b_faces, b_freeform = _distance_complexity(b)
    lo, hi = np.min([brep.bbox(a)[0], brep.bbox(b)[0]], axis=0), np.max([brep.bbox(a)[1], brep.bbox(b)[1]], axis=0)
    deflection = max(0.01, 5e-5 * float(np.linalg.norm(hi - lo)))
    return a_faces + b_faces > EXACT_DISTANCE_FACES or a_freeform or b_freeform, deflection


def _cylindrical_gaps(a: TopoDS_Shape, b: TopoDS_Shape) -> list[float]:
    gaps = []
    for ca in brep.cylinders(a):
        for cb in brep.cylinders(b):
            if ca["kind"] == cb["kind"]:
                continue
            offset, angle = brep.axis_distance(ca["point"], ca["direction"], cb["point"], cb["direction"])
            if angle > 1e-4:
                continue
            overlap = min(ca["t_max"], cb["t_max"]) - max(ca["t_min"], cb["t_min"])
            if overlap < -1e-3:
                continue
            gap = abs(ca["radius"] - cb["radius"]) - offset
            if gap >= -1e-3:
                gaps.append(max(0.0, gap))
    return gaps


_FREEFORM_SURFACES = (
    GeomAbs_BSplineSurface,
    GeomAbs_BezierSurface,
    GeomAbs_OffsetSurface,
    GeomAbs_OtherSurface,
)


def exact_min_distance(
    a: TopoDS_Shape,
    b: TopoDS_Shape,
    *,
    witness: np.ndarray | None = None,
    stop_at: float = 1e-9,
) -> float:
    """Exact OpenCascade B-rep minimum distance via BRepExtrema_DistShapeShape with face-AABB branch-and-bound.

    Conservative per-face AABBs (`BRepBndLib.Add_s`) bound every face pair from below so complex
    or freeform bodies resolve curved contact seats accurately without evaluating all N x M pairs.
    """
    from OCP.TopAbs import TopAbs_FACE

    fa = [TopoDS.Face(f) for f in brep._explore(a, TopAbs_FACE)]
    fb = [TopoDS.Face(f) for f in brep._explore(b, TopAbs_FACE)]
    if not fa or not fb:
        return float("nan")
    free_a = np.array([BRepAdaptor_Surface(f).GetType() in _FREEFORM_SURFACES for f in fa], dtype=bool)
    free_b = np.array([BRepAdaptor_Surface(f).GetType() in _FREEFORM_SURFACES for f in fb], dtype=bool)
    if len(fa) + len(fb) <= EXACT_DISTANCE_FACES and not (free_a.any() or free_b.any()):
        d = BRepExtrema_DistShapeShape(a, b)
        d.Perform()
        return float(d.Value()) if d.IsDone() else float("nan")

    ba = np.array([fast_bbox(f) for f in fa], dtype=float)
    bb = np.array([fast_bbox(f) for f in fb], dtype=float)
    diff1 = ba[:, None, 0, :] - bb[None, :, 1, :]
    diff2 = bb[None, :, 0, :] - ba[:, None, 1, :]
    lb = np.linalg.norm(np.maximum(0.0, np.maximum(diff1, diff2)), axis=-1)
    ii, jj = np.indices(lb.shape)
    ii, jj = ii.ravel(), jj.ravel()
    lb_flat = lb.ravel()
    is_free = (free_a[ii] | free_b[jj]).astype(int)
    if witness is not None:
        w = np.asarray(witness, dtype=float)
        da = np.linalg.norm(np.maximum(0.0, np.maximum(ba[:, 0, :] - w, w - ba[:, 1, :])), axis=-1)
        db = np.linalg.norm(np.maximum(0.0, np.maximum(bb[:, 0, :] - w, w - bb[:, 1, :])), axis=-1)
        wdist = da[ii] + db[jj]
    else:
        wdist = np.zeros_like(lb_flat)
    touching = (lb_flat <= 1e-4).astype(int)
    tier = 1 - touching
    order = np.lexsort((wdist, is_free, np.where(touching == 1, 0.0, lb_flat), tier))

    best = float("inf")
    found = False
    for idx in order:
        i, j = int(ii[idx]), int(jj[idx])
        if found and lb[i, j] >= best - 1e-9:
            if tier[idx] == 1:
                break
            continue
        d = BRepExtrema_DistShapeShape(fa[i], fb[j])
        d.Perform()
        if d.IsDone():
            val = float(d.Value())
            if not found or val < best:
                best = val
                found = True
                if best <= stop_at:
                    return 0.0
    return best if found else float("nan")


def min_distance(a: TopoDS_Shape, b: TopoDS_Shape) -> float:
    use_mesh, deflection = _mesh_route(a, b)
    if use_mesh:
        return mesh_distance(a, b, deflection)
    d = BRepExtrema_DistShapeShape(a, b)
    d.Perform()
    return float(d.Value()) if d.IsDone() else float("nan")


def clearance(a: TopoDS_Shape, b: TopoDS_Shape, *, min_gap: float = 0.0, max_gap: float | None = None, interference_tol: float = 1e-3) -> dict[str, Any]:
    """No interference (common volume below tol) and, when asked, a gap band between two bodies."""
    a_faces, a_freeform = _distance_complexity(a)
    b_faces, b_freeform = _distance_complexity(b)
    has_freeform = a_freeform or b_freeform
    lo, hi = np.min([fast_bbox(a)[0], fast_bbox(b)[0]], axis=0), np.max([fast_bbox(a)[1], fast_bbox(b)[1]], axis=0)
    deflection = max(0.01, 5e-5 * float(np.linalg.norm(hi - lo)))
    use_mesh = a_faces + b_faces > EXACT_DISTANCE_FACES or has_freeform
    gap_method = "brep"
    if use_mesh:
        ma, mb = _mesh(a, deflection), _mesh(b, deflection)
        mesh_inter, mesh_common = _mesh_common(ma, mb)
        if not np.isfinite(mesh_inter):
            inter = _raw_common_volume(a, b)
            mesh_overlapped = False
        else:
            inter = float(mesh_inter)
            mesh_overlapped = inter > interference_tol
            if mesh_overlapped and mesh_common is not None:
                loc = _localized_common_volume(a, b, mesh_common, deflection)
                inter = float(loc) if np.isfinite(loc) else inter
        if inter <= interference_tol:
            gap, witness = _mesh_distance_with_witness(ma, mb, deflection)
            gap_method = "mesh"
            cylindrical = _cylindrical_gaps(a, b)
            if cylindrical:
                candidate = min(cylindrical, key=lambda value: abs(value - gap))
                if abs(candidate - gap) <= max(0.05, 2 * deflection):
                    gap, gap_method = candidate, "cylinder"
            if max_gap is not None and (
                gap > max_gap + 1e-6 or (gap_method != "cylinder" and (mesh_overlapped or not has_freeform))
            ):
                # Also for a cylinder pair: a carrier 0.1 mm clear of its bore all round still rests on the bore's shoulder.
                # Curved seats (cylindrical, conical, toroidal, or pads on curved shells) can show
                # polygonal STL sagitta/sampling gaps up to ~0.5 mm even at exact 0.000 mm B-rep contact,
                # or inward chord crossings hiding a real gap. Refine with exact B-rep distance.
                exact = exact_min_distance(a, b, witness=witness)
                if np.isfinite(exact):
                    gap, gap_method = exact, "brep"
            if gap_method != "brep" and 0.0 < min_gap <= gap:
                # Sampling and a cylinder pair can only overstate a gap (0.98 mm was read where the bodies stand 0.75 mm apart).
                # A clearly closer approach of the facets says where to look; the real surfaces there decide.
                closest = _mesh_min_gap(ma, mb, gap)
                if closest < gap - 3 * deflection:
                    real, settled = _surface_gap(a, b, ma, mb, gap, deflection)
                    if not settled:
                        gap, gap_method = closest, "mesh-closest"
                    elif real < gap - 1e-6:
                        gap, gap_method = real, "surface-closest"
        else:
            gap = 0.0
    else:
        inter = _raw_common_volume(a, b)
        gap = min_distance(a, b) if inter <= interference_tol else 0.0
    ok = inter <= interference_tol and gap >= min_gap - 1e-6 and (max_gap is None or gap <= max_gap + 1e-6)
    return {
        "interference_volume": inter,
        "gap": gap,
        "gap_method": gap_method,
        "min_gap": min_gap,
        "max_gap": max_gap,
        "ok": bool(ok),
    }


# --- wall thickness ---------------------------------------------------------------------------

THIN_CELL_MM = 4.0
THIN_CLUSTERS_MAX = 12


def thin_clusters(pts: np.ndarray, thick: np.ndarray, below: float, cell: float = THIN_CELL_MM, limit: int = THIN_CLUSTERS_MAX) -> list[dict[str, Any]]:
    """Where the sub-minimum wall is: surface samples thinner than `below`, binned on a `cell` mm grid, largest bins first.
    Each cluster is a box with its sample count, share of all samples and median thickness: a worker can act on a box."""
    mask = thick < below
    if not mask.any():
        return []
    p, t = pts[mask], thick[mask]
    keys = [tuple(k) for k in np.floor(p / cell).astype(int)]
    # occupied cells that share a face are one wall: union-find over the cells
    parent: dict[tuple[int, ...], tuple[int, ...]] = {k: k for k in set(keys)}

    def root(k: tuple[int, ...]) -> tuple[int, ...]:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for k in list(parent):
        for d in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):  # face-adjacent cells only: corner contact would chain unrelated skins into one box
            nb = (k[0] + d[0], k[1] + d[1], k[2] + d[2])
            if nb in parent:
                ra, rb = root(k), root(nb)
                if ra != rb:
                    parent[ra] = rb
    labels = np.asarray([hash(root(k)) for k in keys])
    out: list[dict[str, Any]] = []
    for lab in np.unique(labels):
        sel = labels == lab
        q = p[sel]
        out.append({"n": int(sel.sum()), "share": round(float(sel.sum()) / len(pts), 4), "median": round(float(np.median(t[sel])), 3),
                    "min": q.min(axis=0).round(2).tolist(), "max": q.max(axis=0).round(2).tolist()})
    out.sort(key=lambda c: -c["n"])
    return out[:limit]


def thickness(mesh_path: Path, *, samples: int = 4000, seed: int = 0, region: tuple[list[float], list[float]] | None = None,
              floor: float = 0.05, max_thickness: float | None = None, thin_below: float | None = None) -> dict[str, Any]:
    """Local wall thickness at sampled surface points: distance along the inward normal to the next surface hit.

    `region` restricts the sample to surface points inside a box (a wall of interest); hits closer than
    `floor` are the same face (skipped); `max_thickness` caps rays that cross the whole part (open interiors);
    `thin_below` adds `thin_clusters`, the boxes where samples measure under that thickness.
    """
    mesh = trimesh.load(mesh_path, force="mesh")
    if isinstance(mesh, trimesh.Scene):
        mesh = trimesh.util.concatenate(list(mesh.geometry.values()))
    rng = np.random.default_rng(seed)
    pts, fidx = trimesh.sample.sample_surface(mesh, samples * (4 if region else 1), seed=int(rng.integers(0, 2**31)))
    normals = mesh.face_normals[fidx]
    if region is not None:
        lo, hi = np.asarray(region[0], float), np.asarray(region[1], float)
        keep = np.all((pts >= lo) & (pts <= hi), axis=1)
        pts, normals = pts[keep], normals[keep]
    if len(pts) == 0:
        return {"ok": False, "error": "no surface samples in region", "samples": 0}
    origins = pts - normals * (floor * 0.5)
    locations, index_ray, _ = mesh.ray.intersects_location(origins, -normals, multiple_hits=True)
    best = np.full(len(pts), np.inf)
    if len(locations):
        # distances are measured from the true surface point (the origin sits floor/2 inside it)
        d = np.linalg.norm(locations - origins[index_ray], axis=1) + floor * 0.5
        for i, dist in zip(index_ray, d):
            if dist > floor and dist < best[i]:
                best[i] = dist
    finite = best[np.isfinite(best)]
    if max_thickness is not None:
        finite = finite[finite <= max_thickness]
    if len(finite) == 0:
        return {"ok": False, "error": "no inward hits", "samples": int(len(pts))}
    order = np.argsort(best)
    thin_idx = order[:5]
    out = {
        "samples": int(len(pts)), "hits": int(len(finite)),
        "min": float(finite.min()), "p01": float(np.percentile(finite, 1)), "p05": float(np.percentile(finite, 5)), "p50": float(np.percentile(finite, 50)), "max": float(finite.max()),
        "thinnest_points": [pts[i].round(3).tolist() for i in thin_idx if np.isfinite(best[i])],
    }
    if thin_below is not None:
        ok = np.isfinite(best) if max_thickness is None else (np.isfinite(best) & (best <= max_thickness))
        out["thin_clusters"] = thin_clusters(pts[ok], best[ok], float(thin_below))
    return out


# --- passages ---------------------------------------------------------------------------------

def _mesh_key(p: Path) -> tuple[str, int, int]:
    st = p.stat()
    return (str(p.resolve()), st.st_size, st.st_mtime_ns)


def ball_closing(solid: np.ndarray, r_vox: int) -> np.ndarray:
    """Morphological closing by a Euclidean ball of `r_vox` voxels through two distance transforms: dilation is
    `dist(x, solid) <= r`, erosion of that is `dist(x, ~dilated) > r`. Exact for the ball and O(N), where
    scipy's structuring-element closing is O(N * r^3) (minutes per passage on a 0.25 mm duct grid)."""
    from scipy import ndimage

    dilated = ndimage.distance_transform_edt(~solid) <= r_vox
    return ndimage.distance_transform_edt(dilated) > r_vox


FILL_LEAK_RATIO = 0.8


def _rasterize_filled(mesh: trimesh.Trimesh, pitch: float) -> tuple[np.ndarray, np.ndarray]:
    """Anisotropic triangle-to-voxel surface rasterizer + 6-connected interior fill.

    Avoids trimesh's isotropic `voxelize_subdivide` (which crashes at `max_iter=10` on long smooth
    cylinders and spikes RAM to tens of GB on dense annular shells).
    """
    from scipy.ndimage import binary_fill_holes

    lo, hi = np.asarray(mesh.bounds[0], float), np.asarray(mesh.bounds[1], float)
    origin = lo.copy()
    shape = np.maximum(1, np.ceil((hi - lo) / pitch).astype(int) + 1)
    grid = np.zeros(tuple(int(x) for x in shape), dtype=bool)
    tris = np.asarray(mesh.triangles, float)
    if len(tris) == 0:
        return grid, origin
    inv_pitch = 1.0 / pitch
    step = 0.45 * pitch
    v0 = tris[:, 0, :]
    e1 = tris[:, 1, :] - v0
    e2 = tris[:, 2, :] - v0
    l1 = np.linalg.norm(e1, axis=1)
    l2 = np.linalg.norm(e2, axis=1)
    # Ensure e1 is the shorter edge so outer loops stay minimal
    swap = l1 > l2
    if np.any(swap):
        e1[swap], e2[swap] = e2[swap].copy(), e1[swap].copy()
        l1[swap], l2[swap] = l2[swap].copy(), l1[swap].copy()
    n1 = np.maximum(1, np.ceil(l1 / step).astype(int))
    n2 = np.maximum(1, np.ceil(l2 / step).astype(int))
    max_idx = shape - 1

    # Fast vectorized path for small triangles (n1 <= 4 and n2 <= 4)
    small = (n1 <= 4) & (n2 <= 4)
    if np.any(small):
        us, vs = [], []
        for i in range(5):
            u = i / 4.0
            for j in range(5 - i):
                us.append(u)
                vs.append(j / 4.0)
        u_arr = np.asarray(us, float)[None, :, None]
        v_arr = np.asarray(vs, float)[None, :, None]
        s_v0 = v0[small][:, None, :]
        s_e1 = e1[small][:, None, :]
        s_e2 = e2[small][:, None, :]
        # Process in chunks to cap peak memory
        chunk = 16384
        for start in range(0, len(s_v0), chunk):
            pts = s_v0[start:start + chunk] + u_arr * s_e1[start:start + chunk] + v_arr * s_e2[start:start + chunk]
            idx = np.clip(np.rint((pts - origin) * inv_pitch).astype(np.intp), 0, max_idx)
            grid[idx[..., 0], idx[..., 1], idx[..., 2]] = True

    # Anisotropic edge-stepped path for large triangles
    for k in np.flatnonzero(~small):
        p0, a_vec, b_vec = v0[k], e1[k], e2[k]
        na, nb = int(n1[k]), int(n2[k])
        for i in range(na + 1):
            u = i / na
            m = max(1, int(np.ceil((1.0 - u) * nb)))
            v_vals = np.linspace(0.0, 1.0 - u, m + 1)[:, None]
            pts = (p0 + u * a_vec) + v_vals * b_vec
            idx = np.clip(np.rint((pts - origin) * inv_pitch).astype(np.intp), 0, max_idx)
            grid[idx[:, 0], idx[:, 1], idx[:, 2]] = True

    padded = np.pad(grid, 1, constant_values=False)
    filled = binary_fill_holes(padded)[1:-1, 1:-1, 1:-1]
    return filled, origin


@functools.lru_cache(maxsize=4)
def _closed_grid(mesh_key: tuple[str, int, int], pitch: float, seal_radius: float | None, pad_voxels: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, float | None, dict[str, Any]]:
    """(voxel solid before closing, after closing, world origin of voxel (0,0,0), effective seal mm, fill integrity), shared by every passage of one part.

    The flood fill leaks through cracks in a non-watertight shell, leaving thick material as void; a fake cavity
    then reads as a passage (voron reference STL: 802 open edges, fill 11.5 of 40.1 cm3). `fill` records the ratio.
    """
    mesh = trimesh.load(mesh_key[0], force="mesh")
    if isinstance(mesh, trimesh.Scene):
        mesh = trimesh.util.concatenate(list(mesh.geometry.values()))
    solid, origin = _rasterize_filled(mesh, pitch)
    mesh_volume = float(abs(mesh.volume))
    fill_volume = float(solid.sum()) * pitch ** 3
    ratio = fill_volume / mesh_volume if mesh_volume > 0 else None
    open_edges = int((np.bincount(mesh.edges_unique_inverse) == 1).sum())
    fill = {"watertight": bool(mesh.is_watertight), "open_edges": open_edges, "mesh_volume": mesh_volume, "fill_volume": fill_volume, "fill_ratio": ratio,
            "leak": bool(ratio is not None and ratio < FILL_LEAK_RATIO)}
    # pad so the exterior is connected around the part (and the closing has room to work)
    pad = max(pad_voxels, int(np.ceil((seal_radius or 0) / pitch)) + 2)
    solid = np.pad(solid, pad, constant_values=False)
    origin = origin - pad * pitch
    before = solid
    seal_effective = None
    if seal_radius:
        # whole voxels rounded DOWN: a 2.4 mm seal at 0.5 mm pitch must not become a 2.5 mm ball that fills a 2.5 mm bore
        r = max(1, int(seal_radius // pitch))
        seal_effective = r * pitch
        solid = ball_closing(before, r)
    before.setflags(write=False)
    solid.setflags(write=False)
    return before, solid, origin, seal_effective, fill


def passage(mesh_path: Path, a: list[float], b: list[float], *, pitch: float = 0.5, plugs: list[tuple[list[float], list[float]]] | None = None,
            seal_radius: float | None = None, pad_voxels: int = 3, expect_connected: bool = True) -> dict[str, Any]:
    """Is there an interior void path from `a` to `b` that does not go around the outside?

    The STL is voxelized and filled. Ports are sealed either by `plugs` (boxes in mm) or by a
    morphological closing of radius `seal_radius` (mm), which shuts every opening narrower than
    about twice that radius while leaving the passage itself open. Void voxels touching the padded
    bounding box are `exterior`. Both probes must lie in interior void voxels and (when
    `expect_connected`) share a connected component; `reaches_exterior` reports an unsealed opening.
    """
    from scipy import ndimage

    before, solid, origin, seal_effective, fill = _closed_grid(_mesh_key(Path(mesh_path)), float(pitch), seal_radius, pad_voxels)
    solid = solid.copy()  # plugs are painted per passage; the closed grid is shared across passages
    out_err = None
    if fill["leak"]:
        out_err = (f"voxel fill leaked: filled {fill['fill_volume']:.0f} mm3 of a {fill['mesh_volume']:.0f} mm3 mesh ({fill['open_edges']} open edges); "
                   "void components inside the material are artefacts, not passages; tessellate a watertight mesh from the STEP first")
    elif seal_radius:
        sealed_probe = [tuple(int(x) for x in np.round((np.asarray(p, float) - origin) / pitch).astype(int)) for p in (a, b)]
        if all(all(0 <= k < n for k, n in zip(i, solid.shape)) and solid[i] and not before[i] for i in sealed_probe):
            out_err = f"the closing radius {seal_effective:g} mm fills the passage at both probe points; seal a uniform bore with `plugs` over its mouths instead"

    def idx(p: list[float]) -> tuple[int, int, int]:
        i = np.round((np.asarray(p, float) - origin) / pitch).astype(int)
        return tuple(int(x) for x in i)

    def inside(i: tuple[int, int, int]) -> bool:
        return all(0 <= k < n for k, n in zip(i, solid.shape))

    for lo, hi in plugs or []:
        i0, i1 = idx(lo), idx(hi)
        sl = tuple(slice(max(0, min(p, q)), min(n, max(p, q) + 1)) for p, q, n in zip(i0, i1, solid.shape))
        solid[sl] = True
    void = ~solid
    labels, n = ndimage.label(void)
    border = np.zeros_like(void)
    border[0, :, :] = border[-1, :, :] = border[:, 0, :] = border[:, -1, :] = border[:, :, 0] = border[:, :, -1] = True
    exterior_labels = set(np.unique(labels[border & void]).tolist()) - {0}
    ia, ib = idx(a), idx(b)
    out: dict[str, Any] = {"pitch": pitch, "grid": list(solid.shape), "components": int(n), "exterior_components": len(exterior_labels)}
    for name, i in (("a", ia), ("b", ib)):
        if not inside(i):
            out[name] = {"state": "outside-grid"}
            continue
        lab = int(labels[i])
        out[name] = {"index": list(i), "state": "solid" if solid[i] else ("exterior" if lab in exterior_labels else "interior"), "label": lab}
    la, lb = out["a"].get("label"), out["b"].get("label")
    interior_ok = out["a"].get("state") == "interior" and out["b"].get("state") == "interior"
    out["connected"] = bool(interior_ok and la == lb)
    out["reaches_exterior"] = bool((la in exterior_labels) or (lb in exterior_labels))
    if out["a"].get("state") == "interior":
        comp = labels == la
        # the void voxels are wholly void, the solid layer touching them partly: the true volume lies between the two counts
        out["passage_volume"] = float(comp.sum() * pitch ** 3)
        out["passage_volume_max"] = float((comp.sum() + (ndimage.binary_dilation(comp) & solid).sum()) * pitch ** 3)
    out["seal_radius"] = seal_radius
    out["seal_effective_mm"] = seal_effective
    out["fill"] = fill
    if out_err:
        out["error"] = out_err
    out["expect_connected"] = expect_connected
    out["ok"] = bool(interior_ok and not out["reaches_exterior"] and (out["connected"] if expect_connected else not out["connected"]) and not fill["leak"])
    return out
