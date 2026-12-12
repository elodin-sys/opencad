"""Domains: fluid regions derived by boolean (capped box minus walls and inner bodies, the piece holding the seed), sealed and
compared with the source's fluid body; every face of a bounded body mapped to one named boundary, with per-patch STLs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from opencad.assembly import AsmCtx
from opencad.geomcheck import brep

PAD_MM = 2.0
TOUCH_SAMPLES = 16
ANGLE_TOL_DEG = 1.0


def _compound(shapes: list[Any]):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    for s in shapes:
        b.Add(comp, s)
    return comp


def _fuse(shapes: list[Any]):
    """One solid tool: a compound tool leaves a zero-gap seat between two walls (a bolted flange) open as a seam."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.TopTools import TopTools_ListOfShape

    if len(shapes) == 1:
        return shapes[0]
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(shapes[0])
    for s in shapes[1:]:
        tools.Append(s)
    op = BRepAlgoAPI_Fuse()
    op.SetArguments(args)
    op.SetTools(tools)
    op.Build()
    return op.Shape() if op.IsDone() else None


def _boxes_meet(a: Any, b: Any) -> bool:
    (alo, ahi), (blo, bhi) = brep.bbox(a), brep.bbox(b)
    return all(alo[i] <= bhi[i] and blo[i] <= ahi[i] for i in range(3))


def _common_volume(a: Any, b: Any) -> float:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    if not _boxes_meet(a, b):
        return 0.0
    op = BRepAlgoAPI_Common(a, b)
    op.Build()
    return brep.volume(op.Shape()) if op.IsDone() else math.nan


def _union_error(tool: Any, shapes: list[Any], rel: float = 1e-4) -> str | None:
    """None when the fused union's volume lies within its Bonferroni bounds, the bodies' sum less every pairwise overlap and the
    sum less the largest; otherwise the error, naming the pairs whose own fuse breaks inclusion-exclusion. A failed fuse can return
    a valid solid that invents volume or drops a body's piece."""
    vols = [brep.volume(s) for s in shapes]
    pairs = {(i, j): _common_volume(shapes[i], shapes[j]) for i in range(len(shapes)) for j in range(i + 1, len(shapes))}
    total, v = sum(vols), brep.volume(tool)
    tol = rel * total + 1.0
    if not any(math.isnan(x) for x in pairs.values()) and total - sum(pairs.values()) - tol <= v <= total - max(pairs.values(), default=0.0) + tol:
        return None
    bad = []
    for (i, j), ov in pairs.items():
        if ov == 0.0 and not _boxes_meet(shapes[i], shapes[j]):
            continue
        f = _fuse([shapes[i], shapes[j]])
        fv = brep.volume(f) if f is not None else math.nan
        if not abs(fv - (vols[i] + vols[j] - ov)) <= rel * (vols[i] + vols[j]) + 1.0:
            bad.append(f"bodies {i}+{j} fuse to {fv:.1f} mm3, expected {vols[i] + vols[j] - ov:.1f}")
    return f"fused union {v:.1f} mm3 outside [{total - sum(pairs.values()):.1f}, {total - max(pairs.values(), default=0.0):.1f}]" + (
        f"; {'; '.join(bad)}" if bad else "")


def _subtract(box: Any, shapes: list[Any]) -> tuple[Any, str] | tuple[None, str]:
    """The box minus the bodies' fused union (a compound or one cut per body leaves a zero-gap seat or a press fit as a seam); None
    with the reason when the union fails its volume check."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    tool = _fuse(shapes)
    if tool is None:
        return None, "fuse failed"
    err = _union_error(tool, shapes)
    if err:
        return None, err
    cut = BRepAlgoAPI_Cut(box, tool)
    cut.Build()
    return (cut.Shape(), "fused") if cut.IsDone() else (None, "cut failed")


def _half_space(point: list[float], normal: list[float]):
    """The solid half-space on the side opposite to `normal` (the fluid side of an outward cap normal)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    n = np.asarray(normal, float) / np.linalg.norm(normal)
    face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*point), gp_Dir(*n))).Face()
    ref = np.asarray(point, float) - n
    return BRepPrimAPI_MakeHalfSpace(face, gp_Pnt(*ref)).Solid()


def opening_radius(fluid: Any, point: list[float], normal: list[float], tol: float = 0.05) -> float | None:
    """How far the fluid body's planar face in the cap plane reaches from the cap point (None when no such face exists)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    c, n = np.asarray(point, float), np.asarray(normal, float) / np.linalg.norm(normal)
    best = None
    for f in brep._explore(fluid, TopAbs_FACE):
        s = BRepAdaptor_Surface(TopoDS.Face_s(f))
        if s.GetType() != GeomAbs_Plane:
            continue
        pl = s.Plane()
        d, o = pl.Axis().Direction(), pl.Location()
        if abs(abs(d.X() * n[0] + d.Y() * n[1] + d.Z() * n[2]) - 1.0) > 1e-3 or abs((np.array([o.X(), o.Y(), o.Z()]) - c) @ n) > tol:
            continue
        lo, hi = brep.bbox(f)
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        r = float(np.max(np.linalg.norm(corners - c, axis=1)))
        best = r if best is None else min(best, r)
    return best


def _plug(point: list[float], normal: list[float], radius: float, height: float):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    n = np.asarray(normal, float) / np.linalg.norm(normal)
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*point), gp_Dir(*n)), radius, height).Shape()


def _mesh_surface_area(shape: Any) -> float:
    import shutil
    import tempfile

    import trimesh

    from opencad.backends.local import write_stl

    td = Path(tempfile.mkdtemp(prefix="opencad-domain-area-"))
    try:
        path = write_stl(shape, td / "domain.stl", deflection=0.2, angular=0.3)
        return float(trimesh.load(path, force="mesh").area)
    finally:
        shutil.rmtree(td, ignore_errors=True)


def derive_fluid(walls: list[Any], minus: list[Any], caps: list[Any], seed: list[float], fluid_body: Any = None) -> dict[str, Any]:
    """Padded box over the walls and the cap points minus walls and inner bodies, each port closed at its cap, and the piece holding the
    seed. A cap whose plane the fluid body crosses elsewhere gets a local plug just outside the plane (sized from the fluid body's face
    there); every other cap clips the half-space beyond its plane."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut

    from opencad.geomcheck.assembly import make_box

    lo, hi = brep.bbox(_compound(walls))
    # caps can bound the fluid beyond the walls (an open box around a duct)
    pts = [list(cap.point) for cap in caps]
    lo = [min([lo[i], *(p[i] for p in pts)]) - PAD_MM for i in range(3)]
    hi = [max([hi[i], *(p[i] for p in pts)]) + PAD_MM for i in range(3)]
    region, method = _subtract(make_box(lo, hi), [*walls, *minus])
    if region is None:
        return {"ok": False, "error": f"walls/minus subtraction failed ({method}; bodies numbered walls then minus, in order)"}
    for cap in caps:
        r = None
        if fluid_body is not None:
            flo, fhi = brep.bbox(fluid_body)
            corners = np.array([[x, y, z] for x in (flo[0], fhi[0]) for y in (flo[1], fhi[1]) for z in (flo[2], fhi[2])])
            n = np.asarray(cap.normal, float) / np.linalg.norm(cap.normal)
            if float(np.max((corners - np.asarray(cap.point, float)) @ n)) > PAD_MM:  # the fluid crosses this cap's plane elsewhere
                r = opening_radius(fluid_body, list(cap.point), list(cap.normal))
        # a plug touching the wall face must be cut on its own: a compound tool leaves the coplanar contact open
        op = (BRepAlgoAPI_Cut(region, _plug(list(cap.point), list(cap.normal), r + 1.0, PAD_MM)) if r is not None
              else BRepAlgoAPI_Common(region, _half_space(list(cap.point), list(cap.normal))))
        op.Build()
        if not op.IsDone():
            return {"ok": False, "error": f"cap {cap.name}: closing the port failed"}
        region = op.Shape()
    pieces = brep.solids(region)
    piece = next((s for s in pieces if brep.classify_points(s, [tuple(seed)])[0] == "in"), None)
    if piece is None:
        return {"ok": False, "error": f"no fluid piece contains the seed {list(seed)} ({len(pieces)} pieces)", "pieces": len(pieces), "subtraction": method}
    plo, phi = brep.bbox(piece)
    leaks = [f"{'xyz'[i]}{'-' if k == 0 else '+'}" for i in range(3) for k, (a, b) in enumerate(((plo[i], lo[i]), (phi[i], hi[i]))) if abs(a - b) < 1e-3]
    return {
        "ok": not leaks,
        "sealed": not leaks,
        "leaks_to": leaks,
        "volume": brep.volume(piece),
        "surface_area": _mesh_surface_area(piece),
        "surface_area_method": "mesh",
        "bbox_min": plo,
        "bbox_max": phi,
        "pieces": len(pieces),
        "subtraction": method,
        "shape": piece,
    }


def _deviation(a: Any, b: Any) -> dict[str, Any]:
    import shutil
    import tempfile
    from pathlib import Path

    from opencad.backends.local import write_stl
    from opencad.geomcheck import mesh

    td = Path(tempfile.mkdtemp(prefix="opencad-fluid-"))
    try:
        from OCP.BRepTools import BRepTools
        from OCP.TopAbs import TopAbs_FACE

        high_face_count = len(brep._explore(a, TopAbs_FACE)) + len(brep._explore(b, TopAbs_FACE)) > 500
        deflection = 0.2 if high_face_count else 0.02
        BRepTools.Clean_s(a)
        BRepTools.Clean_s(b)
        write_stl(a, td / "a.stl", deflection=deflection, angular=0.3)
        write_stl(b, td / "b.stl", deflection=deflection, angular=0.3)
        samples = 5000
        dev = mesh.deviation(td / "a.stl", td / "b.stl", samples=samples)
        return {
            "p99": max(
                dev["candidate_to_reference"]["p99"],
                dev["reference_to_candidate"]["p99"],
            ),
            "hausdorff_estimate": dev["hausdorff_estimate"],
            "method": "coarse-point-to-mesh",
            "samples": samples,
            "deflection": deflection,
        }
    finally:
        shutil.rmtree(td, ignore_errors=True)


def fluids(actx: AsmCtx, shapes: dict[str, Any]) -> dict[str, Any]:
    from opencad.backends.local import write_step

    out = {}
    for fv in actx.contract.fluid_volumes:
        missing = [b for b in [*fv.walls, *fv.minus] if b not in shapes]
        if missing:
            out[fv.name] = {"ok": False, "error": f"bodies missing from the export: {missing}"}
            continue
        d = derive_fluid([shapes[b] for b in fv.walls], [shapes[b] for b in fv.minus], fv.caps, list(fv.seed), shapes.get(fv.body) if fv.body else None)
        region = d.pop("shape", None)
        row: dict[str, Any] = dict(d)
        if region is not None:
            path = actx.results_dir / "export" / "bodies" / f"{fv.name}-derived.step"
            write_step(region, path, f"{fv.name}-derived")
            row["derived_step"] = str(path)
            if fv.volume is not None:
                ok, band = fv.volume.within(d["volume"])
                row["volume_check"] = {"measured": d["volume"], "expected": fv.volume.expected, "band": band, "ok": ok}
            if fv.body is not None:
                body = shapes.get(fv.body)
                if body is None:
                    row["agreement"] = {"ok": False, "error": f"fluid body {fv.body} missing from the export"}
                else:
                    bv = brep.volume(body)
                    dev = _deviation(body, region)
                    # p99 each way: a boolean-derived region keeps zero-volume fins where faces touch coplanar (a shaft end on a wall)
                    row["agreement"] = {"body": fv.body, "volume_body": bv, "volume_derived": d["volume"], "volume_rel": abs(bv - d["volume"]) / d["volume"],
                                        "deviation_p99_mm": dev["p99"], "hausdorff_mm": dev["hausdorff_estimate"], "hausdorff_max_mm": fv.hausdorff_max,
                                        "ok": dev["p99"] <= fv.hausdorff_max}
        row["ok"] = bool(row.get("ok")) and (row.get("volume_check") or {}).get("ok", True) and (row.get("agreement") or {}).get("ok", True)
        out[fv.name] = row
    return out


def face_table(shape: Any) -> list[dict[str, Any]]:
    """Every face with its type, area, centroid, outward normal (planes) or axis and radius (cylinders)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    rows = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    i = 0
    while exp.More():
        f = TopoDS.Face_s(exp.Current())
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(f, props)
        c = props.CentreOfMass()
        lo, hi = brep.bbox(f)
        row: dict[str, Any] = {
            "id": i,
            "area": float(props.Mass()),
            "centroid": [c.X(), c.Y(), c.Z()],
            "bbox_min": lo,
            "bbox_max": hi,
            "type": "other",
            "face": f,
        }
        s = BRepAdaptor_Surface(f)
        if s.GetType() == GeomAbs_Plane:
            d = s.Plane().Axis().Direction()
            n = np.array([d.X(), d.Y(), d.Z()])
            row.update(type="plane", normal=(-n if f.Orientation() == TopAbs_REVERSED else n).tolist())
        elif s.GetType() == GeomAbs_Cylinder:
            cyl = s.Cylinder()
            ax = cyl.Axis()
            row.update(type="cylinder", axis_point=[ax.Location().X(), ax.Location().Y(), ax.Location().Z()],
                       axis_dir=[ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z()], radius=float(cyl.Radius()))
        rows.append(row)
        i += 1
        exp.Next()
    return rows


def _surface_distance(other: Any) -> Any:
    """Surface signatures of one body, reused for every fluid-face ownership query."""
    return face_table(other)


def _face_points(face: Any, limit: int = TOUCH_SAMPLES) -> list[np.ndarray]:
    """Points on the face's own surface at sampled triangles' parameter centroids: a flat triangle's centroid sags off a curved
    face by up to the mesh deflection, past the touching tolerance on a small fillet."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location

    BRepMesh_IncrementalMesh(face, 0.2, False, 0.5, True)
    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, loc)
    if tri is None:
        return []
    trsf = loc.Transformation()
    surf = BRep_Tool.Surface_s(face) if tri.HasUVNodes() else None
    pts = []
    n = tri.NbTriangles()
    for k in np.linspace(1, n, min(limit, n)).astype(int):
        a, b, c = tri.Triangle(int(k)).Get()
        if surf is not None:
            uv = np.mean([[tri.UVNode(x).X(), tri.UVNode(x).Y()] for x in (a, b, c)], axis=0)
            q = surf.Value(float(uv[0]), float(uv[1]))
            pts.append(np.array([q.X(), q.Y(), q.Z()]))
            continue
        p = [tri.Node(x).Transformed(trsf) for x in (a, b, c)]
        pts.append(np.mean([[q.X(), q.Y(), q.Z()] for q in p], axis=0))
    return pts


def _on_faces(points: list[np.ndarray], candidates: list[dict[str, Any]], tol: float) -> bool:
    """Every point within `tol` of some candidate face, nearest bounding box first."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    for p in points:
        gaps = [(float(np.linalg.norm(np.maximum(np.subtract(c["bbox_min"], p), 0) + np.maximum(np.subtract(p, c["bbox_max"]), 0))), k)
                for k, c in enumerate(candidates)]
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()
        for gap, k in sorted(gaps):
            if gap > tol:
                return False
            distance = BRepExtrema_DistShapeShape(vertex, candidates[k]["face"])
            distance.Perform()
            if distance.IsDone() and distance.Value() <= tol:
                break
        else:
            return False
    return True


def _touches(row: dict[str, Any], surfaces: list[dict[str, Any]], tol: float) -> bool:
    """Whether the fluid face lies on the other body. Same-type faces decide by exact signature, a plane by coplanarity, a
    cylinder by coaxiality; anything else (cones, tori, B-splines: their area centroid lies off the face) by points sampled
    on the face itself against every nearby face of the body."""

    def overlaps(candidate: dict[str, Any]) -> bool:
        return all(
            row["bbox_min"][axis] <= candidate["bbox_max"][axis] + tol
            and candidate["bbox_min"][axis] <= row["bbox_max"][axis] + tol
            for axis in range(3)
        )

    nearby = [candidate for candidate in surfaces if overlaps(candidate)]
    candidates = [candidate for candidate in nearby if candidate["type"] == row["type"]]
    for candidate in candidates:
        centroid_error = float(np.linalg.norm(np.subtract(row["centroid"], candidate["centroid"])))
        bbox_error = max(
            abs(a - b)
            for a, b in zip(
                [*row["bbox_min"], *row["bbox_max"]],
                [*candidate["bbox_min"], *candidate["bbox_max"]],
            )
        )
        area_error = abs(row["area"] - candidate["area"])
        if centroid_error <= tol and bbox_error <= tol and area_error <= 1e-6 * max(1.0, row["area"]):
            return True
    points: list[np.ndarray] | None = None
    if row["type"] == "plane":
        normal = np.asarray(row["normal"], float)
        coplanar = [
            candidate
            for candidate in candidates
            if abs(float(np.dot(normal, np.asarray(candidate["normal"], float)))) >= math.cos(math.radians(ANGLE_TOL_DEG))
            and abs(float(np.dot(np.subtract(row["centroid"], candidate["centroid"]), np.asarray(candidate["normal"], float)))) <= tol
        ]
        if coplanar:
            points = _face_points(row["face"])
            if points and _on_faces(points, coplanar, tol):
                return True
    if row["type"] == "cylinder":
        coaxial = []
        for candidate in candidates:
            offset, angle = brep.axis_distance(
                row["axis_point"],
                row["axis_dir"],
                candidate["axis_point"],
                candidate["axis_dir"],
            )
            if angle <= ANGLE_TOL_DEG and offset <= tol and abs(row["radius"] - candidate["radius"]) <= tol:
                coaxial.append(candidate)
        if coaxial:
            points = _face_points(row["face"])
            if points and _on_faces(points, coaxial, tol):
                return True
    # a plane or a cylinder was decided against its own type above; it can still lie on a free-form face of the body
    rest = [candidate for candidate in nearby if row["type"] == "other" or candidate["type"] == "other"]
    if not rest:
        return False
    if points is None:
        points = _face_points(row["face"])
    return bool(points) and _on_faces(points, rest, tol)


def _selects(b: Any, row: dict[str, Any], dists: dict[str, Any]) -> bool:
    cos_tol = math.cos(math.radians(ANGLE_TOL_DEG))
    if b.select == "plane":
        if row["type"] != "plane":
            return False
        n = np.asarray(b.normal, float) / np.linalg.norm(b.normal)
        return float(np.dot(row["normal"], n)) >= cos_tol and abs(float(np.dot(np.subtract(row["centroid"], b.point), n))) <= b.tolerance
    if b.select == "cylinder":
        if row["type"] != "cylinder":
            return False
        d = np.asarray(b.direction, float) / np.linalg.norm(b.direction)
        if abs(float(np.dot(row["axis_dir"], d))) < cos_tol or abs(row["radius"] - float(b.radius)) > b.tolerance:
            return False
        w = np.subtract(b.point, row["axis_point"])
        return float(np.linalg.norm(w - np.dot(w, d) * d)) <= b.tolerance
    if b.select == "region":
        lo, hi = b.region
        return all(l - 1e-9 <= x <= h + 1e-9 for x, l, h in zip(row["centroid"], lo, hi))
    if b.select == "touching":
        dist = dists.get(b.touching)
        return dist is not None and _touches(row, dist, b.tolerance)
    return False


def _resolve_same_role_conflicts(claims: dict[int, list[str]], specs: list[Any]) -> dict[int, list[str]]:
    roles = {spec.name: spec.role for spec in specs}
    order = {spec.name: index for index, spec in enumerate(specs)}
    counts = {name: 0 for name in roles}
    for names in claims.values():
        if len(names) == 1:
            counts[names[0]] = counts.get(names[0], 0) + 1
    resolved = {}
    for face_id, names in sorted(claims.items()):
        if len(names) < 2 or len({roles.get(name) for name in names}) != 1:
            continue
        choice = min(names, key=lambda name: (counts.get(name, 0), order.get(name, len(order))))
        claims[face_id] = [choice]
        counts[choice] = counts.get(choice, 0) + 1
        resolved[face_id] = names
    return resolved


def boundaries(actx: AsmCtx, shapes: dict[str, Any]) -> dict[str, Any]:
    from opencad.assembly.joints import chain

    out: dict[str, Any] = {}
    by_body: dict[str, list[Any]] = {}
    fluid_bodies = {p.name for p in actx.contract.parts if p.role == "fluid"} | {f.body or f.name for f in actx.contract.fluid_volumes}
    rotating_bodies = [p.name for p in actx.contract.parts if p.name in shapes and p.name not in fluid_bodies
                       and any(j.rotates for j in chain(actx.contract, p.name))]
    for b in actx.contract.boundaries:
        by_body.setdefault(b.body, []).append(b)
    for body, specs in by_body.items():
        shape = shapes.get(body)
        if shape is None:
            out[body] = {"ok": False, "error": f"{body} missing from the export"}
            continue
        physical_specs = [s for s in specs if s.select != "mesh_patch"]
        rows = face_table(shape)
        dists = {
            s.touching: _surface_distance(shapes[s.touching])
            for s in physical_specs
            if s.select == "touching" and s.touching in shapes
        }
        claims: dict[int, list[str]] = {}
        for b in [s for s in physical_specs if s.select != "rest"]:
            for row in rows:
                if _selects(b, row, dists):
                    claims.setdefault(row["id"], []).append(b.name)
        rest = [s for s in physical_specs if s.select == "rest"]
        for row in rows:
            if row["id"] not in claims and rest:
                claims[row["id"]] = [rest[0].name]
        resolved_same_role = _resolve_same_role_conflicts(claims, specs)
        labels = {}
        for b in specs:
            if b.select == "mesh_patch":
                labels[b.name] = {
                    "role": b.role,
                    "faces": [],
                    "area": 0.0,
                    "ok": True,
                    "delegated": "external_mesh_patch",
                }
                continue
            ids = [i for i, names in claims.items() if b.name in names]
            area = sum(rows[i]["area"] for i in ids)
            lab: dict[str, Any] = {"role": b.role, "faces": sorted(ids), "area": area, "ok": bool(ids)}
            if b.area is not None:
                ok, band = b.area.within(area)
                lab["area_check"] = {"measured": area, "expected": b.area.expected, "band": band, "ok": ok}
                lab["ok"] = lab["ok"] and ok
            labels[b.name] = lab
        stationary_on_rotating = []
        if body in fluid_bodies:
            for other in rotating_bodies:
                if other not in dists:
                    dists[other] = _surface_distance(shapes[other])
                for b in specs:
                    if b.role != "wall":
                        continue
                    ids = [i for i in labels[b.name]["faces"] if _touches(rows[i], dists[other], b.tolerance)]
                    if ids:
                        stationary_on_rotating.append({"body": other, "label": b.name, "faces": ids, "tolerance_mm": b.tolerance})
                        labels[b.name]["ok"] = False
        unassigned = [r["id"] for r in rows if r["id"] not in claims]
        conflicts = {i: names for i, names in claims.items() if len(names) > 1}
        surface = write_patches(actx.results_dir / "boundaries" / f"{body}.stl", rows, claims, shape=shape)
        out[body] = {"faces": [{k: v for k, v in r.items() if k != "face"} | {"label": (claims.get(r["id"]) or [None])[0]} for r in rows],
                     "labels": labels, "unassigned": unassigned, "conflicts": conflicts,
                     "resolved_same_role_conflicts": resolved_same_role,
                     "stationary_on_rotating": stationary_on_rotating,
                     "surface": surface,
                     "ok": not unassigned and not conflicts and all(v["ok"] for v in labels.values()) and surface["closed"]}
        if not surface["closed"]:
            out[body]["error"] = (
                f"the boundary surface of {body} is not closed: {surface['open_edges']} open and {surface['nonmanifold_edges']} "
                f"non-manifold edges remain after indexing its triangulation by topology and closing cracks narrower than "
                f"{CRACK_MM:g} mm (near {surface.get('defects_at')}); a mesher cannot tell inside from outside there, so the CAD "
                "body has to be repaired (sliver faces, gaps between faces)"
            )
    return out


CRACK_MM = 0.5  # an open loop of the indexed surface no wider than this is a crack left by a failed face triangulation
T_JUNCTION_MM = 0.06  # a boundary vertex this close to an open edge (past BRepMesh's 0.05 mm chordal deflection) lies on it
MERGE_MM = 1e-4  # mesh edges and B-rep edges shorter than this collapse to a point


def write_patches(path: Path, rows: list[dict[str, Any]], claims: dict[int, list[str]], *, shape: Any = None) -> dict[str, Any]:
    """One ASCII STL with a `solid <label>` block per boundary (the mesher's patch regions); triangles follow each face's
    orientation. Returns the surface record: triangles, open and non-manifold edges as a reader sees them (equal written
    coordinates are one point), `closed`, and `repair` when the face-by-face surface was not closed.

    Each face is written from its own triangulation; where those meet exactly (every surface so far but a few) the file is
    that, byte for byte. Where they do not (sub-micrometre CAD edges, a sliver face whose triangulation misses part of its
    boundary, two faces whose shared-edge nodes differ within the edge tolerance), the same triangulations are re-indexed by
    topology (`_indexed_surface`) and the cracks closed (`_close_cracks`); a distance weld is never used, since it merges the
    two sides of a knife edge such as a pump cutwater into non-manifold edges. A surface still open is written, reported, and
    fails the boundary check."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    labels = [(claims.get(row["id"]) or ["unassigned"])[0] for row in rows]
    groups: dict[str, list[str]] = {}
    written: list[tuple[str, str, str]] = []
    for row, label in zip(rows, labels):
        f = row["face"]
        BRepMesh_IncrementalMesh(f, 0.05, False, 0.3, True)
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(f, loc)
        if tri is None:
            continue
        trsf = loc.Transformation()
        rev = f.Orientation() == TopAbs_REVERSED
        lines = groups.setdefault(label, [])
        for k in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(k).Get()
            if rev:
                b, c = c, b
            p = [np.array([q.X(), q.Y(), q.Z()]) for q in (tri.Node(x).Transformed(trsf) for x in (a, b, c))]
            lines.append(_facet(p))
            written.append(tuple(_vertex(v) for v in p))
    record = _edge_counts(written)
    if not (record["open_edges"] or record["nonmanifold_edges"]) or shape is None:
        record["closed"] = not (record["open_edges"] or record["nonmanifold_edges"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"solid {label}\n{''.join(tris)}endsolid {label}\n" for label, tris in groups.items()), encoding="utf-8")
        return record
    points, per_face, repair = _indexed_surface(shape, [row["face"] for row in rows])
    points, per_face, cracks = _close_cracks(points, per_face)
    repair.update(cracks)
    if cracks["holes_left"]:
        per_face, split = _split_t_junctions(points, per_face)
        repair.update(split)
    groups = {}
    written = []
    for t, label in zip(per_face, labels):
        if t is None:
            continue
        lines = groups.setdefault(label, [])
        for tri_ids in t:
            p = points[tri_ids]
            verts = tuple(_vertex(v) for v in p)
            if len(set(verts)) < 3:
                repair["dropped_when_written"] = repair.get("dropped_when_written", 0) + 1
                continue
            lines.append(_facet(p))
            written.append(verts)
    fixed = _edge_counts(written)
    out = fixed | {"closed": not (fixed["open_edges"] or fixed["nonmanifold_edges"]),
                   "repair": repair | {"face_by_face": record}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"solid {label}\n{''.join(tris)}endsolid {label}\n" for label, tris in groups.items()), encoding="utf-8")
    return out


def _vertex(v: np.ndarray) -> str:
    return f"{v[0]:.6e} {v[1]:.6e} {v[2]:.6e}"


def _facet(p: list[np.ndarray] | np.ndarray) -> str:
    n = np.cross(p[1] - p[0], p[2] - p[0])
    n = n / (np.linalg.norm(n) or 1.0)
    return (f"  facet normal {n[0]:.6e} {n[1]:.6e} {n[2]:.6e}\n    outer loop\n" + "".join(f"      vertex {_vertex(v)}\n" for v in p)
            + "    endloop\n  endfacet\n")


def _edge_counts(written: list[tuple[str, str, str]]) -> dict[str, Any]:
    """Triangles, open and non-manifold edges of written facets, equal vertex text being one point (as a reader merges them);
    facets whose vertices coincide as written are left out of the edge count."""
    ids: dict[str, int] = {}
    tris = [[ids.setdefault(v, len(ids)) for v in t] for t in written]
    tri = np.asarray([t for t in tris if len(set(t)) == 3], int).reshape(-1, 3)
    out: dict[str, Any] = {"triangles": len(written), "degenerate": len(written) - len(tri), "open_edges": 0, "nonmanifold_edges": 0}
    if len(tri):
        e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
        edges, uses = np.unique(e, axis=0, return_counts=True)
        out.update(open_edges=int((uses == 1).sum()), nonmanifold_edges=int((uses > 2).sum()))
        if out["open_edges"] or out["nonmanifold_edges"]:
            text = {i: v for v, i in ids.items()}
            out["defects_at"] = [text[int(edges[k][0])] for k in np.flatnonzero(uses != 2)[:5]]
    return out


def _indexed_surface(shape: Any, faces: list[Any]) -> tuple[np.ndarray, list[np.ndarray | None], dict[str, Any]]:
    """The faces' existing triangulations indexed by topology instead of by coordinates: a node on an edge is (edge,
    parameter), an edge end is its vertex, every node of a degenerated edge (a pole) is its vertex, interior nodes belong to
    their face; one triangulation node carrying two keys joins them, B-rep edges and mesh edges shorter than MERGE_MM
    collapse, and triangles that collapse are dropped. Faces sharing an edge then share its points exactly."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_REVERSED, TopAbs_VERTEX
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    vmap, emap = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_VERTEX, vmap)
    TopExp.MapShapes_s(shape, TopAbs_EDGE, emap)
    keys: dict[tuple, int] = {}
    coords: list[tuple[float, float, float]] = []
    parent: list[int] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    def gid(key: tuple, xyz: tuple[float, float, float]) -> int:
        index = keys.get(key)
        if index is None:
            index = keys[key] = len(coords)
            coords.append(xyz)
            parent.append(index)
        return index

    def vertex(v: Any) -> int:
        p = BRep_Tool.Pnt_s(v)
        return gid(("v", vmap.FindIndex(v)), (p.X(), p.Y(), p.Z()))

    def ends_of(edge: Any) -> list[tuple[float, Any]]:
        ends = []
        exp = TopExp_Explorer(edge, TopAbs_VERTEX)
        while exp.More():
            v = TopoDS.Vertex_s(exp.Current())
            exp.Next()
            ends.append((BRep_Tool.Parameter_s(v, edge), v))
        return ends

    joined = conflicts = missing = 0
    for i in range(1, emap.Extent() + 1):
        edge = TopoDS.Edge_s(emap.FindKey(i))
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, props)
        ends = ends_of(edge)
        if len(ends) == 2 and (BRep_Tool.Degenerated_s(edge) or props.Mass() < MERGE_MM):
            a, b = vertex(ends[0][1]), vertex(ends[1][1])
            if find(a) != find(b):
                union(a, b)
                joined += 1
    per_face: list[np.ndarray | None] = []
    for fi, face in enumerate(faces):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            per_face.append(None)
            missing += 1
            continue
        trsf = loc.Transformation()
        nodes = [(q.X(), q.Y(), q.Z()) for q in (tri.Node(i).Transformed(trsf) for i in range(1, tri.NbNodes() + 1))]
        local = [-1] * len(nodes)

        def assign(local: list[int], node: int, g: int) -> None:
            nonlocal conflicts
            if local[node] >= 0 and find(local[node]) != find(g):
                union(local[node], g)
                conflicts += 1
            local[node] = g

        exp = TopExp_Explorer(face, TopAbs_EDGE)
        while exp.More():
            edge = TopoDS.Edge_s(exp.Current())
            exp.Next()
            poly = BRep_Tool.PolygonOnTriangulation_s(edge, tri, loc)
            if poly is None:
                continue
            idx, n = poly.Nodes(), poly.NbNodes()
            if BRep_Tool.Degenerated_s(edge):
                g = vertex(TopExp.FirstVertex_s(edge))
                for k in range(1, n + 1):
                    assign(local, idx.Value(k) - 1, g)
                continue
            ei = emap.FindIndex(edge)
            params = poly.Parameters() if poly.HasParameters() else None
            ends = ends_of(edge)
            for k in range(1, n + 1):
                node = idx.Value(k) - 1
                if k in (1, n) and ends:
                    if params is not None:
                        t = params.Value(k)
                        v = min(ends, key=lambda end: abs(end[0] - t))[1]
                    else:
                        v = ends[0][1] if k == 1 else ends[-1][1]
                    assign(local, node, vertex(v))
                else:
                    key = ("e", ei, round(params.Value(k), 12)) if params is not None else ("e", ei, k)
                    assign(local, node, gid(key, nodes[node]))
        for i, g in enumerate(local):
            if g < 0:
                local[i] = gid(("f", fi, i), nodes[i])
        t = np.asarray([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)], int).reshape(-1, 3) - 1
        t = np.asarray(local)[t]
        if face.Orientation() == TopAbs_REVERSED:
            t = t[:, [0, 2, 1]]
        per_face.append(t)
    points = np.asarray(coords, float)
    live = [t for t in per_face if t is not None]
    short = 0
    if live:
        allt = np.concatenate(live)
        e = np.unique(np.sort(np.concatenate([allt[:, [0, 1]], allt[:, [1, 2]], allt[:, [2, 0]]]), axis=1), axis=0)
        for a, b in e[np.linalg.norm(points[e[:, 0]] - points[e[:, 1]], axis=1) < MERGE_MM]:
            union(int(a), int(b))
            short += 1
    root = np.asarray([find(i) for i in range(len(points))], int)
    dropped = 0
    out: list[np.ndarray | None] = []
    for t in per_face:
        if t is None:
            out.append(None)
            continue
        t = root[t]
        keep = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
        dropped += int((~keep).sum())
        out.append(t[keep])
    return points, out, {"merge_mm": MERGE_MM, "faces_without_triangulation": missing, "joined_short_brep_edges": joined,
                         "node_conflicts": conflicts, "collapsed_mesh_edges": short, "dropped_triangles": dropped}


def _split_t_junctions(points: np.ndarray, per_face: list[np.ndarray | None]) -> tuple[list[np.ndarray | None], dict[str, Any]]:
    """Close T-junctions: where two faces meet along an edge the B-rep does not share (one side's edge split at a vertex the
    other side's edge does not have), an open edge has open-boundary vertices of the other side lying on it, within
    T_JUNCTION_MM of the segment. The triangle that owns the edge is split at those vertices, in order along it, so both sides
    use the same points; only vertices on open edges are considered, so a closed region is never touched. Repeated until no
    edge splits."""
    from scipy.spatial import cKDTree

    splits = 0
    per_face = [None if t is None else t.copy() for t in per_face]
    for _ in range(8):
        owners: dict[tuple[int, int], tuple[int, int, int]] = {}  # half-edge -> (face, triangle row, third vertex)
        for f, t in enumerate(per_face):
            if t is None:
                continue
            for r, (a, b, c) in enumerate(t.tolist()):
                owners[(a, b)] = (f, r, c)
                owners[(b, c)] = (f, r, a)
                owners[(c, a)] = (f, r, b)
        open_half = [(a, b) for (a, b) in owners if (b, a) not in owners]
        if not open_half:
            break
        ends = sorted({v for edge in open_half for v in edge})
        tree = cKDTree(points[ends])
        replace: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        for a, b in open_half:
            f, r, w = owners[(a, b)]
            if (f, r) in replace:
                continue
            pa, pb = points[a], points[b]
            d = pb - pa
            length = float(np.linalg.norm(d))
            if length == 0.0:
                continue
            on = []
            for k in tree.query_ball_point((pa + pb) / 2, length / 2 + T_JUNCTION_MM):
                v = ends[k]
                if v in (a, b):
                    continue
                s = float(np.dot(points[v] - pa, d)) / length**2
                if 0.0 < s < 1.0 and float(np.linalg.norm(pa + s * d - points[v])) <= T_JUNCTION_MM:
                    on.append((s, v))
            if on:
                chain = [a, *(v for _, v in sorted(on)), b]
                replace[(f, r)] = [(chain[i], chain[i + 1], w) for i in range(len(chain) - 1)]
        if not replace:
            break
        for f in {f for f, _ in replace}:
            rows = [r for g, r in replace if g == f]
            keep = np.ones(len(per_face[f]), bool)
            keep[rows] = False
            added = np.asarray([tri for r in rows for tri in replace[(f, r)]], int)
            per_face[f] = np.concatenate([per_face[f][keep], added])
        splits += len(replace)
    return per_face, {"t_junction_mm": T_JUNCTION_MM, "split_triangles": splits}


def _close_cracks(points: np.ndarray, per_face: list[np.ndarray | None]) -> tuple[np.ndarray, list[np.ndarray | None], dict[str, Any]]:
    """Close the cracks a failed face triangulation leaves (BRepMesh does not always recover the boundary of a micrometre-wide
    sliver face): the half-edges without a twin are chained into loops, a loop is split where it meets itself, and each loop
    no wider than CRACK_MM is fanned from a new point at its centroid (a three-edge loop is one triangle). A fill triangle joins
    the face of the half-edge it closes and runs against it, so the orientation stays consistent."""
    live = [(i, t) for i, t in enumerate(per_face) if t is not None]
    record: dict[str, Any] = {"crack_mm": CRACK_MM, "open_half_edges": 0, "cracks_closed": 0, "fill_triangles": 0, "holes_left": 0}
    if not live:
        return points, per_face, record
    have: set[tuple[int, int]] = set()
    halves: list[tuple[int, int, int]] = []
    for i, t in live:
        for a, b in np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]):
            have.add((int(a), int(b)))
            halves.append((int(a), int(b), i))
    open_half = [(a, b, f) for a, b, f in halves if (b, a) not in have]
    record["open_half_edges"] = len(open_half)
    if not open_half:
        return points, per_face, record
    nxt: dict[int, list[tuple[int, int]]] = {}
    for a, b, f in open_half:
        nxt.setdefault(b, []).append((a, f))
    loops: list[list[tuple[int, int, int]]] = []
    while nxt:
        start = next(iter(nxt))
        loop, cur = [], start
        while cur in nxt:
            a, f = nxt[cur].pop()
            if not nxt[cur]:
                del nxt[cur]
            loop.append((cur, a, f))
            cur = a
            if cur == start:
                break
        loops.append(loop)
    new_points = [tuple(p) for p in points]
    extra: dict[int, list[tuple[int, int, int]]] = {}
    for loop in loops:
        stack: list[tuple[int, int, int]] = []
        simple: list[list[tuple[int, int, int]]] = []
        for seg in loop:
            stack.append(seg)
            starts = [s[0] for s in stack]
            if seg[1] in starts:
                k = starts.index(seg[1])
                simple.append(stack[k:])
                stack = stack[:k]
        if stack:
            simple.append(stack)
        for s in simple:
            ids = [seg[0] for seg in s]
            if s[-1][1] != s[0][0] or float(np.ptp(points[ids], axis=0).max()) > CRACK_MM:
                record["holes_left"] += 1
                continue
            record["cracks_closed"] += 1
            if len(s) == 3:
                extra.setdefault(s[0][2], []).append((s[0][0], s[1][0], s[2][0]))
                record["fill_triangles"] += 1
                continue
            c = len(new_points)
            new_points.append(tuple(points[ids].mean(axis=0)))
            for b, a, f in s:
                extra.setdefault(f, []).append((b, a, c))
                record["fill_triangles"] += 1
    out = [None if t is None else (np.concatenate([t, np.asarray(extra[i], int)]) if i in extra else t) for i, t in enumerate(per_face)]
    return np.asarray(new_points, float), out, record


def run(actx: AsmCtx) -> dict[str, Any]:
    shapes = {}
    for p in actx.contract.parts:
        f = actx.placed_step(p.name)
        if f.exists():
            shapes[p.name] = brep.read_step(f)
    fl = fluids(actx, shapes)
    for fv in actx.contract.fluid_volumes:
        if fv.body is None and fl.get(fv.name, {}).get("derived_step"):
            shapes[fv.name] = brep.read_step(Path(fl[fv.name]["derived_step"]))
    bd = boundaries(actx, shapes)
    for body, row in bd.items():
        problems = row.get("stationary_on_rotating") or []
        if problems:
            names = [fv.name for fv in actx.contract.fluid_volumes if (fv.body or fv.name) == body] or [body]
            error = "; ".join(f"fluid faces {p['faces']} labelled {p['label']} (wall) lie on rotating body {p['body']}" for p in problems)
            for name in names:
                fluid = fl.setdefault(name, {})
                fluid.update(ok=False, stationary_on_rotating=problems, error="; ".join(filter(None, [fluid.get("error"), error])))
    applicable = bool(actx.contract.fluid_volumes or actx.contract.boundaries)
    return {"ok": all(v.get("ok") for v in fl.values()) and all(v.get("ok") for v in bd.values()), "applicable": applicable, "fluids": fl, "boundaries": bd}
