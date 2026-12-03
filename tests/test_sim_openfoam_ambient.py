import math
from types import SimpleNamespace

import numpy as np
import pytest
from test_sim_openfoam import _duct

from opencad.sim import openfoam


def test_ambient_open_ports_are_bidirectional_and_do_not_impose_flow(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), boundary_mode="ambient_open")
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
    )
    u = (tmp_path / "case" / "0" / "U").read_text()
    p = (tmp_path / "case" / "0" / "p").read_text()
    k = (tmp_path / "case" / "0" / "k").read_text()
    assert u.count("type pressureInletOutletVelocity") == 2
    assert "flowRateInletVelocity" not in u
    assert p.count("type totalPressure; p0 uniform 0") == 2
    assert "internalField uniform 0.00015;" in k
    assert info["boundary_mode"] == "ambient_open"
    assert info["turbulence_reference_speed_m_s"] == 1.0
    assert info["inlet_dynamic_pa"] is None


def test_ambient_open_case_values_need_speed_but_not_flow():
    sim = SimpleNamespace(id="ambient", inputs={}, settings={"boundary_mode": "ambient_open", "speed_key": "rpm"})
    q, omega = openfoam._case_values(sim, SimpleNamespace(), SimpleNamespace(values={"rpm": 1500.0}), None)
    assert q == 0.0
    assert omega == pytest.approx(50 * math.pi)


def test_rotation_joint_may_name_a_rotating_ancestor():
    spin = SimpleNamespace(name="spin", parent="case", child="train", closure=False, rotates=True,
                           drive=SimpleNamespace(speed=1500.0, case_value=None))
    attach = SimpleNamespace(name="attach", parent="train", child="rotor", closure=False, rotates=False, drive=None)
    geom = SimpleNamespace(contract=SimpleNamespace(joints=[spin, attach]), joint_of=lambda _: attach)
    sim = SimpleNamespace(id="ambient", inputs={}, settings={"boundary_mode": "ambient_open", "rotation_joint": "spin"})
    assert openfoam._rotation_joint(sim, geom, "rotor") is spin
    q, omega = openfoam._case_values(sim, geom, None, "rotor")
    assert q == 0.0 and omega == pytest.approx(50 * math.pi)
    sim.settings["rotation_joint"] = "not-an-ancestor"
    with pytest.raises(ValueError, match="not an ancestor"):
        openfoam._rotation_joint(sim, geom, "rotor")


def test_ambient_volume_flow_and_torque_remain_signed():
    observable = SimpleNamespace(quantity="volume_flow", location=None)
    history = {"q_in": np.array([-2.0, -3.0]), "q_out": np.array([2.0, 3.0])}
    info = {
        "patches": {"in": "inlet", "out": "outlet"},
        "rotor_axis": [0.0, 0.0, 1.0],
        "boundary_mode": "ambient_open",
        "inlet_dynamic_pa": None,
    }
    flow = openfoam._history(observable, history, info, SimpleNamespace(), None, 1.0, [])
    assert flow.tolist() == [2.0, 3.0]

    observable.quantity = "torque"
    history["moment"] = np.array([[0.0, 0.0, 2.0], [0.0, 0.0, -2.0]])
    torque = openfoam._history(observable, history, info, SimpleNamespace(), "rotor", -1.0, [])
    assert torque.tolist() == [-2.0, 2.0]

