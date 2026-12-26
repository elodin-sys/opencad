"""Acceptance and adapter-contract checks using real opencad schemas."""
import builtins
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.schemas import ObservableSpec, OperatingCase, Simulation
from opencad.sim.reduced import cycle

GUIDE = '354688a:designs/axjet-c2/sources/axjet_design_and_implementation_guide.md'
STATIONS = {
    '0': (288.2, 1.013e5, None), '2': (288.2, 1.013e5, 2.30),
    '2.5': (331.7, 1.545e5, 2.30), '3': (381.3, 2.361e5, 2.30),
    '3.1': (381.3, 2.35e5, 2.30), '4': (1150., 2.243e5, 2.350),
    '4.5': (1150., 2.18e5, 2.350), '5': (1070., 1.594e5, 2.350),
    '9': (1070., 1.594e5, 2.350),
}


def example(uncertainty=0.01):
    # Independently reduce the two stage Euler-work calculations in Appendix A to one compressor.
    omega = 2*math.pi*44000/60
    d1 = .62*(omega*.090*.64)**2/1005.
    d2 = .56*(omega*.090*.72)**2/1005.
    opr = (1+.85*d1/288.15)**3.5 * (1+.86*d2/(288.15+d1))**3.5
    eta = (opr**(2/7)-1)*288.15/(d1+d2)
    values = {'ambientPressurePa': 101325., 'ambientTemperatureK': 288.15, 'designMassFlow': 2.30,
                  'compressorPressureRatio': opr, 'compressorIsentropicEfficiency': eta,
                  'combustorPressureLoss': .05, 'combustorEfficiency': .97, 'fuelLowerHeatingValue': 43.1e6,
                  'turbineIsentropicEfficiency': .86, 'nozzleVelocityCoefficient': .97, 'mechanicalEfficiency': .99,
                  'designTurbineInletTemperature': 1150.}
    inputs = {k: {'value': v, 'unit': cycle.INPUT_UNITS[k], 'provenance': 'stated', 'source': GUIDE}
              for k,v in values.items()}
    for key in ('compressorPressureRatio', 'compressorIsentropicEfficiency'):
        inputs[key].update(provenance='derived', formula='Guide Appendix A Euler stage work, stage PR and overall isentropic efficiency')
    inputs['compressorIsentropicEfficiency']['uncertainty'] = uncertainty
    sim = Simulation.model_validate({'id': 'cycle', 'physics': 'reduced', 'solver': 'reduced:cycle', 'inputs': inputs,
                                         'cases': ['design','idle','overspeed']})
    cases = {name: OperatingCase.model_validate({'id': name, 'values': {'speedRpm': speed}, 'units': {'speedRpm':'rpm'}, 'source': GUIDE})
             for name,speed in [('design',44000.),('idle',19800.),('overspeed',48400.)]}
    obs = [ObservableSpec.model_validate({'id': f'{case}_{quantity}', 'quantity': quantity, 'unit': unit, 'case': case, 'simulation': 'cycle'})
           for case in cases for quantity,unit in cycle.QUANTITY_UNITS.items()]
    return sim, obs, SimpleNamespace(), cases


@pytest.fixture(scope='module')
def solved():
    args = example()
    result = cycle.run(*args)
    assert result['status'] == 'ok', result
    return args, result


@pytest.mark.parametrize('station', STATIONS)
def test_guide_station_table(solved, station):
    _, result = solved
    row = result['design']['stations'][station]
    t, p, mass = STATIONS[station]
    assert abs(row['t0_k']/t-1) <= .01
    assert abs(row['p0_pa']/p-1) <= .01
    if mass is not None:
        assert abs(row['mass_flow_kg_s']/mass-1) <= .01


def test_guide_design_performance(solved):
    _, result = solved
    row = result['design']
    assert abs(row['thrust']/1169.-1) <= .02
    assert abs(row['sfc']/.155-1) <= .02
    assert row['mass_flow'] == pytest.approx(2.3, rel=1e-9)
    assert row['turbine_inlet_temperature'] == pytest.approx(1150., abs=1e-6)
    assert row['exhaust_temperature'] <= 1100.


def test_balances_and_off_design(solved):
    _, result = solved
    for row in result['cases'].values():
        assert abs(row['shaft_residual_w']) < .001
        assert row['nozzle_area_m2'] == pytest.approx(result['design']['nozzle_area_m2'], abs=1e-8)
        assert np.isfinite(row['thrust']) and row['thrust'] > 0
        assert row['sfc'] == pytest.approx(row['fuel_flow']*3600/row['thrust'])
        assert row['stations']['9']['mass_flow_kg_s'] == pytest.approx(row['mass_flow']+row['fuel_flow'])
    assert result['solver']['compressor_map'] == 'FanMap'
    assert result['solver']['turbine_map'] == 'LPT2269'
    idle = result['cases']['idle']
    assert idle['operating_inputs']['speedRpm'] == 19800
    assert idle['thrust'] < result['design']['thrust'] < result['cases']['overspeed']['thrust']
    assert idle['map_extrapolation']  # Explicitly do not call this an in-map prediction.
    assert result['cases']['overspeed']['operating_inputs']['speedRpm'] == 48400
    assert result['cases']['overspeed']['turbine_inlet_temperature'] > 1200  # Reported limit exceedance.


def test_independent_energy_equations(solved):
    args, result = solved
    v = {k: x.value for k,x in args[0].inputs.items()}
    row = result['design']
    t3 = v['ambientTemperatureK']*(1+(v['compressorPressureRatio']**(2/7)-1)/v['compressorIsentropicEfficiency'])
    assert row['station_t0_3'] == pytest.approx(t3, abs=.02)
    far = (1150*(1150-298)-1005*(t3-298))/(v['combustorEfficiency']*v['fuelLowerHeatingValue']-1150*(1150-298))
    assert row['fuel_flow']/row['mass_flow'] == pytest.approx(far, rel=2e-5)
    compressor_power = row['mass_flow']*1005*(row['station_t0_3']-row['station_t0_2'])
    turbine_power = (row['mass_flow']+row['fuel_flow'])*1150*(row['station_t0_4']-row['station_t0_5'])
    assert compressor_power == pytest.approx(.99*turbine_power, abs=1e-3)


def test_efficiency_uncertainty_reaches_thrust(solved):
    args, result = solved
    for name in args[3]:
        ob = result['observables'][name+'_thrust']
        assert ob['u_input'] > 0
        assert ob['u_input'] == pytest.approx(abs(ob['u_input_contributions']['compressorIsentropicEfficiency']))
    # Independent analytic design derivative, using the guide's gas model with consistent R.
    v = {k:x.value for k,x in args[0].inputs.items()}
    def thrust(eta):
        t3 = v['ambientTemperatureK']*(1+(v['compressorPressureRatio']**(2/7)-1)/eta)
        far = (1150*(1150-298)-1005*(t3-298))/(.97*43.1e6-1150*(1150-298))
        dh = 1005*(t3-v['ambientTemperatureK'])/(.99*(1+far))
        p5 = 101325*v['compressorPressureRatio']*.95*((1150-dh/(1150*.86))/1150)**(1.33/.33)
        t5 = 1150-dh/1150
        velocity = .97*math.sqrt(2*1150*t5*(1-(101325/p5)**(.33/1.33)))
        return 2.3*(1+far)*velocity
    eta = v['compressorIsentropicEfficiency']
    expected_u = abs((thrust(eta+1e-5)-thrust(eta-1e-5))/(2e-5)*.01)
    assert result['observables']['design_thrust']['u_input'] == pytest.approx(expected_u, rel=.02)


def test_missing_dependency(monkeypatch):
    args = example(0)
    original = builtins.__import__
    def blocked(name, *a, **kw):
        if name == 'pycycle.api':
            raise ModuleNotFoundError('pycycle intentionally absent')
        return original(name, *a, **kw)
    monkeypatch.setattr(builtins, '__import__', blocked)
    result = cycle.run(*args)
    assert result['status'] == 'unavailable'
    assert result['observables'] == {}
    assert 'pyCycle' in result['reason']


@pytest.mark.parametrize('problem', ['missing','both_targets','no_target','invalid_eta','bad_unit','missing_case_speed','unknown_quantity'])
def test_unavailable_inputs(problem):
    sim, obs, geom, cases = example(0)
    if problem == 'missing': del sim.inputs['fuelLowerHeatingValue']
    if problem == 'both_targets': sim.inputs['designThrust'] = sim.inputs['designTurbineInletTemperature'].model_copy(update={'value':1169.,'unit':'N'})
    if problem == 'no_target': del sim.inputs['designTurbineInletTemperature']
    if problem == 'invalid_eta': sim.inputs['compressorIsentropicEfficiency'].value = 1.1
    if problem == 'bad_unit': sim.inputs['designMassFlow'].unit = 'm'
    if problem == 'missing_case_speed': cases['idle'].values = {}
    if problem == 'unknown_quantity': obs[0].quantity = 'not_a_quantity'
    result = cycle.run(sim,obs,geom,cases)
    assert result['status'] == 'unavailable'
    assert not result['observables']


def test_failed_solver(monkeypatch):
    def fail(*a,**kw): raise RuntimeError('deliberate convergence failure')
    monkeypatch.setattr(cycle,'_solve',fail)
    result = cycle.run(*example(0))
    assert result['status'] == 'failed'
    assert 'deliberate convergence failure' in result['error']
    assert result['observables'] == {}


def test_thrust_design_target_and_units():
    sim, obs, geom, cases = example(0)
    target = sim.inputs.pop('designTurbineInletTemperature')
    sim.inputs['designThrust'] = target.model_copy(update={'value': 1.169, 'unit':'kN'})
    obs = [o for o in obs if o.case == 'design']
    obs[0].unit = 'kN'
    sim.inputs['ambientPressurePa'].value /= 1000
    sim.inputs['ambientPressurePa'].unit = 'kPa'
    result = cycle.run(sim,obs,geom,cases)
    assert result['status'] == 'ok', result
    assert result['observables']['design_thrust']['value'] == pytest.approx(1.169, rel=1e-8)
    assert result['design']['turbine_inlet_temperature'] == pytest.approx(1150., rel=.01)


def test_case_ambient_overrides_and_no_case():
    sim, obs, geom, cases = example(0)
    cases['weather'] = OperatingCase.model_validate({'id': 'weather', 'values': {'speedRpm':44000., 'ambientPressurePa':90., 'ambientTemperatureK':300.},
                                                         'units': {'ambientPressurePa':'kPa','ambientTemperatureK':'K','speedRpm':'rpm'}})
    obs = [ObservableSpec.model_validate({'id': k,'quantity': 'thrust','unit': 'N','case': case}) for k,case in [('base',None),('weather','weather')]]
    result = cycle.run(sim,obs,geom,cases)
    assert result['status'] == 'ok', result
    assert result['cases']['weather']['station_p0_0'] == pytest.approx(90000., abs=1e-6)
    assert result['cases']['weather']['station_t0_0'] == pytest.approx(300., abs=1e-6)
    assert result['observables']['weather']['value'] != pytest.approx(result['observables']['base']['value'])


def test_thermo_table_resolution(solved):
    args, result = solved
    v = {k:x.value for k,x in args[0].inputs.items()}
    refined = cycle._solve(v,{},refinement=2)['design']
    for q in cycle.QUANTITY_UNITS:
        assert abs(refined[q]/result['design'][q]-1) < 2e-4




def test_multiple_uncertainties_add_in_quadrature():
    sim, obs, geom, cases = example(0)
    sim.inputs['nozzleVelocityCoefficient'].uncertainty = .005
    sim.inputs['designMassFlow'].uncertainty = .02
    obs = [o for o in obs if o.id == 'design_thrust']
    result = cycle.run(sim,obs,geom,cases)
    assert result['status'] == 'ok', result
    row = result['observables']['design_thrust']
    expected = row['value']*math.hypot(.005/.97, .02/2.3)
    assert row['u_input'] == pytest.approx(expected, rel=1e-5)


def test_unextended_stock_map_idle_is_not_claimed_valid():
    sim, _, _, _ = example(0)
    v = {k:x.value for k,x in sim.inputs.items()}
    with pytest.raises(Exception, match='failed to converge|inf.*NaN|outside'):
        cycle._solve(v,{'idle': {'speedRpm':19800.}},capacity_extension=False)


if __name__ == '__main__':
    result = cycle.run(*example())
    print(json.dumps(result,indent=2,allow_nan=False))


def _speedlines():
    """Plausible two-stage speedlines (not data): pressure ratio rising as flow falls from choke toward stall."""
    out = []
    for pct, (w_choke, pr0, pr1) in {60: (1.30, 1.25, 1.42), 80: (1.80, 1.45, 1.80), 100: (2.40, 1.80, 2.45)}.items():
        for frac in np.linspace(0, 1, 6):
            out.append({'speed_pct': pct, 'status': 'ok', 'mass_flow': w_choke * (1 - .12 * frac ** 1.5),
                        'total_pressure_ratio': pr0 + (pr1 - pr0) * frac, 'isentropic_efficiency': .80 + .06 * math.sin(math.pi * frac * .8)})
    return out


def test_a_computed_compressor_map_replaces_the_scaled_fan_map_at_unit_scalars(tmp_path):
    amap = cycle.map_from_speedlines(_speedlines(), design_flow=2.30)
    assert amap['RlineMap'][0] == 1. and amap['PRmap'][2][0] == pytest.approx(2.45)  # R 1: the stall side, as in pyCycle's maps
    assert amap['design']['mass_flow'] == pytest.approx(2.30)
    path = tmp_path / 'map.json'
    path.write_text(json.dumps(amap))
    sim, obs, geom, cases = example(uncertainty=0.)
    cases.pop('idle')  # 45 % speed lies below the computed map's slowest speedline (60 %)
    obs = [o for o in obs if o.case != 'idle']
    des = amap['design']
    for key, value in (('compressorPressureRatio', des['pressure_ratio']), ('compressorIsentropicEfficiency', des['efficiency']),
                       ('designMassFlow', des['mass_flow'])):
        sim.inputs[key] = sim.inputs[key].model_copy(update={'value': value})
    sim = sim.model_copy(update={'settings': {'compressor_map': str(path)}})
    result = cycle.run(sim, obs, geom, cases)
    assert result['status'] == 'ok', result
    assert result['solver']['compressor_map'] == str(path)
    for key in ('comp.s_PR', 'comp.s_Wc', 'comp.s_eff'):
        assert result['map_scalars'][key] == pytest.approx(1., abs=1e-6)
    assert result['design']['compressor_pressure_ratio'] == pytest.approx(des['pressure_ratio'], rel=1e-6)
    assert result['cases']['overspeed']['map_coordinates']['comp.map.NcMap'] == pytest.approx(1.1, rel=1e-3)


def test_cycle_accepts_only_a_passing_hash_bound_map(tmp_path):
    amap = cycle.map_from_speedlines(_speedlines(), design_flow=2.30)
    path = tmp_path / 'compressor-map.json'
    path.write_text(json.dumps({'decision': 'HOLD', 'map_hash': 'bound-map', 'cycle_map': amap}))
    sim, obs, geom, cases = example(uncertainty=0.)
    sim = sim.model_copy(update={'settings': {'compressor_map': str(path)}})
    held = cycle.run(sim, obs, geom, cases)
    assert held['status'] == 'unavailable' and 'decision is HOLD' in held['reason']

    path.write_text(json.dumps({'decision': 'PASS', 'map_hash': 'bound-map', 'cycle_map': amap}))
    cases.pop('idle')
    obs = [o for o in obs if o.case != 'idle']
    for key, value in (
        ('compressorPressureRatio', amap['design']['pressure_ratio']),
        ('compressorIsentropicEfficiency', amap['design']['efficiency']),
        ('designMassFlow', amap['design']['mass_flow']),
    ):
        sim.inputs[key] = sim.inputs[key].model_copy(update={'value': value})
    passed = cycle.run(sim, obs, geom, cases)
    assert passed['status'] == 'ok'
    assert passed['solver']['compressor_map_hash'] == 'bound-map'


# ------------------------------------------------------------------------------------------ built turbine and nozzle
TURBINE_POINTS = [  # mass flow kg/s, total temperature ratio, total-to-total efficiency at one inlet state and speed
    {"mass_flow": 2.239, "temperature_ratio": 0.9442, "isentropic_efficiency": 0.9133},
    {"mass_flow": 2.3004, "temperature_ratio": 0.9364, "isentropic_efficiency": 0.9135},
    {"mass_flow": 2.401, "temperature_ratio": 0.9192, "isentropic_efficiency": 0.9111},
]
LINES = {  # speed %: (mass flow, pressure ratio, efficiency) from choke towards stall
    100: [(2.394, 1.748, 0.76), (2.386, 2.043, 0.835), (2.379, 2.132, 0.846), (2.367, 2.221, 0.849), (2.32, 2.352, 0.84), (2.235, 2.372, 0.82)],
    85: [(1.947, 1.436, 0.72), (1.919, 1.599, 0.80), (1.825, 1.736, 0.81)],
}


def built(tmp_path, diameter_mm=136.0, burner=0.08, speeds=(44000.0,), **extra):
    points = [{"speed_pct": n, "status": "ok", "mass_flow": m, "total_pressure_ratio": pr, "isentropic_efficiency": e}
              for n, rows in LINES.items() for m, pr, e in rows]
    (tmp_path / "comp.json").write_text(json.dumps(cycle.map_from_speedlines(points, 2.383)))
    turbine = cycle.turbine_map_from_points(TURBINE_POINTS, inlet_pressure=198337.0, inlet_temperature=1150.0, speed_rpm=44000.0, reference=1)
    (tmp_path / "turb.json").write_text(json.dumps(turbine))
    sim, _, geom, _ = example(None)
    sim.settings.update(compressor_map=str(tmp_path / "comp.json"), turbine_map=str(tmp_path / "turb.json"))
    values = {"designMassFlow": 2.383, "compressorPressureRatio": 2.1326, "compressorIsentropicEfficiency": 0.8454,
              "combustorPressureLoss": burner, "turbineIsentropicEfficiency": 0.9135, "nozzleVelocityCoefficient": 0.985}
    for key, value in values.items():
        sim.inputs[key].value = value
    given = {"nozzleDiameter": (diameter_mm, "mm"), "nozzleDischargeCoefficient": (0.97, "1"), "bufferBleedFraction": (0.02, "1"),
             "exhaustPressureLoss": (0.028, "1"), **extra}
    template = sim.inputs["combustorPressureLoss"]
    for key, item in given.items():
        if item is not None:
            sim.inputs[key] = template.model_copy(update={"value": item[0], "unit": item[1]})
    cases = {f"n{n:.0f}": OperatingCase.model_validate({"id": f"n{n:.0f}", "values": {"speedRpm": n}, "units": {"speedRpm": "rpm"}, "source": GUIDE})
             for n in speeds}
    wanted = {"turbine_inlet_temperature": "K", "thrust": "N", "stall_margin": "1", "mass_flow": "kg/s", "fuel_flow": "kg/s"}
    obs = [ObservableSpec.model_validate({"id": f"{c}_{q}", "quantity": q, "unit": u, "case": c, "simulation": "cycle"}) for c in cases for q, u in wanted.items()]
    return cycle.run(sim, obs, geom, cases)


def test_the_turbine_characteristic_passes_through_its_points():
    d = cycle.turbine_map_from_points(TURBINE_POINTS, inlet_pressure=198337.0, inlet_temperature=1150.0, speed_rpm=44000.0, reference=1)
    e, c = 0.33 / 1.33, d["critical_ratio"]
    for p in TURBINE_POINTS:
        ratio = (1 - (1 - p["temperature_ratio"]) / p["isentropic_efficiency"]) ** (1 / e)
        flow = d["choke_flow_function"] * math.sqrt(1 - ((ratio - c) / (1 - c)) ** 2) * 198337.0 / math.sqrt(1150.0)
        assert flow == pytest.approx(p["mass_flow"], rel=3e-3)
        nu = math.sqrt((1 - d["reference_ratio"] ** e) / (1 - ratio**e))
        assert d["efficiency"] * (1 - d["efficiency_fall"] * (nu - 1) ** 2) == pytest.approx(p["isentropic_efficiency"], abs=1e-3)


def test_built_hardware_sets_the_operating_point(tmp_path):
    r = built(tmp_path)
    assert r["status"] == "ok", r
    row, b = r["design"], 0.02
    # power, checked with the deck's constant gas properties outside pyCycle
    m, f = row["mass_flow"], row["fuel_flow"]
    gas = m * (1 - b) + f
    assert 0.99 * gas * 1150 * (row["turbine_inlet_temperature"] - row["exhaust_temperature"]) == pytest.approx(m * 1005 * (row["station_t0_3"] - 288.15), rel=1e-4)
    # the turbine passes this flow at this inlet by its own characteristic, not by a scale factor
    d = json.loads((tmp_path / "turb.json").read_text())
    c, ratio = d["critical_ratio"], 1 / row["turbine_pressure_ratio"]
    flow = d["choke_flow_function"] * math.sqrt(1 - ((ratio - c) / (1 - c)) ** 2) * row["station_p0_4"] / math.sqrt(row["turbine_inlet_temperature"])
    assert flow == pytest.approx(gas, rel=2e-3)
    assert row["nozzle_area_m2"] == pytest.approx(math.pi / 4 * 0.136**2 * 0.97, rel=1e-6)
    assert row["station_p0_9"] == pytest.approx(row["station_p0_5"] * (1 - 0.028), rel=1e-6)
    assert r["solver"]["turbine_map"].endswith("turb.json") and r["solver"]["turbine_capacity_extension"] is None


def test_a_smaller_built_nozzle_runs_hotter_and_nearer_stall(tmp_path):
    rows = [built(tmp_path, diameter_mm=d)["observables"] for d in (133.0, 136.0, 140.0)]
    hot, mid, cool = ([o[f"n44000_{q}"]["value"] for q in ("turbine_inlet_temperature", "stall_margin")] for o in rows)
    assert hot[0] > mid[0] + 50 > cool[0] + 100
    assert hot[1] < mid[1] < cool[1]
    # a sized cycle is given 1,150 K whatever the nozzle; the built one exceeds it on a nozzle that is too small
    assert hot[0] > 1150 > cool[0]


def test_stall_margin_is_measured_on_the_speed_line(tmp_path):
    r = built(tmp_path, diameter_mm=150.0, speeds=(44000.0, 37400.0))
    assert r["status"] == "ok", r
    for case, last in (("n44000", LINES[100][-1]), ("n37400", LINES[85][-1])):
        row = r["cases"][case]
        want = (last[1] / last[0]) / (row["compressor_pressure_ratio"] / row["mass_flow"]) - 1
        assert row["stall_margin"] == pytest.approx(want, abs=5e-3)


def test_no_operating_point_past_the_computed_map(tmp_path):
    r = built(tmp_path, diameter_mm=136.0, burner=0.12, speeds=(44000.0, 37400.0))
    assert r["status"] == "failed" and "no operating point" in str(r), r


@pytest.mark.parametrize("change", ["no diameter", "no map"])
def test_built_inputs_and_turbine_map_go_together(tmp_path, change):
    if change == "no diameter":
        assert built(tmp_path, nozzleDiameter=None)["status"] == "unavailable"
        return
    sim, obs, geom, cases = example()
    sim.inputs["nozzleDiameter"] = sim.inputs["combustorPressureLoss"].model_copy(update={"value": 136.0, "unit": "mm"})
    r = cycle.run(sim, obs, geom, cases)
    assert r["status"] == "unavailable" and "turbine_map" in str(r)
