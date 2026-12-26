"""Acceptance checks; all physical fixtures use actual placed OCP solids."""
from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

# Third-party caches stay inside the dispatched worker directory.
os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "opencad-mpl-cache"))
os.environ.setdefault("NUMBA_CACHE_DIR", str(Path(tempfile.gettempdir()) / "opencad-numba-cache"))

import numpy as np
import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from opencad.schemas import ObservableSpec, OperatingCase, Simulation
from opencad.sim.reduced import rotordynamics as rd


def cylinder(radius_mm, length_mm, z_mm=0., origin=(0., 0., 0.), axis=(0., 0., 1.), bore_mm=0.):
    axis = np.asarray(axis, float)
    axis /= np.linalg.norm(axis)
    start = np.asarray(origin) + z_mm*axis
    ax = gp_Ax2(gp_Pnt(*start), gp_Dir(*axis))
    shape = BRepPrimAPI_MakeCylinder(ax, radius_mm, length_mm).Shape()
    if bore_mm:
        shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(ax, bore_mm, length_mm).Shape()).Shape()
    return shape


def geometry(shapes, origin=(0., 0., 0.), axis=(0., 0., 1.)):
    joints = {"shaft": SimpleNamespace(name="rotorSpin", rotates=True, kind="revolute", parent="case")}
    for name in shapes:
        if name != "shaft":
            joints[name] = SimpleNamespace(name=f"{name}OnShaft", rotates=False, kind="rigid", parent="shaft")
    return SimpleNamespace(shape=lambda b: shapes[b], joint_of=lambda b: joints.get(b),
                           joint_axis=lambda j: (np.array(origin), np.array(axis)), joints=joints)


def physical(value, unit, uncertainty=None):
    return {"value": value, "unit": unit, "provenance": "stated", "source": "analytic verification fixture", "uncertainty": uncertainty}


def simulation(length=1000., discs=(), rho=7800., stiffness=1e11, damping=0., uncertainty=None,
               speed_max=10000., max_operating=1000., elements=12, points=9, modes=4):
    inputs = {"shaft.density": physical(rho, "kg/m3"), "shaft.youngsModulus": physical(210e9, "Pa")}
    for name in discs:
        inputs[f"{name}.density"] = physical(7800., "kg/m3")
    for name in ("front", "rear"):
        inputs[f"{name}.stiffness"] = physical(stiffness, "N/m", uncertainty)
        inputs[f"{name}.damping"] = physical(damping, "N s/m")
    return Simulation.model_validate({"id": "rotor", "physics": "modal", "solver": "reduced:rotordynamics",
                                     "bodies": ["shaft", *discs], "inputs": inputs,
                                     "settings": {"shaft": "shaft", "discs": json.dumps(list(discs)),
                                                  "bearings": json.dumps([{"name": "front", "axial_mm": 0.}, {"name": "rear", "axial_mm": length}]),
                                                  "speed_range_rpm": [0., speed_max], "max_speed_rpm": max_operating,
                                                  "shaft_elements": elements, "speed_points": points, "modes": modes}})


def observables():
    return [ObservableSpec.model_validate(d) for d in [
        {"id": "first", "quantity": "first_critical_speed", "unit": "rpm"},
        {"id": "second", "quantity": "second_critical_speed", "unit": "rpm"},
        {"id": "margin", "quantity": "separation_margin", "unit": "1"},
        {"id": "natural", "quantity": "natural_frequency_1", "unit": "Hz", "case": "rest"},
        {"id": "campbell", "quantity": "campbell", "unit": "Hz"}]]


CASES = {"rest": OperatingCase.model_validate({"id": "rest", "values": {"speedRpm": 0.}, "units": {"speedRpm": "rpm"}})}


def successful(sim, geom, obs=None, cases=None):
    result = rd.run(sim, observables() if obs is None else obs, geom, CASES if cases is None else cases)
    assert result["status"] == "ok", result
    json.dumps(result, allow_nan=False)
    return result


@pytest.fixture(scope="module")
def beam_result():
    sim = simulation()
    return successful(sim, geometry({"shaft": cylinder(5., 1000.)}))


def test_euler_bernoulli_simply_supported(beam_result):
    expected = math.pi/2 * math.sqrt(210e9 * (math.pi*.01**4/64) / (7800*math.pi*.01**2/4))
    measured = beam_result["observables"]["natural"]["value"]
    print(f"Euler-Bernoulli: measured={measured:.9f} Hz expected={expected:.9f} Hz error={abs(measured/expected-1):.6%}")
    assert measured == pytest.approx(expected, rel=.01)
    assert beam_result["inputs_used"]["shaft_elements"] == 12
    assert beam_result["resolved"] is None


def test_campbell_crossings_and_units(beam_result):
    series = beam_result["observables"]["campbell"]["series"]
    assert series["x_unit"] == "rpm" and series["y_unit"] == "Hz"
    assert len(series["x"]) == 9
    assert len(series["y"]) == 4
    assert np.allclose(series["synchronous_1x"], np.array(series["x"])/60)
    for key in series["y"]:
        assert np.allclose(series["damped"][key], series["undamped"][key])
    first = beam_result["observables"]["first"]["value"]
    assert first > 0
    assert beam_result["observables"]["second"]["value"] > first
    assert beam_result["observables"]["margin"]["value"] == pytest.approx(first/1000-1)


@pytest.mark.parametrize("shaft_density", [0., .0078])
def test_jeffcott_massless_limit(shaft_density):
    m, r = 1., .05
    width = m / (7800*math.pi*r*r)
    sim = simulation(discs=["disk"], rho=shaft_density, elements=10, max_operating=1000., speed_max=4000.)
    geom = geometry({"shaft": cylinder(5., 1000.), "disk": cylinder(r*1000, width*1000, 500-width*500)})
    result = successful(sim, geom)
    k = 48*210e9*(math.pi*.01**4/64)
    expected = math.sqrt(k/m)*30/math.pi
    measured = result["observables"]["first"]["value"]
    print(f"Jeffcott: measured={measured:.9f} rpm expected={expected:.9f} rpm error={abs(measured/expected-1):.6%}; shaft/disc mass={shaft_density*math.pi*.005**2/m:.3e}")
    assert measured == pytest.approx(expected, rel=.01)


def test_placed_cylinder_mass_and_inertia():
    origin, axis = np.array([123., -73., 58.]), np.array([1., 2., -3.])/math.sqrt(14)
    radius, bore, width, rho = .06, .02, .03, 7800.
    shape = cylinder(radius*1000, width*1000, 260., origin, axis, bore*1000)
    disk = rd.measure_disk(shape, "disk", origin, axis)
    mass = rho*math.pi*(radius**2-bore**2)*width
    ip = mass*(radius**2+bore**2)/2
    id_ = mass*(3*(radius**2+bore**2)+width**2)/12
    measured = np.array([disk.volume_m3, disk.polar_volume_m5, disk.diametral_volume_m5])*rho
    expected = np.array([mass, ip, id_])
    print(f"Placed cylinder: measured mass,Ip,Id={measured.tolist()}; expected={expected.tolist()}; relative errors={abs(measured/expected-1).tolist()}")
    assert np.allclose(measured, expected, rtol=.001)
    assert disk.axial_m == pytest.approx(.275, abs=1e-12)


def test_stepped_hollow_shaft_and_rotated_axis():
    origin, axis = np.array([17., 31., -43.]), np.array([2., -1., 3.])/math.sqrt(14)
    a = cylinder(10, 100, 0, origin, axis, 4)
    b = cylinder(15, 100, 100, origin, axis, 4)
    shape = BRepAlgoAPI_Fuse(a, b).Shape()
    sections = rd.measure_sections(shape, origin, axis, [0, 50, 200], elements=4)
    assert sections[0].left_m == pytest.approx(0, abs=1e-10)
    assert sections[-1].right_m == pytest.approx(.2)
    assert any(s.left_m == pytest.approx(.1) for s in sections)
    for s in sections:
        assert s.inner_radius_m == pytest.approx(.004, rel=1e-8)
        assert s.outer_radius_m == pytest.approx(.01 if s.left_m < .1-1e-9 else .015, rel=1e-8)


def test_rotated_assembly_and_rigid_chain(beam_result):
    origin, axis = [83., -45., 91.], np.array([1., 1., 2.])/math.sqrt(6)
    result = successful(simulation(), geometry({"shaft": cylinder(5, 1000, origin=origin, axis=axis)}, origin, axis))
    assert result["observables"]["natural"]["value"] == pytest.approx(beam_result["observables"]["natural"]["value"], rel=1e-6)


@pytest.fixture(scope="module")
def soft_bearing_case():
    width = 1/(7800*math.pi*.03**2)*1000
    sim = simulation(length=200., discs=["disk"], stiffness=1e4, damping=5., uncertainty=1000.,
                     speed_max=12000., max_operating=500., elements=6, modes=4, points=9)
    geom = geometry({"shaft": cylinder(10, 200), "disk": cylinder(30, width, 100-width/2)})
    return sim, geom, successful(sim, geom)


def test_bearing_uncertainty_reaches_first_critical(soft_bearing_case):
    sim, geom, result = soft_bearing_case
    actual = result["observables"]["first"]["u_input"]
    assert actual > 0
    # Independently perturb each bearing by +/-1 N/m, without uncertainty propagation.
    clean = sim.model_copy(deep=True)
    for value in clean.inputs.values():
        value.uncertainty = None
    sensitivities = []
    for name in ("front", "rear"):
        output = []
        for offset in (-1., 1.):
            perturbed = clean.model_copy(deep=True)
            perturbed.inputs[f"{name}.stiffness"].value += offset
            output.append(successful(perturbed, geom)["observables"]["first"]["value"])
        sensitivities.append((output[1]-output[0])/2)
    expected = np.linalg.norm(sensitivities)*1000
    print(f"Bearing uncertainty: u_input={actual:.9f} rpm; independent finite difference={expected:.9f} rpm")
    assert actual == pytest.approx(expected, rel=.001)
    assert result["observables"]["natural"]["u_input"] > 0
    assert max(result["series"]["campbell"]["u_input"]["damped"]["mode_1"]) > 0


def test_damped_and_zero_damping_solutions(soft_bearing_case):
    result = soft_bearing_case[2]
    series = result["series"]["campbell"]
    assert series["damped"]["mode_1"][0] < series["undamped"]["mode_1"][0]
    assert series["damping_ratio"]["mode_1"][0] > 0
    assert result["critical_speeds"][0]["rpm"] < result["undamped_critical_speeds"][0]["rpm"]


def test_material_uncertainty_and_nonzero_operating_speed():
    sim = simulation(elements=6)
    sim.inputs["shaft.density"].uncertainty = 78.
    obs = observables() + [ObservableSpec.model_validate({"id": "running", "quantity": "natural_frequency_4",
                                                          "unit": "Hz", "case": "running"})]
    cases = {**CASES, "running": OperatingCase.model_validate({"id": "running", "values": {"speedRpm": 5000.}})}
    result = successful(sim, geometry({"shaft": cylinder(5, 1000)}), obs, cases)
    natural = result["observables"]["natural"]
    assert natural["u_input"] == pytest.approx(.005*natural["value"], rel=1e-4)
    series = result["series"]["campbell"]
    assert result["observables"]["running"]["value"] == pytest.approx(series["damped"]["mode_4"][4])
    assert abs(series["damped"]["mode_4"][4]-series["damped"]["mode_4"][0]) > .001


def test_matches_ross_modal_api():
    rs = rd._ross()
    sim = simulation(elements=6, stiffness=1e7, damping=1., modes=4)
    sections = [rd.Section(i/6, (i+1)/6, 0, .005) for i in range(6)]
    bearings = json.loads(sim.settings["bearings"])
    rotor = rd.build_rotor(rs, "shaft", sections, [], bearings, {k:v.value for k,v in sim.inputs.items()})
    spec = rd.Spectrum(rotor, 4)
    # Compare the full ROSS modal solver, selecting its lowest lateral modes (the fixture's axial/torsional modes are higher).
    modal = rotor.run_modal(speed=100., num_modes=16, sparse=False)
    measured = spec.at(100*30/math.pi)[0]
    expected = modal.wd[:4]/(2*math.pi)
    print(f"ROSS modal API Hz: adapter={measured.tolist()}, ROSS={expected.tolist()}")
    assert measured == pytest.approx(expected, rel=1e-5)


def test_missing_ross_unavailable(monkeypatch):
    def missing():
        raise ImportError("ROSS intentionally absent")
    monkeypatch.setattr(rd, "_ross", missing)
    result = rd.run(simulation(), observables(), None, CASES)
    assert result["status"] == "unavailable"
    assert result["observables"] == {}
    assert "ROSS intentionally absent" in result["reason"]


@pytest.mark.parametrize("missing", ["shaft.density", "shaft.youngsModulus", "front.stiffness", "rear.damping"])
def test_missing_input_unavailable(missing):
    sim = simulation()
    del sim.inputs[missing]
    result = rd.run(sim, observables(), None, CASES)
    assert result["status"] == "unavailable" and missing in result["reason"]


def test_missing_disc_density_unavailable():
    sim = simulation(discs=["disk"])
    del sim.inputs["disk.density"]
    result = rd.run(sim, observables(), None, CASES)
    assert result["status"] == "unavailable" and "disk.density" in result["reason"]


def test_no_crossing_is_unavailable_not_zero():
    sim = simulation(speed_max=100., max_operating=50., elements=4)
    result = successful(sim, geometry({"shaft": cylinder(5, 1000)}))
    for key in ("first", "second", "margin"):
        assert result["observables"][key]["status"] == "unavailable"
        assert "value" not in result["observables"][key]


def test_missing_operating_case_is_unavailable():
    sim = simulation(elements=4, speed_max=100., max_operating=50.)
    result = successful(sim, geometry({"shaft": cylinder(5, 1000)}), cases={})
    assert result["observables"]["natural"]["status"] == "unavailable"


def test_unrelated_rotor_and_outside_bearing_rejected():
    sim = simulation(discs=["disk"])
    geom = geometry({"shaft": cylinder(5, 1000), "disk": cylinder(20, 10, 495)})
    geom.joints["disk"] = SimpleNamespace(name="otherSpin", rotates=True)
    assert rd.run(sim, observables(), geom, CASES)["status"] == "unavailable"
    sim.settings["discs"] = "[]"
    sim.settings["bearings"] = json.dumps([{"name":"front", "axial_mm":0}, {"name":"rear", "axial_mm":1001}])
    result = rd.run(sim, observables(), geom, CASES)
    assert result["status"] == "unavailable" and "outside" in result["reason"]


@pytest.mark.parametrize("key,value", [("shaft.density", -1.), ("front.stiffness", 0.), ("rear.damping", -1.)])
def test_invalid_physics_failed(key, value):
    sim = simulation()
    sim.inputs[key].value = value
    assert rd.run(sim, observables(), None, CASES)["status"] == "failed"


def test_solver_exception_failed(monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("deliberate solver error")
    monkeypatch.setattr(rd, "build_rotor", crash)
    result = rd.run(simulation(elements=4), observables(), geometry({"shaft": cylinder(5, 1000)}), CASES)
    assert result["status"] == "failed" and "deliberate solver error" in result["error"]


def overhung_case(points=13):
    """A 10 mm shaft on bearings at 0 and 250 mm with a 120 x 20 mm disc overhung at 350 mm: a strongly gyroscopic rotor."""
    width = 20.
    sim = simulation(length=250., discs=["disk"], stiffness=1e7, damping=50., speed_max=60000., max_operating=30000.,
                     elements=10, modes=4, points=points)
    shapes = {"shaft": cylinder(10, 360), "disk": cylinder(60, width, 350 - width/2)}
    return sim, geometry(shapes)


def test_whirl_direction_matches_ross():
    rs = rd._ross()
    sim, geom = overhung_case()
    values = {k: v.value for k, v in sim.inputs.items()}
    disk = rd.measure_disk(geom.shape("disk"), "disk", np.zeros(3), np.array([0., 0., 1.]))
    sections = rd.measure_sections(geom.shape("shaft"), np.zeros(3), np.array([0., 0., 1.]), [0., 250., disk.axial_m*1e3], elements=10)
    rotor = rd.build_rotor(rs, "shaft", sections, [disk], json.loads(sim.settings["bearings"]), values)
    spec = rd.Spectrum(rotor, 4)
    rpm = 20000.
    frequency, _, whirl = spec.full(rpm)
    modal = rotor.run_modal(speed=rpm*math.pi/30, num_modes=16, sparse=False)
    lateral = [(f, w) for f, w in zip(modal.wd/(2*math.pi), modal.whirl_direction()) if w in ("Forward", "Backward")]
    for f, w in zip(frequency[:4], whirl[:4]):
        ross_f, ross_w = min(lateral, key=lambda fw: abs(fw[0] - f))
        assert ross_f == pytest.approx(f, rel=1e-4)
        assert w == (1 if ross_w == "Forward" else -1)


def test_forward_family_stiffens_and_its_critical_is_tracked():
    sim, geom = overhung_case()
    obs = [ObservableSpec.model_validate(d) for d in [
        {"id": "fwd1", "quantity": "forward_critical_speed_1", "unit": "rpm"},
        {"id": "bwd1", "quantity": "backward_critical_speed_1", "unit": "rpm"},
        {"id": "fwdNat", "quantity": "forward_natural_frequency_2", "unit": "Hz", "case": "running"},
        {"id": "bwdNat", "quantity": "backward_natural_frequency_2", "unit": "Hz", "case": "running"},
        {"id": "campbell", "quantity": "campbell", "unit": "Hz"}]]
    cases = {"running": OperatingCase.model_validate({"id": "running", "values": {"speedRpm": 30000.}})}
    result = successful(sim, geom, obs, cases)
    series = result["series"]["campbell"]
    forward, backward = np.array(series["forward"]["mode_2"]), np.array(series["backward"]["mode_2"])
    assert (np.diff(forward) > 0).all() and (np.diff(backward) < 0).all()  # gyroscopic stiffening and softening of the disc mode
    o = result["observables"]
    assert o["fwdNat"]["value"] > o["bwdNat"]["value"]
    assert o["fwd1"]["value"] == result["critical_speeds_forward"][0]["rpm"]
    assert o["bwd1"]["value"] == result["critical_speeds_backward"][0]["rpm"]
    assert all(v in (-1, 0, 1) for mode in series["whirl"].values() for v in mode)


def test_unbalance_response_matches_the_jeffcott_rotor():
    """Massless shaft, 1 kg midspan disc, no damping: below resonance the disc orbit is e r^2 / (1 - r^2), r = Omega/omega_n."""
    m, r = 1., .05
    width = m / (7800*math.pi*r*r)
    k = 48*210e9*(math.pi*.01**4/64)
    critical = math.sqrt(k/m)*30/math.pi
    sim = simulation(discs=["disk"], rho=0., elements=10, max_operating=critical/2, speed_max=critical, points=21)
    e = 1e-5
    sim.settings["unbalance"] = json.dumps([{"body": "disk", "kg_m": m*e}])
    geom = geometry({"shaft": cylinder(5., 1000.), "disk": cylinder(r*1000, width*1000, 500-width*500)})
    obs = [ObservableSpec.model_validate({"id": "orbit", "quantity": "max_unbalance_displacement", "unit": "mm"}),
           ObservableSpec.model_validate({"id": "load", "quantity": "max_bearing_force", "unit": "N"})]
    result = successful(sim, geom, obs)
    assert result["observables"]["orbit"]["value"] == pytest.approx(e*.25/.75*1e3, rel=.01)
    # each rigid bearing carries half the shaft spring force k x
    assert result["observables"]["load"]["value"] == pytest.approx(k*e*.25/.75/2, rel=.02)
    assert result["unbalance_response"]["at"]["max_unbalance_displacement"]["rpm"] == pytest.approx(critical/2)

    sim.settings.pop("unbalance")
    sim.settings["balance_grade_mm_s"] = 2.5
    graded = successful(sim, geom, obs)["unbalance_response"]
    assert graded["unbalance_kg_m"]["disk"] == pytest.approx(m * 2.5e-3 / (critical/2*math.pi/30), rel=.001)


def test_a_modelled_thread_does_not_move_the_steps_of_the_shaft():
    """Many thread vertices make the slicer thin its stations; a shoulder is a circle about the axis and has to stay."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound

    from opencad.sim.reduced.rotordynamics import measure_sections

    def cylinder(radius, z0, z1):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z0), gp_Dir(0, 0, 1)), radius, z1 - z0).Shape()

    shaft = cylinder(10.0, 0.0, 100.0)
    for z0, z1, radius in ((41.0, 43.0, 14.0), (43.0, 100.0, 12.0)):
        shaft = BRepAlgoAPI_Fuse(shaft, cylinder(radius, z0, z1)).Shape()
    # stand-ins for thread vertices: pairs of small blocks inside the first 20 mm, opposite each other so that sections stay centred
    body, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(body)
    builder.Add(body, shaft)
    for k in range(40):
        for x in (3.0, -4.0):
            builder.Add(body, BRepPrimAPI_MakeBox(gp_Pnt(x, -0.5, 0.45 * k), 1.0, 1.0, 0.2).Shape())
    sections = measure_sections(body, np.zeros(3), np.array([0.0, 0.0, 1.0]), [10.0, 90.0], 10, axis_tol_mm=0.1)
    ends = {round(1000 * s.left_m, 3) for s in sections}
    assert {41.0, 43.0} <= ends
