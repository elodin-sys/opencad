"""The OpenFOAM adapter's sampling without a container: circumferential tap rings, difference observables, y+ for a
wall-resolved (OpenGrid) mesh, and a solve key that leaves sampling out, with the migration of markers keyed the old way and
the resume of a finished level whose sampling changed."""

import copy
import re
from types import SimpleNamespace as NS

import numpy as np
import pytest
from test_sim_openfoam import CONTRACT as CFD
from test_sim_openfoam import _duct, _runnable_duct

from opencad.io import dump_json, load_json
from opencad.schemas import AssemblyContract
from opencad.sim import openfoam

AXIS = (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]))


def observable(oid, quantity="pressure", **kw):
    return NS(
        **{
            "id": oid,
            "quantity": quantity,
            "unit": "Pa",
            "case": "run",
            "location": None,
            "averaging": "steady",
            "of": None,
            **kw,
        }
    )


def write(case_dir, sim, geom, probes=()):
    return openfoam.write_case(
        case_dir,
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=1.0,
        flow_m3s=0.01,
        omega=0.0,
        probes=[list(p) for p in probes],
        iterations=10,
        procs=1,
    )


# --- schema ---------------------------------------------------------------------------------------------------------


def contract(*observables, outputs=None, solver="openfoam"):
    raw = copy.deepcopy(CFD)
    raw["observables"] = [{"unit": "Pa", "simulation": "cfd", "case": "run", **o} for o in observables]
    raw["simulations"][0]["outputs"] = outputs if outputs is not None else [o["id"] for o in observables]
    raw["simulations"][0]["solver"] = solver
    return raw


P2 = {"id": "p2", "quantity": "pressure", "location": [52.0, 0.0, -30.0], "averaging": "circumferential"}
P3 = {"id": "p3", "quantity": "pressure", "location": [52.0, 0.0, 100.0], "averaging": "circumferential"}
DP = {"id": "dp", "quantity": "pressure_difference", "of": ["p3", "p2"]}


def test_a_tap_ring_and_a_difference_are_declared_observables():
    c = AssemblyContract.model_validate(contract(P2, P3, DP))
    by_id = {o.id: o for o in c.observables}
    assert by_id["p2"].averaging == "circumferential" and by_id["dp"].of == ("p3", "p2")


@pytest.mark.parametrize(
    "observables, outputs, solver, message",
    [
        (({**P2, "location": None},), None, "openfoam", "needs the `location`"),
        ((P2,), None, "calculix", "is not openfoam"),
        ((P2, P3, {**DP, "of": ["p3", "p9"]}), None, "openfoam", "unknown observable 'p9'"),
        ((P2, {**P3, "unit": "kPa"}, DP), None, "openfoam", "share its simulation, case and unit"),
        ((P2, P3, DP), ["p2", "dp"], "openfoam", "not both of"),
        ((P2, P3, DP, {**DP, "id": "ddp", "of": ["dp", "p2"]}), None, "openfoam", "itself a difference"),
        ((P2, P3, {**DP, "location": [0.0, 0.0, 0.0]}), None, "openfoam", "no location or line"),
        ((P2, P3, {**DP, "of": ["p2", "p2"]}), None, "openfoam", "two other, distinct"),
    ],
)
def test_a_tap_ring_or_difference_that_cannot_be_formed_is_refused(observables, outputs, solver, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        AssemblyContract.model_validate(contract(*observables, outputs=outputs, solver=solver))


# --- ring layout and series -----------------------------------------------------------------------------------------


def test_a_tap_ring_samples_uniform_points_on_its_circle_after_the_point_probes():
    point = observable("pt", location=(10.0, 25.0, 40.0))
    ring = observable("ring", location=(50.0, 25.0, 40.0), averaging="circumferential")
    points, columns = openfoam.probe_layout([point, ring, observable("rise", "pressure_rise")], AXIS, 72)
    assert columns == {"pt": [0], "ring": list(range(1, 73))} and points[:2] == [[10.0, 25.0, 40.0], [50.0, 25.0, 40.0]]
    ring_pts = np.asarray(points[1:])
    r = np.linalg.norm(ring_pts[:, 1:] - [25.0, 25.0], axis=1)
    assert np.allclose(ring_pts[:, 0], 50.0) and np.allclose(r, 15.0)
    angles = np.unwrap(np.arctan2(ring_pts[:, 2] - 25.0, ring_pts[:, 1] - 25.0))
    assert np.allclose(np.diff(angles), 2 * np.pi / 72)
    assert openfoam.probe_layout([point], None) == ([[10.0, 25.0, 40.0]], {"pt": [0]})
    with pytest.raises(ValueError, match="rotation axis"):
        openfoam.probe_layout([ring], None)
    with pytest.raises(ValueError, match="on the rotation axis"):
        openfoam.probe_layout([observable("hub", location=(50.0, 25.0, 25.0), averaging="circumferential")], AXIS)


def test_a_ring_series_is_the_per_sample_ring_mean_and_a_difference_the_per_sample_difference():
    t = np.arange(10.0, 210.0, 10.0)
    p = np.column_stack([np.sin(t / 30.0), *[1.0 + 0.5 * np.cos(2 * np.pi * k / 4) + 0.01 * t for k in range(4)]])
    h = {"time_probe_p": t, "probe_p": p, "time_probe_u": t, "probe_u": np.ones((len(t), 5, 3))}
    point, ring = observable("pt", location=(0, 0, 0)), observable("ring", location=(0, 0, 0))
    dp = observable("dp", "pressure_difference", of=("ring", "pt"))
    columns, by_id = {"pt": [0], "ring": [1, 2, 3, 4]}, {"pt": point, "ring": ring, "dp": dp}
    args = (h, {"patches": {}}, None, None, 0.0, columns, by_id)
    times, ring_series = openfoam._series(ring, *args)
    assert np.array_equal(times, t) and np.allclose(ring_series, 1.0 + 0.01 * t)
    assert np.array_equal(openfoam._series(point, *args)[1], p[:, 0])  # one column: the point value exactly
    assert np.allclose(openfoam._series(dp, *args)[1], 1.0 + 0.01 * t - np.sin(t / 30.0))
    speed = openfoam._series(observable("u", "velocity_magnitude"), *args[:5], {"u": [1, 2]}, by_id)[1]
    assert np.allclose(speed, np.sqrt(3.0))
    assert openfoam._history(point, h, {"patches": {}}, None, None, 0.0, [point]).tolist() == p[:, 0].tolist()


def test_a_history_restarts_where_its_header_changes_and_a_late_series_keeps_tail_and_trend_windows(tmp_path):
    def table(start, header, rows):
        path = tmp_path / "postProcessing" / "probes" / str(start) / "p"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"# Probe {i} {xyz}\n" for i, xyz in enumerate(header)) + "# Time\n" + rows)

    table(0, ["(0.052 0 -0.03)", "(0.052 0 0.1)"], "".join(f"{i} 1 2\n" for i in range(10, 8010, 10)))
    table(
        8000,
        ["(0.052 0 -0.03)", "(0 0.052 -0.03)", "(0.03 0.04 0.1)  # Not Found"],
        "".join(f"{i} 3 4 5\n" for i in range(8010, 12010, 10)),
    )
    tab = openfoam._table(tmp_path, "probes", "p")
    assert tab.shape == (400, 4) and tab[0, 0] == 8010
    points, missing = openfoam.probe_header(tmp_path)
    assert points.shape == (3, 3) and missing == [2]
    times = tab[:, 0]
    assert openfoam.tail_fraction(np.arange(10.0, 12010.0, 10.0), 10.0) == openfoam.TAIL
    late = openfoam.tail(times, openfoam.tail_fraction(times, 10.0))
    assert late["samples"] == 200 and late["drift"] is not None  # min(run tail 2400 it, half of 4000 it): 2000 it each
    longer = np.arange(8010.0, 16010.0, 10.0)
    assert openfoam.tail(longer, openfoam.tail_fraction(longer, 10.0))["samples"] == 320  # the run's tail: 3200 it
    table(8000, ["(0.052 0 -0.03)", "(0.052 0 0.1)"], "".join(f"{i} 3 4\n" for i in range(8010, 12010, 10)))
    assert openfoam._table(tmp_path, "probes", "p").shape == (1200, 3)  # same header: one history


def test_a_probe_outside_the_fluid_or_a_stale_sampling_is_an_error_naming_it():
    probes = [[52.0, 0.0, -30.0], [0.0, 52.0, -30.0], [30.0, 40.0, 100.0]]
    good = np.asarray(probes) * 1e-3
    h = {"probe_p": np.ones((5, 3)), "probe_points_m": good, "probe_not_found": []}
    assert openfoam.sampling_problem(h, probes, [0, 1, 2]) is None
    h["probe_p"][:, 1] = -1e300
    assert "outside the fluid mesh" in openfoam.sampling_problem(h, probes, [0, 1]) and "[0.0, 52.0, -30.0]" in (
        openfoam.sampling_problem(h, probes, [0, 1])
    )
    assert openfoam.sampling_problem(h, probes, [0]) is None
    h = {"probe_p": np.ones((5, 3)), "probe_points_m": good, "probe_not_found": [2]}
    assert "[30.0, 40.0, 100.0]" in openfoam.sampling_problem(h, probes, [2])
    h = {"probe_p": np.ones((5, 2)), "probe_points_m": good[:2], "probe_not_found": []}
    assert "finished before its sampling changed" in openfoam.sampling_problem(h, probes, [2])


def test_an_opengrid_ring_outside_the_annulus_is_named_before_any_solve():
    sim = NS(id="sim", settings={"hub_mm": [-60.0, 20.0, 120.0, 18.0], "shroud_mm": [-60.0, 53.0, 120.0, 53.0]})
    assert openfoam.outside_annulus(sim, [[52.0, 0.0, -30.0], [0.0, 52.0, 100.0]]) == []
    assert openfoam.outside_annulus(sim, [[53.5, 0.0, 0.0], [0.0, 10.0, 0.0], [0.0, 30.0, 130.0]]) == [
        [53.5, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, 30.0, 130.0],
    ]


# --- y+ on a wall-resolved mesh -------------------------------------------------------------------------------------


def test_a_native_case_writes_y_plus_after_the_solve_and_a_cfmesh_case_does_not():
    native, cfmesh = openfoam.script(4, native=True), openfoam.script(4)
    run = "mpirun -np 4 simpleFoam -parallel -postProcess -dict system/yPlusDict -latestTime > log.yPlus 2>&1 || true"
    solve = native.index("simpleFoam -parallel >>")
    assert solve < native.index(run) < native.index("reconstructPar -latestTime > log", solve)
    serial = openfoam.script(1, native=True)
    assert serial.index("simpleFoam >> log.simpleFoam") < serial.index("simpleFoam -postProcess -dict system/yPlusDict")
    assert "yPlus" not in cfmesh and "yPlus" not in openfoam.script(1)
    assert "yPlusArea_blade1" in openfoam.yplus_dict(["blade1", "hub1"]) and "type yPlus;" in openfoam.yplus_dict([])


def test_y_plus_is_read_from_the_post_solve_log_with_each_patch_area_mean(tmp_path):
    (tmp_path / "log.yPlus").write_text(
        "yPlus yPlus1 write:\n    patch blade1 y+ : min = 0.45, max = 3.59, average = 1.73\n"
        "    patch hub1 y+ : min = 0.2, max = 4.09, average = 1.16\n"
        "surfaceFieldValue yPlusArea_blade1 write:\n    areaAverage(blade1) of yPlus = 1.700448\n"
    )
    assert openfoam.yplus_report(tmp_path) == {
        "blade1": {"min": 0.45, "max": 3.59, "average": 1.73, "area_average": 1.700448},
        "hub1": {"min": 0.2, "max": 4.09, "average": 1.16},
    }


# --- solve key, migration, adoption ---------------------------------------------------------------------------------


def _control(case, functions):
    path = case / "system" / "controlDict"
    text = path.read_text()
    head, _, _ = text.partition("functions\n{")
    path.write_text(head + "functions\n{\n" + functions + "\n}\n")


def test_sampling_function_objects_stay_out_of_the_solve_key(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0))
    case = tmp_path / "case"
    write(case, sim, geom, [[50.0, 25.0, 25.0]])
    base = openfoam._solve_key(case)
    text = (case / "system" / "controlDict").read_text()
    entries = openfoam.function_objects(openfoam._functions(case))
    assert {kind for _, kind in entries} >= {"probes", "surfaceFieldValue", "pressure", "opencadObservables"}
    (case / "system" / "controlDict").write_text(
        text.replace("probeLocations ((0.05 0.025 0.025))", "probeLocations ((0.05 0.025 0.025) (0.05 0.03 0.025))")
        .replace("writeInterval 10; log false;", "writeInterval 20; log false;")
        .replace(
            "functions\n{",
            "functions\n{\n    yPlusField { type yPlus; libs (fieldFunctionObjects); writeControl writeTime; }",
        )
    )
    assert openfoam._solve_key(case) == base
    assert openfoam._legacy_solve_key(case) != base
    (case / "system" / "controlDict").write_text(text.replace("pressureAbsTol 0.01;", "pressureAbsTol 0.02;"))
    assert openfoam._solve_key(case) != base  # the stop controls' measurement stays keyed
    torque = "    torque { type forces; libs (forces); patches (walls); rho rhoInf; rhoInf 1.2; CofR (0 0 0); }"
    (case / "system" / "controlDict").write_text(text.replace("functions\n{", "functions\n{\n" + torque))
    assert openfoam._solve_key(case) != base  # and so does the forces object whose moments its torqueDrift reads


def test_a_marker_keyed_the_old_way_is_rekeyed_only_when_its_own_inputs_reproduce_it(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0))
    case = tmp_path / "case"
    write(case, sim, geom, [[50.0, 25.0, 25.0]])
    legacy = openfoam._legacy_solve_key(case, "mesh")
    for name in ("started.json", "result.json"):
        dump_json(case / name, {"mesh_key": "mesh", "solve_key": legacy, "iterations": 10})
    assert openfoam.migrate_solve_key(case, write=False) == {
        "started.json": openfoam._solve_key(case, "mesh"),
        "result.json": openfoam._solve_key(case, "mesh"),
    }
    assert load_json(case / "started.json")["solve_key"] == legacy  # write=False reads only
    openfoam.migrate_solve_key(case)
    marker = load_json(case / "result.json")
    assert marker["solve_key"] == openfoam._solve_key(case, "mesh") and marker["legacy_solve_key"] == legacy
    assert marker["solve_key_form"] == openfoam.SOLVE_KEY_FORM and marker["iterations"] == 10
    assert openfoam.migrate_solve_key(case) == {}  # idempotent
    stale = tmp_path / "stale"
    write(stale, sim, geom)  # another probe set than the run the marker records
    dump_json(stale / "started.json", {"mesh_key": "mesh", "solve_key": legacy})
    assert openfoam.migrate_solve_key(stale) == {}
    assert load_json(stale / "started.json") == {"mesh_key": "mesh", "solve_key": legacy}


def test_a_native_case_adopts_the_previous_attempts_checkpoints_of_the_same_solve(tmp_path):
    case, old = tmp_path / "sim" / "cfd" / "run-level-1", tmp_path / "sim.prev" / "cfd" / "run-level-1"
    for d in (case, old):
        (d / "constant" / "polyMesh").mkdir(parents=True)
        (d / "constant" / "polyMesh" / "boundary").write_text("native mesh")
        (d / "mesh.key").write_text("mesh")
        (d / "system").mkdir()
    (case / "system" / "controlDict").write_text("endTime 12000;")
    (old / "8000").mkdir()
    (old / "8000" / "U").write_text("checkpoint")
    dump_json(old / "started.json", {"mesh_key": "mesh", "solve_key": "other", "processes": 14})
    openfoam.adopt(case, old, "solve", 12000, 14, "mesh", force_iteration_limit=True)
    assert old.exists() and not (case / "8000").exists()  # another solve's checkpoint is not taken
    dump_json(old / "started.json", {"mesh_key": "mesh", "solve_key": "solve", "processes": 14})
    openfoam.adopt(case, old, "solve", 12000, 14, "mesh", force_iteration_limit=True)
    assert not old.exists() and (case / "8000" / "U").read_text() == "checkpoint"
    assert (case / "system" / "controlDict").read_text() == "endTime 12000;"


# --- a run: ring, difference, resume after the sampling changed, y+ limits -------------------------------------------


def _probe_points(case):
    text = (case / "system" / "controlDict").read_text()
    if "probeLocations (" not in text:
        return []
    inner = text.split("probeLocations (", 1)[1].split("); }", 1)[0]
    return [[float(v) for v in m.split()] for m in re.findall(r"\(([^()]*)\)", inner)]


def _solve(case, pressure=lambda point, t: 1.0):
    """A solver stand-in: continues from the case's latest time to endTime, writing the patch tables, the probe tables (its
    header from probeLocations, a point outside the box as OpenFOAM's -VGREAT) and the logs."""
    end = int(re.search(r"endTime (\d+);", (case / "system" / "controlDict").read_text())[1])
    start = max((int(p.name) for p in case.iterdir() if p.is_dir() and p.name.isdigit()), default=0)
    (case / "constant/polyMesh").mkdir(parents=True, exist_ok=True)
    (case / "constant/polyMesh/boundary").write_text("inlet { nFaces 10; } outlet { nFaces 10; } walls { nFaces 100; }")
    (case / "mesh.key").write_text(openfoam._mesh_key(case))
    steps = range(start + 1, end + 1)
    for name, value in (("pIn_inlet", 1.0), ("pOut_outlet", 2.0), ("qIn_inlet", -0.001), ("qOut_outlet", 0.001)):
        directory = case / "postProcessing" / name / str(start)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "surfaceFieldValue.dat").write_text(
            "# Region type : patch\n" + "".join(f"{i} {value}\n" for i in steps)
        )
    points = _probe_points(case)
    inside = [all(0 < c < s for c, s in zip(p, (0.1, 0.05, 0.05))) for p in points]
    directory = case / "postProcessing" / "probes" / str(start)
    directory.mkdir(parents=True, exist_ok=True)
    header = "".join(f"# Probe {i} ({' '.join(f'{c:.8g}' for c in p)})\n" for i, p in enumerate(points)) + "# Time\n"
    rows = [[pressure(p, i) if ok else -1e300 for p, ok in zip(points, inside)] for i in steps]
    (directory / "p").write_text(
        header + "".join(f"{i} " + " ".join(f"{v:.12g}" for v in r) + "\n" for i, r in zip(steps, rows))
    )
    (directory / "U").write_text(header + "".join(f"{i} " + " ".join("(1 0 0)" for _ in points) + "\n" for i in steps))
    with (case / "log.simpleFoam").open("a") as log:
        log.write("".join(f"Time = {i}\n" for i in steps) + "\nEnd\n")
    (case / "log.reconstructPar").write_text("\nEnd\n")
    (case / "log.checkMesh").write_text("cells: 2000\nMesh OK.\n")
    (case / str(end)).mkdir(exist_ok=True)
    return {
        "code": 0,
        "runtime": "mock",
        "image": openfoam.IMAGE,
        "digest": "d",
        "seconds": 1.0,
        "log": "log.container",
        "command": [],
    }


def _ringed(tmp_path, monkeypatch, **settings):
    sim, geom, obs, cases = _runnable_duct(tmp_path, rotor="air", smoke=False, **settings)
    geom.joint_of = lambda _: NS(name="spin", rotates=True, drive=None)
    geom.joint_axis = lambda _: AXIS
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "mock")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *a: True)
    return sim, geom, obs, cases


def ring_pressure(point, t):
    """A station value (1 upstream of x 50 mm, 3 downstream), a 1-per-rev lobe about the duct's x axis through (0, 25, 25) mm
    and a slow rise with the iteration."""
    theta = np.arctan2(point[2] - 0.025, point[1] - 0.025)
    return (1.0 if point[0] < 0.05 else 3.0) + 0.4 * np.sin(theta) + 1e-4 * t


def test_a_run_reports_ring_means_and_their_difference_with_iteration_statistics(tmp_path, monkeypatch):
    sim, geom, obs, cases = _ringed(tmp_path, monkeypatch, ring_points=8)
    obs += [
        observable("p2", location=(30.0, 25.0, 15.0), averaging="circumferential"),
        observable("p2pt", location=(30.0, 25.0, 15.0)),
        observable("p3", location=(70.0, 25.0, 15.0), averaging="circumferential"),
        observable("dp", "pressure_difference", of=("p3", "p2")),
    ]
    monkeypatch.setattr(
        openfoam.runtime, "run", lambda image, argv, **kw: _solve(next(iter(kw["mounts"])), ring_pressure)
    )
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "ok", result
    assert len(_probe_points(geom.work_dir(sim.id) / "run-level-1")) == 1 + 8 + 8
    out = result["observables"]
    rho = 1.2
    assert out["p2"]["value"] == pytest.approx(rho * (1.0 + 1e-4 * 18.5))  # the lobe averages out over the ring
    assert out["p2pt"]["value"] == pytest.approx(rho * (0.6 + 1e-4 * 18.5))  # the point keeps it (at its trough)
    assert out["p3"]["value"] == pytest.approx(rho * (3.0 + 1e-4 * 18.5))
    assert out["dp"]["value"] == pytest.approx(rho * 2.0) and out["dp"]["u_iteration"] == pytest.approx(0.0, abs=1e-9)
    assert out["p2"]["u_iteration"] == pytest.approx(rho * 1e-4 * np.std([17, 18, 19, 20]))


def test_a_ring_outside_the_fluid_is_an_error_that_names_its_points(tmp_path, monkeypatch):
    sim, geom, obs, cases = _ringed(tmp_path, monkeypatch, ring_points=3)
    sim.levels = lambda: [NS(factor=1.0, label="1", regions={}, iterations=None)]
    ring = observable("p", location=(50.0, 45.0, 45.0), averaging="circumferential")  # radius 28.3 mm in a 50 mm square
    obs.append(ring)
    monkeypatch.setattr(openfoam.runtime, "run", lambda image, argv, **kw: _solve(next(iter(kw["mounts"]))))
    result = openfoam.run(sim, obs, geom, cases)
    assert result["observables"]["p"]["status"] == "unavailable" and result["observables"]["rise"]["status"] == "ok"
    [error] = [e for e in result["errors"] if "observable p " in e]
    points, _ = openfoam.probe_layout([ring], AXIS, 3)
    outside = [[round(v, 6) for v in p] for p in points if not (0 < p[1] < 50 and 0 < p[2] < 50)]
    assert len(outside) == 2 and "2 probe points lie outside the fluid mesh" in error and str(outside) in error


def test_a_finished_level_keyed_the_old_way_resumes_from_its_checkpoint_to_sample_a_new_ring(tmp_path, monkeypatch):
    sim, geom, obs, cases = _ringed(tmp_path, monkeypatch)
    sim.levels = lambda: [NS(factor=1.0, label="1", regions={}, iterations=None)]
    point = observable("p2", location=(30.0, 25.0, 15.0))
    calls = []

    def execute(image, argv, **kw):
        case = next(iter(kw["mounts"]))
        calls.append(sorted(p.name for p in case.iterdir() if p.is_dir() and p.name.isdigit()))
        return _solve(case, ring_pressure)

    monkeypatch.setattr(openfoam.runtime, "run", execute)
    assert openfoam.run(sim, [*obs, point], geom, cases)["status"] == "ok"
    case = geom.work_dir(sim.id) / "run-level-1"
    for name in ("started.json", "result.json"):  # as the live BabyJet levels were keyed: every function object hashed
        marker = load_json(case / name)
        marker.pop("solve_key_form")
        dump_json(case / name, {**marker, "solve_key": openfoam._legacy_solve_key(case, marker["mesh_key"])})
    point.averaging = "circumferential"
    sim.settings["ring_points"] = 8
    stale = openfoam.run(sim, [*obs, point], geom, cases)  # same iterations: satisfied, but it never sampled the ring
    assert len(calls) == 1 and stale["observables"]["p2"]["status"] == "unavailable"
    assert any("finished before its sampling changed" in e for e in stale["errors"])
    assert load_json(case / "result.json")["solve_key_form"] == openfoam.SOLVE_KEY_FORM
    sim.settings["iterations"] = 40
    resumed = openfoam.run(sim, [*obs, point], geom, cases)
    assert resumed["status"] == "ok" and calls[-1] == ["0", "20"]  # resumed from 20, not wiped
    p2 = resumed["observables"]["p2"]
    assert p2["value"] == pytest.approx(
        1.2 * (1.0 + 1e-4 * 36.5)
    )  # the ring mean over the run's tail: iterations 33-40
    assert p2["drift"] == [
        pytest.approx(8e-4 / (1.0 + 36.5e-4), rel=1e-6)
    ]  # against 25-32: the ring holds both windows
    rise = resumed["observables"]["rise"]
    assert rise["value"] == pytest.approx(1.2) and rise["drift"] == [0.0]


def test_a_wall_resolved_level_is_held_to_the_y_plus_limits_from_its_post_solve_log(tmp_path, monkeypatch):
    sim, geom, obs, cases = _runnable_duct(tmp_path, yplus_area_max=2.0, yplus_peak_max=5.0)
    sim.levels = lambda: [NS(factor=1.0, label="1", regions={}, iterations=None)]
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "mock")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *a: True)
    from opencad.sim import openfoam_cfmesh

    cfmesh = openfoam_cfmesh.case
    monkeypatch.setattr(openfoam_cfmesh, "case", lambda *a, **kw: {**cfmesh(*a, **kw), "wall_resolved": True})
    area = {"value": 1.7}

    def execute(image, argv, **kw):
        case = next(iter(kw["mounts"]))
        r = _solve(case)
        (case / "log.yPlus").write_text(
            f"    patch walls y+ : min = 0.1, max = 4.0, average = 1.9\n    areaAverage(walls) of yPlus = {area['value']}\n"
        )
        return r

    monkeypatch.setattr(openfoam.runtime, "run", execute)
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "ok" and result["runs"][0]["yplus"]["walls"]["area_average"] == 1.7
    area["value"] = 2.5
    sim.settings["iterations"] = 30
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "failed" and "exceeds y+ limits" in result["error"]
