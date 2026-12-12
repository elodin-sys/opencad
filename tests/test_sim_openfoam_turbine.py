import copy
import math
from types import SimpleNamespace

import numpy as np
import pytest
from test_sim_openfoam import CONTAINER, CONTRACT, RT, _duct, _runnable_duct, _write_mock_solve

from opencad.schemas import AssemblyContract
from opencad.sim import openfoam, runtime


def _observable(quantity):
    return SimpleNamespace(quantity=quantity, location=None)


def test_reservoir_backpressure_writes_pressure_driven_ports_and_total_pressure(tmp_path):
    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        boundary_mode="reservoir_backpressure",
        machine_mode="turbine",
        ambient_turbulence_speed_m_s=2.0,
        ambient_turbulence_length_mm=2.0,
    )
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.0,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
        turbulence_pct=1.0,
        pressure_drop_pa=200.0,
    )
    u = (tmp_path / "case" / "0" / "U").read_text()
    p = (tmp_path / "case" / "0" / "p").read_text()
    k = (tmp_path / "case" / "0" / "k").read_text()
    control = (tmp_path / "case" / "system" / "controlDict").read_text()
    assert u.count("type pressureInletOutletVelocity") == 2
    assert "flowRateInletVelocity" not in u
    assert "inlet { type totalPressure; p0 uniform 166.666667; value uniform 166.666667; }" in p
    assert "outlet { type fixedValue; value uniform 0; }" in p
    assert "internalField uniform 0.0006;" in k
    assert "result totalPressurePa" in control
    assert "ptIn_inlet" in control and "ptOut_outlet" in control
    assert info["boundary_mode"] == "reservoir_backpressure"
    assert info["machine_mode"] == "turbine"
    assert info["reservoir_pressure_drop_pa"] == 200.0
    assert info["inlet_dynamic_pa"] is None


def test_reservoir_case_pressure_is_signed_and_flow_is_not_imposed():
    sim = SimpleNamespace(
        id="turbine",
        inputs={},
        settings={"boundary_mode": "reservoir_backpressure", "pressure_key": "dp", "speed_key": "rpm"},
    )
    case = SimpleNamespace(values={"dp": -50.0, "rpm": 1500.0})
    assert openfoam._pressure_drop_pa(sim, case) == -50.0
    q, omega = openfoam._case_values(sim, SimpleNamespace(), case, None)
    assert q == 0.0
    assert omega == pytest.approx(50 * math.pi)
    sim.inputs["dp"] = SimpleNamespace(value=75.0)
    assert openfoam._pressure_drop_pa(sim, SimpleNamespace(values={"rpm": 1500.0})) == 75.0


def test_reservoir_static_inlet_is_an_explicit_diagnostic_mode(tmp_path):
    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        boundary_mode="reservoir_backpressure",
        pressure_inlet_mode="static",
    )
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.0,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
        pressure_drop_pa=200.0,
    )
    pressure = (tmp_path / "case" / "0" / "p").read_text()
    assert "inlet { type fixedValue; value uniform 166.666667; }" in pressure
    assert "inlet { type totalPressure" not in pressure
    assert info["pressure_inlet_mode"] == "static"


def _reservoir_case(tmp_path, pressure_drop_pa, **settings):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), boundary_mode="reservoir_backpressure", **settings)
    info = openfoam.write_case(
        tmp_path / "case", sim=sim, geom=geom, fluid="air", rotor=None, cell_mm=5.0, flow_m3s=0.0, omega=0.0, probes=[],
        iterations=10, procs=1, pressure_drop_pa=pressure_drop_pa,
    )
    return info, (tmp_path / "case" / "0" / "p").read_text()


def test_reservoir_outlet_is_static_by_default_and_a_reservoir_on_request(tmp_path):
    info, pressure = _reservoir_case(tmp_path / "static", 12.0)
    assert "outlet { type fixedValue; value uniform 0; }" in pressure and "pressure_outlet_mode" not in info
    info, pressure = _reservoir_case(tmp_path / "total", 12.0, pressure_outlet_mode="total")
    assert "outlet { type totalPressure; p0 uniform 0; value uniform 0; }" in pressure
    assert "inlet { type totalPressure; p0 uniform 10; value uniform 10; }" in pressure
    assert info["pressure_outlet_mode"] == "total"
    with pytest.raises(ValueError, match="pressure_outlet_mode"):
        _reservoir_case(tmp_path / "bad", 12.0, pressure_outlet_mode="mixed")


def test_the_interior_starts_from_the_downstream_reservoir_in_either_direction(tmp_path):
    """initial_pressure_fraction counts from the downstream reservoir: the outlet for a positive drop (unchanged), the inlet port
    for a negative one, so a reversed fixture starts as the mirror of the forward one."""
    for name, drop, fraction, interior in (
        ("forward0", 12.0, 0.0, "uniform 0;"),
        ("forward5", 12.0, 0.5, "uniform 5;"),
        ("reverse0", -12.0, 0.0, "uniform -10;"),
        ("reverse5", -12.0, 0.5, "uniform -5;"),
        ("reverse1", -12.0, 1.0, "uniform -0;"),
    ):
        _, pressure = _reservoir_case(tmp_path / name, drop, initial_pressure_fraction=fraction, pressure_outlet_mode="total")
        assert f"internalField {interior}" in pressure, (name, pressure)


def test_contract_checks_reservoir_pressure_and_rotating_ancestor():
    contract = copy.deepcopy(CONTRACT)
    contract["operating_cases"][0]["values"]["pressureDropPa"] = 200.0
    settings = contract["simulations"][0]["settings"]
    settings.update(
        boundary_mode="reservoir_backpressure", machine_mode="turbine", rotor="rotor", rotation_joint="spin"
    )
    AssemblyContract.model_validate(contract)

    missing = copy.deepcopy(contract)
    del missing["operating_cases"][0]["values"]["pressureDropPa"]
    with pytest.raises(ValueError, match="pressureDropPa"):
        AssemblyContract.model_validate(missing)

    unrelated = copy.deepcopy(contract)
    unrelated["simulations"][0]["settings"]["rotation_joint"] = "fluidFixed"
    with pytest.raises(ValueError, match="rotating ancestor"):
        AssemblyContract.model_validate(unrelated)

    invalid_model = copy.deepcopy(contract)
    invalid_model["simulations"][0]["settings"]["turbulence_model"] = "magic"
    with pytest.raises(ValueError, match="turbulence_model"):
        AssemblyContract.model_validate(invalid_model)

    transient = copy.deepcopy(contract)
    transient["simulations"][0]["physics"] = "cfd_transient"
    with pytest.raises(ValueError, match="only implements cfd_steady"):
        AssemblyContract.model_validate(transient)

    mesh_only = copy.deepcopy(contract)
    mesh_only["simulations"][0]["settings"]["mesh_only"] = True
    with pytest.raises(ValueError, match="CLI preflight override"):
        AssemblyContract.model_validate(mesh_only)

    thermal = copy.deepcopy(contract)
    thermal["observables"].append(
        {"id": "temperature", "quantity": "total_temperature", "unit": "K", "simulation": "cfd", "case": "run"}
    )
    thermal["simulations"][0]["outputs"].append("temperature")
    with pytest.raises(ValueError, match="does not solve temperature"):
        AssemblyContract.model_validate(thermal)


def test_physical_first_layer_and_yplus_are_explicit(tmp_path):
    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        layers=8,
        first_layer_mm=0.1,
        layer_expansion=1.18,
    )
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.01,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
    )
    mesh_dict = (tmp_path / "case" / "system" / "meshDict").read_text()
    control = (tmp_path / "case" / "system" / "controlDict").read_text()
    assert "walls { nLayers 8; thicknessRatio 1.18; maxFirstLayerThickness 0.0001; allowDiscontinuity 0; }" in mesh_dict
    assert "yPlusField { type yPlus" in control
    assert info["layer_sizing"] == "physical" and info["first_layer_mm"] == 0.1


def test_robust_pressure_driven_startup_controls_are_explicit(tmp_path):
    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        boundary_mode="reservoir_backpressure",
        momentum_scheme="upwind",
        velocity_relaxation=0.25,
        pressure_relaxation=0.3,
        consistent_simple=False,
        pressure_solver="smoothSolver",
        potential_initialise=True,
        initial_axial_velocity_m_s=8.0,
        initial_pressure_fraction=0.5,
    )
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.0,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=2,
        pressure_drop_pa=200.0,
    )
    schemes = (tmp_path / "case" / "system" / "fvSchemes").read_text()
    solution = (tmp_path / "case" / "system" / "fvSolution").read_text()
    velocity = (tmp_path / "case" / "0" / "U").read_text()
    pressure = (tmp_path / "case" / "0" / "p").read_text()
    allrun = openfoam.script(2, potential_initialise=True)
    assert "div(phi,U) bounded Gauss upwind" in schemes
    assert "solver smoothSolver; smoother symGaussSeidel" in solution
    assert "Phi { solver GAMG; smoother GaussSeidel" in solution
    assert "consistent no" in solution
    assert 'U 0.25; ".*" 0.25' in solution and "fields { p 0.3; }" in solution
    assert "mpirun -np 2 potentialFoam -parallel -initialiseUBCs" in allrun
    assert "internalField uniform (0 0 8)" in velocity
    assert "internalField uniform 83.3333333" in pressure
    assert info["momentum_scheme"] == "upwind" and info["potential_initialise"] is True


def test_operator_hash_is_separate_reduction_provenance(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), operator_path="operators.json")
    geom.actx.design_dir = tmp_path
    (tmp_path / "operators.json").write_text('{"version":"1"}\n', encoding="utf-8")
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.01,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
    )
    assert len(info["reduction_operator_hash"]) == 64


def test_acceptance_key_changes_without_claiming_a_new_physical_solve(tmp_path):
    sim, _ = _duct(tmp_path)
    original = openfoam._acceptance_key(sim)
    sim.settings["require_mesh_ok"] = False
    assert openfoam._acceptance_key(sim) != original


def test_force_iteration_limit_disables_early_observable_stop(tmp_path):
    controls = openfoam.write_observation_support(
        tmp_path,
        inlets=["IN"],
        outlets=["OUT"],
        rotating=["rotorWall"],
        axis=np.array([0.0, 0.0, 1.0]),
        rho=1.2,
        omega=100.0,
        min_iterations=200,
        iterations=500,
        force_iteration_limit=True,
    )
    assert "mode maximum; value 499.5; groupID 1;" in controls


def test_yplus_report_keeps_latest_patch_summary(tmp_path):
    (tmp_path / "log.simpleFoam").write_text(
        "patch rotorWall y+ : min = 0.2, max = 7, average = 1.8\n"
        "patch stationaryWalls y+ : min = 0.1, max = 4, average = 1.2\n"
        "patch rotorWall y+ : min = 0.3, max = 5, average = 1.4\n",
        encoding="utf-8",
    )
    report = openfoam.yplus_report(tmp_path)
    assert report["rotorWall"] == {"min": 0.3, "max": 5.0, "average": 1.4}
    assert report["stationaryWalls"]["average"] == 1.2


def test_patch_faces_aggregates_distributed_mesh_and_ignores_processor_interfaces(tmp_path):
    root = tmp_path / "constant" / "polyMesh"
    root.mkdir(parents=True)
    (root / "boundary").write_text("background { type patch; nFaces 7440; }\n", encoding="utf-8")
    assert openfoam.patch_faces(tmp_path) == {"background": 7440}

    for rank, text in enumerate(
        (
            (
                "IN { type patch; nFaces 201; }\nOUT { type patch; nFaces 0; }\n"
                "rotorWall { type wall; nFaces 10; }\nprocBoundary0to1 { type processor; nFaces 30; }\n"
            ),
            (
                "IN { type patch; nFaces 199; }\nOUT { type patch; nFaces 200; }\n"
                "rotorWall { type wall; nFaces 11; }\nprocBoundary1to0 { type processor; nFaces 30; }\n"
            ),
        )
    ):
        boundary = tmp_path / f"processor{rank}" / "constant" / "polyMesh"
        boundary.mkdir(parents=True)
        (boundary / "boundary").write_text(text, encoding="utf-8")

    assert openfoam.patch_faces(tmp_path) == {"IN": 400, "OUT": 200, "rotorWall": 21}


def test_laminar_sensitivity_omits_turbulence_fields(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), turbulence_model="laminar")
    info = openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.01,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
    )
    assert (tmp_path / "case" / "constant" / "turbulenceProperties").read_text().endswith("simulationType laminar;\n")
    assert sorted(path.name for path in (tmp_path / "case" / "0").iterdir()) == ["U", "p"]
    assert info["turbulence_model"] == "laminar"


def test_turbine_history_preserves_fluid_moment_and_extracted_power_signs():
    history = {
        "p_in": np.array([100.0, 110.0]),
        "p_out": np.array([20.0, 30.0]),
        "pt_in": np.array([120.0, 130.0]),
        "pt_out": np.array([25.0, 35.0]),
        "q_in": np.array([-0.01, -0.02]),
        "q_out": np.array([0.01, 0.02]),
        "energy_in": np.array([-1.2, -2.6]),
        "energy_out": np.array([0.25, 0.7]),
        "moment": np.array([[0.0, 0.0, 0.002], [0.0, 0.0, -0.003]]),
        "pressure_moment": np.array([[0.0, 0.0, 0.0015], [0.0, 0.0, -0.0025]]),
        "viscous_moment": np.array([[0.0, 0.0, 0.0005], [0.0, 0.0, -0.0005]]),
    }
    info = {
        "patches": {"in": "inlet", "out": "outlet"},
        "rotor_axis": [0.0, 0.0, 1.0],
        "boundary_mode": "reservoir_backpressure",
        "machine_mode": "turbine",
        "inlet_dynamic_pa": None,
        "rho": 1.2,
        "power_resolution_w": 1e-9,
    }
    args = (history, info, SimpleNamespace(), "rotor", 100.0, [])
    assert openfoam._history(_observable("pressure_drop"), *args).tolist() == [80.0, 80.0]
    assert openfoam._history(_observable("total_pressure_drop"), *args).tolist() == [95.0, 95.0]
    assert openfoam._history(_observable("volume_flow"), *args).tolist() == [0.01, 0.02]
    assert openfoam._history(_observable("mass_flow"), *args).tolist() == pytest.approx([0.012, 0.024])
    assert openfoam._history(_observable("fluid_moment"), *args).tolist() == [0.002, -0.003]
    assert openfoam._history(_observable("fluid_pressure_moment"), *args).tolist() == [0.0015, -0.0025]
    assert openfoam._history(_observable("fluid_viscous_moment"), *args).tolist() == [0.0005, -0.0005]
    assert openfoam._history(_observable("extracted_torque"), *args).tolist() == [0.002, -0.003]
    assert openfoam._history(_observable("extracted_power"), *args).tolist() == [0.2, -0.3]
    assert openfoam._history(_observable("pressure_power_proxy"), *args).tolist() == pytest.approx([0.95, 1.9])
    assert openfoam._history(_observable("mechanical_energy_change"), *args).tolist() == pytest.approx([-0.95, -1.9])
    assert openfoam._history(_observable("fluid_power"), *args).tolist() == pytest.approx([0.95, 1.9])
    assert openfoam._history(_observable("unrecovered_power"), *args).tolist() == pytest.approx([0.75, 2.2])
    assert openfoam._history(_observable("turbine_efficiency"), *args).tolist() == pytest.approx(
        [0.2 / 0.95, -0.3 / 1.9]
    )


def test_patch_histories_align_by_timestamp_and_area_not_trailing_length():
    history = {
        "time_p_in1": np.array([10.0, 30.0]),
        "p_in1": np.array([100.0, 300.0]),
        "time_p_in2": np.array([20.0, 30.0]),
        "p_in2": np.array([500.0, 400.0]),
        "time_p_out": np.array([30.0]),
        "p_out": np.array([60.0]),
    }
    info = {
        "patches": {"in1": "inlet", "in2": "inlet", "out": "outlet"},
        "patch_area_m2": {"in1": 1.0, "in2": 3.0, "out": 4.0},
        "inlet_dynamic_pa": None,
    }
    pressure_drop = openfoam._history(_observable("pressure_drop"), history, info, SimpleNamespace(), None, 0.0, [])
    assert pressure_drop.tolist() == [315.0]


def test_turbine_smoke_requires_positive_extracted_work_and_accepts_locked_rotor_torque(tmp_path):
    info = {
        "patches": {"in": "inlet", "out": "outlet"},
        "rotor_origin_m": [0.0, 0.0, 0.0],
        "rotor_axis": [0.0, 0.0, 1.0],
        "omega": 100.0,
        "boundary_mode": "reservoir_backpressure",
        "machine_mode": "turbine",
        "blade_rows": [],
    }
    result = {"patch_flow_m3s": {"in": -0.01, "out": 0.01}, "moment_nm": [0.0, 0.0, 0.002]}
    checks = openfoam.smoke_checks(tmp_path, info, result, {})
    assert all(check["ok"] for check in checks)
    assert {check["assertion"] for check in checks} == {"mass_balance", "extracted_torque", "extracted_power"}
    result["moment_nm"][2] = -0.002
    assert not all(check["ok"] for check in openfoam.smoke_checks(tmp_path, info, result, {}))

    info["omega"] = 0.0
    result["moment_nm"][2] = 0.002
    checks = openfoam.smoke_checks(tmp_path, info, result, {})
    assert all(check["ok"] for check in checks)
    assert next(check for check in checks if check["assertion"] == "extracted_power")["value"] == 0.0


def test_locked_rotor_smoke_requires_a_stationary_rotating_patch(tmp_path):
    raw = tmp_path / "postProcessing" / "smokeWall_rotor" / "10" / "U.raw"
    raw.parent.mkdir(parents=True)
    raw.write_text("# x y z Ux Uy Uz\n0.05 0 0 0 0 0\n", encoding="utf-8")
    info = {
        "patches": {"in": "inlet", "out": "outlet", "rotor": "rotating_wall"},
        "rotor_origin_m": [0.0, 0.0, 0.0],
        "rotor_axis": [0.0, 0.0, 1.0],
        "omega": 0.0,
        "boundary_mode": "reservoir_backpressure",
        "machine_mode": "turbine",
        "blade_rows": [],
    }
    result = {
        "patch_flow_m3s": {"in": -0.01, "out": 0.01},
        "moment_nm": [0.0, 0.0, 0.002],
        "iterations": 10,
    }
    checks = openfoam.smoke_checks(tmp_path, info, result, {})
    assert all(check["ok"] for check in checks)
    raw.write_text("# x y z Ux Uy Uz\n0.05 0 0 0.001 0 0\n", encoding="utf-8")
    assert not next(
        check for check in openfoam.smoke_checks(tmp_path, info, result, {}) if check["assertion"] == "wall_velocity"
    )["ok"]


def test_locked_rotor_needs_no_mrf_containment_zone(tmp_path):
    stl = tmp_path / "constant" / "triSurface" / "fluid.stl"
    stl.parent.mkdir(parents=True)
    stl.write_text(
        "solid rotor\nfacet normal 0 0 1\nouter loop\n"
        "vertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid rotor\n",
        encoding="utf-8",
    )
    info = {"patches": {"rotor": "rotating_wall"}, "mrf_cylinders": [], "omega": 0.0}
    [check] = openfoam.rotating_triangles_outside(tmp_path, info)
    assert check["ok"] and "locked rotor" in check["note"]
    info["omega"] = 1.0
    assert not openfoam.rotating_triangles_outside(tmp_path, info)[0]["ok"]


def test_locked_rotor_convergence_monitor_retains_torque(tmp_path):
    controls = openfoam.write_observation_support(
        tmp_path,
        inlets=["inlet"],
        outlets=["outlet"],
        rotating=["rotor"],
        axis=np.array([0.0, 0.0, 1.0]),
        rho=1.2,
        omega=0.0,
        min_iterations=200,
        iterations=1000,
    )
    assert "torque true" in controls
    assert "fields (torqueDrift)" in controls


def test_turbine_row_smoke_requires_total_pressure_drop(tmp_path):
    for side, pressure in (("up", 100.0), ("down", 80.0)):
        table = tmp_path / "postProcessing" / f"smokeRow_rotor_{side}" / "0" / "surfaceFieldValue.dat"
        table.parent.mkdir(parents=True)
        table.write_text(f"# Time value\n10 {pressure}\n", encoding="utf-8")
    info = {
        "patches": {"in": "inlet", "out": "outlet"},
        "rotor_origin_m": [0.0, 0.0, 0.0],
        "rotor_axis": [0.0, 0.0, 1.0],
        "omega": 100.0,
        "boundary_mode": "reservoir_backpressure",
        "machine_mode": "turbine",
        "blade_rows": ["rotor"],
    }
    result = {"patch_flow_m3s": {"in": -0.01, "out": 0.01}, "moment_nm": [0.0, 0.0, 0.002], "iterations": 10}
    check = next(
        check
        for check in openfoam.smoke_checks(tmp_path, info, result, {})
        if check["assertion"] == "row_total_pressure_drop"
    )
    assert check["ok"] and check["value"] == 20.0


def test_run_rejects_failed_checkmesh_unless_exploratory_override_is_explicit(tmp_path, monkeypatch):
    sim, geom, obs, cases = _runnable_duct(tmp_path)
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "container")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *args: True)

    def execute(_image, _argv, **kwargs):
        case = next(iter(kwargs["mounts"]))
        result = _write_mock_solve(case)
        (case / "log.checkMesh").write_text("cells: 2000\nFailed 1 mesh checks.\n", encoding="utf-8")
        return result

    monkeypatch.setattr(openfoam.runtime, "run", execute)
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "failed" and "checkMesh" in result["error"]

    sim.settings["require_mesh_ok"] = False
    assert openfoam.run(sim, obs, geom, cases)["status"] == "ok"


@CONTAINER
@pytest.mark.parametrize(("pressure_drop_pa", "direction"), [(10.0, 1.0), (-10.0, -1.0)])
def test_reservoir_fixture_drives_both_flow_directions(tmp_path, pressure_drop_pa, direction):
    """A reservoir on each side (total pressure on both ports), so the reversed flow enters from a reservoir as the forward flow
    does; with a fixed static outlet pressure the reversed case is ill-posed and settles on a spurious high-flow state."""
    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        boundary_mode="reservoir_backpressure",
        pressure_outlet_mode="total",
        machine_mode="turbine",
        min_iterations=50,
        inlet_turbulence_pct=1.0,
    )
    case = tmp_path / "case"
    info = openfoam.write_case(
        case,
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=5.0,
        flow_m3s=0.0,
        omega=0.0,
        probes=[],
        iterations=100,
        procs=2,
        turbulence_pct=1.0,
        pressure_drop_pa=pressure_drop_pa,
    )
    (case / "Allrun").write_text(openfoam.script(2), encoding="utf-8")
    (case / "mesh.request").write_text(openfoam._mesh_key(case) + "\n", encoding="utf-8")
    result = runtime.run(
        openfoam.IMAGE,
        ["bash", "/case/Allrun"],
        mounts={case: "/case"},
        workdir="/case",
        rt=RT,
        cpus=2,
        memory="4G",
        timeout=600,
    )
    assert result["code"] == 0, (case / "log.simpleFoam").read_text(errors="replace")[-3000:]
    parsed = openfoam.parse_results(case, 1.2, 0.0)
    qin = parsed["patch_flow_m3s"]["inlet"]
    qout = parsed["patch_flow_m3s"]["outlet"]
    flow = (qout - qin) / 2
    assert direction * flow > 0
    assert abs(qin + qout) / max(abs(qin), abs(qout)) < 0.02
    assert parsed["patch_total_pressure_pa"]
    measured_drop = parsed["patch_total_pressure_pa"]["inlet"] - parsed["patch_total_pressure_pa"]["outlet"]
    assert direction * measured_drop > 0
    assert all(math.isfinite(value) for value in parsed["patch_mechanical_power_w"].values())
    power = openfoam._history(_observable("fluid_power"), parsed["history"], info, geom, None, 0.0, [])
    assert power is not None and float(power[-1]) > 0
    assert info["reservoir_pressure_drop_pa"] == pressure_drop_pa
