import json
from types import SimpleNamespace

import numpy as np
import pytest

vtk = pytest.importorskip("vtk")

from opencad.sim import openfoam_viz


def test_flow_context_skips_construction_inputs_and_packaging_envelopes(tmp_path):
    from opencad.schemas import AssemblyPart

    parts = [
        AssemblyPart(name="shaft", design="rig-shaft"),
        AssemblyPart(name="clearance", design="rig-clearance", display="envelope"),
        AssemblyPart(name="tool", design="rig-tool", role="construction"),
        AssemblyPart(name="air", kind="derived", role="fluid"),
    ]
    for part in parts:
        if part.design:
            root = tmp_path / part.design / "handoff"
            root.mkdir(parents=True)
            (root / f"{part.design}.stl").touch()
    actx = SimpleNamespace(contract=SimpleNamespace(parts=parts), part_results=lambda design: tmp_path / design)
    assert openfoam_viz._part_stls(actx) == [("shaft", tmp_path / "rig-shaft/handoff/rig-shaft.stl")]


def uniform_duct_field():
    field = vtk.vtkImageData()
    field.SetDimensions(11, 11, 21)
    field.SetOrigin(-0.05, -0.05, -0.1)
    field.SetSpacing(0.01, 0.01, 0.01)
    velocity = vtk.vtkDoubleArray()
    velocity.SetName("U")
    velocity.SetNumberOfComponents(3)
    velocity.SetNumberOfTuples(field.GetNumberOfPoints())
    for index in range(field.GetNumberOfPoints()):
        velocity.SetTuple3(index, 0.0, 0.0, 1.0)
    field.GetPointData().AddArray(velocity)
    return field


def test_section_flux_preserves_sign_and_area():
    field = uniform_duct_field()
    section = openfoam_viz.section_flux(field, np.array([0.0, 0.0, 1.0]), np.zeros(3), 0.0)
    assert section["area_m2"] == pytest.approx(0.01)
    assert section["net_flow_m3_s"] == pytest.approx(0.01)
    assert section["forward_flow_m3_s"] == pytest.approx(0.01)
    assert section["reverse_flow_m3_s"] == 0.0
    assert section["reverse_area_fraction"] == 0.0
    assert section["operator"]["mass_flow_kg_s"]["net"] == pytest.approx(0.01)
    assert section["operator"]["total_pressure_pa"]["forward"] == pytest.approx(0.5)
    assert section["operator"]["mechanical_energy_flux_w"] == pytest.approx(0.005)


def test_streamlines_reach_the_outlet_in_uniform_forward_flow():
    paths, metrics = openfoam_viz.trace_paths(uniform_duct_field(), np.array([0.0, 0.0, 1.0]), np.zeros(3), 1.0)
    assert metrics["seed_count"] > 100
    assert metrics["reached_outlet"] == metrics["traced"]
    assert metrics["inlet_flux_weight_reaching_outlet"] == pytest.approx(1.0)
    assert metrics["points_outside_fluid_mesh"] == 0
    assert paths and all(path["reached_outlet"] for path in paths)
    assert all(type(path["reached_outlet"]) is bool for path in paths)


def test_path_velocity_is_mrf_relative_only_inside_rotor_cylinder():
    from vtk.util.numpy_support import vtk_to_numpy

    field = uniform_duct_field()
    name = openfoam_viz._path_velocity(
        field,
        np.array([0.0, 0.0, 1.0]),
        np.zeros(3),
        10.0,
        [{"p1": [0.0, 0.0, -0.05], "p2": [0.0, 0.0, 0.05], "radius": 0.08}],
    )
    assert name == "UPath"
    points = vtk_to_numpy(field.GetPoints().GetData())
    absolute = vtk_to_numpy(field.GetPointData().GetArray("U"))
    relative = vtk_to_numpy(field.GetPointData().GetArray(name))
    inside = np.argmin(np.linalg.norm(points - np.array([0.05, 0.0, 0.0]), axis=1))
    outside = np.argmin(np.linalg.norm(points - np.array([0.05, 0.0, 0.1]), axis=1))
    assert relative[inside] == pytest.approx([0.0, -0.5, 1.0])
    assert relative[outside] == pytest.approx(absolute[outside])


def test_sliding_visual_selects_finest_step_longest_window_and_rotating_tree():
    simulation = SimpleNamespace(solver="openfoam_sliding", settings={"rotation_joint": "spin"})
    runs = [
        {"controls": {"delta_t": 2e-5, "average_periods": 4}, "factor": 1.0},
        {"controls": {"delta_t": 1e-5, "average_periods": 3}, "factor": 1.0},
        {"controls": {"delta_t": 1e-5, "average_periods": 5}, "factor": 1.0},
    ]
    assert openfoam_viz._select_run(simulation, runs) is runs[2]
    joints = [
        SimpleNamespace(name="spin", parent="case", child="shaft"),
        SimpleNamespace(name="rotorOnShaft", parent="shaft", child="rotor"),
        SimpleNamespace(name="fixed", parent="case", child="housing"),
    ]
    actx = SimpleNamespace(contract=SimpleNamespace(joints=joints))
    assert openfoam_viz._moving_parts(actx, simulation) == {"shaft", "rotor"}


def test_openfoam_viewer_page_labels_path_counts_and_claim_boundary(tmp_path, monkeypatch):
    panel = {
        "case": "nominal",
        "glb": "flow.glb",
        "paths": {
            "seed_count": 100,
            "traced": 100,
            "reached_outlet": 80,
            "inlet_flux_weight_reaching_outlet": 0.75,
            "streamline_points": 1000,
            "points_outside_fluid_mesh": 0,
        },
        "stations": [
            {"station_m": 0.0, "net_flow_m3_s": 0.01, "reverse_flow_m3_s": -0.001, "reverse_area_fraction": 0.2}
        ],
        "mesh": {"cells": 1234, "mesh_ok": True, "level": "fine"},
        "converged": True,
        "stop_reason": "observable_convergence",
        "snapshot": {"time_s": 0.2, "phase_rad": 1.25, "moving_parts": ["rotor", "shaft"]},
        "provenance": {"visualization_key": "abc123"},
    }
    page = openfoam_viz.page("Turbine flow", [panel])
    assert "model-viewer" in page and "flow.glb" in page
    assert "80 / 100 seeds reached the outlet" in page
    assert "75.0% of sampled positive inlet-flux weight" in page
    assert "Points outside fluid mesh: 0 / 1000" in page
    assert "reverse area (%)" in page
    assert "visualization key abc123" in page
    assert "camera-orbit='90deg 75deg 0.45m'" in page
    assert "Cyan reaches OUT" in page and "orange terminates inside" in page
    assert "t=0.2 s" in page and "rotor phase=1.25 rad" in page and "rotor, shaft" in page

    from opencad import workspace
    from opencad.site import VIEWER_RUNTIME

    monkeypatch.setattr(workspace, "CODE_ROOT", tmp_path)
    monkeypatch.setenv("OPENCAD_WORKSPACE", "ocad")
    handoff = tmp_path / "ocad/results/cadquery/rig/handoff"
    handoff.mkdir(parents=True)
    simulation = SimpleNamespace(id="flow", solver="openfoam", cases=["nominal"])
    actx = SimpleNamespace(name="rig", contract=SimpleNamespace(simulations=[simulation]))
    monkeypatch.setattr(openfoam_viz, "case_visual", lambda *args: panel)
    openfoam_viz.generate(actx, handoff, {"flow": {"runs": [{"case": "nominal", "case_dir": str(handoff)}]}})
    private_page = (handoff / "flow.html").read_text()
    assert f"src='{VIEWER_RUNTIME}'" in private_page and (handoff / VIEWER_RUNTIME).stat().st_size > 0
    assert "https://" not in private_page and "flow.glb" in private_page


def test_field_hash_binds_mesh_and_latest_native_fields(tmp_path):
    mesh = tmp_path / "constant" / "polyMesh"
    mesh.mkdir(parents=True)
    for name in ("points", "faces", "owner", "neighbour", "boundary"):
        (mesh / name).write_text(name, encoding="utf-8")
    latest = tmp_path / "10"
    latest.mkdir()
    (latest / "polyMesh").mkdir()
    (latest / "polyMesh" / "points").write_text("moved points", encoding="utf-8")
    (latest / "U").write_text("velocity", encoding="utf-8")
    (latest / "p").write_text("pressure", encoding="utf-8")
    original = openfoam_viz._field_hash(tmp_path)
    (latest / "polyMesh" / "points").write_text("changed moved points", encoding="utf-8")
    assert openfoam_viz._field_hash(tmp_path) != original
    original = openfoam_viz._field_hash(tmp_path)
    (latest / "U").write_text("changed velocity", encoding="utf-8")
    assert openfoam_viz._field_hash(tmp_path) != original


def test_declared_operator_stations_are_used_in_the_assembly_frame(tmp_path):
    operator = tmp_path / "operators.json"
    operator.write_text(
        json.dumps(
            {
                "frame": {"origin_m": [0, 0, 0], "z_axis": [0, 0, 1]},
                "stations": [{"id": "S1", "z_m": -0.05}, {"id": "S3", "z_m": 0.04}],
            }
        ),
        encoding="utf-8",
    )
    actx = SimpleNamespace(design_dir=tmp_path)
    simulation = SimpleNamespace(settings={"operator_path": "operators.json"})
    stations, digest = openfoam_viz._operator_stations(
        actx, simulation, np.array([0.0, 0.0, 1.0]), np.array([0.0, 0.0, 0.01])
    )
    assert [station[0] for station in stations] == ["S1", "S3"]
    assert [station[1] for station in stations] == pytest.approx([-0.06, 0.03])
    assert [station[2] for station in stations] == pytest.approx([-0.05, 0.04])
    assert len(digest) == 64
