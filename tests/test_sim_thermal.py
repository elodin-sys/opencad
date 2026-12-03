"""Lane E acceptance checks on the patched CalculiX adapter.

Run from this directory with ``.venv/bin/python -m pytest -q -s test_calculix_lane_e.py``.
The local conftest installs calculix.py as opencad.sim.calculix; the repository is read-only.
The bar is slender so the maximum displacement and axial elongation differ by less than
0.05 percent. Poisson's ratio zero makes the analytic axial restraint check independent
of lateral Poisson restraint; these are solver verification materials, not engine data.
"""

import math
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.schemas import ObservableSpec, OperatingCase, Simulation
from opencad.sim import calculix

E = 200e9
ALPHA = 12e-6
L = 0.1
B_MM = 2.0
T_REF = 300.0


def stated(value, unit):
    return {"value": value, "unit": unit, "provenance": "stated",
            "source": "Lane E analytic homogeneous bar verification specification"}


def bar_inputs(cold=300.0, hot=400.0):
    return {
        "beam.youngsModulus": stated(E, "Pa"),
        "beam.poissonRatio": stated(0.0, "1"),
        "beam.density": stated(7800.0, "kg/m3"),
        "beam.conductivity": stated(10.0, "W/mK"),
        "beam.thermalExpansion": stated(ALPHA, "1/K"),
        "beam.referenceTemperature": stated(T_REF, "K"),
        "temperature.cold": stated(cold, "K"),
        "temperature.hot": stated(hot, "K"),
    }


def bar_sim(inputs, **settings):
    return Simulation.model_validate({
        "id": "bar", "solver": "calculix", "physics": "structural_static",
        "bodies": ["beam"], "cases": ["rest"], "inputs": inputs,
        "settings": {"thermal_static": True, "mesh_size_mm": 2.0, **settings},
        "refinement": [1.0],
    })


def bar_observables():
    return [ObservableSpec.model_validate({"id": q, "quantity": q, "unit": unit,
                                          "case": "rest", "body": "beam", "simulation": "bar"})
            for q, unit in (("max_temperature", "K"), ("max_displacement", "m"), ("max_von_mises", "Pa"))]


@pytest.fixture
def bar_geometry(tmp_path):
    from build123d import Align, Box, export_step

    step = tmp_path / "beam.step"
    export_step(Box(100.0, B_MM, B_MM, align=(Align.MIN, Align.CENTER, Align.CENTER)), str(step))
    rows = [{"label": label, "id": i, "centroid": [x, 0.0, 0.0], "area": B_MM ** 2}
            for i, (label, x) in enumerate((("cold", 0.0), ("hot", 100.0)), start=1)]
    boundaries = [SimpleNamespace(name="cold", role="fixed", body="beam"),
                  SimpleNamespace(name="hot", role="thermal", body="beam")]

    def work_dir(name):
        work = tmp_path / "sim" / name
        work.mkdir(parents=True, exist_ok=True)
        return work

    return SimpleNamespace(
        step=lambda body: step, boundaries=lambda body: {"faces": rows}, work_dir=work_dir,
        previous_dir=lambda name: tmp_path / "previous" / name,
        contract=SimpleNamespace(boundaries=boundaries, joints=[]),
    )


def last_field(path, field):
    blocks = calculix.parse_dat(path, field)
    assert blocks, f"missing {field} in {path}"
    return blocks[max(blocks)]


def deck_nodes(path: Path):
    nodes = {}
    reading = False
    for line in path.read_text().splitlines():
        if line.upper().startswith("*NODE,"):
            reading = True
            continue
        if line.startswith("*"):
            reading = False
        if reading:
            values = line.split(",")
            nodes[int(values[0])] = np.array([float(v) for v in values[1:4]])
    assert nodes
    return nodes


def solve_bar(sim, geom):
    cases = {"rest": OperatingCase.model_validate({"id": "rest", "values": {"speedRpm": 0.0},
                                                  "units": {"speedRpm": "rpm"}})}
    out = calculix.run(sim, bar_observables(), geom, cases)
    assert out["status"] == "ok", out
    assert all(v["status"] == "ok" for v in out["observables"].values()), out
    return out


@pytest.mark.skipif(not calculix.available(), reason="host ccx not installed")
def test_fixed_end_temperature_gradient_and_free_expansion(bar_geometry):
    sim = bar_sim(bar_inputs())
    out = solve_bar(sim, bar_geometry)
    work = bar_geometry.work_dir(sim.id) / "level-1"
    temperatures = last_field(work / "heat" / "job.dat", "temperatures")
    nodes = deck_nodes(work / "heat" / "job.inp")
    assert set(temperatures) == set(nodes)
    profile_error = max(abs(float(temperatures[n][0]) - (300.0 + 100.0 * xyz[0] / L))
                        for n, xyz in nodes.items())
    assert profile_error / 100.0 <= 0.005
    displacements = last_field(work / "static" / "job.dat", "displacements")
    tip = [float(displacements[n][0]) for n, xyz in nodes.items() if np.isclose(xyz[0], L)]
    expansion = float(np.mean(tip))
    expected = ALPHA * 50.0 * L
    assert expansion == pytest.approx(expected, rel=0.005)
    assert out["observables"]["max_displacement"]["value"] == pytest.approx(expected, rel=0.005)
    assert out["observables"]["max_temperature"]["value"] == pytest.approx(400.0, rel=0.005)
    print(f"fixed gradient: max profile error={profile_error:.9g} K (limit 0.5 K); "
          f"axial expansion={expansion:.9g} m expected={expected:.9g} m; "
          f"max displacement={out['observables']['max_displacement']['value']:.9g} m")


@pytest.mark.skipif(not calculix.available(), reason="host ccx not installed")
def test_uniform_heating_of_clamped_bar_gives_analytic_stress(bar_geometry):
    """E alpha dT is the nominal interior axial stress, away from clamp end effects.

    Both end faces constrain all three translations. Their suppressed lateral thermal
    expansion creates edge stresses in addition to the uniform interior axial stress;
    the true global von Mises peak must still be reported without trimming those edges.
    """
    bar_geometry.contract.boundaries[1].role = "fixed"
    sim = bar_sim(bar_inputs(cold=400.0, hot=400.0))
    out = solve_bar(sim, bar_geometry)
    work = bar_geometry.work_dir(sim.id) / "level-1" / "static"
    nodes = deck_nodes(work / "job.inp")
    interior_elements = set()
    reading = False
    for line in (work / "job.inp").read_text().splitlines():
        if line.upper().startswith("*ELEMENT,"):
            reading = True
            continue
        if line.startswith("*"):
            reading = False
        if reading:
            element, *connectivity = [int(v) for v in line.split(",")]
            if all(0.25 * L <= nodes[n][0] <= 0.75 * L for n in connectivity):
                interior_elements.add(element)
    blocks = calculix.parse_stresses(work / "job.dat")
    assert blocks and interior_elements
    stresses = blocks[max(blocks)]
    keys = list(stresses)
    tensor = np.array([stresses[key] for key in keys])
    # Independent invariant calculation: do not reuse the adapter's von_mises helper.
    normal_deviator = tensor[:, :3] - np.mean(tensor[:, :3], axis=1, keepdims=True)
    equivalent = np.sqrt(1.5 * np.sum(normal_deviator ** 2, axis=1)
                         + 3.0 * np.sum(tensor[:, 3:] ** 2, axis=1))
    interior = np.array([element in interior_elements for element, _ in keys])
    assert interior.any()
    expected = E * ALPHA * 100.0
    assert np.allclose(tensor[interior, 0], -expected, rtol=0.02, atol=0.0)
    assert np.allclose(equivalent[interior], expected, rtol=0.02, atol=0.0)
    measured_peak = out["observables"]["max_von_mises"]["value"]
    assert measured_peak == pytest.approx(float(equivalent.max()), rel=1e-12)
    assert out["observables"]["max_temperature"]["value"] == pytest.approx(400.0, rel=0.005)
    print(f"uniform clamped bar: interior axial stress range="
          f"[{tensor[interior, 0].min():.9g}, {tensor[interior, 0].max():.9g}] Pa; "
          f"interior von Mises range=[{equivalent[interior].min():.9g}, {equivalent[interior].max():.9g}] Pa "
          f"expected E alpha dT={expected:.9g} Pa; true global peak={measured_peak:.9g} Pa")


@pytest.mark.skipif(not calculix.available(), reason="host ccx not installed")
def test_end_film_boundary_matches_series_thermal_resistances(bar_geometry):
    inputs = bar_inputs()
    del inputs["temperature.hot"]
    inputs["filmCoefficient.hot"] = stated(100.0, "W/m2K")
    inputs["sinkTemperature.hot"] = stated(400.0, "K")
    sim = bar_sim(inputs)
    out = solve_bar(sim, bar_geometry)
    # h*(400 - T_hot) = k*(T_hot - 300)/L; h=k/L=100 -> T_hot=350 K.
    expected_temperature = 350.0
    expected_expansion = ALPHA * 25.0 * L
    measured_temperature = out["observables"]["max_temperature"]["value"]
    measured_expansion = out["observables"]["max_displacement"]["value"]
    assert measured_temperature == pytest.approx(expected_temperature, abs=0.25)
    assert measured_expansion == pytest.approx(expected_expansion, rel=0.005)
    print(f"end film: max T={measured_temperature:.9g} K expected={expected_temperature:.9g} K; "
          f"max displacement={measured_expansion:.9g} m expected={expected_expansion:.9g} m")


def test_campbell_hand_computed_crossings_and_series():
    families = [{"nodal_diameter": 0, "mode": 1, "frequency_hz": 100.0},
                {"nodal_diameter": 2, "mode": 1, "frequency_hz": 250.0},
                {"nodal_diameter": 4, "mode": 1, "frequency_hz": 400.0}]
    result = calculix.campbell_check(families, [1, 2, 3], {"idle": 3000.0, "design": 6000.0})
    crossings = sorted((r["frequency_hz"], r["engine_order"], r["rpm"]) for r in result["crossings"])
    assert crossings == [(100.0, 1, 6000.0), (100.0, 2, 3000.0), (250.0, 3, 5000.0)]
    assert result["campbell_margin"] == 0
    assert result["families"][2]["campbell_margin"] == pytest.approx(.25)  # nearest is 8000 rpm
    assert result["families"][1]["case_margins"]["design"] == pytest.approx(.2)
    series = result["series"]
    assert series["rpm"] == [3000.0, 5000.0, 6000.0]
    assert series["engine_orders"][2]["frequency_hz"] == [150.0, 250.0, 300.0]
    assert series["mode_families"][1]["frequency_hz"] == [250.0] * 3
    print(f"Campbell crossings={crossings}; 400 Hz nearest-crossing margin={result['families'][2]['campbell_margin']}")


@pytest.mark.parametrize("orders", [[], [0], [-1], [1.5], [True]])
def test_invalid_engine_orders_are_rejected(orders):
    with pytest.raises(ValueError, match="engine_orders"):
        calculix.campbell_check([{"frequency_hz": 100.0}], orders, {"design": 6000.0})


def creep_inputs():
    # Synthetic verification curve. This is deliberately not an IN713LC material claim.
    return {"beam.larsonMillerConstant": stated(20.0, "1"),
            "beam.larsonMiller.0.stress": stated(100e6, "Pa"),
            "beam.larsonMiller.0.parameter": stated(24000.0, "K"),
            "beam.larsonMiller.1.stress": stated(400e6, "Pa"),
            "beam.larsonMiller.1.parameter": stated(22000.0, "K")}


def test_creep_screen_colocates_hot_high_stress_and_preserves_curve_provenance():
    sim = bar_sim({**bar_inputs(), **creep_inputs()})
    stresses = {(1, 1): np.array([200e6, 0, 0, 0, 0, 0]),
                (1, 2): np.array([250e6, 0, 0, 0, 0, 0]),
                (2, 1): np.array([10e6, 0, 0, 0, 0, 0])}
    temperatures = {(1, 1): 1000., (1, 2): 800., (2, 1): 1400.}
    screen = calculix.creep_screen(sim, "beam", stresses, temperatures)
    assert screen["status"] == "ok"
    assert (screen["element"], screen["integration_point"]) == (1, 1)
    assert screen["larson_miller_parameter"] == pytest.approx(23000)
    assert screen["creep_life_hours"] == pytest.approx(1000)
    assert screen["temperature_K"] == 1000
    assert screen["provenance"]["beam.larsonMiller.0.stress"]["source"]
    print(f"Larson-Miller synthetic screen: P={screen['larson_miller_parameter']} K; life={screen['creep_life_hours']} h")


def test_creep_does_not_extrapolate_and_requires_provenance():
    sim = bar_sim({**bar_inputs(), **creep_inputs()})
    stresses = {(1, 1): np.array([500e6, 0, 0, 0, 0, 0])}
    result = calculix.creep_screen(sim, "beam", stresses, {(1, 1): 1000.})
    assert result["status"] == "unavailable" and "extrapolation" in result["reason"]
    bad = {**bar_inputs(), **creep_inputs()}
    bad["beam.larsonMillerConstant"] = {"value": 20, "unit": "1", "provenance": "inferred", "rationale": "not a stated material curve"}
    sim = bar_sim(bad)
    with pytest.raises(ValueError, match="provenance"):
        calculix.creep_screen(sim, "beam", stresses, {(1, 1): 1000.})


def test_stress_parser_retains_every_integration_point(tmp_path):
    path = tmp_path / "stress.dat"
    path.write_text(" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EBEAM and time 1.0\n\n"
                    "1 1 1.0D+08 0 0 0 0 0\n1 2 2e8 0 0 0 0 0\n\n"
                    " displacements for set NALL and time 1.0\n1 0 0 0\n")
    stress = calculix.parse_stresses(path)[1.0]
    assert set(stress) == {(1, 1), (1, 2)}
    assert max(calculix.von_mises(s) for s in stress.values()) == 2e8


def test_pardiso_execution_routes_through_runtime_and_records_digest(tmp_path, monkeypatch):
    from opencad.sim import runtime

    calls = []
    def execute(image, argv, **kw):
        calls.append((image, argv, kw))
        (tmp_path / "job.dat").write_text("solver data\n")
        kw["log"].write_text("PARDISO solved\n")
        return {"code": 0, "runtime": "container", "image": image, "digest": "sha256:test", "seconds": 0}
    monkeypatch.setattr(runtime, "run", execute)
    monkeypatch.setattr(calculix, "CCX", "/host/ccx/must/not/run")
    result = calculix.run_ccx(tmp_path, ["*HEADING", "test"], solver="pardiso")
    assert result["ok"] and result["digest"] == "sha256:test"
    assert calls[0][0:2] == (calculix.PARDISO_IMAGE, ["ccx", "-i", "job"])
    assert calls[0][2]["mounts"] == {tmp_path.resolve(): "/work"}
    assert calls[0][2]["workdir"] == "/work" and calls[0][2]["platform"] == "linux/amd64"
    threads = min(8, os.cpu_count() or 2)  # Apple container's default is 4 CPUs and 1 GB, which kills any real model
    assert calls[0][2]["cpus"] == threads and calls[0][2]["env"]["MKL_NUM_THREADS"] == str(threads)
    assert calls[0][2]["memory"] == "8G" == result["memory"]


def test_pardiso_memory_follows_the_deck_and_a_run_killed_for_memory_is_retried_once_at_twice_it(tmp_path, monkeypatch):
    from opencad.sim import runtime

    deck = ["*HEADING", "** comment", "*NODE, NSET=NALL", *[f"{i},0,0,{i}" for i in range(1, 6)], "** inside", "*ELEMENT, TYPE=C3D4",
            "1,1,2,3,4", "*NODE PRINT, NSET=NALL", "U"]
    assert calculix._deck_nodes(deck) == 5
    assert calculix._container_memory_gb(5) == 8.0 and calculix._container_memory_gb(400_000) == 40.0
    assert calculix._container_memory_gb(200_000) == math.ceil(6 * (200_000 / 88.6e3) ** (4 / 3))
    memories = []
    def execute(image, argv, **kw):
        memories.append(kw["memory"])
        kw["log"].write_text("Killed\n")
        return {"code": 137, "runtime": "container", "image": image, "digest": None, "seconds": 0}
    monkeypatch.setattr(runtime, "run", execute)
    assert not calculix.run_ccx(tmp_path, deck, solver="pardiso")["ok"] and memories == ["8G", "16G"]
    memories.clear()
    assert calculix.run_ccx(tmp_path, deck, solver="pardiso", memory="20G")["memory"] == "20G" and memories == ["20G"]


def test_pardiso_missing_image_is_unavailable_without_using_host(monkeypatch):
    from opencad.sim import runtime

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda *args: False)
    sim = bar_sim(bar_inputs(), solver="pardiso")
    assert calculix.run(sim, [], None, {})["status"] == "unavailable"


def test_failed_run_cannot_reuse_stale_dat(tmp_path, monkeypatch):
    (tmp_path / "job.dat").write_text("old successful output")
    monkeypatch.setattr(calculix.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    assert not calculix.run_ccx(tmp_path, ["*HEADING"])["ok"]
    assert not (tmp_path / "job.dat").exists()


@pytest.mark.skipif(not calculix.available(), reason="host ccx not installed")
def test_thermal_input_uncertainty_uses_same_mesh(bar_geometry):
    inputs = bar_inputs()
    inputs["beam.thermalExpansion"]["uncertainty"] = ALPHA * .1
    out = solve_bar(bar_sim(inputs), bar_geometry)
    disp = out["observables"]["max_displacement"]
    assert disp["u_input"] == pytest.approx(.1 * disp["value"], rel=1e-4)
    assert out["observables"]["max_temperature"]["u_input"] == pytest.approx(0, abs=1e-10)
    assert not disp["input_uncertainty_errors"]
    print(f"expansion u_input={disp['u_input']:.9g} m; expected={.1 * disp['value']:.9g} m")


def test_missing_thermal_input_returns_unavailable(bar_geometry):
    inputs = bar_inputs()
    del inputs["beam.conductivity"]
    out = calculix.run(bar_sim(inputs), bar_observables(), bar_geometry,
                       {"rest": OperatingCase(id="rest", values={})})
    assert out["status"] == "unavailable" and "conductivity" in out["reason"]


def test_campbell_modal_path_and_reuse_changes_with_case_speeds(tmp_path, monkeypatch):
    step = tmp_path / "unchanged.step"
    step.write_text("mock geometry")
    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": []},
                           contract=SimpleNamespace(boundaries=[]),
                           work_dir=lambda s: tmp_path / s, previous_dir=lambda s: tmp_path / "previous" / s)
    sim = Simulation(id="modal", solver="calculix", physics="modal", bodies=["beam"], cases=["idle", "design"],
                     settings={"engine_orders": [1, 2, 3]}, refinement=[1.0])
    cases = {cid: OperatingCase(id=cid, values={"speedRpm": v}) for cid, v in (("idle", 3000.), ("design", 6000.))}
    obs = [ObservableSpec(id="margin", quantity="campbell_margin", unit="1"),
           ObservableSpec(id="case_margin", quantity="campbell_margin", unit="1", case="design")]
    calls = []
    monkeypatch.setattr(calculix, "_solid_deck", lambda *args: (SimpleNamespace(size={}), [], [], None))
    def execute(sim, work, deck):
        calls.append(deck)
        work.mkdir(parents=True, exist_ok=True)
        (work / "job.dat").write_text("E I G E N V A L U E   O U T P U T\n\n1 0 0 250.0\n\n")
        return {"ok": True}
    monkeypatch.setattr(calculix, "_execute", execute)
    result = calculix.modal(sim, obs, geom, cases)
    assert result["observables"]["margin"]["value"] == 0
    assert result["observables"]["case_margin"]["value"] == pytest.approx(.2)
    assert result["campbell"]["crossings"][0]["rpm"] == 5000
    calculix.modal(sim, obs, geom, cases)
    assert len(calls) == 1
    cases["design"].values["speedRpm"] = 4500
    result = calculix.modal(sim, obs, geom, cases)
    assert len(calls) == 2
    assert result["observables"]["margin"]["value"] == pytest.approx(.1)


@pytest.mark.skipif(not calculix.available(), reason="host ccx not installed")
def test_creep_observables_use_the_computed_thermal_stress_field(bar_geometry):
    bar_geometry.contract.boundaries[1].role = "fixed"
    inputs = {**bar_inputs(cold=400, hot=400), **creep_inputs()}
    # A synthetic unscaled-K curve for the 400 K verification problem, not an alloy data set.
    inputs["beam.larsonMiller.0.parameter"] = stated(9600., "K")
    inputs["beam.larsonMiller.1.parameter"] = stated(8800., "K")
    sim = bar_sim(inputs)
    obs = bar_observables() + [ObservableSpec(id=q, quantity=q, unit=unit, body="beam", case="rest")
                              for q, unit in (("larson_miller_parameter", "K"), ("creep_life_hours", "h"))]
    out = calculix.run(sim, obs, bar_geometry, {"rest": OperatingCase(id="rest", values={})})
    assert out["status"] == "ok", out
    screen = out["runs"][-1]["creep_screen"]
    assert screen["status"] == "ok", screen
    assert screen["von_mises_Pa"] >= .8 * out["runs"][-1]["max_von_mises_Pa"]
    expected_p = 9600 - 800 * np.log(screen["von_mises_Pa"] / 100e6) / np.log(4)
    assert out["observables"]["larson_miller_parameter"]["value"] == pytest.approx(expected_p)
    assert out["observables"]["creep_life_hours"]["value"] == pytest.approx(10**(expected_p / screen["temperature_K"] - 20))


def test_cyclic_campbell_checks_every_diameter_at_every_level(tmp_path, monkeypatch):
    # Exercise the selection logic without CAD or solver costs; no mode tracking is assumed.
    step = tmp_path / "unchanged.step"
    step.write_text("mock geometry")
    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": []},
                           contract=SimpleNamespace(boundaries=[]),
                           work_dir=lambda s: tmp_path / s, previous_dir=lambda s: tmp_path / "previous" / s)
    sim = Simulation(id="modal", solver="calculix", physics="modal", bodies=["beam"], cases=["low", "high"],
                     settings={"engine_orders": [1, 2], "cyclic_sectors": 6, "modes": 1}, refinement=[1., .7])
    monkeypatch.setattr(calculix, "_solid_deck", lambda *args: (SimpleNamespace(size={}), [], [], {"sectors": 6}))
    decks = []
    def execute(sim, work, deck):
        decks.append(deck)
        work.mkdir(parents=True, exist_ok=True)
        (work / "job.dat").write_text("".join("E I G E N V A L U E   O U T P U T\n\n"
                                              f"{nd} 1 0 0 {100 + 10*nd}\n{nd} 2 0 0 {100 + 10*nd}\n\n"
                                              for nd in range(4)))
        return {"ok": True}
    monkeypatch.setattr(calculix, "_execute", execute)
    out = calculix.modal(sim, [], geom, {cid: OperatingCase(id=cid, values={"speedRpm": rpm})
                                       for cid, rpm in (("low", 1000), ("high", 10000))})
    assert len(decks) == 2
    assert all("*SELECT CYCLIC SYMMETRY MODES, NMIN=0, NMAX=3" in d for d in decks)
    assert all(len(r["campbell"]["families"]) == 4 for r in out["runs"])
    assert len(out["campbell"]["crossings"]) == 8


def test_explicit_spooles_fallback_still_uses_the_container(tmp_path, monkeypatch):
    sim = bar_sim(bar_inputs(), solver="pardiso", container_solver="spooles")
    assert calculix._solver(sim) == "SPOOLES"
    captured = {}
    def execute(work, deck, **kwargs):
        captured.update(kwargs)
        return {"ok": True}
    monkeypatch.setattr(calculix, "run_ccx", execute)
    assert calculix._execute(sim, tmp_path, ["*STATIC, SOLVER=SPOOLES"])["ok"]
    assert captured["solver"] == "pardiso"  # transport selector, not the deck's factorization
    assert captured["image"] == calculix.PARDISO_IMAGE
