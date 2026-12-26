"""Single-spool turbojet pyCycle reduced adapter (constant-property thermodynamics).

Its gas properties, 44000 rpm design speed and diagnostic station allocations come from the AXJET-220/2 design guide
(sections 3–7, Appendices A/B)."""
from __future__ import annotations

import itertools
import json
import math
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np

from opencad.sim import failed, observable, unavailable

DESIGN_SPEED = 44000.0

DOC = """`reduced:cycle` — single-spool turbojet, sea-level-static design at 44000 rpm; bodies []. Required sim.inputs
(all InputValue): ambientPressurePa (Pa), ambientTemperatureK (K), designMassFlow (kg/s), compressorPressureRatio (1),
compressorIsentropicEfficiency (1), combustorPressureLoss (fraction of compressor discharge pressure, 1),
combustorEfficiency (1), fuelLowerHeatingValue (J/kg), turbineIsentropicEfficiency (1), nozzleVelocityCoefficient (1),
mechanicalEfficiency (1), and exactly one of designTurbineInletTemperature (K) or designThrust (N). Cases require speedRpm
(rpm), with optional ambientPressurePa/ambientTemperatureK overrides; no case means design. Settings: thermo_refinement
(integer 1–4, table resolution). Quantities: thrust (N), sfc (kg/N/h), mass_flow (kg/s, inlet air),
turbine_inlet_temperature (K), compressor_pressure_ratio (1), exhaust_temperature (K, total T5), fuel_flow (kg/s),
station_t0_<n> (K), station_p0_<n> (Pa), n in 0,2,2.5,3,3.1,4,4.5,5,9. Native pyCycle components and built-in FanMap / LPT2269
maps are scaled at design; a design-normalized Stodola ellipse capacity extension is required for the unchoked turbine
(Cooke, 1985, doi:10.1115/1.3239778). This is an explicitly extended map deck, not an unmodified stock-map prediction.
Constant gas properties and diagnostic station allocations are fixed (the result's assumptions list them);
no coefficient is fitted to measurements. Independent standard input uncertainties propagate by local finite differences,
including re-sizing and map re-scaling at design; output units may be any compatible OpenMDAO unit.
settings.compressor_map: a JSON map (path, repository-relative) from `map_from_speedlines` over the machine's own computed
speedlines (an su2 stage passage at several speeds and back pressures) in place of the scaled FanMap; set
compressorPressureRatio, compressorIsentropicEfficiency and designMassFlow to its design point so its scalars stay 1 and the
off-design cases run on the computed compressor (whole-engine matching).
settings.turbine_map: a JSON turbine characteristic (`turbine_map_from_points` over the machine's own computed turbine points) in
absolute flow. It needs the input nozzleDiameter (length, the built exit) and takes nozzleDischargeCoefficient (1), bufferBleedFraction
(compressor air that leaves the cycle ahead of the burner, 1) and exhaustPressureLoss (turbine exit to nozzle, 1). Every case, the design
speed included, is then solved on the built hardware: nothing is rescaled to make the turbine or the nozzle fit, so turbine inlet
temperature is a result. The design inputs only start the solution. Adds the quantity stall_margin (1): pressure ratio over flow at the
compressor map's last point on the same speed line, against the operating point's."""

ASSUMPTIONS = [
    "Steady, sea-level-static single spool; ambient pressure and temperature may vary; no ram thrust, bleed or cooling.",
    "pyCycle 4.4.0 native Inlet, Compressor, Combustor, Turbine, CV Nozzle, Shaft and Performance elements solve the deck.",
    "Guide Appendix A: cold cp=1005 J/kg/K, gamma=1.4; hot cp=1150 J/kg/K, gamma=1.33; h=cp*(T-298 K).",
    "R=cp*(gamma-1)/gamma enforces consistent ideal-gas properties; the guide rounds both gas constants to 287 J/kg/K.",
    "The combustor receives eta_b*LHV as fuel enthalpy; all fuel mass enters the hot stream, including combustion losses.",
    "One compressor represents both stages. Station 2.5 uses the stated 43.7:50.0 work split and 1.525:1.528 log-pressure split.",
    "Station 3.1 assigns 0.5% diffuser loss inside the total burner loss; station 4.5 assigns 3% NGV loss inside turbine loss.",
    "Intermediate stations are diagnostic allocations, not independently solved blade rows; allocations stay fixed off-design.",
    "FanMap is a generic axial low-pressure compressor surrogate; LPT2269 is a generic turbine surrogate, not engine rig data.",
    "Stock maps are scaled once at design using pyCycle's native pressure-rise, corrected-flow, speed and efficiency scalars.",
    "Turbine flow capacity additionally scales by sqrt((1-PR^-2)/(1-PR_design^-2)), the Stodola ellipse approximation.",
    "Stodola's multistage approximation is unvalidated for this single stage; stock-map-only idle convergence was not achieved.",
    "Map extrapolation is allowed and reported; convergence does not establish stall margin, thermal feasibility or hardware validity.",
    "Off-design speed is prescribed; FAR solves shaft power and airflow solves the design nozzle effective area.",
    "Nozzle Cv multiplies momentum thrust; pyCycle's ideal throat area is held fixed, with geometric area estimated as area/Cv.",
    "Independent InputValue uncertainties use first-order propagation, re-sizing the uncertain design; no model-form uncertainty is implied.",
]

INPUT_UNITS = {
    'ambientPressurePa': 'Pa', 'ambientTemperatureK': 'K', 'designMassFlow': 'kg/s',
    'compressorPressureRatio': '1', 'compressorIsentropicEfficiency': '1', 'combustorPressureLoss': '1',
    'combustorEfficiency': '1', 'fuelLowerHeatingValue': 'J/kg', 'turbineIsentropicEfficiency': '1',
    'nozzleVelocityCoefficient': '1', 'mechanicalEfficiency': '1',
    'designTurbineInletTemperature': 'K', 'designThrust': 'N',
}
BUILT_INPUT_UNITS = {'nozzleDiameter': 'm', 'nozzleDischargeCoefficient': '1', 'bufferBleedFraction': '1', 'exhaustPressureLoss': '1'}
BUILT_ASSUMPTIONS = [
    "Built hardware: every case, the design speed included, runs on the turbine's computed characteristic in absolute flow and the stated nozzle.",
    "The design inputs only start the built-hardware solution.",
    "The turbine characteristic is an ellipse law through the computed points; its efficiency falls with the square of the change in velocity ratio.",
    "Burner and exhaust losses are constant fractions at every speed; the buffer bleed leaves the cycle ahead of the burner.",
    "stall_margin is measured to the last computed point of the compressor map's speed line, which is stall only where stall was computed.",
]
QUANTITY_UNITS = {"thrust": 'N', "sfc": 'kg/N/h', "mass_flow": 'kg/s', "turbine_inlet_temperature": 'K',
                      "compressor_pressure_ratio": '1', "exhaust_temperature": 'K', "fuel_flow": 'kg/s'}
for _station in ('0', '2', '2.5', '3', '3.1', '4', '4.5', '5', '9'):
    QUANTITY_UNITS[f'station_t0_{_station}'] = 'K'
    QUANTITY_UNITS[f'station_p0_{_station}'] = 'Pa'
MAP_QUANTITY_UNITS = {**QUANTITY_UNITS, 'stall_margin': '1'}  # stall_margin exists only on a computed compressor map

@lru_cache(maxsize=4)
def _gas_table(cp, gamma, refinement=1):
    """Analytical ideal-gas data, not a regression against station measurements."""
    far = np.array([0., .1])
    pressure = np.geomspace(5000., 2e6, 401 * refinement)
    temperature = np.linspace(100., 2500., 481 * refinement)
    _f, p, t = np.meshgrid(far, pressure, temperature, indexing='ij')
    gas_r = cp * (gamma - 1) / gamma
    one = np.ones_like(t)
    return {"FAR": far, "P": pressure, "T": temperature, "h": cp*(t-298.),
                "S": cp*np.log(t/298.)-gas_r*np.log(p/101325.),
                "gamma": gamma*one, "Cp": cp*one, "Cv": (cp-gas_r)*one,
                "rho": p/(gas_r*t), "R": gas_r*one}


def _dependencies():
    import openmdao.api as om
    import pycycle.api as pyc
    _numpy_scalar_fix()
    return om, pyc


_BROKEN = "W_other_out[self.idx_compo] += W_other_mix"


def _numpy_scalar_fix() -> None:
    """pyCycle 4.4.0's tabular ThermoAdd adds a one-element array into a scalar slot, which numpy 2.5 rejects ("setting an
    array element with a sequence"); recompile that method with the element taken out, only while pyCycle still has the line."""
    import inspect
    import textwrap

    from pycycle.thermo.tabular import thermo_add

    method = thermo_add.ThermoAdd.compute
    if getattr(method, "_opencad_fixed", False):
        return
    try:
        src = textwrap.dedent(inspect.getsource(method))
    except (OSError, TypeError):
        return
    if _BROKEN not in src:
        return
    ns: dict[str, Any] = {}
    exec(compile(src.replace(_BROKEN, "W_other_out[self.idx_compo] += np.asarray(W_other_mix).reshape(-1)[0]"),  # noqa: S102
                 thermo_add.__file__, "exec"), thermo_add.__dict__, ns)
    ns["compute"]._opencad_fixed = True
    thermo_add.ThermoAdd.compute = ns["compute"]


R_GRID = [1.0 + 0.1 * k for k in range(11)]


def map_from_speedlines(points: list[dict], design_flow: float) -> dict:
    """A compressor map, JSON-ready, from converged speedline points ({speed_pct, status, mass_flow, total_pressure_ratio,
    isentropic_efficiency}, corrected to the standard inlet): per speed, the R-line runs, as in pyCycle's maps, from 1 at its
    highest pressure ratio (the last converged point toward stall, the map's stall line) to 2 at its lowest (choke), linear in
    pressure ratio. The design point is where the design-speed line passes design_flow, or its best efficiency when it does
    not."""
    by_speed: dict[float, list[dict]] = {}
    for p in points:
        if p.get('status') == 'ok' and p.get('mass_flow'):
            by_speed.setdefault(p['speed_pct'] / 100., []).append(p)
    speeds = sorted(by_speed)
    if len(speeds) < 2 or 1. not in speeds:
        raise ValueError('a map needs the design speedline and at least one other')
    grids = {key: [] for key in ('mass_flow', 'total_pressure_ratio', 'isentropic_efficiency')}
    for nc in speeds:
        pts = sorted(by_speed[nc], key=lambda p: -p['total_pressure_ratio'])
        pr = np.array([p['total_pressure_ratio'] for p in pts])
        r = 1. + (pr[0] - pr) / max(pr[0] - pr[-1], 1e-9)
        for key, rows in grids.items():
            rows.append(np.interp(R_GRID, r, [p[key] for p in pts]).tolist())
    w, pr, eff = (np.array(grids[k][speeds.index(1.)]) for k in grids)
    r_des = float(np.interp(design_flow, w, R_GRID)) if w.min() <= design_flow <= w.max() and np.all(np.diff(w) >= 0) else \
        R_GRID[int(np.argmax(eff))]
    design = {'Nc': 1., 'R': r_des, 'mass_flow': float(np.interp(r_des, R_GRID, w)),
              'pressure_ratio': float(np.interp(r_des, R_GRID, pr)), 'efficiency': float(np.interp(r_des, R_GRID, eff))}
    return {'NcMap': speeds, 'RlineMap': R_GRID, 'WcMap': grids['mass_flow'], 'PRmap': grids['total_pressure_ratio'],
            'effMap': grids['isentropic_efficiency'], 'design': design}


def _map_data(d: dict) -> Any:
    """pyCycle MapData from map_from_speedlines' dict (alpha duplicated at 0 and 90 deg: the map has no variable geometry)."""
    from pycycle.maps.map_data import MapData

    m = MapData()
    des = d['design']
    m.alphaMap, m.NcMap, m.RlineMap = np.array([0., 90.]), np.array(d['NcMap'], float), np.array(d['RlineMap'], float)
    m.WcMap, m.PRmap, m.effMap = (np.array([d[k], d[k]], float) for k in ('WcMap', 'PRmap', 'effMap'))
    m.RlineStall, m.Npts = 1., 11
    m.units = {'NcMap': 'rpm', 'WcMap': 'kg/s'}
    m.defaults = {'alphaMap': 0., 'NcMap': des['Nc'], 'PR': des['pressure_ratio'], 'RlineMap': des['R']}
    m.param_data = [{'name': 'alphaMap', 'values': m.alphaMap, 'default': 0, 'units': None},
                    {'name': 'NcMap', 'values': m.NcMap, 'default': des['Nc'], 'units': 'rpm'},
                    {'name': 'RlineMap', 'values': m.RlineMap, 'default': des['R'], 'units': None}]
    m.output_data = [{'name': 'WcMap', 'values': m.WcMap, 'default': des['mass_flow'], 'units': 'kg/s'},
                     {'name': 'effMap', 'values': m.effMap, 'default': des['efficiency'], 'units': None},
                     {'name': 'PRmap', 'values': m.PRmap, 'default': des['pressure_ratio'], 'units': None}]
    return m


def turbine_map_from_points(points: list[dict], *, inlet_pressure: float, inlet_temperature: float, speed_rpm: float, reference: int) -> dict:
    """A turbine characteristic, JSON-ready, from computed points at one inlet state and speed ({mass_flow kg/s, temperature_ratio,
    isentropic_efficiency}, total to total, hot gas as this deck's): flow function against expansion by an ellipse law, efficiency
    against blade speed over spouting velocity. `reference` is the index of the point whose efficiency is the peak."""
    from scipy.optimize import least_squares

    e = (1.33 - 1.) / 1.33
    tr = np.array([p['temperature_ratio'] for p in points])
    eta = np.array([p['isentropic_efficiency'] for p in points])
    ratio = (1. - (1. - tr) / eta) ** (1. / e)
    ff = np.array([p['mass_flow'] for p in points]) * math.sqrt(inlet_temperature) / inlet_pressure
    if len(points) < 3:
        raise ValueError('a turbine characteristic needs at least three points')
    fit = least_squares(lambda x: x[0] * np.sqrt(np.clip(1. - ((ratio - x[1]) / (1. - x[1])) ** 2, 0., None)) / ff - 1.,
                        [ff.max() * 1.05, .55], x_scale=[ff.max(), .1])
    choke, critical = (float(x) for x in fit.x)
    if not (choke > 0 and 0. < critical < 1.) or np.max(np.abs(fit.fun)) > .01:
        raise ValueError(f'the ellipse law misses the turbine points by {100 * np.max(np.abs(fit.fun)):.1f} %')
    nu = 1. / np.sqrt(1. - ratio ** e)
    x = nu / nu[reference] - 1.
    fall = float(np.sum((1. - eta / eta[reference]) * x ** 2) / np.sum(x ** 4))
    return {'kind': 'turbine-ellipse', 'choke_flow_function': choke, 'critical_ratio': critical, 'efficiency': float(eta[reference]),
            'efficiency_fall': fall, 'reference_ratio': float(ratio[reference]), 'speed_rpm': float(speed_rpm),
            'inlet_temperature_k': float(inlet_temperature), 'points': points}


_TURBINE_SPEEDS = np.linspace(40., 130., 19)  # corrected speed, % of the reference
_TURBINE_RATIOS = np.concatenate([np.linspace(1.01, 1.5, 50), np.linspace(1.52, 2.2, 18)])


def _turbine_data(d: dict) -> Any:
    """pyCycle MapData in pyCycle's own turbine flow parameter, W sqrt(T)/P in lbm/s, degR and psi, so its scalars stay 1."""
    from pycycle.maps.map_data import MapData

    if d.get('kind') != 'turbine-ellipse':
        raise ValueError('turbine_map is not a turbine-ellipse characteristic')
    e, k, c = (1.33 - 1.) / 1.33, d['choke_flow_function'], d['critical_ratio']
    r = np.maximum(1. / _TURBINE_RATIOS, c)
    flow = k * np.sqrt(np.clip(1. - ((r - c) / (1. - c)) ** 2, 0., None))
    corrected = flow * 2.2046226 * math.sqrt(1.8) * 6894.757
    # past choking the flow is constant; a slight slope keeps the map's inverse, pressure ratio from flow, single valued
    corrected = corrected * (1. + 1e-4 * (_TURBINE_RATIOS - 1.))
    nu0 = 1. / math.sqrt(1. - d['reference_ratio'] ** e)
    nu = np.outer(_TURBINE_SPEEDS / 100., 1. / np.sqrt(1. - (1. / _TURBINE_RATIOS) ** e)) / nu0
    eff = np.clip(d['efficiency'] * (1. - d['efficiency_fall'] * (nu - 1.) ** 2), .05, 1.)
    wp = np.tile(corrected, (len(_TURBINE_SPEEDS), 1))
    m = MapData()
    m.alphaMap, m.NpMap, m.PRmap = np.array([0., 90.]), _TURBINE_SPEEDS, _TURBINE_RATIOS
    m.WpMap, m.effMap = np.array([wp, wp]), np.array([eff, eff])
    pr0 = 1. / d['reference_ratio']
    w0 = float(np.interp(pr0, _TURBINE_RATIOS, corrected))
    m.Npts = len(_TURBINE_RATIOS)
    m.opencad_reference_np = d['speed_rpm'] / math.sqrt(1.8 * d['inlet_temperature_k'])
    m.units = {'NpMap': 'rpm', 'WpMap': 'lbm/s'}
    m.defaults = {'alphaMap': 0., 'NpMap': 100., 'PRmap': pr0}
    m.param_data = [{'name': 'alphaMap', 'values': m.alphaMap, 'default': 0, 'units': None},
                    {'name': 'NpMap', 'values': m.NpMap, 'default': 100., 'units': 'rpm'},
                    {'name': 'PRmap', 'values': m.PRmap, 'default': pr0, 'units': None}]
    m.output_data = [{'name': 'WpMap', 'values': m.WpMap, 'default': w0, 'units': 'lbm/s'},
                     {'name': 'effMap', 'values': m.effMap, 'default': d['efficiency'], 'units': None}]
    return m


def _stall_margin(cmap: Any, speed: float, line: float) -> float:
    """(PR/W at the speed line's last point) over (PR/W at the operating point), less one."""
    def at(rline):
        col = [[np.interp(rline, cmap.RlineMap, row) for row in m[0]] for m in (cmap.PRmap, cmap.WcMap)]
        return np.interp(speed, cmap.NcMap, col[0]) / np.interp(speed, cmap.NcMap, col[1])
    return float(at(1.) / at(line) - 1.)


def _problem(v, design=True, refinement=1, capacity_extension=True, cmap=None, tmap=None):
    om, pyc = _dependencies()
    bleed, exhaust = v.get('bufferBleedFraction', 0.), v.get('exhaustPressureLoss', 0.)

    class Turbojet(pyc.Cycle):
        def setup(self):
            self.options['thermo_method'] = 'TABULAR'
            self.options['thermo_data'] = _gas_table(1005., 1.4, refinement)
            self.add_subsystem('ambient', pyc.FlowStart())
            self.add_subsystem('inlet', pyc.Inlet(statics=False))
            self.add_subsystem('comp', pyc.Compressor(statics=False, map_data=cmap or pyc.FanMap, map_extrap=True),
                               promotes_inputs=['Nmech'])
            if bleed:
                self.add_subsystem('buffer', pyc.BleedOut(statics=False, bleed_names=['cool']))
            self.add_subsystem('burner', pyc.Combustor(statics=False, fuel_type='FAR'))
            self.add_subsystem('turb', pyc.Turbine(statics=False, map_data=tmap or pyc.LPT2269, map_extrap=True),
                               promotes_inputs=['Nmech'])
            if exhaust:
                self.add_subsystem('duct', pyc.Duct(statics=False))
            self.add_subsystem('nozz', pyc.Nozzle(nozzType='CV', lossCoef='Cv'))
            self.add_subsystem('shaft', pyc.Shaft(num_ports=2), promotes_inputs=['Nmech'])
            self.add_subsystem('perf', pyc.Performance(num_nozzles=1, num_burners=1))
            chain = ['ambient', 'inlet', 'comp', *(['buffer'] if bleed else []), 'burner', 'turb', *(['duct'] if exhaust else []), 'nozz']
            for a, b in itertools.pairwise(chain):
                self.pyc_connect_flow(a+'.Fl_O', b+'.Fl_I', connect_stat=False)
            self.connect('comp.trq', 'shaft.trq_0')
            self.connect('turb.trq', 'shaft.trq_1')
            self.connect('ambient.Fl_O:tot:P', 'nozz.Ps_exhaust')
            self.connect('inlet.Fl_O:tot:P', 'perf.Pt2')
            self.connect('comp.Fl_O:tot:P', 'perf.Pt3')
            self.connect('burner.Wfuel', 'perf.Wfuel_0')
            self.connect('inlet.F_ram', 'perf.ram_drag')
            self.connect('nozz.Fg', 'perf.Fg_0')
            bal = self.add_subsystem('balance', om.BalanceComp())
            bal.add_balance('FAR', val=.022, lower=.0001, upper=.08,
                            eq_units=('K' if 'designTurbineInletTemperature' in v else 'N') if design else 'W',
                            rhs_val=0.)
            self.connect('balance.FAR', 'burner.Fl_I:FAR')
            if design:
                self.connect('burner.Fl_O:tot:T' if 'designTurbineInletTemperature' in v else 'perf.Fn',
                             'balance.lhs:FAR')
                bal.add_balance('turb_PR', val=1.41, lower=1.001, upper=10., eq_units='W', rhs_val=0.)
                self.connect('balance.turb_PR', 'turb.PR')
                self.connect('shaft.pwr_net', 'balance.lhs:turb_PR')
            else:
                if capacity_extension:
                    self.add_subsystem('capacity', om.ExecComp(
                        'scale = reference * ((1 - PR**(-2))/(1 - design_PR**(-2)))**0.5',
                        reference=1., PR=1.41, design_PR=1.41, scale=1.))
                    self.connect('turb.PR', 'capacity.PR')
                    self.connect('capacity.scale', 'turb.s_Wp')
                self.connect('shaft.pwr_net', 'balance.lhs:FAR')
                bal.add_balance('W', val=v['designMassFlow'], lower=.001, upper=50., units='kg/s', eq_units='m**2')
                self.connect('balance.W', 'ambient.W')
                self.connect('nozz.Throat:stat:area', 'balance.lhs:W')
            self.set_input_defaults('Nmech', DESIGN_SPEED, units='rpm')
            self.set_input_defaults('inlet.Fl_I:stat:V', 0., units='m/s')
            self.nonlinear_solver = om.NewtonSolver(solve_subsystems=True, maxiter=50, atol=1e-8, rtol=1e-10,
                                                    iprint=-1, err_on_non_converge=True)
            self.nonlinear_solver.linesearch = om.BoundsEnforceLS()
            self.linear_solver = om.DirectSolver()
            super().setup()
            # Cycle propagates its default data during super.setup; set hot-gas data before child setup.
            for name in ('burner', 'turb', *(['duct'] if exhaust else []), 'nozz'):
                getattr(self, name).options['thermo_data'] = _gas_table(1150., 1.33, refinement)

    p = om.Problem(model=Turbojet(design=design), reports=False)
    p.setup(check=False)
    p.set_solver_print(level=-1)
    p.set_val('ambient.P', v['ambientPressurePa'], units='Pa')
    p.set_val('ambient.T', v['ambientTemperatureK'], units='K')
    p.set_val('ambient.MN', 1e-6)
    p.set_val('inlet.Fl_I:stat:V', 0., units='m/s')
    p.set_val('inlet.ram_recovery', 1.)
    p.set_val('burner.dPqP', v['combustorPressureLoss'])
    p.set_val('burner.mix_fuel.mix:h', v['combustorEfficiency']*v['fuelLowerHeatingValue'], units='J/kg')
    p.set_val('nozz.Cv', v['nozzleVelocityCoefficient'])
    if bleed:
        p.set_val('buffer.cool:frac_W', bleed)
    if exhaust:
        p.set_val('duct.dPqP', exhaust)
    p.set_val('shaft.fracLoss', 1.-v['mechanicalEfficiency'])
    if design:
        p.set_val('ambient.W', v['designMassFlow'], units='kg/s')
        p.set_val('comp.PR', v['compressorPressureRatio'])
        p.set_val('comp.eff', v['compressorIsentropicEfficiency'])
        p.set_val('turb.eff', v['turbineIsentropicEfficiency'])
        target = 'designTurbineInletTemperature' if 'designTurbineInletTemperature' in v else 'designThrust'
        p.set_val('balance.rhs:FAR', v[target], units='K' if target.endswith('Temperature') else 'N')
    return p


def _get(p, key, unit=None):
    return float(p.get_val(key, units=unit).item())


def _read(p, cmap=None, tmap=None, bleed=0.):
    out = {name: _get(p, path, unit) for name, path, unit in [
        ('thrust','perf.Fn','N'), ('mass_flow','inlet.Fl_O:stat:W','kg/s'),
        ('fuel_flow','burner.Wfuel','kg/s'), ('compressor_pressure_ratio','comp.PR',None),
        ('turbine_inlet_temperature','burner.Fl_O:tot:T','K'),
        ('exhaust_temperature','turb.Fl_O:tot:T','K')]}
    out['sfc'] = out['fuel_flow']*3600/out['thrust']
    for n, el in [('0','ambient'), ('2','inlet'), ('3','comp'), ('4','burner'), ('5','turb'), ('9','nozz')]:
        for symbol, kind, unit in [('t0','T','K'), ('p0','P','Pa')]:
            out[f'station_{symbol}_{n}'] = _get(p, el+'.Fl_O:tot:'+kind, unit)
    out['station_t0_2.5'] = out['station_t0_2']+(out['station_t0_3']-out['station_t0_2'])*43.7/93.7
    out['station_p0_2.5'] = out['station_p0_2']*out['compressor_pressure_ratio']**(math.log(1.525)/math.log(1.525*1.528))
    out['station_t0_3.1'] = out['station_t0_3']
    out['station_p0_3.1'] = out['station_p0_3']*.995
    out['station_t0_4.5'] = out['station_t0_4']
    out['station_p0_4.5'] = out['station_p0_4']*.97
    out['shaft_residual_w'] = _get(p,'shaft.pwr_net','W')
    out['nozzle_area_m2'] = _get(p,'nozz.Throat:stat:area','m**2')
    out['compressor_efficiency'] = _get(p,'comp.eff')
    out['turbine_efficiency'] = _get(p,'turb.eff')
    out['map_coordinates'] = {key:_get(p,key) for key in ['comp.map.NcMap','comp.map.RlineMap','turb.map.NpMap','turb.map.PRmap']}
    _, pyc = _dependencies()
    comp, turb = cmap or pyc.FanMap, tmap or pyc.LPT2269
    axes = {'comp.map.NcMap': comp.NcMap, 'comp.map.RlineMap': comp.RlineMap,
            'turb.map.NpMap': turb.NpMap, 'turb.map.PRmap': turb.PRmap}
    out['map_extrapolation'] = {key: {'value': out['map_coordinates'][key], 'bounds': [float(axis.min()), float(axis.max())]}
                                for key, axis in axes.items()
                                if not axis.min()-1e-8 <= out['map_coordinates'][key] <= axis.max()+1e-8}
    out['stations'] = {n: {"t0_k": out[f'station_t0_{n}'], "p0_pa": out[f'station_p0_{n}'],
                              "mass_flow_kg_s": (None if n == '0' else out['mass_flow'] +
                                              (out['fuel_flow'] - bleed * out['mass_flow'] if float(n) >= 4 else 0.)),
                              "diagnostic": n in ('2.5', '3.1', '4.5')}
                       for n in ('0', '2', '2.5', '3', '3.1', '4', '4.5', '5', '9')}
    out['stall_margin'] = _stall_margin(cmap, out['map_coordinates']['comp.map.NcMap'], out['map_coordinates']['comp.map.RlineMap']) \
        if cmap else None
    numeric = [out[k] for k in QUANTITY_UNITS]
    if not all(math.isfinite(x) and x > 0 for x in numeric):
        raise ValueError('Non-finite or non-positive solved cycle state')
    if abs(out['shaft_residual_w']) > 1e-3:
        raise ValueError(f"Shaft power residual {out['shaft_residual_w']} W exceeds 0.001 W")
    if not all(0 < out[k] <= 1 for k in ('compressor_efficiency', 'turbine_efficiency')):
        raise ValueError('Map produced an efficiency outside (0,1]')
    return out


def _solve(v, points, refinement=1, capacity_extension=True, cmap=None):
    p = _problem(v, refinement=refinement, cmap=cmap)
    try:
        p.run_model()
        des = _read(p, cmap)
        out = {'design': des, 'cases': {}}
        scales = {el+'.'+key:_get(p,el+'.'+key) for el, keys in
                  [('comp',('s_PR','s_Wc','s_eff','s_Nc')),('turb',('s_PR','s_Wp','s_eff','s_Np'))] for key in keys}
        far = _get(p,'balance.FAR')
        pr = _get(p,'turb.PR')
        des['turbine_pressure_ratio'] = pr
        out['map_scalars'] = scales
        seed = p.model.list_outputs(val=True, units=True, out_stream=None, return_format='dict')
    finally:
        p.cleanup()
    if not points:
        return out
    od = _problem(v, design=False, refinement=refinement, capacity_extension=capacity_extension, cmap=cmap)
    try:
        for key, value in scales.items():
            od.set_val('capacity.reference' if key == 'turb.s_Wp' and capacity_extension else key,value)
        if capacity_extension:
            od.set_val('capacity.design_PR',pr)
            od.set_val('capacity.scale',scales['turb.s_Wp'])
        od.set_val('balance.rhs:W',des['nozzle_area_m2'],units='m**2')
        od.set_val('balance.FAR',far)
        od.set_val('turb.PR',pr)
        od.final_setup()
        for key in od.model.get_io_metadata(iotypes='output'):
            if key in seed and not key.startswith('_auto_ivc.'):
                od.set_val(key, seed[key]['val'], units=seed[key]['units'])
        od.run_model()
        previous = np.array([DESIGN_SPEED,v['ambientPressurePa'],v['ambientTemperatureK']])
        for name, case in points.items():
            target = np.array([case['speedRpm'],case.get('ambientPressurePa',v['ambientPressurePa']),
                               case.get('ambientTemperatureK',v['ambientTemperatureK'])])
            n = max(1,int(np.ceil(np.max(np.abs(target-previous)/np.array([2200.,5000.,10.])))))
            for state in np.linspace(previous,target,n+1)[1:]:
                for key,value,unit in zip(['Nmech','ambient.P','ambient.T'],state,['rpm','Pa','K']):
                    od.set_val(key,value,units=unit)
                od.run_model()
            row = _read(od, cmap)
            row['turbine_pressure_ratio'] = _get(od,'turb.PR')
            row['nozzle_area_residual_m2'] = row['nozzle_area_m2'] - des['nozzle_area_m2']
            if abs(row['nozzle_area_residual_m2']) > 1e-8:
                raise ValueError('Off-design nozzle area balance did not converge')
            row['turbine_capacity_factor'] = _get(od,'turb.s_Wp')/scales['turb.s_Wp']
            row['operating_inputs'] = dict(zip(('speedRpm','ambientPressurePa','ambientTemperatureK'), target.tolist()))
            out['cases'][name] = row
            previous=target
    finally:
        od.cleanup()
    return out


def _walk(problem, apply, steps, label):
    """Solve at fraction 0, then on to 1, halving a step that does not converge. Past the end of the computed compressor map there is no
    operating point to find, and the walk says so."""
    from openmdao.api import AnalysisError

    done, size = 0., 1. / steps
    apply(0.)
    problem.run_model()
    good = dict(problem.model.list_outputs(val=True, units=True, out_stream=None, return_format='dict'))
    while done < 1. - 1e-12:
        target = min(1., done + size)
        try:
            apply(target)
            problem.run_model()
        except AnalysisError:
            size /= 2.
            if size < 1. / steps / 32.:
                line = _get(problem, 'comp.map.RlineMap')
                raise ValueError(f'{label}: no operating point {100 * target:.0f} % of the way there; the compressor is at R-line {line:.3f} '
                                 f'of its computed speed line (1 is the last point toward stall, 2 is choke)') from None
            for key, item in good.items():
                if not key.startswith('_auto_ivc.'):
                    problem.set_val(key, item['val'], units=item['units'])
            continue
        done, size = target, min(size * 1.5, 1. / steps)
        good = dict(problem.model.list_outputs(val=True, units=True, out_stream=None, return_format='dict'))


def _solve_built(v, points, refinement=1, cmap=None, tmap=None):
    """Every case on the built turbine and nozzle. The sized cycle, solved with the same maps, bleed and exhaust duct, is an exact
    starting point: it fits its turbine and compressor by map scalars and its nozzle by area. Those then go in small steps to the maps'
    own values and to the built area, and speed and ambient go from there to each case."""
    start = _problem(v, refinement=refinement, cmap=cmap, tmap=tmap)
    names = [f'{el}.{k}' for el, keys in (('comp', ('s_PR', 's_Wc', 's_eff', 's_Nc')), ('turb', ('s_PR', 's_Wp', 's_eff', 's_Np'))) for k in keys]
    try:
        start.run_model()
        sized = _read(start, cmap, tmap)
        scales = {k: _get(start, k) for k in names}
        far, pr = _get(start, 'balance.FAR'), _get(start, 'turb.PR')
        coordinates = {k: _get(start, k) for k in ('comp.map.NcMap', 'comp.map.RlineMap', 'turb.map.NpMap', 'turb.map.PRmap')}
        seed = start.model.list_outputs(val=True, units=True, out_stream=None, return_format='dict')
    finally:
        start.cleanup()
    # 100 % on the turbine map is its reference speed at its reference inlet temperature, in pyCycle's rpm per root degR
    own = {**dict.fromkeys(names, 1.), 'comp.s_Nc': scales['comp.s_Nc'], 'turb.s_Np': tmap.opencad_reference_np / 100.}
    built = math.pi / 4. * v['nozzleDiameter'] ** 2 * v.get('nozzleDischargeCoefficient', 1.)
    bleed = v.get('bufferBleedFraction', 0.)
    od = _problem(v, design=False, refinement=refinement, capacity_extension=False, cmap=cmap, tmap=tmap)
    try:
        def place(fraction):
            for key in names:
                od.set_val(key, scales[key] + fraction * (own[key] - scales[key]))
            od.set_val('balance.rhs:W', sized['nozzle_area_m2'] + fraction * (built - sized['nozzle_area_m2']), units='m**2')

        place(0.)
        od.final_setup()
        for key in od.model.get_io_metadata(iotypes='output'):
            if key in seed and not key.startswith('_auto_ivc.'):
                od.set_val(key, seed[key]['val'], units=seed[key]['units'])
        od.set_val('balance.FAR', far)
        od.set_val('turb.PR', pr)
        for key, value in coordinates.items():
            od.set_val(key.replace('.map.', '.map.map_bal.'), value)
        steps = max(4, math.ceil(max(abs(built / sized['nozzle_area_m2'] - 1.), *(abs(own[k] / scales[k] - 1.) for k in names)) / .02))
        _walk(od, place, steps, 'design speed on the built nozzle')

        def record(target):
            row = _read(od, cmap, tmap, bleed)
            row['turbine_pressure_ratio'] = _get(od, 'turb.PR')
            row['nozzle_area_residual_m2'] = row['nozzle_area_m2'] - built
            if abs(row['nozzle_area_residual_m2']) > 1e-8:
                raise ValueError('Built nozzle area balance did not converge')
            row['operating_inputs'] = dict(zip(('speedRpm', 'ambientPressurePa', 'ambientTemperatureK'), target.tolist()))
            return row

        previous = np.array([DESIGN_SPEED, v['ambientPressurePa'], v['ambientTemperatureK']])
        out = {'design': record(previous), 'cases': {}, 'sized': {k: sized[k] for k in ('thrust', 'turbine_inlet_temperature', 'nozzle_area_m2')},
               'map_scalars': own, 'built_nozzle_area_m2': built}
        for name, case in points.items():
            target = np.array([case['speedRpm'], case.get('ambientPressurePa', v['ambientPressurePa']),
                               case.get('ambientTemperatureK', v['ambientTemperatureK'])])
            n = max(1, int(np.ceil(np.max(np.abs(target - previous) / np.array([1100., 5000., 10.])))))

            def move(fraction, a=previous, b=target):
                for key, value, unit in zip(['Nmech', 'ambient.P', 'ambient.T'], a + fraction * (b - a), ['rpm', 'Pa', 'K']):
                    od.set_val(key, value, units=unit)

            _walk(od, move, n, f'case {name}')
            out['cases'][name] = record(target)
            previous = target
        return out
    finally:
        od.cleanup()


def _convert(value, source, target):
    from openmdao.utils.units import convert_units
    dimensionless = {'1', '', '-', 'dimensionless', 'unitless'}
    if source in dimensionless or target in dimensionless:
        if source not in dimensionless or target not in dimensionless:
            raise ValueError(f'incompatible units {source!r} and {target!r}')
        return float(value)
    return float(convert_units(value, source, target))


def _validate(v):
    for key, value in v.items():
        if not math.isfinite(value):
            raise ValueError(f'{key} must be finite')
        if key in ('combustorPressureLoss', 'bufferBleedFraction', 'exhaustPressureLoss'):
            if not 0 <= value < 1:
                raise ValueError(f'{key} must be in [0,1)')
        elif 'Efficiency' in key or key in ('nozzleVelocityCoefficient', 'nozzleDischargeCoefficient'):
            if not 0 < value <= 1:
                raise ValueError(f'{key} must be in (0,1]')
        elif value <= 0:
            raise ValueError(f'{key} must be positive')
    if v['compressorPressureRatio'] <= 1:
        raise ValueError('compressorPressureRatio must exceed 1')
    if not 100 <= v['ambientTemperatureK'] <= 2500:
        raise ValueError('ambientTemperatureK outside thermo table [100,2500] K')
    if not 5000 <= v['ambientPressurePa'] <= 2e6:
        raise ValueError('ambientPressurePa outside thermo table [5000,2000000] Pa')
    if 'designTurbineInletTemperature' in v and not 100 < v['designTurbineInletTemperature'] < 2500:
        raise ValueError('designTurbineInletTemperature outside thermo table (100,2500) K')


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    """Solve a design and speed-governed operating points; geometry is intentionally unused."""
    solver = {'name': 'reduced:cycle', 'compressor_map': 'FanMap', 'turbine_map': 'LPT2269',
              'thermo': 'guide constant-property TABULAR', 'turbine_capacity_extension': 'Stodola ellipse'}
    try:
        _dependencies()
    except (ImportError, ModuleNotFoundError) as exc:
        return unavailable(f'pyCycle/OpenMDAO is required: {exc}', solver=solver)
    cmap = None
    if sim.settings.get('compressor_map'):
        from opencad.paths import REPO_ROOT

        path = Path(str(sim.settings['compressor_map']))
        path = path if path.is_absolute() else REPO_ROOT / path
        try:
            map_doc = json.loads(path.read_text())
            if "cycle_map" in map_doc:
                if map_doc.get("decision") != "PASS":
                    raise ValueError(f"hash-bound map decision is {map_doc.get('decision')}, not PASS")
                if map_doc.get("cycle_map") is None:
                    raise ValueError(map_doc.get("cycle_map_deferred_because") or "hash-bound map has no 100% design speedline")
                solver['compressor_map_hash'] = map_doc.get("map_hash")
                map_doc = map_doc["cycle_map"]
            cmap = _map_data(map_doc)
        except (OSError, ValueError, KeyError) as exc:
            return unavailable(f'compressor_map {path}: {exc}', solver=solver)
        solver['compressor_map'] = str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT) else str(path)
    tmap, units = None, dict(INPUT_UNITS)
    if sim.settings.get('turbine_map'):
        from opencad.paths import REPO_ROOT

        if cmap is None:
            return unavailable('turbine_map needs compressor_map: the built machine is matched on both', solver=solver)
        path = Path(str(sim.settings['turbine_map']))
        path = path if path.is_absolute() else REPO_ROOT / path
        try:
            tmap = _turbine_data(json.loads(path.read_text()))
        except (OSError, ValueError, KeyError) as exc:
            return unavailable(f'turbine_map {path}: {exc}', solver=solver)
        if 'nozzleDiameter' not in sim.inputs:
            return unavailable('turbine_map needs the input nozzleDiameter', solver=solver)
        solver['turbine_map'] = str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT) else str(path)
        solver['turbine_capacity_extension'] = None
        units |= BUILT_INPUT_UNITS
    elif set(BUILT_INPUT_UNITS) & set(sim.inputs):
        return unavailable(f'{sorted(set(BUILT_INPUT_UNITS) & set(sim.inputs))} need settings.turbine_map', solver=solver)

    def solve(values):
        if tmap is not None:
            return _solve_built(values, points, refinement=int(refinement), cmap=cmap, tmap=tmap)
        return _solve(values, points, refinement=int(refinement), cmap=cmap)

    try:
        missing = set(INPUT_UNITS) - {'designTurbineInletTemperature', 'designThrust'} - set(sim.inputs)
        if missing:
            return unavailable('Missing sim.inputs: ' + ', '.join(sorted(missing)), solver=solver)
        if len({'designTurbineInletTemperature', 'designThrust'} & set(sim.inputs)) != 1:
            return unavailable('Supply exactly one of designTurbineInletTemperature or designThrust', solver=solver)
        v, uncertainties = {}, {}
        for key, unit in units.items():
            if key in sim.inputs:
                inp = sim.inputs[key]
                v[key] = _convert(inp.value, inp.unit, unit)
                uncertainties[key] = abs(_convert(inp.value+(inp.uncertainty or 0), inp.unit, unit)-v[key])
                if not math.isfinite(uncertainties[key]):
                    raise ValueError(f'{key} uncertainty must be finite')
        _validate(v)
        refinement = sim.settings.get('thermo_refinement', 1)
        if isinstance(refinement, bool) or int(refinement) != refinement or not 1 <= refinement <= 4:
            raise ValueError('thermo_refinement must be an integer 1–4')
        points, design_aliases = {}, set()
        for ob in obs:
            if ob.quantity not in MAP_QUANTITY_UNITS:
                raise ValueError(f'Unsupported quantity {ob.quantity!r}')
            if ob.quantity == 'stall_margin' and cmap is None:
                raise ValueError('stall_margin needs settings.compressor_map')
            _convert(1., MAP_QUANTITY_UNITS[ob.quantity], ob.unit)
            if ob.case is None:
                continue
            if ob.case not in cases or 'speedRpm' not in cases[ob.case].values:
                return unavailable(f'Case {ob.case!r} needs speedRpm', solver=solver)
            case = cases[ob.case]
            point = {k: _convert(case.values[k], case.units.get(k, unit), unit)
                     for k, unit in [('speedRpm','rpm'),('ambientPressurePa','Pa'),('ambientTemperatureK','K')]
                     if k in case.values}
            if any(not math.isfinite(x) or x <= 0 for x in point.values()):
                raise ValueError(f'Case {ob.case!r} has invalid operating inputs')
            _validate({**v, **{k: x for k, x in point.items() if k != 'speedRpm'}})
            if not .3*DESIGN_SPEED <= point['speedRpm'] <= 1.15*DESIGN_SPEED:
                raise ValueError('Speed outside the supported 30–115% design-speed envelope')
            # Omitted ambient overrides follow the uncertain design ambient during propagation.
            if point == {'speedRpm': DESIGN_SPEED}:
                design_aliases.add(ob.case)
            else:
                points[ob.case] = point
    except (ValueError, TypeError, KeyError) as exc:
        return unavailable(str(exc), solver=solver)
    try:
        result = solve(v)
        for name in design_aliases:
            result['cases'][name] = result['design']
        variance = {ob.id: 0. for ob in obs}
        contributions = {ob.id: {} for ob in obs}
        for key, sigma in uncertainties.items():
            if not sigma:
                continue
            # Small local step estimates the derivative; sigma is a standard uncertainty, not a fitting range.
            h = max(abs(v[key])*1e-4, 1e-8)
            lo, hi = {**v, key: v[key]-h}, {**v, key: v[key]+h}
            try:
                _validate(lo)
            except ValueError:
                lo = v
            try:
                _validate(hi)
            except ValueError:
                hi = v
            low = result if lo is v else solve(lo)
            high = result if hi is v else solve(hi)
            denominator = hi[key] - lo[key]
            for ob in obs:
                is_design = ob.case is None or ob.case in design_aliases
                a = low['design'] if is_design else low['cases'][ob.case]
                b = high['design'] if is_design else high['cases'][ob.case]
                term = (b[ob.quantity]-a[ob.quantity])/denominator*sigma
                variance[ob.id] += term*term
                contributions[ob.id][key] = term
        out = {}
        for ob in obs:
            row = result['design'] if ob.case is None else result['cases'][ob.case]
            native = MAP_QUANTITY_UNITS[ob.quantity]
            scale = _convert(1., native, ob.unit)-_convert(0., native, ob.unit)
            out[ob.id] = observable(_convert(row[ob.quantity], native, ob.unit), ob.unit, case=ob.case,
                                    model='cycle', u_input=math.sqrt(variance[ob.id])*abs(scale),
                                    u_input_contributions={k: value*scale for k,value in contributions[ob.id].items()})
        solver.update(pycycle_version=version('om-pycycle'), openmdao_version=version('openmdao'))
        return {'status': 'ok', 'solver': solver, 'observables': out, 'assumptions': ASSUMPTIONS + (BUILT_ASSUMPTIONS if tmap is not None else []),
                'inputs_used': {k: {'value': value, 'unit': units[k], 'uncertainty': uncertainties[k],
                                    'provenance': sim.inputs[k].provenance, 'source': sim.inputs[k].source,
                                    'formula': sim.inputs[k].formula, 'rationale': sim.inputs[k].rationale}
                                for k,value in v.items()},
                'design': result['design'], 'cases': result['cases'], 'map_scalars': result['map_scalars']}
    except Exception as exc:  # noqa: BLE001 -- a deck that does not converge is a failed analysis, recorded
        return failed(f'{type(exc).__name__}: {exc}', solver=solver, assumptions=ASSUMPTIONS)
