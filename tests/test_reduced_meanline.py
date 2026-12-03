"""Run with .venv/bin/python -m pytest -q test_meanline.py; no production source writes."""
import sys

sys.dont_write_bytecode = True
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.schemas import ObservableSpec, OperatingCase, Simulation
from opencad.sim.reduced import meanline as ml

GUIDE = "354688a:designs/axjet-c2/sources/axjet_design_and_implementation_guide.md"


def guide_rows(stage=1):
    if stage == 1:
        return [ml.Row("R1", "rotor", .0738, .0576, .09, .022, 29, -67.3, -53.3),
                ml.Row("S1", "stator", .0738, .0576, .09, .015, 41, 43.5, -11.0)]
    return [ml.Row("R2", "rotor", .0774, .0648, .09, .020, 31, -70.1, -56.5),
            ml.Row("OGV", "stator", .0774, .0648, .09, .014, 47, 48.9, -11.5)]


def guide_values(stage=1):
    return {"inletTotalPressure": 101300 if stage == 1 else 154500,
            "inletTotalTemperature": 288.2 if stage == 1 else 331.7,
            "gamma": 1.4, "gasConstant": 287.0,
            "axialVelocity": 135.0 if stage == 1 else 122.0,
            "isentropicEfficiency": .85 if stage == 1 else .86}


def simulation(rows=None, machine="compressor", overrides=None, **settings):
    inputs = {k: {"value": v, "unit": {"inletTotalPressure": "Pa", "inletTotalTemperature": "K",
                                      "gasConstant": "J/kg/K", "axialVelocity": "m/s"}.get(k, "1"),
                  "provenance": "stated", "source": GUIDE} for k, v in guide_values().items()}
    inputs["isentropicEfficiency"]["uncertainty"] = .02
    inputs.update(overrides or {})
    return Simulation.model_validate({"id": "meanline", "physics": "reduced", "solver": "reduced:meanline",
                                      "bodies": [r["body"] for r in (rows or [{"body": "R1", "kind": "rotor"}])],
                                      "settings": {"machine": machine, "rows": json.dumps(rows or [{"body": "R1", "kind": "rotor"}]),
                                                   "radial_samples": 9, **settings}, "inputs": inputs})


def observable(q, case="design", unit="1"):
    return ObservableSpec.model_validate({"id": q, "quantity": q, "unit": unit, "case": case, "simulation": "meanline"})


def cases(**values):
    return {"design": OperatingCase.model_validate({"id": "design", "values": {"speedRpm": 44000, **values}})}


def synthetic_row(reference, *, tilted=True, with_hub=True, clock=.13):
    """OCP solids: loft cylinder-wrapped circular camber sections, then place the whole row.

    The fixture is independent of the adapter's extraction. Physical UV camber is a
    circle, bounded by two smooth flanks with a sinusoidal chord-normal thickness.
    Each blade is cut with an annular cylinder to set its radial tips and roots.
    """
    from OCP.BRep import BRep_Builder
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.GeomAPI import GeomAPI_Interpolate
    try:
        from OCP.TColgp import TColgp_HArray1OfPnt
        from OCP.TColStd import TColStd_HArray1OfReal
    except ImportError:  # OCP 8 moved the container wrappers.
        from OCP.OCP.collections import HArray1_double as TColStd_HArray1OfReal
        from OCP.OCP.collections import HArray1_gp_Pnt as TColgp_HArray1OfPnt
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.TopoDS import TopoDS_Compound
    c, rm, rh, rt = (reference.chord_m*1000, reference.radius_m*1000,
                     reference.hub_m*1000, reference.tip_m*1000)
    turn = math.radians(reference.metal_in_deg-reference.metal_out_deg)
    stagger = math.radians((reference.metal_in_deg+reference.metal_out_deg)/2)
    x = .5*c*(1-np.cos(np.linspace(0, math.pi, 121)))
    if abs(turn) < 1e-8:
        y = np.zeros_like(x)
    else:
        rc = c/(2*math.sin(abs(turn)/2))
        y = np.sign(turn)*(np.sqrt(rc*rc-(x-c/2)**2)-rc*math.cos(turn/2))
    half_thickness = .025*c*np.sin(math.pi*x/c)

    def wire(radius):
        builder = BRepBuilderAPI_MakeWire()
        for side in (1, -1):
            yy = y+side*half_thickness
            axial = x*math.cos(stagger)-yy*math.sin(stagger)
            tangent = x*math.sin(stagger)+yy*math.cos(stagger)
            pts = np.column_stack([radius*np.cos(tangent/rm), radius*np.sin(tangent/rm), axial])
            if side == -1:
                pts = pts[::-1]
            arr = TColgp_HArray1OfPnt(1, len(pts))
            parameters = TColStd_HArray1OfReal(1, len(pts))
            for i, p in enumerate(pts, 1):
                arr.SetValue(i, gp_Pnt(*p))
                parameters.SetValue(i, float(i))
            # Shared parameters give identical basis functions at every radius,
            # so ruling is radial. Automatic chord-length parameters distort the
            # intended circular camber between the two cylindrical end sections.
            interp = GeomAPI_Interpolate(arr, parameters, False, 1e-8)
            interp.Perform()
            builder.Add(BRepBuilderAPI_MakeEdge(interp.Curve()).Edge())
        return builder.Wire()

    loft = BRepOffsetAPI_ThruSections(True, True, 1e-7)
    loft.AddWire(wire(rh-5))
    loft.AddWire(wire(rt+5))
    loft.Build()
    # Cut exact cylindrical radial boundaries, not just approximate loft end caps.
    ax = gp_Ax2(gp_Pnt(0, 0, -2*c), gp_Dir(0, 0, 1))
    annulus = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(ax, rt, 4*c).Shape(),
                            BRepPrimAPI_MakeCylinder(ax, rh, 4*c).Shape()).Shape()
    blade = BRepAlgoAPI_Common(loft.Shape(), annulus).Shape()
    assert BRepCheck_Analyzer(blade).IsValid()
    assembly = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(assembly)
    for k in range(reference.blade_count):
        rotation = gp_Trsf()
        rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), clock+2*math.pi*k/reference.blade_count)
        builder.Add(assembly, BRepBuilderAPI_Transform(blade, rotation, True).Shape())
    if with_hub:
        hub = BRepPrimAPI_MakeCylinder(ax, rh, 4*c).Shape()
        builder.Add(assembly, hub)
    placement = gp_Trsf()
    placement.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 2, 3)), .67 if tilted else 0)
    placement.SetTranslationPart(gp_Vec(31, -17, 59))
    placed = BRepBuilderAPI_Transform(assembly, placement, True).Shape()
    origin, direction = gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)
    origin.Transform(placement)
    direction.Transform(placement)
    joint = SimpleNamespace(name="rotor1OnDrum", rotates=False)  # actual assembly uses a rigid rotor mount
    geom = SimpleNamespace(shape=lambda body: placed, joint_of=lambda body: joint,
                           joint_axis=lambda name: (np.array(origin.Coord()), np.array(direction.Coord())),
                           radial_extent=lambda body, joint=None: (0 if with_hub else rh, rt))
    return geom


@pytest.fixture(scope="module")
def placed():
    geom = synthetic_row(guide_rows()[0])
    obs = [observable("stage_pressure_ratio"), observable("isentropic_efficiency"), observable("stage_work", unit="kJ/kg"),
           observable("diffusion_factor_R1"), observable("deviation_deg_R1", unit="rad"),
           observable("incidence_deg_R1", unit="deg")]
    result = ml.run(simulation(), obs, geom, cases())
    assert result["status"] == "ok", result
    report = result["inputs_used"]["rows"]["R1"]
    measured = ml.Row(**{k: report[k] for k in ml.Row.__dataclass_fields__})
    return geom, measured, report, result


@pytest.mark.parametrize("stage,target,angles", [(1, 1.525, (68.3, 57.4, 43.5)), (2, 1.528, (71.1, 60.5, 48.9))])
def test_guide_mean_pressure_and_triangles(stage, target, angles):
    result = ml.analyze(guide_rows(stage), guide_values(stage), 44000)
    tr = result["rows"][f"R{stage}"]
    assert result["quantities"]["stage_pressure_ratio"] == pytest.approx(target, rel=.01)
    measured = (-tr["frame_angle_in_deg"], -tr["frame_angle_out_deg"], tr["alpha_out_deg"])
    assert measured == pytest.approx(angles, abs=1.0)
    assert abs(result["quantities"]["exit_flow_angle"]) < 1.0
    assert 0 < result["quantities"]["degree_of_reaction"] < 1
    assert result["quantities"]["isentropic_efficiency"] == pytest.approx(guide_values(stage)["isentropicEfficiency"])


@pytest.mark.parametrize("stage,radius,chord,metal,expected", [
    (1, .0576, .024, (62.0, 29.3), (63.0, 36.7, 50.5)),
    (1, .09, .020, (71.4, 63.8), (71.9, 66.4, 37.9)),
    (2, .0648, .022, (66.7, 40.4), (67.7, 47.0, 53.8)),
    (2, .09, .018, (73.1, 64.6), (73.6, 67.4, 44.5)),
])
def test_guide_hub_and_tip_angles(stage, radius, chord, metal, expected):
    row = replace(guide_rows(stage)[0], radius_m=radius, chord_m=chord, metal_in_deg=-metal[0], metal_out_deg=-metal[1])
    tr = ml.triangle(row, 44000, guide_values(stage)["axialVelocity"], 0)
    assert (-tr["frame_angle_in_deg"], -tr["frame_angle_out_deg"], tr["alpha_out_deg"]) == pytest.approx(expected, abs=1.0)


def test_geometry_acceptance(placed):
    _, row, report, _ = placed
    expected = guide_rows()[0]
    assert row.metal_in_deg == pytest.approx(expected.metal_in_deg, abs=.5)
    assert row.metal_out_deg == pytest.approx(expected.metal_out_deg, abs=.5)
    assert row.chord_m == pytest.approx(expected.chord_m, rel=.01)
    assert row.radius_m == pytest.approx(expected.radius_m, abs=1e-5)
    assert row.hub_m == pytest.approx(expected.hub_m, abs=2e-5)
    assert row.blade_count == 29
    assert row.pitch_m == pytest.approx(expected.pitch_m, rel=.001)
    assert row.solidity == pytest.approx(expected.solidity, rel=.01)
    assert len(report["sections"]) == 29
    # Every measured blade must meet the acceptance, including the cylinder seam.
    for section in report["sections"]:
        assert section["metal_in_deg"] == pytest.approx(-67.3, abs=.5)
        assert section["metal_out_deg"] == pytest.approx(-53.3, abs=.5)
        assert section["chord_mm"] == pytest.approx(22, rel=.01)


def test_placed_row_pressure_and_triangles(placed):
    row = placed[1]
    result = ml.analyze([row], guide_values(), 44000)
    tr = result["rows"]["R1"]
    assert result["quantities"]["stage_pressure_ratio"] == pytest.approx(1.525, rel=.01)
    assert (-tr["frame_angle_in_deg"], -tr["frame_angle_out_deg"], tr["alpha_out_deg"]) == pytest.approx((68.3, 57.4, 43.5), abs=1)


def test_adapter_and_efficiency_uncertainty(placed):
    result = placed[3]
    assert result["status"] == "ok", result
    assert result["solver"]["name"] == "reduced:meanline"
    rr = result["observables"]
    pr = rr["stage_pressure_ratio"]
    assert pr["value"] == pytest.approx(1.525, rel=.01)
    cp = 1004.5
    dh = rr["stage_work"]["value"]*1000
    expected_u = 3.5*(1+.85*dh/(cp*288.2))**2.5*dh/(cp*288.2)*.02
    assert pr["u_input"] == pytest.approx(expected_u, rel=1e-6)
    assert rr["isentropic_efficiency"]["u_input"] == pytest.approx(.02, rel=1e-7)
    assert rr["deviation_deg_R1"]["value"] == pytest.approx(math.radians(-4.1157), abs=.01)
    assert json.loads(json.dumps(result, allow_nan=False))["status"] == "ok"


def test_camber_physical_perturbation_not_parent_circle():
    # A noncircular change near the trailing edge must change its measured tangent.
    x = np.linspace(0, 1, 1601)
    y = .14*x*(1-x)+.08*x**5*(1-x)
    h = .025*np.sin(math.pi*x)
    p = np.vstack([np.column_stack([x, y+h]), np.column_stack([x[::-1], (y-h)[::-1]])])*22
    m = ml.camber_measurement(p)
    assert m["metal_in_deg"] == pytest.approx(math.degrees(math.atan(.14)), abs=.1)
    assert m["metal_out_deg"] == pytest.approx(math.degrees(math.atan(-.22)), abs=.1)


def test_mass_flow_continuity_and_choking():
    area = math.pi*(.09**2-.0576**2)
    cx, choke = ml.axial_from_mass_flow(2.30, area, 101325, 288.15, 0, 1.4, 287)
    assert cx == pytest.approx(135, rel=.01)
    ts = 288.15-cx*cx/(2*1004.5)
    rho = 101325*(ts/288.15)**3.5/(287*ts)
    assert rho*cx*area == pytest.approx(2.30, rel=1e-10)
    with pytest.raises(ml.MissingInput, match="choking"):
        ml.axial_from_mass_flow(choke*1.01, area, 101325, 288.15, 0, 1.4, 287)


def test_mass_case_override_and_multistage():
    v = {**guide_values(), "isentropicEfficiency_R2": .86, "axialVelocity": 9}
    result = ml.analyze(guide_rows()+guide_rows(2), v, 44000, mass_flow=2.3)
    assert result["rows"]["R1"]["Cx_m_s"] == pytest.approx(135, rel=.01)
    assert result["quantities"]["stage_pressure_ratio"] == pytest.approx(2.331, rel=.02)
    assert len(result["stages"]) == 2
    assert result["quantities"]["stage_pressure_ratio"] == pytest.approx(math.prod(s["pressure_ratio"] for s in result["stages"]))
    assert "flow_coefficient" not in result["quantities"]


def test_loss_drives_pressure_without_efficiency():
    v = guide_values()
    del v["isentropicEfficiency"]
    low = ml.analyze(guide_rows(), {**v, "profileLossMultiplier": .8}, 44000)
    high = ml.analyze(guide_rows(), {**v, "profileLossMultiplier": 1.2}, 44000)
    assert low["quantities"]["stage_pressure_ratio"] > high["quantities"]["stage_pressure_ratio"] > 1
    assert low["quantities"]["isentropic_efficiency"] > high["quantities"]["isentropic_efficiency"] > 0
    assert low["quantities"]["stage_work"] == high["quantities"]["stage_work"]


def test_declared_efficiency_does_not_double_count_loss():
    low = ml.analyze(guide_rows(), {**guide_values(), "profileLossMultiplier": .8}, 44000)
    high = ml.analyze(guide_rows(), {**guide_values(), "profileLossMultiplier": 1.2}, 44000)
    assert low["quantities"]["stage_pressure_ratio"] == high["quantities"]["stage_pressure_ratio"]
    assert low["quantities"]["profile_loss_R1"] < high["quantities"]["profile_loss_R1"]


def test_turbine_work_pressure_and_signs():
    # Independent synthetic turbine metal angles, not fitted to the guide's cycle.
    rows = [ml.Row("NGV", "stator", .07, .0476, .0924, .026, 17, 0, 65),
            ml.Row("T", "rotor", .07, .0476, .0924, .020, 23, -10, -75)]
    v = {**guide_values(), "inletTotalTemperature": 1150, "inletTotalPressure": 224300,
         "gamma": 1.33, "axialVelocity": 210, "isentropicEfficiency": .86, "profileLossCoefficient": .04}
    r = ml.analyze(rows, v, 44000, "turbine")
    q, tr = r["quantities"], r["rows"]["T"]
    cp = 1.33*287/.33
    assert q["stage_pressure_ratio"] > 1
    assert q["stage_temperature_ratio"] < 1
    assert tr["work_to_gas_j_kg"] < 0
    assert q["stage_work"] == pytest.approx(-tr["U_m_s"]*(tr["Ctheta_out_m_s"]-tr["Ctheta_in_m_s"]))
    assert q["stage_pressure_ratio"] == pytest.approx((1150/(1150-q["stage_work"]/(cp*.86)))**(1.33/.33))
    assert q["isentropic_efficiency"] == pytest.approx(.86)
    assert any("turbine" in w for w in r["warnings"])
    del v["profileLossCoefficient"]
    with pytest.raises(ml.MissingInput, match="profileLossCoefficient"):
        ml.analyze(rows, v, 44000, "turbine")


def test_speed_similarity():
    for fraction in (.45, .60, .80):
        v = {**guide_values(), "axialVelocity": 135*fraction}
        off = ml.analyze(guide_rows(), v, 44000*fraction)
        full = ml.analyze(guide_rows(), guide_values(), 44000)
        assert off["quantities"]["stage_work"] == pytest.approx(full["quantities"]["stage_work"]*fraction**2)
        assert off["quantities"]["flow_coefficient"] == pytest.approx(full["quantities"]["flow_coefficient"])


def test_missing_input_and_bad_unit_return_status():
    sim = simulation()
    del sim.inputs["gamma"]
    assert ml.run(sim, [observable("stage_pressure_ratio")], None, cases())["status"] == "unavailable"
    sim = simulation()
    sim.inputs["gamma"].unit = "Pa"
    result = ml.run(sim, [], None, cases())
    assert result["status"] == "failed"
    assert "unit" in result["error"]


def test_invalid_handedness():
    row = replace(guide_rows()[0], metal_in_deg=67.3, metal_out_deg=53.3)
    with pytest.raises((ml.MissingInput, ValueError)):
        ml.analyze([row], guide_values(), 44000, "turbine")


def test_adapter_loss_uncertainty_and_case_override(placed, monkeypatch):
    # Isolate adapter/uncertainty behavior using a row already measured from OCP above.
    monkeypatch.setattr(ml, "measure_row", lambda *args, **kwargs: (placed[1], placed[2]))
    sim = simulation(overrides={"profileLossMultiplier": {"value": 1, "unit": "1", "provenance": "inferred",
                                                          "rationale": "uncertain loss correlation", "uncertainty": .2}})
    del sim.inputs["isentropicEfficiency"]
    obs = [observable("stage_pressure_ratio"), observable("profile_loss_R1"), observable("does_not_exist"),
           observable("stage_temperature_ratio", case="missing")]
    result = ml.run(sim, obs, placed[0], cases(massFlowKgs=2.30))
    assert result["status"] == "ok", result
    rr = result["observables"]
    assert rr["stage_pressure_ratio"]["u_input"] > 0
    assert rr["profile_loss_R1"]["u_input"] == pytest.approx(.2*rr["profile_loss_R1"]["value"], rel=1e-6)
    assert rr["does_not_exist"]["status"] == "unavailable"
    assert "value" not in rr["does_not_exist"]
    assert rr["stage_temperature_ratio"]["status"] == "unavailable"
    assert result["cases"]["design"]["rows"]["R1"]["Cx_m_s"] == pytest.approx(135, rel=.01)
    assert result["inputs_used"]["input_provenance"]["profileLossMultiplier"]["uncertainty"] == .2


def test_adapter_unsupported_geometry_and_dependency(placed, monkeypatch):
    def missing(*args, **kwargs):
        raise ml.MissingInput("no isolated blades")
    monkeypatch.setattr(ml, "measure_row", missing)
    assert ml.run(simulation(), [observable("stage_pressure_ratio")], placed[0], cases())["status"] == "unavailable"
    def dependency(*args, **kwargs):
        raise ImportError("OCP")
    monkeypatch.setattr(ml, "measure_row", dependency)
    result = ml.run(simulation(), [observable("stage_pressure_ratio")], placed[0], cases())
    assert result["status"] == "unavailable"
    assert result["observables"] == {}


def test_unit_conversion(placed, monkeypatch):
    monkeypatch.setattr(ml, "measure_row", lambda *args, **kwargs: (placed[1], placed[2]))
    sim = simulation()
    sim.inputs["inletTotalPressure"].value = 1.013
    sim.inputs["inletTotalPressure"].unit = "bar"
    point = OperatingCase.model_validate({"id": "design", "values": {"speedRpm": 44000*math.pi/30},
                                         "units": {"speedRpm": "rad/s"}})
    r = ml.run(sim, [observable("stage_pressure_ratio")], placed[0], {"design": point})
    assert r["status"] == "ok", r
    assert r["observables"]["stage_pressure_ratio"]["value"] == pytest.approx(1.525, rel=.01)


def test_stator_geometry_with_opposite_endpoint_signs():
    reference = guide_rows()[1]
    geom = synthetic_row(reference, with_hub=False, clock=3.14)
    row, _ = ml.measure_row(geom, "S1", "stator", radial_samples=9)
    assert row.metal_in_deg == pytest.approx(43.5, abs=.5)
    assert row.metal_out_deg == pytest.approx(-11, abs=.5)
    assert row.chord_m == pytest.approx(.015, rel=.01)
    assert row.solidity == pytest.approx(reference.solidity, rel=.01)
    assert row.blade_count == 41


if __name__ == "__main__":
    from pathlib import Path

    guide = {}
    for stage in (1, 2):
        res = ml.analyze(guide_rows(stage), guide_values(stage), 44000)
        guide[str(stage)] = res
        print(f"Guide stage {stage}:", json.dumps(res["quantities"], sort_keys=True))
        print("Rotor triangle:", json.dumps(res["rows"][f"R{stage}"], sort_keys=True))
    geom = synthetic_row(guide_rows()[0])
    result = ml.run(simulation(), [observable("stage_pressure_ratio"), observable("isentropic_efficiency")], geom, cases())
    assert result["status"] == "ok", result
    measured = result["inputs_used"]["rows"]["R1"]
    row = ml.Row(**{k: measured[k] for k in ml.Row.__dataclass_fields__})
    print("Synthetic placed row:", json.dumps(row.report(), sort_keys=True))
    print("Adapter observables:", json.dumps(result["observables"], sort_keys=True))
    print("Synthetic quantities:", json.dumps(result["cases"]["design"]["quantities"], sort_keys=True))
    Path(__file__).with_name("verification.json").write_text(json.dumps({"guide": guide, "placed": result}, indent=2, allow_nan=False)+"\n")
