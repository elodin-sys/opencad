"""WS1: supplied CAD whose every face is a B-spline (IGES-derived or a NURBS-only exporter) reads like the analytic CAD it
came from. The NURBS twins convert placed bodies of qualified machines with BRepBuilderAPI_NurbsConvert and need the same
blade count and hub and casing meridians within 1e-4 r; the CAD-derived tolerances leave every analytic body on today's
values. The placed STEPs are local evidence (results/build123d/<case>/export/bodies): a test skips without them."""

from types import SimpleNamespace as NS

import numpy as np
import pytest

from opencad.paths import REPO_ROOT
from opencad.sim import su2

pytest.importorskip("OCP")
Z = (np.zeros(3), np.array([0.0, 0.0, 1.0]))


def nurbs(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def surface_kinds(shape):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out, ex = set(), TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        out.add(str(BRepAdaptor_Surface(TopoDS.Face_s(ex.Current())).GetType()).rsplit(".", 1)[-1])
        ex.Next()
    return out


def geometry(case):
    from opencad.assembly import AsmCtx
    from opencad.assembly.simulate import Geometry

    bodies = REPO_ROOT / "results" / "build123d" / case / "export" / "bodies"
    if not bodies.is_dir():
        pytest.skip(f"no placed bodies of {case} (local evidence)")
    return Geometry(AsmCtx.load(case, backend="build123d"))


class Nurbs:
    """A geometry whose every body is its NURBS twin."""

    def __init__(self, geom):
        self.geom, self._shapes = geom, {}

    def __getattr__(self, name):
        return getattr(self.geom, name)

    def shape(self, body):
        if body not in self._shapes:
            self._shapes[body] = nurbs(self.geom.shape(body))
        return self._shapes[body]


def test_the_numeric_meridian_of_converted_faces_and_its_refusals():
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    cone = nurbs(BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 10), gp_Dir(0, 0, 1)), 40.0, 30.0, 20.0, 2.0).Shape())
    assert surface_kinds(cone) == {"GeomAbs_BSplineSurface"}
    assert su2._coaxial_count(cone, *Z) == 0
    side = [m for m in su2._revolution_points(cone, *Z) if np.ptp(m[:, 0]) > 1.0]
    assert len(side) == 1  # the end discs are radial meridians without axial extent
    z, r = side[0].T
    assert z[0] == pytest.approx(10.0, abs=1e-9) and z[-1] == pytest.approx(30.0, abs=1e-9)
    assert np.abs(r - (40.0 - 0.5 * (z - 10.0))).max() < 1e-4 * 40.0
    assert len(su2._revolution_points(cone, *Z, min_span=2.1)) == 0  # a 2 rad sector spans no more
    # off the axis, or a box's faces: nothing turns about +z
    off = nurbs(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(5, 0, 0), gp_Dir(0, 0, 1)), 20.0, 10.0).Shape())
    assert su2._revolution_points(off, *Z) == []
    box = nurbs(BRepPrimAPI_MakeBox(gp_Pnt(10, -2, 0), 30.0, 4.0, 20.0).Shape())
    found = [su2._numeric_meridian(f, *Z) for f in su2._numeric_faces(box)]
    assert sum(m is not None for m in found) == 2  # its top and bottom lie on planes normal to the axis
    assert all(np.ptp(m[0][:, 0]) == 0.0 for m in found if m is not None)


def test_an_analytic_shape_never_takes_the_numeric_path(monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    hub = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 20.0, 30.0).Shape()
    monkeypatch.setattr(su2, "_numeric_meridian", lambda *a: pytest.fail("numeric test on an analytic shape"))
    assert su2._coaxial_count(hub, *Z) == 1
    assert len(su2._revolution_points(hub, *Z)) == 1


def test_babyjet_t1_rotor_nurbs_twin_reads_like_the_analytic_rotor():
    geom = geometry("babyjet-t1")
    sim = next(s for s in geom.contract.simulations if s.id == "annulus-mrf")
    shrouds = [b for b in sim.bodies if b != sim.settings["fluid"]]
    twin = Nurbs(geom)
    assert surface_kinds(twin.shape("turbine_rotor")) == {"GeomAbs_BSplineSurface"}
    assert all(su2._coaxial_count(geom.shape(b), *Z) for b in shrouds)  # the analytic bodies take today's path
    assert not any(su2._coaxial_count(twin.shape(b), *Z) for b in shrouds)
    a = su2.rotor_geometry(geom, sim, "turbine_rotor", shrouds, -8.0, 41.0, frame=Z)
    b = su2.rotor_geometry(twin, sim, "turbine_rotor", shrouds, -8.0, 41.0, frame=Z)
    assert len(su2._blade_components(geom.shape("turbine_rotor"))) == a["blade_count"]
    assert b["blade_count"] == a["blade_count"] and len(b["sections"]) == len(a["sections"])
    fa, fb = a["flowpath"], b["flowpath"]
    assert np.abs(fb.hub_r - fa.hub_r).max() <= 1e-4 * fa.hub_r.max()
    assert np.abs(fb.case_r - fa.case_r).max() <= 1e-4 * fa.case_r.max()
    assert b["rotating"] == pytest.approx(a["rotating"], abs=1e-9)
    assert b["clearance"] == pytest.approx(a["clearance"], abs=0.01) and b["hub_clearance"] == a["hub_clearance"] == 0.0
    for sa, sb in zip(a["sections"], b["sections"], strict=True):  # (z, r) within the 0.005 mm tessellation's reach
        assert np.ptp(sb[:, 0]) == pytest.approx(np.ptp(sa[:, 0]), abs=0.02)
        assert np.median(sb[:, 1]) == pytest.approx(np.median(sa[:, 1]), abs=0.02)


def test_rotor_37_nurbs_twin_has_the_same_blades_and_hub():
    geom = geometry("rotor-37")
    o, ax = geom.joint_axis(su2._spin_joint(geom, "rotor").name)
    axis = (np.asarray(o, float), np.asarray(ax, float))
    shape, twin = geom.shape("rotor"), nurbs(geom.shape("rotor"))
    assert su2._coaxial_count(shape, *axis) and not su2._coaxial_count(twin, *axis)
    assert len(su2._blade_components(twin, axis)) == len(su2._blade_components(shape)) == 36
    for below in (None, 200.0):
        ma, mb = su2._revolution_points(shape, *axis, below=below), su2._revolution_points(twin, *axis, below=below)
        assert len(ma) == len(mb)
        for a, b in zip(sorted(ma, key=lambda m: tuple(m[0])), sorted(mb, key=lambda m: tuple(m[0])), strict=True):
            assert np.abs(a[[0, -1]] - b[[0, -1]]).max() <= 1e-4 * a[:, 1].max()  # same ends
            assert np.abs(np.interp(b[:, 0], a[:, 0], a[:, 1]) - b[:, 1]).max() <= 1e-4 * a[:, 1].max()


def test_cad_tolerances_keep_todays_values_on_analytic_bodies_and_follow_supplied_cad():
    geom = geometry("babyjet-t1")
    sim = next(s for s in geom.contract.simulations if s.id == "annulus-mrf")
    shrouds = [b for b in sim.bodies if b != sim.settings["fluid"]]
    for body in ("inlet_nozzle_duct", "turbine_rotor"):
        assert su2.cad_tolerance(geom, su2._row_solids(sim, geom, body)) < 1e-5
        assert su2.row_tolerances(geom, sim, body) == (su2.ATTACHED_MM, float(sim.settings.get("blade_deflection_mm", 0.005)))
    rg = su2.rotor_geometry(geom, sim, "turbine_rotor", shrouds, -8.0, 41.0, frame=Z)
    assert not {"attached_mm", "intake_deflection_mm"} & set(rg)
    source = su2.rotor_provenance(geom, sim, "turbine_rotor", shrouds, "air", "machine axis", -8.0, 41.0, geometry=rg)
    assert source == su2.rotor_provenance(geom, sim, "turbine_rotor", shrouds, "air", "machine axis", -8.0, 41.0)
    assert source["deflection_mm"] == 0.005 and not {"attached_mm", "blade_deflection_mm"} & set(source["extraction"])
    rough = NS(settings={"fluid": "air", "blade_deflection_mm": 0.015}, bodies=["air", "rotor"])
    for tol, want in ((0.0033, (0.05, 0.015)), (0.04, (0.08, 0.04))):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(su2, "cad_tolerance", lambda g, bodies, t=tol: t)
            assert su2.row_tolerances(None, rough, "rotor") == pytest.approx(want)
    stated = NS(settings={**rough.settings, "attached_mm": 0.1, "intake_deflection_mm": 0.05}, bodies=rough.bodies)
    assert su2.row_tolerances(None, stated, "rotor") == (0.1, 0.05)  # stated: the CAD is not read
    moved = su2.rotor_provenance(geom, sim, "turbine_rotor", shrouds, "air", "machine axis", -8.0, 41.0,
                                 geometry={**rg, "attached_mm": 0.1, "intake_deflection_mm": 0.05})
    assert moved["deflection_mm"] == 0.05
    assert moved["extraction"] == {**source["extraction"], "attached_mm": 0.1, "blade_deflection_mm": 0.005}
