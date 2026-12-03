"""Solver-neutral CFD interchange manifests."""

import json

import numpy as np
import pytest
from pydantic import ValidationError

from opencad.sim import interchange


def _case(**mesh):
    boundaries = [
        interchange.Boundary(name="inlet", role="inlet", zone="passage", cgns_type="BCInflowSubsonic"),
        interchange.Boundary(name="outlet", role="outlet", zone="passage", cgns_type="BCOutflowSubsonic"),
        interchange.Boundary(name="periodic1", role="periodic", zone="passage", cgns_type="BCPeriodic", pair="periodic2"),
        interchange.Boundary(name="periodic2", role="periodic", zone="passage", cgns_type="BCPeriodic", pair="periodic1"),
        interchange.Boundary(name="blade", role="wall", zone="passage", cgns_type="BCWallViscousHeatFlux"),
    ]
    plane = interchange.MeasurementPlane(
        id="station4", station="z=0.1067 m", point_m=(0, 0, 0.1067), normal=(0, 0, 1),
        operator_id="nasa-rotor37-18-radius-rake", operator_hash="a" * 64,
    )
    return interchange.SolverCase(
        id="rotor37-peak",
        physics="compressible_rans",
        frame=interchange.Frame(axis=(0, 0, 1), origin=(0, 0, 0), rotation_sign="right_handed"),
        boundaries=boundaries,
        measurement_planes=[plane],
        mesh=interchange.MeshProvenance(
            generator="TurboGrid", version="2026R1", topology=mesh.get("topology", "O-H"),
            native_to_solver=True, files={"mesh.cgns": "b" * 64}, cells=1_000_000, points=1_100_000,
        ),
        operating_condition={"rpm": 17188.7, "inlet_total_pressure_pa": 101325.0},
        method={"turbulence": "SST"},
    )


def test_case_hash_binds_mesh_boundaries_measurement_operator_and_method(tmp_path):
    case = _case()
    assert case.hash == _case().hash and case.hash != _case(topology="H").hash
    path = interchange.write_case(tmp_path / "case.json", case)
    data = json.loads(path.read_text())
    assert data["case_hash"] == case.hash
    assert data["boundaries"][2]["cgns_type"] == "BCPeriodic"


def test_boundary_pairs_must_exist_and_names_are_unique():
    case = _case().model_dump()
    case["boundaries"] = case["boundaries"][:-1] + [case["boundaries"][0]]
    with pytest.raises(ValidationError, match="unique"):
        interchange.SolverCase.model_validate(case)
    bad = _case().model_dump()
    bad["boundaries"][2]["pair"] = "missing"
    with pytest.raises(ValidationError, match="pairs are missing"):
        interchange.SolverCase.model_validate(bad)


def test_raw_result_is_identity_bound_and_preserves_external_files(tmp_path):
    case = _case()
    result = interchange.RawResult(
        case_hash=case.hash,
        solver="CFX",
        solver_version="2026R1",
        image_or_binary="/opt/ansys/cfx5solve",
        exit_code=0,
        completed=True,
        fields={"fields.cgns": "c" * 64},
        histories={"monitor.csv": "d" * 64},
    )
    path = interchange.write_result(tmp_path / "result.json", result)
    assert interchange.RawResult.model_validate_json(path.read_text()) == result


def test_capability_probe_does_not_mistake_unix_trace_for_dlr_trace(monkeypatch):
    monkeypatch.setattr(interchange.shutil, "which", lambda name: "/usr/bin/trace" if name == "trace" else None)
    report = interchange.capability_report()
    assert not report["commercial"]["dlr_trace"]["installed"]
    assert report["commercial"]["dlr_trace"]["license"] == "unavailable"


def test_cgns_volume_mesh_round_trips_and_is_independently_validated(tmp_path):
    points = np.array([
        [0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1],
    ], float)
    path = tmp_path / "mesh.cgns"
    digest = interchange.write_cgns(path, points, {"tetra": np.arange(4)[None, :]})
    read_points, cells = interchange.read_cgns(path)
    assert read_points == pytest.approx(points)
    assert cells["tetra"].tolist() == [list(range(4))]
    report = interchange.validate_cgns(path)
    assert report["sha256"] == digest and report["points"] == 4 and report["cells"] == {"tetra": 1}
