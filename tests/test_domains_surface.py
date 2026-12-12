"""The domains stage's boundary STL must be a closed surface: written face by face when the faces meet exactly, re-indexed by
topology and crack-closed when they do not, and refused when it stays open."""

import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from opencad.assembly import domains


def _edges(tri):
    e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    return np.unique(e, axis=0, return_counts=True)[1]


def _rows(shape):
    rows = domains.face_table(shape)
    return rows, {row["id"]: ["wall" if row["type"] != "plane" else "flat"] for row in rows}


def _read(path):
    verts, labels = [], []
    label = None
    for line in path.read_text().splitlines():
        w = line.split()
        if w and w[0] == "solid":
            label = w[1]
        elif w and w[0] == "vertex":
            verts.append(" ".join(w[1:]))
            if len(verts) % 3 == 0:
                labels.append(label)
    _, inv = np.unique(np.asarray(verts), return_inverse=True)
    return inv.reshape(-1, 3), labels


def test_a_closed_face_by_face_surface_is_written_as_before(tmp_path):
    shape = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(10, 10, 10).Shape(),
                            BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(5, 5, 2), gp_Dir(0, 0, 1)), 2.0, 10.0).Shape()).Shape()
    rows, claims = _rows(shape)
    rec = domains.write_patches(tmp_path / "a.stl", rows, claims, shape=shape)
    assert rec["closed"] and rec["open_edges"] == rec["nonmanifold_edges"] == 0 and "repair" not in rec
    tri, labels = _read(tmp_path / "a.stl")
    assert len(tri) == rec["triangles"] and set(labels) == {"wall", "flat"}
    assert (_edges(tri) == 2).all()
    # the same bytes as the writer without the shape (the face-by-face text is kept whenever it is closed)
    rows2, claims2 = _rows(shape)
    domains.write_patches(tmp_path / "b.stl", rows2, claims2)
    assert (tmp_path / "a.stl").read_bytes() == (tmp_path / "b.stl").read_bytes()


def test_indexing_by_topology_closes_poles_and_shared_edges():
    shape = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, -10), gp_Pnt(10, 10, 10)).Shape(),
                            BRepPrimAPI_MakeSphere(4.0).Shape()).Shape()
    rows, _ = _rows(shape)
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    for row in rows:
        BRepMesh_IncrementalMesh(row["face"], 0.05, False, 0.3, True)
    _, per_face, rec = domains._indexed_surface(shape, [row["face"] for row in rows])
    tri = np.concatenate([t for t in per_face if t is not None])
    assert rec["faces_without_triangulation"] == 0
    assert (_edges(tri) == 2).all()  # the sphere's poles and seam and the box's edges are shared exactly


def _tetra():
    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float) * 0.1
    tris = [np.array([[0, 2, 1]]), np.array([[0, 1, 3]]), np.array([[1, 2, 3]]), np.array([[0, 3, 2]])]
    return points, tris


def test_close_cracks_fills_a_small_loop_against_its_neighbours():
    points, tris = _tetra()
    tris[2] = tris[2][:0]  # a face whose triangulation lost its triangle: a 0.14 mm crack
    points2, out, rec = domains._close_cracks(points, tris)
    tri = np.concatenate(out)
    assert rec["cracks_closed"] == 1 and rec["holes_left"] == 0 and rec["fill_triangles"] == 1
    assert (_edges(tri) == 2).all()
    halves = {tuple(h) for h in np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])}
    assert all((b, a) in halves for a, b in halves)  # consistently oriented
    # the four-sided crack is fanned from its centroid
    points, tris = _tetra()
    quad_pts = np.vstack([points, [[0.1, 0.1, 0.0]]])
    sq = [np.array([[0, 2, 4], [0, 4, 1]]), np.array([[0, 1, 3]]), np.array([[0, 3, 2]])]  # 1-4-2-3 left open
    points2, out, rec = domains._close_cracks(quad_pts, sq)
    tri = np.concatenate(out)
    assert rec["cracks_closed"] == 1 and len(points2) == len(quad_pts) + 1 and (_edges(tri) == 2).all()


def test_close_cracks_leaves_a_hole_wider_than_a_crack():
    points, tris = _tetra()
    points = points * 100  # 10 mm
    tris[2] = tris[2][:0]
    _, out, rec = domains._close_cracks(points, tris)
    assert rec["holes_left"] == 1 and rec["fill_triangles"] == 0
    assert (_edges(np.concatenate(out)) == 1).sum() == 3


def test_edge_counts_reads_equal_text_as_one_point():
    a, b, c, d = "0 0 0", "1 0 0", "0 1 0", "0 0 1"
    rec = domains._edge_counts([(a, c, b), (a, b, d), (b, c, d), (a, d, c), (a, a, b)])
    assert rec == {"triangles": 5, "degenerate": 1, "open_edges": 0, "nonmanifold_edges": 0}
    rec = domains._edge_counts([(a, c, b), (a, b, d)])
    assert rec["open_edges"] == 4 and rec["defects_at"]


def test_t_junctions_are_split_so_both_sides_share_the_points():
    """One face's edge p0-p1 against another face that splits it at m (a non-conformal B-rep seam): the triangle owning p0-p1
    is split at m, so p0-m and m-p1 are shared from both sides; a vertex further than T_JUNCTION_MM off the edge is left."""
    points = np.array([[0, 0, 0], [2, 0, 0], [1, 1, 0], [1, 0, 0], [1, -1, 0]], float)
    upper = np.array([[0, 1, 2]])  # p0 -> p1 -> p2
    lower = np.array([[3, 0, 4], [1, 3, 4]])  # m -> p0 -> q, p1 -> m -> q
    out, rec = domains._split_t_junctions(points, [upper, lower])
    tri = np.concatenate(out)
    halves = {tuple(h) for h in np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]).tolist()}
    assert rec["split_triangles"] == 1 and len(out[0]) == 2
    assert {(0, 3), (3, 0), (3, 1), (1, 3)} <= halves and (0, 1) not in halves
    far = points.copy()
    far[3, 1] = -0.1  # 0.1 mm below the edge
    out, rec = domains._split_t_junctions(far, [upper, lower])
    assert rec["split_triangles"] == 0 and len(out[0]) == 1
