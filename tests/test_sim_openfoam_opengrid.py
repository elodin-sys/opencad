"""The OpenFOAM adapter's OpenGrid route without a container or the compiled extension: the mesher setting, the machine
spec and its key, the native case script, and the MeshProvenance a written machine mesh carries."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from opencad.sim import openfoam, su2
from opencad.sim.interchange import MeshProvenance

HUB = [-60.0, 21.0, 25.0, 21.0, 30.0, 23.0, 80.0, 23.0]
SHROUD = [-60.0, 53.0, 80.0, 53.0]
HUB_PTS = tuple(zip(HUB[::2], HUB[1::2]))
SHROUD_PTS = tuple(zip(SHROUD[::2], SHROUD[1::2]))


def simulation(**settings):
    return NS(id="sim", settings=settings, bodies=["fluid", "rotor", "stator"])


def test_declared_blade_rows_select_opengrid_and_a_mesher_setting_is_refused():
    assert openfoam.mesher(simulation()) == "snappy"
    assert openfoam.mesher(simulation(blade_rows=["rotor", "stator"])) == "opengrid"
    for settings in ({"blade_rows": "rotor, stator", "mesher": "snappy"}, {"mesher": "opengrid"}, {"mesher": "snappy"}):
        with pytest.raises(ValueError, match="remove the mesher setting"):
            openfoam.mesher(simulation(**settings))
    assert openfoam._row_names('["rotor", "stator"]') == openfoam._row_names("rotor, stator") == ["rotor", "stator"]


def test_the_smoke_takes_the_ladders_coarsest_level_on_opengrid_rows_and_twice_the_cell_on_snappy():
    def laddered(**settings):
        sim = simulation(**settings)
        sim.levels = lambda: [NS(factor=f) for f in (1.25, 1.0, 0.8)]
        return sim

    assert openfoam.smoke_factor(laddered(blade_rows=["rotor", "stator"])) == 1.25
    assert openfoam.smoke_factor(laddered(blade_rows=["rotor", "stator"], smoke_factor=1.6)) == 1.6
    assert openfoam.smoke_factor(laddered()) == 2.0
    assert openfoam.smoke_factor(laddered(smoke_factor=3)) == 3.0


def test_endwall_polylines_and_slope_breaks():
    sim = simulation(hub_mm=HUB, shroud_mm=SHROUD)
    hub = openfoam._polyline(sim, "hub_mm")
    assert hub[0] == (-60.0, 21.0) and len(hub) == 4
    assert openfoam._breaks(hub) == [25.0, 30.0]
    assert openfoam._breaks(openfoam._polyline(sim, "shroud_mm")) == []
    for bad in ([-60.0, 21.0], [0.0, 21.0, -1.0, 22.0], [0.0, 21.0, 1.0, 0.0], [0.0, 21.0, 1.0]):
        with pytest.raises(ValueError):
            openfoam._polyline(simulation(hub_mm=bad), "hub_mm")


def bladed(count, inclined=False, ring=False):
    """A hub cylinder (r 20, z 0..30) with `count` flat blades (chord 20 along z, thickness 4) on radial lines theta 0, 2 pi/count,
    ...; `inclined` turns each blade 45 deg about its radial line (a fan plate), `ring` fuses its tips into a casing r 53..56."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    def moved(shape, axis, angle):
        t = gp_Trsf()
        t.SetRotation(axis, angle)
        return BRepBuilderAPI_Transform(shape, t, True).Shape()

    z_axis = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    body = BRepPrimAPI_MakeCylinder(z_axis, 20.0, 30.0).Shape()
    if ring:
        outer = BRepPrimAPI_MakeCylinder(z_axis, 56.0, 30.0).Shape()
        body = BRepAlgoAPI_Fuse(
            body, BRepAlgoAPI_Cut(outer, BRepPrimAPI_MakeCylinder(z_axis, 53.0, 30.0).Shape()).Shape()
        ).Shape()
    for k in range(count):
        blade = BRepPrimAPI_MakeBox(gp_Pnt(10.0, -2.0, 5.0), 44.0 if ring else 40.0, 4.0, 20.0).Shape()
        if inclined:
            blade = moved(blade, gp_Ax1(gp_Pnt(0, 0, 15.0), gp_Dir(1, 0, 0)), np.pi / 4)
        blade = moved(blade, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * np.pi * k / count)
        body = BRepAlgoAPI_Fuse(body, blade).Shape()
    return body


@pytest.mark.parametrize("inclined, ring", [(True, False), (False, True)])
def test_plate_blades_and_rectangle_from_a_bladed_solid(inclined, ring):
    pytest.importorskip("OCP")
    blades = openfoam.plate_blades(bladed(6, inclined=inclined, ring=ring))
    assert len(blades) == 6
    steps = [g["theta"] / (np.pi / 3) for g in blades]
    assert np.allclose(steps, np.round(steps), atol=1e-9) and sorted(round(s) % 6 for s in steps) == list(range(6))
    ref = min(blades, key=lambda g: abs(g["theta"]))
    assert ref["faces"] == (4 if inclined else 2)  # a fused vane's LE and TE are axial planes: its two sides only
    rect = openfoam.plate_rectangle(np.asarray(ref["vertices"]))
    assert rect["chord"] == pytest.approx(20.0, abs=1e-6) and rect["thickness"] == pytest.approx(4.0, abs=1e-6)
    assert rect["centre"] == pytest.approx([0.0, 15.0], abs=1e-6)
    want = [-np.sqrt(0.5), np.sqrt(0.5)] if inclined else [0.0, 1.0]
    assert np.abs(rect["direction"]) == pytest.approx(np.abs(want), abs=1e-9) and rect["direction"][1] > 0


def test_a_plain_hub_or_a_lone_flat_face_is_not_a_plate_row():
    pytest.importorskip("OCP")
    assert openfoam.plate_blades(bladed(0)) == []
    assert openfoam.plate_blades(bladed(1)) == []  # one group is not a row


def test_row_mesh_spec_carries_spacing_factor_and_break_columns():
    sim = simulation(wall_um=2.0, hmax_mm=1.0, inlet_mm=2.0, le_mm=0.05)
    spec = openfoam.row_mesh_spec(sim, 0.8, (-60.0, 30.0), True)
    assert spec["profile"] == "openfoam" and spec["topology"] == "OH"
    assert spec["refinement_factor"] == pytest.approx(1.25)
    assert spec["stations"] == {"kind": "explicit", "inlet_m": pytest.approx(-0.06), "outlet_m": pytest.approx(0.03)}
    assert spec["spacing"]["first_layer_m"] == pytest.approx(2e-6)
    assert spec["spacing"]["first_layer_rule"] == {"kind": "d32_margin", "margin": 1.25}
    assert spec["row"]["outlet_break_columns"] is True
    assert openfoam.row_mesh_spec(sim, 1.0, (30.0, 80.0), False)["row"]["outlet_break_columns"] is False


def rows():
    return [
        {
            "id": "rotor",
            "body": "rotor",
            "template": "plate",
            "spec": {"semantic_sha256": "a" * 64, "blade_count": 12},
            "stations_mm": (-60.0, 30.0),
            "rotating": True,
            "outlet_break_columns": True,
            "breaks_in_outlet_mm": [25.0],
        },
        {
            "id": "stator",
            "body": "stator",
            "template": "plate",
            "spec": {"semantic_sha256": "b" * 64, "blade_count": 17},
            "stations_mm": (30.0, 80.0),
            "rotating": False,
            "outlet_break_columns": False,
            "breaks_in_outlet_mm": [],
        },
    ]


def test_machine_spec_and_key_exclude_speed_and_include_the_build(monkeypatch):
    sim = simulation()
    geom = NS(contract=NS(name="jet"))
    spec = openfoam.machine_spec(sim, geom, rows(), 1.0)
    assert spec["name"] == "jet-sim" and spec["stations_m"] == pytest.approx([-0.06, 0.03, 0.08])
    assert [r["passages"] for r in spec["rows"]] == [12, 17]
    assert [r["case"]["path"] for r in spec["rows"]] == ["rows/rotor.json", "rows/stator.json"]
    assert [r["spec"]["row"]["outlet_break_columns"] for r in spec["rows"]] == [True, False]
    assert len(spec["interfaces"]) == 1 and "omega" not in json.dumps(spec)
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "0.1.0", "sha256": "1" * 64})
    key = openfoam.opengrid_key(spec, rows())
    assert key == openfoam.opengrid_key(json.loads(json.dumps(spec)), rows())
    assert key != openfoam.opengrid_key(openfoam.machine_spec(sim, geom, rows(), 0.8), rows())
    equal = openfoam.machine_spec(simulation(max_tangential_mm=1.0), geom, rows(), 1.0)
    assert spec == equal and key == openfoam.opengrid_key(equal, rows())
    changed = openfoam.machine_spec(simulation(max_tangential_mm=0.8), geom, rows(), 1.0)
    for old, new in zip(spec["rows"], changed["rows"], strict=True):
        assert new["spec"]["spacing"] == {**old["spec"]["spacing"], "max_tangential_m": 0.0008}
    assert key != openfoam.opengrid_key(changed, rows())
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "0.1.0", "sha256": "2" * 64})
    assert key != openfoam.opengrid_key(spec, rows())


def test_key_ignores_row_provenance_but_not_row_geometry(monkeypatch):
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "0.1.0", "sha256": "1" * 64})
    sim, geom = simulation(), NS(contract=NS(name="jet"))

    def keyed(provenance, chord):
        machine = rows()
        machine[0]["spec"] = {
            **machine[0]["spec"],
            "chord_m": chord,
            "provenance": provenance,
            "semantic_sha256": str(hash((provenance["sources"][0], chord))),
        }
        spec = openfoam.machine_spec(sim, geom, machine, 1.0)
        return openfoam.opengrid_key(spec, machine)

    before = keyed({"sources": ["contract sha256 1"]}, 0.03)
    assert keyed({"sources": ["contract sha256 2"]}, 0.03) == before
    assert keyed({"sources": ["contract sha256 1"]}, 0.031) != before


def test_patch_roles_turn_only_the_rotating_rows_blade_and_hub():
    roles = openfoam.patch_roles({"rows": [{"rotating": True}, {"rotating": False}]})
    assert roles == {
        "inlet": "inlet",
        "outlet": "outlet",
        "blade1": "rotating_wall",
        "hub1": "rotating_wall",
        "shroud1": "wall",
        "blade2": "wall",
        "hub2": "wall",
        "shroud2": "wall",
    }


def test_native_script_never_rewrites_the_mesh():
    native = openfoam.script(4, native=True)
    legacy = openfoam.script(4)
    for word in ("snappyHexMesh", "topoSet", "reconstructParMesh", "createPatch"):
        assert word not in native
    assert "snappyHexMesh -parallel" in legacy and "topoSet" in legacy
    head = native.index("constant/polyMesh is not the requested native mesh")
    assert head < native.index("checkMesh -allGeometry -allTopology") < native.index("simpleFoam")
    assert "cp mesh.key mesh.checked" in native and "exit 3" in native


BOUNDARY = """FoamFile { version 2.0; format ascii; class polyBoundaryMesh; object boundary; }
10
(
inlet { type patch; nFaces 4; startFace 10; }
outlet { type patch; nFaces 4; startFace 14; }
blade1 { type wall; nFaces 4; startFace 18; }
hub1 { type wall; nFaces 4; startFace 22; }
shroud1 { type wall; nFaces 4; startFace 26; }
blade2 { type wall; nFaces 4; startFace 30; }
hub2 { type wall; nFaces 4; startFace 34; }
shroud2 { type wall; nFaces 4; startFace 38; }
mixout1 { type cyclicAMI; neighbourPatch mixin2; transform noOrdering; nFaces 4; startFace 42; }
mixin2 { type cyclicAMI; neighbourPatch mixout1; transform noOrdering; nFaces 4; startFace 46; }
)
"""


def fake_opengrid(monkeypatch, verdict="PASS_WITH_NOTES", tamper=False):
    """opengrid.mesh_machine as the extension behaves: polyMesh files under <output>/constant/polyMesh, the record with
    each file's SHA-256 (writes.files), the AMI pairs and perf."""
    calls = []

    def mesh_machine(text, base, output, factor=None):
        calls.append(json.loads(text))
        poly = Path(output) / "constant" / "polyMesh"
        poly.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in ("points", "faces", "owner", "neighbour", "boundary", "cellZones"):
            body = BOUNDARY if name == "boundary" else f"FoamFile {{ object {name}; }}\n// note: nCells:5000\n0()\n"
            (poly / name).write_text(body)
            files[name] = hashlib.sha256(body.encode()).hexdigest()
        if tamper:
            (poly / "points").write_text("changed")
        return json.dumps(
            {
                "verdict": verdict,
                "cells": 5000,
                "points": 6000,
                "rows": [
                    {"id": "rotor", "verdict": "PASS", "cells": 3000, "rotating": True},
                    {"id": "stator", "verdict": verdict, "cells": 2000, "rotating": False, "failed_gates": []},
                ],
                "ami_pairs": [{"station": 1, "z_m": 0.03, "patches": ["mixout1", "mixin2"]}],
                "writes": {"files": files},
                "perf": {"total_wall_s": 12.5, "stages": []},
            }
        )

    monkeypatch.setitem(sys.modules, "opengrid", NS(__version__="0.1.0-test", mesh_machine=mesh_machine))
    return calls


def test_written_machine_mesh_carries_its_provenance(tmp_path, monkeypatch):
    calls = fake_opengrid(monkeypatch)
    spec = openfoam.machine_spec(simulation(), NS(contract=NS(name="jet")), rows(), 1.0)
    record = openfoam.write_opengrid_mesh(tmp_path, spec, rows(), "k" * 64)
    assert calls == [json.loads(json.dumps(spec))]
    assert openfoam.mesh_ready(tmp_path, "k" * 64)
    assert json.loads((tmp_path / "rows/rotor.json").read_text()) == rows()[0]["spec"]
    provenance = MeshProvenance.model_validate_json((tmp_path / "provenance.json").read_text())
    assert provenance.generator == "opengrid" and provenance.native_to_solver
    assert provenance.cells == record["cells"] == 5000 and provenance.perf["total_wall_s"] == 12.5
    poly = tmp_path / "constant/polyMesh"
    for path in poly.iterdir():  # what opencad.truth.native_mesh.record hashes: every file the solver reads
        assert provenance.files[f"constant/polyMesh/{path.name}"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert provenance.files["machine.json"] == hashlib.sha256((tmp_path / "machine.json").read_bytes()).hexdigest()
    layout = openfoam.opengrid_layout(tmp_path, rows(), record, HUB_PTS, SHROUD_PTS)
    assert layout["ami_patches"] == ["mixin2", "mixout1"] and layout["cells"] == 5000
    assert layout["inlet_area_m2"] == pytest.approx(np.pi * (0.053**2 - 0.021**2))
    assert layout["machine"]["rows"][0]["outlet_break_columns"] and layout["machine"]["perf_total_s"] == 12.5
    body, plane_in, plane_out, _ = layout["row_bands"][0]
    assert body == "rotor" and plane_in[2] == pytest.approx(-0.0595) and plane_out[2] == pytest.approx(0.0295)
    (poly / "boundary").write_text(BOUNDARY.replace("mixin2 {", "mixinX {"))
    with pytest.raises(ValueError, match="are not the machine's"):
        openfoam.opengrid_layout(tmp_path, rows(), record, HUB_PTS, SHROUD_PTS)


def test_the_mrf_zone_keeps_the_interface_faces_non_rotating(tmp_path, monkeypatch):
    """cyclicAMIPolyPatch is not `coupled()` in v2412: MRF would zero the relative flux on the rotor side of an unlisted
    interface (a rotating wall), and the interface would stop conserving mass."""
    from test_sim_openfoam import _duct

    fake_opengrid(monkeypatch)
    spec = openfoam.machine_spec(simulation(), NS(contract=NS(name="jet")), rows(), 1.0)
    record = openfoam.write_opengrid_mesh(tmp_path / "case", spec, rows(), "k" * 64)
    layout = openfoam.opengrid_layout(tmp_path / "case", rows(), record, HUB_PTS, SHROUD_PTS)
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), boundary_mode="ambient_open")
    geom.joint_of = lambda _: NS(name="spin")
    geom.joint_axis = lambda _: (np.zeros(3), np.array([0.0, 0.0, 1.0]))
    openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor="rotor",
        cell_mm=1.0,
        flow_m3s=0.0,
        omega=100.0,
        probes=[],
        iterations=10,
        procs=1,
        opengrid=layout,
    )
    mrf = (tmp_path / "case" / "constant" / "MRFProperties").read_text()
    fixed = mrf.split("nonRotatingPatches (", 1)[1].split(")", 1)[0].split()
    assert {"mixout1", "mixin2", "inlet", "outlet", "shroud1"} <= set(fixed)
    assert not {"blade1", "hub1"} & set(fixed)


def test_a_failed_or_mismatched_machine_commits_no_mesh(tmp_path, monkeypatch):
    spec = openfoam.machine_spec(simulation(), NS(contract=NS(name="jet")), rows(), 1.0)
    fake_opengrid(monkeypatch, verdict="FAIL")
    with pytest.raises(ValueError, match="verdict FAIL"):
        openfoam.write_opengrid_mesh(tmp_path / "a", spec, rows(), "k" * 64)
    assert not (tmp_path / "a/mesh.key").exists() and not (tmp_path / "a/provenance.json").exists()
    fake_opengrid(monkeypatch, tamper=True)
    with pytest.raises(ValueError, match="write record"):
        openfoam.write_opengrid_mesh(tmp_path / "b", spec, rows(), "k" * 64)
    assert not openfoam.mesh_ready(tmp_path / "b", "k" * 64)


def test_native_mesh_judges_the_route_provenance_true(tmp_path, monkeypatch):
    native_mesh = pytest.importorskip("opencad.truth.native_mesh")
    fake_opengrid(monkeypatch)
    spec = openfoam.machine_spec(simulation(), NS(contract=NS(name="jet")), rows(), 1.0)
    openfoam.write_opengrid_mesh(tmp_path, spec, rows(), "k" * 64)
    (tmp_path / "log.simpleFoam").write_text("End\n")
    rec = native_mesh.record(tmp_path, solver="openfoam")
    assert all(m["ok"] for m in rec["provenance_match"].values())
    verdict = native_mesh.judge(rec, None)
    assert verdict["clauses"]["opengrid"] and verdict["clauses"]["native"] and verdict["clauses"]["hash"]
