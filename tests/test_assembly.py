"""Multi-body and interior checks: clearance, solid selection, wall thickness, passage connectivity."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Compound

from opencad.geomcheck import assembly
from opencad.geomcheck import brep
from opencad.truth.mutants import write_stl


def _duct():
    outer = BRepPrimAPI_MakeBox(40, 40, 40).Shape()
    inner = BRepPrimAPI_MakeBox(gp_Pnt(2, 2, 2), gp_Pnt(38, 38, 38)).Shape()
    shell = BRepAlgoAPI_Cut(outer, inner).Shape()
    port = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-1, 20, 20), gp_Dir(1, 0, 0)), 3, 42).Shape()
    return BRepAlgoAPI_Cut(shell, port).Shape()


PLUGS = [([-0.5, 16, 16], [2.5, 24, 24]), ([37.5, 16, 16], [40.5, 24, 24])]


def test_passage_refuses_a_leaked_voxel_fill(tmp_path: Path):
    """A cracked shell (one face missing) lets the flood fill into the material: the fake cavity must not read as a passage."""
    import trimesh

    solid = trimesh.creation.box(extents=(40, 40, 40))
    stl = tmp_path / "solid.stl"
    solid.export(stl)
    ok = assembly.passage(stl, [0, 0, 0], [10, 0, 0], pitch=1.0)
    assert ok["a"]["state"] == "solid" and not ok["fill"]["leak"] and ok["fill"]["fill_ratio"] > 0.9
    # drop one face of the box: the fill leaks, the interior becomes a fake air component
    cracked = trimesh.Trimesh(solid.vertices.copy(), solid.faces[:-1].copy(), process=False)
    cracked_stl = tmp_path / "cracked.stl"
    cracked.export(cracked_stl)
    r = assembly.passage(cracked_stl, [0, 0, 0], [10, 0, 0], pitch=1.0)
    assert r["fill"]["leak"] and r["fill"]["open_edges"] == 3 and r["fill"]["fill_ratio"] < assembly.FILL_LEAK_RATIO
    assert not r["ok"] and "voxel fill leaked" in r["error"]


def test_clearance_gap_and_interference():
    a = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(11.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    r = assembly.clearance(a, b, min_gap=1.0)
    assert r["ok"] and abs(r["gap"] - 1.5) < 1e-9 and r["interference_volume"] < 1e-9
    assert not assembly.clearance(a, b, min_gap=2.0)["ok"]
    c = BRepPrimAPI_MakeBox(gp_Pnt(9.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    r = assembly.clearance(a, c)
    assert not r["ok"] and abs(r["interference_volume"] - 50) < 1e-6


def test_a_broken_pool_keeps_what_came_back_and_evaluates_the_rest_here(monkeypatch, capsys):
    import concurrent.futures

    import numpy as np

    from opencad.assembly import kinematics

    class Breaks:
        def __init__(self, **_kw): ...

        def __enter__(self):
            return self

        def __exit__(self, *_exc): ...

        def map(self, f, jobs):
            yield f(jobs[0])
            raise concurrent.futures.process.BrokenProcessPool("killed")

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", Breaks)
    shapes = {"a": BRepPrimAPI_MakeBox(10, 10, 10).Shape(), "b": BRepPrimAPI_MakeBox(10, 10, 10).Shape()}
    tasks = []
    for k in range(6):
        step = np.eye(4)
        step[0, 3] = 2.0 * k
        tasks.append((k, "a", "b", np.eye(4), step))
    out = kinematics.interference(shapes, tasks, workers=3)
    assert {k: round(v) for k, v in out.items()} == {(k, "a", "b"): max(0, 1000 - 200 * k) for k in range(6)}
    assert "evaluating 2 of 3 shares" in capsys.readouterr().out


def test_min_distance_routes_complex_pairs_to_bounded_mesh(monkeypatch):
    a = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(11.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 1)
    monkeypatch.setattr(assembly, "mesh_distance", lambda *args: 1.5)
    assert assembly.min_distance(a, b) == 1.5


def test_min_distance_routes_freeform_pairs_to_bounded_mesh(monkeypatch):
    a = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(11.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    monkeypatch.setattr(assembly, "_distance_complexity", lambda shape: (6, shape is a))
    monkeypatch.setattr(assembly, "mesh_distance", lambda *args: 1.5)
    assert assembly.min_distance(a, b) == 1.5


def test_complex_clearance_uses_bounded_mesh_boolean(monkeypatch):
    a = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(11.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 1)
    separated = assembly.clearance(a, b, min_gap=1.0)
    assert separated["ok"] and abs(separated["gap"] - 1.5) < 0.01
    c = BRepPrimAPI_MakeBox(gp_Pnt(9.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    overlapping = assembly.clearance(a, c)
    assert not overlapping["ok"] and abs(overlapping["interference_volume"] - 50) < 0.1
    touching = BRepPrimAPI_MakeBox(gp_Pnt(10, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    contact = assembly.clearance(a, touching, max_gap=0.05)
    assert contact["ok"] and contact["interference_volume"] < 1e-3 and contact["gap"] < 0.01


def test_cylindrical_gap_uses_exact_step_radii():
    pin = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 10.0, 20.0).Shape()
    outer = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 12.0, 20.0).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 10.21, 20.0).Shape()
    shroud = BRepAlgoAPI_Cut(outer, bore).Shape()
    gaps = assembly._cylindrical_gaps(pin, shroud)
    assert any(abs(gap - 0.21) < 1e-9 for gap in gaps)


def test_mass_props_match_full_properties():
    shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
    fast = brep.mass_props(shape)
    full = brep.volume_props(shape)
    assert abs(fast["volume"] - full["volume"]) < 1e-9
    assert abs(fast["volume"] - 6000) < 1e-9
    assert all(abs(a - b) < 1e-12 for a, b in zip(fast["center_of_mass"], full["center_of_mass"]))
    assert all(abs(a - b) < 1e-12 for a, b in zip(fast["center_of_mass"], [5.0, 10.0, 15.0]))


def test_agreement_volumes_are_gauss_kronrod_to_1e7_or_a_twentieth_of_the_limit(monkeypatch):
    from opencad.assembly.verify import _agreement_volumes

    expected, measured = object(), object()
    precise_calls = []

    def precise(shape, tolerance):
        precise_calls.append((shape, tolerance))
        return (100.0 if shape is expected else 100.005), 1e-8

    monkeypatch.setattr(brep, "precise_volume", precise)
    result = _agreement_volumes(expected, measured, 1e-4)
    assert result["method"] == "gauss-kronrod" and result["estimated_errors"] == [1e-8, 1e-8]
    assert abs(result["relative"] - 5e-5) < 1e-12
    assert precise_calls == [(expected, 1e-7), (measured, 1e-7)]
    precise_calls.clear()
    _agreement_volumes(expected, measured, 1e-7)
    assert [t for _, t in precise_calls] == [5e-9, 5e-9]


def _periodic_bspline_prism(height=100.0):
    """A prism over one closed periodic B-spline outline, the LS89 vane's topology (one free-form side face, two planar caps), with
    its reference volume and centroid x from the outline's dense polygon."""
    import math

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.gp import gp_Vec
    from OCP.TColgp import TColgp_HArray1OfPnt

    n = 40
    pts = TColgp_HArray1OfPnt(1, n)
    for i in range(n):
        t = 2 * math.pi * i / n
        pts.SetValue(i + 1, gp_Pnt(30 * math.cos(t), 6 * math.sin(t) + 3 * math.sin(2 * t), 0))
    interp = GeomAPI_Interpolate(pts, True, 1e-7)
    interp.Perform()
    curve = interp.Curve()
    face = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(curve).Edge()).Wire()).Face()
    xy = np.array([[curve.Value(u).X(), curve.Value(u).Y()] for u in np.linspace(curve.FirstParameter(), curve.LastParameter(), 20001)])
    cross = xy[:-1, 0] * xy[1:, 1] - xy[1:, 0] * xy[:-1, 1]
    signed = 0.5 * float(np.sum(cross))
    centroid_x = float(np.sum((xy[:-1, 0] + xy[1:, 0]) * cross)) / (6 * signed)
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape(), abs(signed) * height, centroid_x


def test_volume_is_bounded_on_a_bspline_prism():
    """ls-89: fixed-order Gauss read the vane 27 % low and the derived passage 2.7 % high, outside the contract's 1e-4 band; the
    adaptive rule reads this prism 19 % low, its centroid 3.9 mm off, while reporting a 1e-16 error. Gauss-Kronrod over the knot
    spans is bounded."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    prism, reference, centroid_x = _periodic_bspline_prism()
    fixed = GProp_GProps()
    BRepGProp.VolumeProperties_s(prism, fixed, True, False, False)
    assert abs(fixed.Mass() - reference) > 5e-3 * reference
    assert abs(brep.volume(prism) - reference) < 1e-6 * reference
    props = brep.mass_props(prism)
    assert abs(props["volume"] - reference) < 1e-6 * reference
    assert np.allclose(props["center_of_mass"], [centroid_x, 0.0, 50.0], atol=1e-4)
    assert np.isfinite(props["inertia_about_com"]).all()


def test_mesh_distance_sees_face_interiors(monkeypatch):
    import trimesh

    def fail_unbounded(*args, **kwargs):
        raise AssertionError("unbounded full-mesh R-tree")

    monkeypatch.setattr(trimesh.proximity, "closest_point", fail_unbounded)

    def cyl(r, z, h):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), r, h).Shape()

    # a land 0.25 under the middle of a bore whose vertices are only at its ends, and a collar 1.0 past the tube end
    tube = BRepAlgoAPI_Cut(cyl(12, 0, 40), cyl(10.25, 0, 40)).Shape()
    pin = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(cyl(9, 5, 37), cyl(10, 15, 10)).Shape(), cyl(11.5, 41, 1)).Shape()
    assert abs(assembly.mesh_distance(pin, tube, 0.0003) - 0.25) < 0.01


def test_dense_surface_sampling_does_not_build_all_vertex_normals(monkeypatch):
    import numpy as np
    import trimesh

    class DenseMesh:
        vertices = np.zeros((11, 3))
        face_normals = np.ones((1, 3))

        @property
        def vertex_normals(self):
            raise AssertionError("unbounded dense vertex-normal calculation")

    monkeypatch.setattr(
        trimesh.sample,
        "sample_surface",
        lambda mesh, count, seed: (np.zeros((count, 3)), np.zeros(count, dtype=int)),
    )
    points, normals = assembly._surface_points(DenseMesh(), 10, 0)
    assert points.shape == normals.shape == (10, 3)


def test_select_solid_by_point():
    a = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(11.5, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    comp = TopoDS_Compound()
    bb = BRep_Builder()
    bb.MakeCompound(comp)
    bb.Add(comp, a)
    bb.Add(comp, b)
    assert assembly.solid_props(assembly.select_solid(comp, [15, 5, 5]))["bbox_min"] == [11.5, 0.0, 0.0]
    assert assembly.select_solid(comp, [10.7, 5, 5]) is None


def test_thickness_and_passage(tmp_path: Path):
    duct = _duct()
    stl = write_stl(duct, tmp_path / "duct.stl", 0.05)
    th = assembly.thickness(stl, samples=3000, max_thickness=10)
    assert abs(th["min"] - 2.0) < 0.05 and abs(th["p50"] - 2.0) < 0.05
    # a 2 mm wall is never "thin" under a 0.75 minimum; under a 3 mm minimum every sample is, and the clusters box the whole duct
    assert assembly.thickness(stl, samples=3000, max_thickness=10, thin_below=0.75)["thin_clusters"] == []
    clusters = assembly.thickness(stl, samples=3000, max_thickness=10, thin_below=3.0)["thin_clusters"]
    assert clusters and clusters[0]["n"] >= clusters[-1]["n"] and abs(clusters[0]["median"] - 2.0) < 0.05 and 0 < clusters[0]["share"] <= 1
    assert all(len(c["min"]) == 3 and len(c["max"]) == 3 and all(a <= b for a, b in zip(c["min"], c["max"])) for c in clusters)
    r = assembly.passage(stl, [5, 20, 20], [35, 20, 20], pitch=0.5, plugs=PLUGS)
    assert r["ok"] and r["connected"] and not r["reaches_exterior"] and r["a"]["state"] == "interior"
    true_volume = 36.0 ** 3 - 2 * 0.5 * 8 * 8  # the cavity less the plugs' 0.5 mm reach into it
    assert r["passage_volume"] < true_volume < r["passage_volume_max"], (r["passage_volume"], r["passage_volume_max"])
    from opencad.geomcheck.multibody import check_passages

    spec = {"name": "p", "point_a": [5, 20, 20], "point_b": [35, 20, 20], "pitch": 1.0, "plugs": PLUGS, "volume_min": 0.98 * true_volume, "volume_max": 1.02 * true_volume}
    band = check_passages(stl, [spec])["p"]
    assert band["volume_check"]["measured"] < spec["volume_min"] and band["volume_check"]["ok"] and band["ok"]  # the raw count alone misses the band
    assert not check_passages(stl, [{**spec, "volume_min": 1.2 * true_volume, "volume_max": 1.3 * true_volume}])["p"]["ok"]
    unplugged = assembly.passage(stl, [5, 20, 20], [35, 20, 20], pitch=0.5, plugs=[])
    assert unplugged["reaches_exterior"] and not unplugged["ok"]
    blocked = BRepAlgoAPI_Fuse(duct, BRepPrimAPI_MakeBox(gp_Pnt(18, 0, 0), gp_Pnt(22, 40, 40)).Shape()).Shape()
    stl2 = write_stl(blocked, tmp_path / "blocked.stl", 0.05)
    r3 = assembly.passage(stl2, [5, 20, 20], [35, 20, 20], pitch=0.5, plugs=PLUGS)
    assert not r3["connected"] and not r3["ok"]
    assert assembly.passage(stl, [20, 20, 1], [35, 20, 20], pitch=0.5, plugs=PLUGS)["a"]["state"] == "solid"


def test_a_closer_approach_that_sampling_missed_fails_the_minimum_gap(monkeypatch):
    a, b = BRepPrimAPI_MakeBox(10, 10, 10).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(10.7, 0, 0), gp_Pnt(20, 10, 10)).Shape()
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 0)
    monkeypatch.setattr(assembly, "exact_min_distance", lambda *_, **__: pytest.fail("bladed bodies cannot afford the exact distance for a minimum gap"))
    monkeypatch.setattr(assembly, "_mesh_distance_with_witness", lambda *_: (0.95, None))  # sampling that missed the closest approach
    r = assembly.clearance(a, b, min_gap=0.9)
    assert not r["ok"] and r["gap_method"] == "surface-closest" and abs(r["gap"] - 0.7) < 1e-6
    monkeypatch.setattr(assembly, "_mesh_distance_with_witness", lambda *_: (0.71, None))
    assert assembly.clearance(a, b, min_gap=0.7)["ok"], "a difference within the facets' own error changes nothing"


def test_a_facet_cutting_across_a_curve_does_not_fail_the_minimum_gap(monkeypatch, tmp_path):
    import trimesh

    from opencad.backends.local import write_stl

    axis = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    shaft = BRepPrimAPI_MakeCylinder(axis, 9, 0.9).Shape()
    bore = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 0), gp_Pnt(20, 20, 0.9)).Shape(), BRepPrimAPI_MakeCylinder(axis, 10, 0.9).Shape()).Shape()
    fine, coarse = trimesh.load(write_stl(shaft, tmp_path / "a.stl", 0.005), force="mesh"), trimesh.load(write_stl(bore, tmp_path / "b.stl", 0.5, 0.8), force="mesh")
    assert assembly._mesh_min_gap(fine, coarse, 5.0) < 0.85, "the coarse bore stands well inside the real one"
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 0)
    monkeypatch.setattr(assembly, "_mesh", lambda shape, _: fine if shape is shaft else coarse)
    monkeypatch.setattr(assembly, "_mesh_distance_with_witness", lambda *_: (1.0, None))
    r = assembly.clearance(shaft, bore, min_gap=1.0)
    assert r["ok"] and abs(r["gap"] - 1.0) < 1e-6, r
    monkeypatch.setattr(assembly, "SURFACE_SPOTS", 0)
    assert assembly.clearance(shaft, bore, min_gap=1.0)["gap_method"] == "mesh-closest", "unsettled spots keep the lower figure"


def test_a_bands_lower_limit_is_not_met_by_a_cylinder_pair_alone(monkeypatch):
    """Tip in a bore with 0.25 mm all round, but a pin on the bore reaches to 0.1 mm: the band 0.2 to 0.3 fails."""
    axis = gp_Dir(0, 0, 1)
    tip = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), axis), 20.0, 10.0).Shape()
    ring = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), axis), 30.0, 10.0).Shape(),
                           BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), axis), 20.25, 10.0).Shape()).Shape()
    pin = BRepPrimAPI_MakeBox(gp_Pnt(20.1, -0.5, 4), gp_Pnt(25, 0.5, 5)).Shape()
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 0)
    monkeypatch.setattr(assembly, "_mesh_distance_with_witness", lambda *_: (0.25, None))
    assert assembly.clearance(tip, ring, min_gap=0.2, max_gap=0.3)["ok"]
    r = assembly.clearance(tip, BRepAlgoAPI_Fuse(ring, pin).Shape(), min_gap=0.2, max_gap=0.3)
    assert not r["ok"] and r["gap"] == pytest.approx(0.1, abs=0.03)


def test_a_shoulder_contact_is_not_hidden_by_the_film_gap_around_it(monkeypatch):
    """A carrier 0.1 mm clear of its bore all round rests on the bore's shoulder: the bodies touch, whatever the cylinders' gap."""
    axis = gp_Dir(0, 0, 1)
    carrier = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), axis), 26.0, 40.0).Shape()
    block = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -5), axis), 35.0, 45.0).Shape()
    bored = BRepAlgoAPI_Cut(block, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), axis), 26.1, 40.0).Shape()).Shape()
    frame = BRepAlgoAPI_Cut(bored, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -5), axis), 24.0, 5.0).Shape()).Shape()
    monkeypatch.setattr(assembly, "EXACT_DISTANCE_FACES", 0)
    monkeypatch.setattr(assembly, "_mesh_distance_with_witness", lambda *_: (0.0756, None))  # sampling that missed the shoulder
    r = assembly.clearance(carrier, frame, max_gap=0.001)
    assert r["ok"] and r["gap_method"] == "brep" and r["gap"] < 1e-6
