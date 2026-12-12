"""Fluid labels must agree with the motion of the bodies they touch."""

from types import SimpleNamespace

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt

from opencad.assembly import AsmCtx, domains, gates
from opencad.io import dump_json, load_json
from opencad.schemas import Boundary, Joint


def _machine(tmp_path, *, role="wall", tolerance=0.05, gap=0.0):
    frame = {"origin": [0, 0, 0], "ref": [1, 0, 0]}
    contract = SimpleNamespace(
        parts=[SimpleNamespace(name=n, role="fluid" if n == "fluid" else "solid", kind="derived")
               for n in ("housing", "shaft", "blade", "fluid")],
        joints=[Joint(name="spin", kind="revolute", parent="housing", child="shaft", parent_frame=frame, child_frame=frame),
                Joint(name="bladeFixed", kind="rigid", parent="shaft", child="blade", parent_frame=frame, child_frame=frame)],
        boundaries=[Boundary(name="casingWall", role="wall", body="fluid", select="rest", tolerance=tolerance)],
        fluid_volumes=[SimpleNamespace(name="flow", body="fluid")],
        simulations=[],
        designs=list,
    )
    if role == "rotating_wall":
        contract.boundaries.insert(0, Boundary(name="bladeWall", role=role, body="fluid", select="touching", touching="blade"))
    inner = BRepPrimAPI_MakeBox(gp_Pnt(3 - gap, 3 - gap, 3 - gap), gp_Pnt(7 + gap, 7 + gap, 7 + gap)).Shape()
    shapes = {
        "housing": BRepPrimAPI_MakeBox(gp_Pnt(20, 20, 20), gp_Pnt(30, 30, 30)).Shape(),
        "shaft": BRepPrimAPI_MakeBox(gp_Pnt(15, 15, 15), gp_Pnt(16, 16, 16)).Shape(),
        "blade": BRepPrimAPI_MakeBox(gp_Pnt(3, 3, 3), gp_Pnt(7, 7, 7)).Shape(),
        "fluid": BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(10, 10, 10).Shape(), inner).Shape(),
    }
    ctx = AsmCtx("label-test", tmp_path, contract, tmp_path / "results", tmp_path / "parts", "build123d")
    return ctx, shapes


def test_stationary_label_on_rigid_child_of_rotor_fails_fluid_gate(tmp_path, monkeypatch):
    ctx, shapes = _machine(tmp_path)
    for name in shapes:
        path = ctx.placed_step(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(domains.brep, "read_step", lambda p: shapes[p.stem])
    monkeypatch.setattr(domains, "fluids", lambda *_: {"flow": {"ok": True, "sealed": True}})
    result = domains.run(ctx)
    dump_json(ctx.stage_file("domains"), result)
    saved = load_json(ctx.stage_file("domains"))
    violation, = saved["boundaries"]["fluid"]["stationary_on_rotating"]
    assert violation["body"] == "blade" and violation["label"] == "casingWall"
    assert len(violation["faces"]) == 6 and violation["tolerance_mm"] == 0.05
    assert not saved["ok"] and not saved["fluids"]["flow"]["ok"]
    assert "casingWall" in saved["fluids"]["flow"]["error"] and "blade" in saved["fluids"]["flow"]["error"]
    assert "fluid_domain" in gates.evaluate(ctx)["failed"]


def test_correct_rotating_label_keeps_stationary_outer_walls(tmp_path):
    ctx, shapes = _machine(tmp_path, role="rotating_wall")
    result = domains.boundaries(ctx, shapes)["fluid"]
    assert result["ok"] and result["stationary_on_rotating"] == []
    assert len(result["labels"]["casingWall"]["faces"]) == 6
    assert len(result["labels"]["bladeWall"]["faces"]) == 6


def test_external_mesh_patch_does_not_claim_cad_faces(tmp_path):
    ctx, shapes = _machine(tmp_path, role="rotating_wall")
    ctx.contract.boundaries.insert(
        0, Boundary(name="amiR", role="interface", body="fluid", select="mesh_patch")
    )
    result = domains.boundaries(ctx, shapes)["fluid"]
    assert result["ok"]
    assert result["labels"]["amiR"] == {
        "role": "interface",
        "faces": [],
        "area": 0.0,
        "ok": True,
        "delegated": "external_mesh_patch",
    }
    assert len(result["labels"]["casingWall"]["faces"]) == 6
    assert len(result["labels"]["bladeWall"]["faces"]) == 6


@pytest.mark.parametrize(("tolerance", "violations"), [(0.05, 1), (0.01, 0)])
def test_stationary_label_assertion_uses_boundary_touching_tolerance(tmp_path, tolerance, violations):
    ctx, shapes = _machine(tmp_path, tolerance=tolerance, gap=0.02)
    result = domains.boundaries(ctx, shapes)["fluid"]
    assert len(result["stationary_on_rotating"]) == violations
    assert result["ok"] == (violations == 0)


def test_coplanar_edge_adjacent_wall_does_not_claim_fluid_side_walls(tmp_path):
    """A chamber wall spanning the fluid box width shares edges with coplanar box side walls but must not claim them."""
    frame = {"origin": [0, 0, 0], "ref": [1, 0, 0]}
    contract = SimpleNamespace(
        parts=[
            SimpleNamespace(name="wall", role="solid", kind="derived"),
            SimpleNamespace(name="fluid", role="fluid", kind="derived"),
        ],
        joints=[Joint(name="fixed", kind="rigid", parent="wall", child="fluid", parent_frame=frame, child_frame=frame)],
        boundaries=[
            Boundary(name="wallFaces", role="wall", body="fluid", select="touching", touching="wall"),
            Boundary(name="sideWalls", role="wall", body="fluid", select="rest"),
        ],
        fluid_volumes=[SimpleNamespace(name="flow", body="fluid")],
        simulations=[],
        designs=list,
    )
    # Wall spans x=0..10, y=4..6, z=0..10; fluid spans y=0..4 with the same x/z box planes.
    shapes = {
        "wall": BRepPrimAPI_MakeBox(gp_Pnt(0, 4, 0), gp_Pnt(10, 6, 10)).Shape(),
        "fluid": BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(10, 4, 10)).Shape(),
    }
    ctx = AsmCtx("coplanar-test", tmp_path, contract, tmp_path / "results", tmp_path / "parts", "build123d")
    result = domains.boundaries(ctx, shapes)["fluid"]
    assert result["ok"]
    assert len(result["labels"]["wallFaces"]["faces"]) == 1
    assert len(result["labels"]["sideWalls"]["faces"]) == 5

