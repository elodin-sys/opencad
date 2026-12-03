"""OpenFOAM adapter: case writing on a box duct (no container), and on a synthetic mixer with an inlet and an outlet, snappyHexMesh
from the labelled fluid STL, MRF rotor zone, patch pressures, mass balance and rotor torque (needs a running container runtime with
the OpenFOAM image; about 3 minutes)."""

import copy
import math
import shutil
from types import SimpleNamespace

import numpy as np
import pytest
import yaml
from test_assembly_pipeline import CONTRACT as MIXER

from opencad.assembly import AsmCtx
from opencad.schemas import AssemblyContract
from opencad.sim import openfoam, runtime

RT = runtime.detect()
CONTAINER = pytest.mark.skipif(
    RT is None or not runtime.has_image(openfoam.IMAGE, RT), reason="no container runtime or OpenFOAM image"
)


def _box_stl(path, size, inward: bool = False) -> None:
    """ASCII STL of the box [0, size] (mm) with regions inlet (x = 0), outlet (x = max) and walls, triangles facing outward."""
    lx, ly, lz = size
    quads = {
        "inlet": [((0, 0, 0), (0, 0, lz), (0, ly, lz), (0, ly, 0))],
        "outlet": [((lx, 0, 0), (lx, ly, 0), (lx, ly, lz), (lx, 0, lz))],
        "walls": [
            ((0, 0, 0), (lx, 0, 0), (lx, 0, lz), (0, 0, lz)),
            ((0, ly, 0), (0, ly, lz), (lx, ly, lz), (lx, ly, 0)),
            ((0, 0, 0), (0, ly, 0), (lx, ly, 0), (lx, 0, 0)),
            ((0, 0, lz), (lx, 0, lz), (lx, ly, lz), (0, ly, lz)),
        ],
    }
    lines = []
    for region, qs in quads.items():
        lines.append(f"solid {region}")
        for a, b, c, d in qs:
            for tri in ((a, b, c), (a, c, d)):
                tri = tri[::-1] if inward else tri
                lines += [
                    "  facet normal 0 0 0",
                    "    outer loop",
                    *(f"      vertex {x} {y} {z}" for x, y, z in tri),
                    "    endloop",
                    "  endfacet",
                ]
        lines.append(f"endsolid {region}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _duct(tmp_path, size=(1000.0, 100.0, 100.0), inward=False, **settings):
    _box_stl(tmp_path / "boundaries" / "air.stl", size, inward)
    contract = SimpleNamespace(
        boundaries=[
            SimpleNamespace(name=n, role=r, body="air")
            for n, r in (("inlet", "inlet"), ("outlet", "outlet"), ("walls", "wall"))
        ],
        fluid_volumes=[SimpleNamespace(name="air", body="air", seed=[s / 2 for s in size])],
    )
    geom = SimpleNamespace(
        contract=contract,
        actx=SimpleNamespace(results_dir=tmp_path),
        fluid=lambda _: {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": list(size), "volume": float(np.prod(size))},
    )
    sim = SimpleNamespace(
        id="cfd",
        inputs={"fluidDensity": SimpleNamespace(value=1.2), "fluidViscosity": SimpleNamespace(value=1.8e-5)},
        settings={"inlet_diameter_mm": 100.0, **settings},
    )
    return sim, geom


def _case(tmp_path, sim, geom, cell_mm=1.0, **kw):
    return openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor=None,
        cell_mm=cell_mm,
        flow_m3s=0.01,
        omega=0.0,
        probes=[],
        iterations=10,
        procs=1,
        **kw,
    )


def test_background_is_coarsened_under_its_cap_and_the_fluid_refined_back(tmp_path):
    sim, geom = _duct(tmp_path)
    info = _case(tmp_path, sim, geom)
    snappy = (tmp_path / "case" / "system" / "snappyHexMeshDict").read_text()
    assert (
        info["inside_level"] == 1
        and info["cell_background_mm"] == 2.0
        and np.prod(info["cells_background"]) <= openfoam.BACKGROUND_CELLS_MAX
    )
    assert (
        "fluid { mode inside; levels ((1e15 1)); }" in snappy
        and "walls { level (2 2);" in snappy
        and "addLayers false" in snappy
    )
    assert (
        info["wall_cell_mm"] == 0.5 and info["cells_estimate"] > 1e7
    )  # the fluid at 1 mm is 1e7 cells whatever the box
    sim, geom = _duct(tmp_path / "b", background_cells_max=1e9)
    info = _case(tmp_path / "b", sim, geom)
    assert (
        info["inside_level"] == 0
        and info["cell_background_mm"] == 1.0
        and "mode inside" not in (tmp_path / "b" / "case" / "system" / "snappyHexMeshDict").read_text()
    )


def test_steady_mesher_ignores_external_mesh_patches(tmp_path):
    sim, geom = _duct(tmp_path)
    geom.contract.boundaries.append(
        SimpleNamespace(name="amiR", role="interface", body="air", select="mesh_patch")
    )
    _case(tmp_path, sim, geom)
    snappy = (tmp_path / "case" / "system" / "snappyHexMeshDict").read_text()
    assert "amiR" not in snappy


def test_a_rotating_wall_spins_with_the_rotor_outside_its_zone(tmp_path, monkeypatch):
    """MRF sets the velocity only on the zone's faces; the rest of a rotating wall (a drum past the zone) carries the rotor speed itself."""
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0))
    geom.contract.boundaries[2].role = "rotating_wall"
    geom.joint_of = lambda _: SimpleNamespace(name="spin")
    geom.joint_axis = lambda _: (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]))
    geom.radial_extent = lambda _: (0.0, 10.0)
    geom.bbox = lambda _: (np.array([40.0, 15.0, 15.0]), np.array([60.0, 35.0, 35.0]))
    monkeypatch.setattr(openfoam, "blade_bands", lambda *a: [])
    openfoam.write_case(
        tmp_path / "case",
        sim=sim,
        geom=geom,
        fluid="air",
        rotor="hub",
        cell_mm=5.0,
        flow_m3s=0.01,
        omega=100.0,
        probes=[],
        iterations=10,
        procs=1,
    )
    u = (tmp_path / "case" / "0" / "U").read_text()
    assert (
        "walls { type rotatingWallVelocity; origin (0 0.025 0.025); axis (1 0 0); omega 100; value uniform (0 0 0); }"
        in u
    )
    assert "nonRotatingPatches (inlet outlet)" in (tmp_path / "case" / "constant" / "MRFProperties").read_text()


def test_prism_layers_and_the_inlet_turbulence_are_written(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), layers=3, final_layer_thickness=0.4)
    info = _case(tmp_path, sim, geom, turbulence_pct=7.0)
    snappy = (tmp_path / "case" / "system" / "snappyHexMeshDict").read_text()
    assert (
        "addLayers true" in snappy
        and "walls { nSurfaceLayers 3; }" in snappy
        and "inlet { nSurfaceLayers" not in snappy
        and "finalLayerThickness 0.4" in snappy
    )
    k = float((tmp_path / "case" / "0" / "k").read_text().split("internalField uniform ")[1].split(";")[0])
    assert info["inlet_turbulence_pct"] == 7.0 and k == pytest.approx(1.5 * (0.07 * info["u_inlet"]) ** 2)
    case = SimpleNamespace(values={"inletTurbulencePct": 4.0})
    assert (
        openfoam.inlet_turbulence(sim, case) == 4.0
        and openfoam.inlet_turbulence(sim, SimpleNamespace(values={})) == 5.0
    )
    sim.settings["turbulence_key"] = "tu"
    assert openfoam.inlet_turbulence(sim, case) == 5.0


def test_an_inside_out_fluid_surface_is_refused(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), inward=True)
    with pytest.raises(ValueError, match="face inward"):
        _case(tmp_path, sim, geom)


def test_a_run_killed_for_memory_is_retried_once_at_twice_the_memory(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        openfoam.runtime,
        "run",
        lambda image, argv, **kw: calls.append(kw["memory"]) or {"code": 137 if len(calls) == 1 else 0},
    )
    r = openfoam.container_run("img", tmp_path, rt="docker", procs=8, need_gb=8.5, mem_cap=40.0, settings={})
    assert calls == ["17G", "34G"] and r == {"code": 0, "memory": "34G"}
    calls.clear()
    assert (
        openfoam.container_run("img", tmp_path, rt="docker", procs=8, need_gb=30.0, mem_cap=40.0, settings={})["code"]
        == 137
    )
    assert calls == ["40G"]
    calls.clear()
    openfoam.container_run("img", tmp_path, rt="docker", procs=8, need_gb=8.5, mem_cap=40.0, settings={"memory": "16G"})
    assert calls == ["16G"]


def test_a_changed_case_starts_clean(tmp_path):
    """A later time directory would make snappyHexMesh (startFrom latestTime) write its mesh there, leaving constant/polyMesh the box."""
    for d in (
        "0",
        "1500/polyMesh",
        "processor0/1500",
        "postProcessing/pIn_inlet/0",
        "constant/polyMesh",
        "constant/triSurface",
        "system",
    ):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "result.json").write_text("{}")
    openfoam.fresh(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["0", "constant", "system"] and [
        p.name for p in (tmp_path / "constant").iterdir()
    ] == ["triSurface"]


def test_a_run_whose_driver_died_is_recovered_only_with_its_own_inputs(tmp_path):
    (tmp_path / "started.json").write_text('{"solve_key": "k", "mesh_key": "mesh", "processes": 8}')
    (tmp_path / "log.simpleFoam").write_text("Time = 3000\n\nEnd\n\nFinalising parallel run\n")
    (tmp_path / "log.reconstructPar").write_text("Reconstructing\n\nEnd\n")
    assert not openfoam.recovered(tmp_path, "k", 3000, 8)  # no 3000 time directory: the solver stopped short
    (tmp_path / "3000").mkdir()
    assert openfoam.recovered(tmp_path, "k", 3000, 8) and not openfoam.recovered(tmp_path, "other", 3000, 8)
    (tmp_path / "log.reconstructPar").write_text("Reconstructing\n")
    assert not openfoam.recovered(tmp_path, "k", 3000, 8) and not openfoam.recovered(tmp_path, "k", 3000, 1)


def test_a_finished_case_is_adopted_from_the_previous_attempt_only_when_its_inputs_match(tmp_path):
    case, old = tmp_path / "sim" / "cfd" / "run-level-1", tmp_path / "sim.prev" / "cfd" / "run-level-1"
    for d in (case, old):
        (d / "system").mkdir(parents=True)
    (old / "result.json").write_text(
        '{"solve_key": "abc", "mesh_key": "mesh", "iterations": 3000, "stop_reason": "iterations"}'
    )
    (old / "log.simpleFoam").write_text("End")
    openfoam.adopt(case, old, "xyz", 3000, 8)
    assert not (case / "log.simpleFoam").exists() and old.exists()
    openfoam.adopt(case, old, "abc", 3000, 8)
    assert (case / "log.simpleFoam").read_text() == "End" and not old.exists()


def test_a_run_finished_elsewhere_is_adopted_by_its_start_marker(tmp_path):
    """A case run on another host and copied back has its start marker and logs but no result.json."""
    case, old = tmp_path / "sim" / "cfd" / "run-level-1", tmp_path / "sim.prev" / "cfd" / "run-level-1"
    for d in (case, old / "3000"):
        d.mkdir(parents=True)
    (old / "started.json").write_text('{"solve_key": "abc", "mesh_key": "mesh", "processes": 8}')
    (old / "log.simpleFoam").write_text("Time = 3000\n\nEnd\n")
    (old / "log.reconstructPar").write_text("Reconstructing\n\nEnd\n")
    openfoam.adopt(case, old, "xyz", 3000, 8)
    assert old.exists()
    openfoam.adopt(case, old, "abc", 3000, 8)
    assert (case / "3000").is_dir() and not old.exists()


@CONTAINER
def test_snappy_refines_only_inside_a_tip_annulus(tmp_path, monkeypatch):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0))
    sim.regions = [
        SimpleNamespace(name="tip", shape="rotor_tip", body=None, inside_mm=2.0, outside_mm=2.0, axial_margin_mm=0.0)
    ]
    monkeypatch.setattr(
        openfoam, "tip_band", lambda *a: (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]), 15.0, 20.0, 80.0)
    )
    cells = {}
    for name, regions in (("plain", None), ("tip", {"tip": 1})):
        case = tmp_path / name
        openfoam.write_case(
            case / "case",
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
            regions=regions,
        )
        (case / "case" / "Allrun").write_text(
            f"source {openfoam.BASHRC}\nset -e\ncd /case\nblockMesh > log.blockMesh 2>&1\n"
            "snappyHexMesh -overwrite > log.snappyHexMesh 2>&1\ncheckMesh > log.checkMesh 2>&1 || true\n"
        )
        r = runtime.run(
            openfoam.IMAGE,
            ["bash", "/case/Allrun"],
            mounts={case / "case": "/case"},
            workdir="/case",
            rt=RT,
            cpus=2,
            memory="4G",
            timeout=600,
        )
        assert r["code"] == 0, (case / "case" / "log.snappyHexMesh").read_text()[-2000:]
        cells[name] = openfoam.parse_results(case / "case", 1.2, 0.0)["cells"]
    annulus = math.pi * (17.0**2 - 13.0**2) * 60.0 / 1.25**3  # cells of 1.25 mm filling the annulus
    assert cells["plain"] + 0.5 * annulus < cells["tip"] < cells["plain"] + 3 * annulus, cells


def test_a_blade_row_on_a_spinning_drum_gets_its_own_mrf_band(tmp_path):
    import trimesh

    # a drum r 20 on the spinning joint; a row fixed to it with blades out to r 90 over z 40 ... 50 and a sleeve r 60 back to z 80
    row = trimesh.util.concatenate(
        [
            trimesh.creation.cylinder(90.0, 10.0, transform=trimesh.transformations.translation_matrix([0, 0, 45])),
            trimesh.creation.cylinder(60.0, 30.0, transform=trimesh.transformations.translation_matrix([0, 0, 65])),
        ]
    )
    row.export(tmp_path / "row.stl")
    joints = [
        SimpleNamespace(name="spin", parent="case", child="drum", closure=False),
        SimpleNamespace(name="rowOnDrum", parent="drum", child="row", closure=False),
    ]
    geom = SimpleNamespace(
        contract=SimpleNamespace(joints=joints),
        joint_of=lambda b: next(j for j in joints if j.child == b),
        stl=lambda b: tmp_path / f"{b}.stl",
    )
    sim = SimpleNamespace(bodies=["air", "drum", "row"], settings={})
    [(p1, p2, r)] = openfoam.blade_bands(sim, geom, "drum", "air", np.zeros(3), np.array([0.0, 0.0, 1.0]))
    assert (
        p1[2] == pytest.approx((40 - 2.7) * 1e-3)
        and p2[2] == pytest.approx((50 + 2.7) * 1e-3)
        and r == pytest.approx(92.7e-3)
    )  # the sleeve stays out


CONTRACT = copy.deepcopy(MIXER)
CONTRACT["fluid_volumes"][0]["caps"].append(
    {"name": "outletCap", "point": [30.0, 0.0, 15.0], "normal": [1.0, 0.0, 0.0]}
)
CONTRACT["fluid_volumes"][0]["volume"] = None
CONTRACT["boundaries"].insert(
    1,
    {
        "name": "outlet",
        "role": "outlet",
        "body": "fluid",
        "select": "plane",
        "point": [30.0, 0.0, 15.0],
        "normal": [1.0, 0.0, 0.0],
    },
)
CONTRACT["observables"] = [
    {"id": "rise", "quantity": "pressure_rise", "unit": "Pa", "simulation": "cfd", "case": "run"},
    {"id": "torque", "quantity": "torque", "unit": "N m", "simulation": "cfd", "case": "run"},
]
CONTRACT["operating_cases"] = [{"id": "run", "values": {"flowLMin": 2.0, "speedRpm": 3000.0}}]
CONTRACT["simulations"] = [
    {
        "id": "cfd",
        "physics": "cfd_steady",
        "solver": "openfoam",
        "cases": ["run"],
        "bodies": ["fluid", "rotor"],
        "outputs": ["rise", "torque"],
        "inputs": {
            "fluidDensity": {"value": 1000.0, "unit": "kg/m3", "provenance": "defaulted", "rationale": "test"},
            "fluidViscosity": {"value": 1e-3, "unit": "Pa s", "provenance": "defaulted", "rationale": "test"},
        },
        "settings": {
            "flow_key": "flowLMin",
            "speed_key": "speedRpm",
            "cell_mm": 2.5,
            "iterations": 150,
            "processes": 4,
            "memory": "8G",
        },
        "refinement": [1.0],
    }
]
SOURCE = """from build123d import Align, Axis, Box, Cylinder, Location, Pos, import_step

housing = import_step("inputs/t-mixer-housing.step")
rotor = import_step("inputs/t-mixer-rotor.step").moved(Location((0, 0, 15)))
region = Box(60, 40, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) - housing - rotor
fluid = next(s for s in region.solids() if s.is_inside((0, 10, 15)))
result = [housing, rotor, fluid]
placements = {
    "housing": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
    "rotor": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 15], [0, 0, 0, 1]],
    "fluid": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
}
"""


@CONTAINER
def test_mrf_case_runs_and_balances_mass(tmp_path, monkeypatch):
    from build123d import Align, Axis, Box, Cylinder, Pos, export_step

    from opencad.assembly import domains, simulate, verify
    from opencad.backends.registry import set_backend
    from opencad.sim import azure_cfd

    # The pipeline dispatches CFD to the managed Azure worker, whose guest runs this same adapter; here the local container stands in.
    monkeypatch.setattr(azure_cfd, "dispatch", lambda s, obs, geom, cases: simulate.adapter(s.solver).run(s, obs, geom, cases))

    set_backend("build123d")
    part_dir = tmp_path / "parts" / "t-mixer"
    (part_dir / "inputs").mkdir(parents=True)
    housing = Box(60, 40, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) - Pos(0, 0, 4) * Box(
        52, 32, 22, align=(Align.CENTER, Align.CENTER, Align.MIN)
    )
    housing -= Pos(0, 0, 26) * Cylinder(5, 4, align=(Align.CENTER, Align.CENTER, Align.MIN))
    housing -= Pos(28, 0, 15) * Cylinder(4, 4, rotation=(0, 90, 0))
    export_step(housing, str(part_dir / "inputs" / "t-mixer-housing.step"))
    export_step(Box(20, 4, 10), str(part_dir / "inputs" / "t-mixer-rotor.step"))
    (part_dir / "main.py").write_text(SOURCE, encoding="utf-8")
    design = tmp_path / "designs" / "t-mixer"
    design.mkdir(parents=True)
    (design / "assembly.yaml").write_text(yaml.safe_dump(CONTRACT), encoding="utf-8")
    actx = AsmCtx(
        "t-mixer",
        design,
        AssemblyContract.model_validate(CONTRACT),
        tmp_path / "results" / "t-mixer",
        part_dir,
        "build123d",
    )
    actx.results_dir.mkdir(parents=True)
    actx.write_stage("verify", verify.run(actx))
    dom = domains.run(actx)
    actx.write_stage("domains", dom)
    assert dom["fluids"]["fluid"]["sealed"] and dom["boundaries"]["fluid"]["ok"], dom
    sim = simulate.run(actx)
    cfd = sim["simulations"]["cfd"]
    assert cfd["status"] == "ok", cfd.get("error")
    run = cfd["runs"][0]
    assert run["mesh_ok"] and run["cells"] > 1000, run
    assert cfd["conservation"]["mass_balance"]["value"] < 0.02, cfd["conservation"]
    rise, torque = sim["observables"]["rise"]["value"], sim["observables"]["torque"]["value"]
    assert math.isfinite(rise) and math.isfinite(torque) and torque > 0, (
        rise,
        torque,
    )  # driving torque: the flow takes power from the rotor
    _ = Axis


def test_patch_levels_override_each_surface_and_keep_the_rotating_increment(tmp_path):
    sim, geom = _duct(tmp_path, surface_level=1, level_inlet=0, level_walls=3)
    geom.contract.boundaries[2].role = "rotating_wall"
    info = _case(tmp_path, sim, geom)
    snappy = (tmp_path / "case" / "system" / "snappyHexMeshDict").read_text()
    assert info["inside_level"] == 1
    assert "inlet { level (1 1);" in snappy
    assert "outlet { level (2 2);" in snappy
    assert "walls { level (4 5);" in snappy


@pytest.mark.parametrize(
    "shape, geometry",
    [
        ("cylinder", {"point1": [100, 50, 50], "point2": [200, 50, 50], "radius": 20}),
        ("box", {"min": [100, 30, 30], "max": [200, 70, 70]}),
    ],
)
def test_absolute_regions_use_interior_level_and_preserve_relative_default(tmp_path, shape, geometry):
    from opencad.schemas import RefinementRegion

    sim, geom = _duct(tmp_path, surface_level=1, level_walls=4)
    sim.regions = [RefinementRegion(name="bladeRow", shape=shape, surface_level=3, **geometry)]
    info = _case(tmp_path, sim, geom, regions={"bladeRow": 2})
    snappy = (tmp_path / "case" / "system" / "snappyHexMeshDict").read_text()
    assert info["inside_level"] == 1
    assert "bladeRow { mode inside; levels ((1e15 4)); }" in snappy
    assert info["refinement_regions"]["bladeRow"]["cell_mm"] == pytest.approx(0.125)
    sim.regions[0].surface_level = None
    info = _case(tmp_path, sim, geom, regions={"bladeRow": 2})
    assert info["refinement_regions"]["bladeRow"]["level"] == 7  # finest patch 5 plus two relative levels
    assert info["refinement_regions"]["bladeRow"]["cell_mm"] == pytest.approx(0.015625)


def _smoke_triangles(case_dir, regions):
    path = case_dir / "constant" / "triSurface" / "fluid.stl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for patch, triangles in regions.items():
        lines.append(f"solid {patch}")
        for tri in triangles:
            lines += [
                "facet normal 0 0 0",
                "outer loop",
                *(f"vertex {x} {y} {z}" for x, y, z in tri),
                "endloop",
                "endfacet",
            ]
        lines.append(f"endsolid {patch}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_smoke_precheck_reports_patch_and_number_of_outside_triangles(tmp_path):
    inside = [(0, 0, 0.2), (0.2, 0, 0.2), (0, 0.2, 0.8)]
    outside = [(2, 0, 0.2), (2.2, 0, 0.2), (2, 0.2, 0.8)]
    _smoke_triangles(tmp_path, {"rotor1Wall": [inside, outside], "casingWall": [outside]})
    info = {
        "patches": {"rotor1Wall": "rotating_wall", "casingWall": "wall"},
        "mrf_cylinders": [{"p1": [0, 0, 0], "p2": [0, 0, 1], "radius": 1}],
    }
    checks = openfoam.rotating_triangles_outside(tmp_path, info)
    assert checks == [{"patch": "rotor1Wall", "triangles_outside": 1, "ok": False}]


def test_smoke_precheck_checks_triangle_interior_across_cylinder_union(tmp_path):
    # Each vertex lies inside a cylinder, but the triangle bridges an uncovered axial gap.
    _smoke_triangles(tmp_path, {"rowWall": [[(0, 0, 0.5), (0.2, 0, 0.5), (0, 0.2, 2.5)]]})
    info = {
        "patches": {"rowWall": "rotating_wall"},
        "mrf_cylinders": [
            {"p1": [0, 0, 0], "p2": [0, 0, 1], "radius": 1},
            {"p1": [0, 0, 2], "p2": [0, 0, 3], "radius": 1},
        ],
    }
    assert openfoam.rotating_triangles_outside(tmp_path, info) == [
        {"patch": "rowWall", "triangles_outside": 1, "ok": False}
    ]


def test_smoke_precheck_counts_but_accepts_a_rotating_surface_of_revolution_outside_the_zones(tmp_path):
    # a disc face beyond the blade-row cylinder (normal along the axis) and a drum strip (normal radial) are valid rotating walls;
    # a blade-like triangle in a meridional plane (normal circumferential) outside the zones is not
    disc = [(1.2, 0, 1.5), (1.3, 0, 1.5), (1.2, 0.1, 1.5)]
    # A coarse cylinder facet: its normal is radial at the facet centre but
    # differs by >0.05 from each endpoint's radial direction.
    drum = [(1.5, 0, 1.2), (1.5, 0, 1.4), (1.483, 0.225, 1.2)]
    blade = [(1.2, 0, 1.2), (1.6, 0, 1.2), (1.2, 0, 1.6)]
    _smoke_triangles(tmp_path, {"rotorWall": [disc, drum], "bladeWall": [blade]})
    info = {
        "patches": {"rotorWall": "rotating_wall", "bladeWall": "rotating_wall"},
        "mrf_cylinders": [{"p1": [0, 0, 0], "p2": [0, 0, 1], "radius": 1}],
    }
    assert openfoam.rotating_triangles_outside(tmp_path, info) == [
        {"patch": "rotorWall", "triangles_outside": 0, "ok": True, "revolved_outside": 2},
        {"patch": "bladeWall", "triangles_outside": 1, "ok": False},
    ]


def test_smoke_precheck_accepts_triangle_fully_inside_mrf_cylinder(tmp_path):
    _smoke_triangles(tmp_path, {"rowWall": [[(0, 0, 0.5), (0.2, 0, 0.5), (0, 0.2, 2.5)]]})
    info = {"patches": {"rowWall": "rotating_wall"}, "mrf_cylinders": [{"p1": [0, 0, 0], "p2": [0, 0, 3], "radius": 1}]}
    assert openfoam.rotating_triangles_outside(tmp_path, info) == [
        {"patch": "rowWall", "triangles_outside": 0, "ok": True}
    ]


def test_smoke_geometry_failure_stops_before_meshing_or_ladder(tmp_path, monkeypatch):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), cell_mm=5.0, fluid="air", rotor="hub", processes=2)
    geom.contract.boundaries[2].role = "rotating_wall"
    geom.joint_of = lambda _: SimpleNamespace(name="spin", rotates=True, drive=SimpleNamespace(speed=1000.0))
    geom.joint_axis = lambda _: (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]))
    geom.radial_extent = lambda _: (0.0, 10.0)
    geom.bbox = lambda _: (np.array([40.0, 15.0, 15.0]), np.array([60.0, 35.0, 35.0]))
    geom.work_dir = lambda name: tmp_path / "sim" / name
    geom.previous_dir = lambda name: tmp_path / "sim.prev" / name
    sim.inputs["flowRate"] = SimpleNamespace(value=0.01)
    sim.bodies = ["air", "hub"]
    sim.cases = []
    sim.regions = []
    sim.levels = lambda: [SimpleNamespace(factor=1.0, label="1", regions={}, iterations=None)]
    monkeypatch.setattr(openfoam, "blade_bands", lambda *a: [])
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "container")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *a: True)
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    calls = []
    monkeypatch.setattr(openfoam.runtime, "run", lambda *a, **kw: calls.append(kw) or {"code": 0})
    result = openfoam.run(sim, [], geom, {})
    assert result["status"] == "failed" and "walls" in result["error"]
    assert calls == []
    assert (geom.work_dir(sim.id) / "case-smoke").is_dir()
    assert not list(geom.work_dir(sim.id).glob("*level*"))


def test_split_keys_exclude_execution_controls_and_track_their_inputs(tmp_path):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0))
    _case(tmp_path, sim, geom)
    case = tmp_path / "case"

    def keys():
        return openfoam._mesh_key(case), openfoam._solve_key(case)

    original = keys()
    (case / "Allrun").write_text("different launch commands\n")
    (case / "system" / "decomposeParDict").write_text("numberOfSubdomains 32; method scotch;\n")
    control = case / "system" / "controlDict"
    text = control.read_text()
    control.write_text(text.replace("endTime 10;", "endTime 50;").replace("writeInterval 250;", "writeInterval 500;"))
    assert keys() == original
    (case / "0" / "cellToRegion").write_text("written by the mesh stage after the key is recorded\n")
    assert keys() == original
    snappy = case / "system" / "snappyHexMeshDict"
    old_snappy = snappy.read_text()
    snappy.write_text(old_snappy.replace("nCellsBetweenLevels 2;", "nCellsBetweenLevels 3;"))
    mesh_changed = keys()
    assert mesh_changed[0] != original[0] and mesh_changed[1] != original[1]
    snappy.write_text(old_snappy)
    schemes = case / "system" / "fvSchemes"
    schemes.write_text(schemes.read_text().replace("Gauss linearUpwind limited", "Gauss upwind"))
    solve_changed = keys()
    assert solve_changed[0] == original[0] and solve_changed[1] != original[1]


def test_matching_mesh_survives_changed_solve_inputs(tmp_path):
    from opencad.io import dump_json

    for path in (
        "constant/polyMesh",
        "250",
        "processor0/constant/polyMesh",
        "processor0/250",
        "postProcessing/pIn_inlet/0",
    ):
        (tmp_path / path).mkdir(parents=True)
    for prefix in ("", "processor0/"):
        (tmp_path / prefix / "constant/polyMesh/boundary").write_text("mesh unchanged")
    (tmp_path / "mesh.key").write_text("mesh")
    (tmp_path / "log.snappyHexMesh").write_text("old meshing log")
    (tmp_path / "log.simpleFoam").write_text("old solver log")
    dump_json(tmp_path / "started.json", {"mesh_key": "mesh", "solve_key": "old", "processes": 1})
    openfoam.fresh(tmp_path, "mesh", "new")
    assert openfoam.mesh_ready(tmp_path, "mesh")
    assert (tmp_path / "constant/polyMesh/boundary").read_text() == "mesh unchanged"
    assert (tmp_path / "processor0/constant/polyMesh/boundary").read_text() == "mesh unchanged"
    assert (tmp_path / ".solve-reset").exists()
    assert (tmp_path / "log.snappyHexMesh").read_text() == "old meshing log"
    assert not any(
        (tmp_path / name).exists()
        for name in ("250", "processor0/250", "postProcessing", "log.simpleFoam", "started.json")
    )


def test_matching_partial_solve_resumes_from_its_checkpoint(tmp_path):
    from opencad.io import dump_json

    for path in (
        "constant/polyMesh",
        "250",
        "processor0/constant/polyMesh",
        "processor0/250",
        "postProcessing/pIn_inlet/0",
    ):
        (tmp_path / path).mkdir(parents=True)
    (tmp_path / "constant/polyMesh/boundary").write_text("mesh")
    (tmp_path / "mesh.key").write_text("mesh")
    (tmp_path / "250/U").write_bytes(b"checkpoint\x00data")
    (tmp_path / "processor0/250/U").write_bytes(b"rank checkpoint\x00data")
    (tmp_path / "log.simpleFoam").write_text("Time = 250\nKilled\n")
    dump_json(tmp_path / "started.json", {"mesh_key": "mesh", "solve_key": "solve", "processes": 1})
    openfoam.fresh(tmp_path, "mesh", "solve")
    assert (tmp_path / "250/U").read_bytes() == b"checkpoint\x00data"
    assert (tmp_path / "processor0/250/U").read_bytes() == b"rank checkpoint\x00data"
    assert (tmp_path / "postProcessing/pIn_inlet/0").is_dir()
    assert (tmp_path / "log.simpleFoam").read_text() == "Time = 250\nKilled\n"
    assert not (tmp_path / ".solve-reset").exists()


def test_recovered_accepts_observable_convergence_before_requested_end(tmp_path):
    from opencad.io import dump_json

    dump_json(tmp_path / "started.json", {"mesh_key": "mesh", "solve_key": "solve", "processes": 2})
    (tmp_path / "350").mkdir()
    (tmp_path / "log.simpleFoam").write_text(
        "Time = 350\nrunTimeControl observableConvergence write:\n    Satisfied\n\nEnd\n"
    )
    assert not openfoam.recovered(tmp_path, "solve", 1500, 2)
    (tmp_path / "log.reconstructPar").write_text("Reconstructed\n\nEnd\n")
    assert openfoam.recovered(tmp_path, "solve", 1500, 2)
    assert not openfoam.recovered(tmp_path, "solve", 1500, 2, force_iteration_limit=True)
    assert not openfoam.recovered(tmp_path, "different", 1500, 2)


@pytest.mark.parametrize("produced, requested, accepted", [(1, 8, True), (8, 1, False)])
def test_recovered_uses_producer_ranks_to_require_reconstruction(tmp_path, produced, requested, accepted):
    from opencad.io import dump_json

    dump_json(tmp_path / "started.json", {"mesh_key": "mesh", "solve_key": "solve", "processes": produced})
    (tmp_path / "350").mkdir()
    (tmp_path / "log.simpleFoam").write_text("Time = 350\n\nEnd\n")
    assert openfoam.recovered(tmp_path, "solve", 350, requested) is accepted
    (tmp_path / "log.reconstructPar").write_text("\nEnd\n")
    assert openfoam.recovered(tmp_path, "solve", 350, requested)


def test_recovered_requires_the_latest_solver_time_to_be_reconstructed(tmp_path):
    from opencad.io import dump_json

    dump_json(tmp_path / "started.json", {"mesh_key": "mesh", "solve_key": "solve", "processes": 2})
    (tmp_path / "250").mkdir()
    (tmp_path / "log.simpleFoam").write_text(
        "Time = 350\nrunTimeControl observableConvergence write:\nSatisfied\n\nEnd\n"
    )
    (tmp_path / "log.reconstructPar").write_text("\nEnd\n")
    assert not openfoam.recovered(tmp_path, "solve", 1500, 2)
    (tmp_path / "350").mkdir()
    assert openfoam.recovered(tmp_path, "solve", 1500, 2)


def test_old_single_hash_records_are_readable_but_do_not_match(tmp_path):
    case, old = tmp_path / "case", tmp_path / "old"
    case.mkdir()
    (old / "3000").mkdir(parents=True)
    (old / "started.json").write_text('{"hash": "same"}')
    (old / "result.json").write_text('{"hash": "same", "run": {"code": 0}}')
    (old / "log.simpleFoam").write_text("Time = 3000\n\nEnd\n")
    assert not openfoam.recovered(old, "same", 3000, 1)
    openfoam.adopt(case, old, "same", 3000, 1)
    assert old.exists() and not (case / "result.json").exists()


def test_finished_case_requires_enough_iterations_or_its_own_convergence(tmp_path):
    from opencad.io import dump_json

    case = tmp_path / "sim" / "cfd" / "run-level-1"
    case.mkdir(parents=True)
    geom = SimpleNamespace(
        work_dir=lambda sid: tmp_path / "sim" / sid, previous_dir=lambda sid: tmp_path / "sim.prev" / sid
    )
    result = {"mesh_key": "mesh", "solve_key": "solve", "iterations": 350, "stop_reason": "iterations"}
    dump_json(case / "result.json", result)
    assert openfoam.finished(geom, "cfd", case.name, "solve", 300, 16) == str(case)
    assert openfoam.finished(geom, "cfd", case.name, "solve", 500, 16) is None
    result["stop_reason"] = "observable_convergence"
    dump_json(case / "result.json", result)
    assert openfoam.finished(geom, "cfd", case.name, "solve", 500, 16) == str(case)
    assert openfoam.finished(geom, "cfd", case.name, "solve", 500, 16, force_iteration_limit=True) is None
    assert openfoam.finished(geom, "cfd", case.name, "other", 300, 16) is None


def _runnable_duct(tmp_path, **settings):
    from opencad.schemas import RefinementLevel

    sim, geom = _duct(
        tmp_path,
        size=(100.0, 50.0, 50.0),
        fluid="air",
        flow_key="flow",
        speed_key="speed",
        cell_mm=10.0,
        iterations=20,
        processes=2,
        **settings,
    )
    sim.bodies, sim.regions, sim.cases = ["air"], [], ["run"]
    sim.levels = lambda: [RefinementLevel(factor=f) for f in (1.0, 0.8, 0.6)]
    geom.work_dir = lambda sid: tmp_path / "sim" / sid
    geom.previous_dir = lambda sid: tmp_path / "sim.prev" / sid
    geom.joint_of = lambda _: None
    obs = [SimpleNamespace(id="rise", quantity="pressure_rise", location=None, case="run", unit="Pa")]
    cases = {"run": SimpleNamespace(values={"flow": 2.0, "speed": 0.0})}
    return sim, geom, obs, cases


def _write_mock_solve(case):
    """Synthetic solver files keep the adapter's real parsers and reuse checks in the fast execution tests."""
    (case / "constant/polyMesh").mkdir(parents=True, exist_ok=True)
    (case / "constant/polyMesh/boundary").write_text("inlet { nFaces 10; } outlet { nFaces 10; } walls { nFaces 100; }")
    (case / "mesh.key").write_text(openfoam._mesh_key(case))
    for name, value in (("pIn_inlet", 1.0), ("pOut_outlet", 2.0), ("qIn_inlet", -0.001), ("qOut_outlet", 0.001)):
        directory = case / "postProcessing" / name / "0"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "surfaceFieldValue.dat").write_text("".join(f"{i} {value}\n" for i in range(1, 21)))
    (case / "log.simpleFoam").write_text("".join(f"Time = {i}\n" for i in range(1, 21)) + "\nEnd\n")
    (case / "log.reconstructPar").write_text("\nEnd\n")
    (case / "log.checkMesh").write_text("cells: 2000\nMesh OK.\n")
    (case / "20").mkdir(exist_ok=True)
    return {
        "code": 0,
        "runtime": "mock",
        "image": openfoam.IMAGE,
        "digest": "mock-digest",
        "seconds": 1.0,
        "log": "log.container",
        "command": [],
    }


@pytest.mark.parametrize("source", ["settings", "environment"])
def test_remote_sends_every_needed_level_in_one_batch_and_reuses_finished_levels(tmp_path, monkeypatch, source):
    import sys

    import opencad.sim as sim_package
    from opencad.io import dump_json, load_json

    batches = []
    spec = "azure:eastus:Standard_HB368rs_v5"
    sim, geom, obs, cases = _runnable_duct(tmp_path, memory_cap_gb=0.0)
    if source == "settings":
        sim.settings["remote"] = spec
        monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    else:
        monkeypatch.setenv("OPENCAD_REMOTE", spec)
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: None)
    monkeypatch.setattr(
        openfoam.runtime, "run", lambda *a, **kw: pytest.fail("remote execution called the local runtime")
    )

    def run_many(jobs, spec):
        batches.append((jobs, spec))
        assert len(list(geom.work_dir(sim.id).glob("run-level-*/Allrun"))) == 3
        assert all(job["cpus"] == 368 and job["argv"] == ["bash", "/case/Allrun"] for job in jobs)
        assert all(
            {"case_dir", "image", "argv", "cpus", "memory", "timeout", "log", "pull", "exclude"} <= job.keys()
            for job in jobs
        )
        return [{**_write_mock_solve(job["case_dir"]), "host": "mock-remote"} for job in jobs]

    stub = SimpleNamespace(run_many=run_many, AZURE_CORES=368)
    monkeypatch.setitem(sys.modules, "opencad.sim.remote", stub)
    monkeypatch.setattr(sim_package, "remote", stub, raising=False)
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "ok", result
    assert len(batches) == 1 and len(batches[0][0]) == 3
    assert batches[0][1] == spec
    assert [r["level"] for r in result["runs"]] == [1.0, 0.8, 0.6]
    assert all(r["host"] == "mock-remote" for r in result["runs"])
    assert result["conservation"]["mass_balance"]["value"] == 0
    repeated = openfoam.run(sim, obs, geom, cases)
    assert repeated["status"] == "ok" and len(batches) == 1
    assert all(r["reused"] for r in repeated["runs"])
    stale = batches[0][0][1]["case_dir"]
    for filename in ("result.json", "started.json"):
        record = load_json(stale / filename)
        record["solve_key"] = "different"
        dump_json(stale / filename, record)
    assert openfoam.run(sim, obs, geom, cases)["status"] == "ok"
    assert len(batches) == 2 and [job["case_dir"] for job in batches[-1][0]] == [stale]


def test_changed_solve_reuses_the_mesh_when_the_runtime_runs_again(tmp_path, monkeypatch):
    sim, geom, obs, cases = _runnable_duct(tmp_path)
    calls = []
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "mock")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *a: True)

    def execute(image, argv, **kwargs):
        case = next(iter(kwargs["mounts"]))
        mesh_present = openfoam.mesh_ready(case, openfoam._mesh_key(case))
        calls.append(mesh_present)
        if mesh_present:
            assert (case / ".solve-reset").exists()
            assert not (case / "20").exists()
        return _write_mock_solve(case)

    monkeypatch.setattr(openfoam.runtime, "run", execute)
    assert openfoam.run(sim, obs, geom, cases)["status"] == "ok"
    sim.inputs["fluidViscosity"].value *= 2
    assert openfoam.run(sim, obs, geom, cases)["status"] == "ok"
    assert calls == [False, False, False, True, True, True]


def test_remote_resume_transports_distributed_checkpoints_without_a_local_runtime(tmp_path, monkeypatch):
    import sys
    import tarfile

    sim, geom, obs, cases = _runnable_duct(tmp_path, remote="azure:eastus:Standard_HB368rs_v5")
    sim.levels = lambda: [SimpleNamespace(factor=1.0, label="1", regions={}, iterations=600)]
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: None)
    calls = []

    def run_many(jobs, spec):
        [job] = jobs
        assert spec == "azure:eastus:Standard_HB368rs_v5" and job["cpus"] == 368
        case = job["case_dir"]
        if calls:
            with tarfile.open(case / "parallel-checkpoint.tar") as archive:
                assert archive.extractfile("processor0/250/U").read() == b"restart velocity"
                assert "processor0/constant/polyMesh/boundary" in archive.getnames()
        else:
            (case / "processor0/constant/polyMesh").mkdir(parents=True)
            (case / "processor0/constant/polyMesh/boundary").write_text("fluid mesh")
            (case / "processor0/250").mkdir()
            (case / "processor0/250/U").write_text("restart velocity")
            (case / "mesh.key").write_text(openfoam._mesh_key(case))
        calls.append(case)
        return [{"code": 124, "seconds": 10}]

    stub = SimpleNamespace(run_many=run_many, AZURE_CORES=368)
    monkeypatch.setitem(sys.modules, "opencad.sim.remote", stub)
    monkeypatch.setattr(sys.modules["opencad.sim"], "remote", stub, raising=False)
    assert openfoam.run(sim, obs, geom, cases)["status"] == "failed"
    assert openfoam.run(sim, obs, geom, cases)["status"] == "failed"
    assert len(calls) == 2
    assert not (calls[-1] / "parallel-checkpoint.tar").exists()
    assert (calls[-1] / "processor0/250/U").read_text() == "restart velocity"


def test_observable_support_keys_measurements_but_excludes_stop_controls(tmp_path, monkeypatch):
    control = tmp_path / "system" / "controlDict"
    control.parent.mkdir()
    parameters = {
        "inlets": ["inlet"],
        "outlets": ["outlet"],
        "rotating": ["rotorWall"],
        "axis": np.array([0.0, 0.0, 1.0]),
        "rho": 1.2,
        "omega": 100.0,
    }

    def write_controls(minimum, maximum):
        functions = openfoam.write_observation_support(
            tmp_path, min_iterations=minimum, iterations=maximum, **parameters
        )
        control.write_text("application simpleFoam;\nfunctions\n{\n" + functions + "\n}\n")
        return functions, openfoam._solve_key(tmp_path)

    functions, original = write_controls(300, 1500)
    assert (
        "fields (pressureDrift)" in functions
        and "fields (flowDrift)" in functions
        and "fields (torqueDrift)" in functions
    )
    assert "value 299.5; groupID 1;" in functions and "value 1499.5;" in functions
    assert "type runTimeControl" in functions and "satisfiedAction end" in functions
    assert (
        tmp_path / "observationSupport/Make/files"
    ).read_text() == "observations.C\nLIB = $(FOAM_USER_LIBBIN)/libopencadObservables\n"
    assert write_controls(100, 150)[1] == original
    monkeypatch.setattr(
        openfoam, "OBSERVATION_SOURCE", openfoam.OBSERVATION_SOURCE + "\n// measurement implementation revision\n"
    )
    assert write_controls(100, 150)[1] != original
    assert "measurement implementation revision" in (tmp_path / "observationSupport/observations.C").read_text()


@pytest.mark.parametrize(
    "log, reason",
    [
        (
            (
                "runTimeControl observableStop:\n\nTime = 150\nrunTimeControl iterationLimit output:\n"
                "    minMax: iterationLimit condition satisfied\n    Stopping calculation\n    Writing fields\n"
            ),
            "iterations",
        ),
        (
            (
                "Time = 150\nrunTimeControl observableStop output:\n    minMax: minimum pressureDrift: satisfied = true\n"
                "    Conditions not met\nrunTimeControl iterationLimit output:\n    Stopping calculation\n"
            ),
            "iterations",
        ),
        (
            (
                "Time = 350\nrunTimeControl observableStop output:\n    minMax: pressure condition satisfied\n"
                "    minMax: torque condition satisfied\n    minMax: minimumIterations condition satisfied\n"
                "    Stopping calculation\n    Writing fields\n"
            ),
            "observable_convergence",
        ),
        (
            (
                "Time = 350\nrunTimeControl observableStop output:\n    Stopping calculation\n\nEnd\n"
                "Time = 400\nrunTimeControl observableStop output:\n    Conditions not met\n\nEnd\n"
            ),
            "iterations",
        ),
    ],
)
def test_stop_reason_requires_the_observable_control_to_actually_stop(log, reason):
    assert openfoam._stop_reason(log) == reason


def test_recovered_accepts_the_native_v2412_observable_stop_log(tmp_path):
    from opencad.io import dump_json

    dump_json(tmp_path / "started.json", {"solve_key": "solve", "mesh_key": "mesh", "processes": 2})
    (tmp_path / "350").mkdir()
    (tmp_path / "log.simpleFoam").write_text(
        "Time = 350\nrunTimeControl observableStop output:\n"
        "    minMax: pressure condition satisfied\n    minMax: torque condition satisfied\n"
        "    Stopping calculation\n    Writing fields\n\nEnd\n"
    )
    (tmp_path / "log.reconstructPar").write_text("\nEnd\n")
    assert openfoam.recovered(tmp_path, "solve", 1500, 2)
    result = openfoam.parse_results(tmp_path, 1.2, 100.0)
    assert result["iterations"] == 350 and result["converged"] is True
    assert result["stop_reason"] == "observable_convergence"


def test_allrun_parallel_phases_keep_mesh_and_resume_after_a_rank_change(tmp_path):
    """Execute the real shell branching with fake utilities; this checks orchestration, not OpenFOAM flag support."""
    import json
    import shlex
    import subprocess
    import sys

    from opencad.io import dump_json

    case, binaries = tmp_path / "case", tmp_path / "bin"
    binaries.mkdir()
    for name in ("system", "0", "observationSupport/Make"):
        (case / name).mkdir(parents=True)
    (case / "0/U").write_text("initial velocity")
    (case / "mesh.request").write_text("mesh")
    for name in ("observations.C", "Make/files", "Make/options"):
        (case / "observationSupport" / name).write_text("test source")
    command = binaries / "foam-command"
    command.write_text(
        f"#!{sys.executable}\n"
        + """import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

name = Path(sys.argv[0]).name
root = Path.cwd()
with (root / "commands.jsonl").open("a") as stream:
    stream.write(json.dumps([name, *sys.argv[1:]]) + "\\n")

def latest(directory):
    return max((int(p.name) for p in directory.iterdir() if p.is_dir() and p.name.isdigit()), default=0)

if name == "mpirun":
    sys.exit(subprocess.run(sys.argv[3:], check=False).returncode)
elif name == "blockMesh":
    (root / "constant/polyMesh").mkdir(parents=True, exist_ok=True)
    (root / "constant/polyMesh/boundary").write_text("background")
elif name == "decomposePar":
    path = sys.argv[sys.argv.index("-decomposeParDict") + 1] if "-decomposeParDict" in sys.argv else "system/decomposeParDict"
    ranks = int(re.search(r"numberOfSubdomains (\\d+)", (root / path).read_text())[1])
    for i in range(ranks):
        processor = root / f"processor{i}"
        shutil.copytree(root / "constant", processor / "constant", dirs_exist_ok=True)
        shutil.copytree(root / str(latest(root)), processor / str(latest(root)), dirs_exist_ok=True)
elif name == "snappyHexMesh":
    for processor in root.glob("processor[0-9]*"):
        (processor / "constant/polyMesh/boundary").write_text("fluid mesh")
elif name == "reconstructParMesh":
    shutil.copytree(root / "processor0/constant", root / "constant", dirs_exist_ok=True)
elif name == "reconstructPar":
    processor = root / "processor0"
    assert (root / "constant/polyMesh/boundary").read_text() == "fluid mesh"
    shutil.copytree(processor / str(latest(processor)), root / str(latest(processor)), dirs_exist_ok=True)
elif name == "simpleFoam":
    processors = list(root.glob("processor[0-9]*")) if "-parallel" in sys.argv else [root]
    start = latest(processors[0])
    (root / "solver-start").write_text(str(start))
    for processor in processors:
        (processor / str(start + 10)).mkdir(exist_ok=True)
        (processor / str(start + 10) / "U").write_text("solved velocity")
elif name == "wmake":
    (Path(os.environ["FOAM_USER_LIBBIN"]) / "libopencadObservables.so").touch()
print("End")
"""
    )
    command.chmod(0o755)
    for name in (
        "blockMesh",
        "decomposePar",
        "mpirun",
        "snappyHexMesh",
        "topoSet",
        "checkMesh",
        "redistributePar",
        "simpleFoam",
        "reconstructParMesh",
        "reconstructPar",
        "wmake",
    ):
        (binaries / name).symlink_to(command)
    bashrc = tmp_path / "bashrc"
    bashrc.write_text(f"export PATH={shlex.quote(str(binaries))}:$PATH\n")

    def execute(ranks, mesh=None, *, mesh_only=False):
        (case / "system/decomposeParDict").write_text(f"numberOfSubdomains {ranks}; method scotch;")
        script = openfoam.script(ranks, mesh, bashrc=shlex.quote(str(bashrc)), mesh_only=mesh_only).replace(
            "/case", str(case)
        )
        completed = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stderr
        records = [json.loads(line) for line in (case / "commands.jsonl").read_text().splitlines()]
        (case / "commands.jsonl").unlink()
        return [row for row in records if row[0] not in ("mpirun", "wmake")]

    initial = execute(2)
    assert [row[0] for row in initial] == [
        "blockMesh",
        "decomposePar",
        "snappyHexMesh",
        "topoSet",
        "checkMesh",
        "redistributePar",
        "simpleFoam",
        "reconstructParMesh",
        "reconstructPar",
    ]
    assert ["snappyHexMesh", "-parallel", "-overwrite"] in initial
    assert ["decomposePar", "-force", "-copyZero"] in initial
    assert ["redistributePar", "-parallel", "-overwrite"] in initial
    assert (case / "constant/polyMesh/boundary").read_text() == "fluid mesh"
    assert (case / "10/U").read_text() == "solved velocity"

    dump_json(case / "started.json", {"mesh_key": "mesh", "solve_key": "old", "processes": 2})
    openfoam.fresh(case, "mesh", "new")
    rerun = execute(2)
    assert [row[0] for row in rerun] == [
        "reconstructParMesh",
        "decomposePar",
        "topoSet",
        "simpleFoam",
        "reconstructParMesh",
        "reconstructPar",
    ]
    assert (case / "solver-start").read_text() == "0"

    for processor in case.glob("processor[0-9]*"):
        (processor / "250").mkdir()
        (processor / "250/U").write_text("checkpoint")
    dump_json(case / "started.json", {"mesh_key": "mesh", "solve_key": "new", "processes": 2})
    openfoam.fresh(case, "mesh", "new")
    resumed = execute(3)
    assert [row[0] for row in resumed] == [
        "reconstructParMesh",
        "reconstructPar",
        "decomposePar",
        "topoSet",
        "simpleFoam",
        "reconstructParMesh",
        "reconstructPar",
    ]
    assert (case / "solver-start").read_text() == "250"
    assert (case / "260/U").read_text() == "solved velocity"
    assert len(list(case.glob("processor[0-9]*"))) == 3

    for processor in case.glob("processor[0-9]*"):  # a fresh mesh at its own rank count, the solve at another
        shutil.rmtree(processor)
    (case / "mesh.key").unlink()
    (case / "system/decomposeParDict.mesh").write_text("numberOfSubdomains 4; method scotch;")
    meshed = execute(2, mesh=4)
    assert [row[0] for row in meshed] == [
        "blockMesh",
        "decomposePar",
        "snappyHexMesh",
        "topoSet",
        "checkMesh",
        "reconstructParMesh",
        "decomposePar",
        "simpleFoam",
        "reconstructParMesh",
        "reconstructPar",
    ]
    assert ["decomposePar", "-force", "-copyZero", "-decomposeParDict", "system/decomposeParDict.mesh"] in meshed
    assert ["snappyHexMesh", "-parallel", "-overwrite", "-decomposeParDict", "system/decomposeParDict.mesh"] in meshed
    assert len(list(case.glob("processor[0-9]*"))) == 2

    for processor in case.glob("processor[0-9]*"):
        shutil.rmtree(processor)
    (case / "mesh.key").unlink()
    mesh_only = execute(2, mesh_only=True)
    assert [row[0] for row in mesh_only] == [
        "blockMesh",
        "decomposePar",
        "snappyHexMesh",
        "topoSet",
        "checkMesh",
        "redistributePar",
    ]
    assert not any(row[0] == "simpleFoam" for row in mesh_only)


def _smoke_measurements(case):
    info = {
        "patches": {"inlet": "inlet", "outlet": "outlet", "bladeWall": "rotating_wall"},
        "rotor_origin_m": [0.0, 0.0, 0.0],
        "rotor_axis": [0.0, 0.0, 1.0],
        "omega": 10.0,
        "blade_rows": ["bladeRow"],
    }
    result = {"patch_flow_m3s": {"inlet": -1.0, "outlet": 1.003}, "moment_nm": [0.0, 0.0, -2.0], "iterations": 150}
    for time, samples in ((90, "1 0 0 0 0 0\n"), (150, "1 0 0 0 10 0\n0 2 0 -20 0 0\n")):
        directory = case / "postProcessing/smokeWall_bladeWall" / str(time)
        directory.mkdir(parents=True)
        (directory / "U_bladeWall.raw").write_text("# x y z U_x U_y U_z\n" + samples)
    for side, pressure in (("up", 100), ("down", 110)):
        directory = case / f"postProcessing/smokeRow_bladeRow_{side}/0"
        directory.mkdir(parents=True)
        (directory / "surfaceFieldValue.dat").write_text(f"# Time weightedAreaAverage\n100 0\n150 {pressure}\n")
    return info, result


def test_smoke_checks_use_latest_raw_wall_velocity_and_row_total_pressure(tmp_path):
    info, result = _smoke_measurements(tmp_path)
    checks = openfoam.smoke_checks(tmp_path, info, result, {})
    assert all(check["ok"] for check in checks)
    by_assertion = {check["assertion"]: check for check in checks}
    assert by_assertion["mass_balance"]["value"] == pytest.approx(0.003)
    assert by_assertion["wall_velocity"]["value"] == 0.0
    assert by_assertion["wall_velocity"]["patch"] == "bladeWall"
    assert by_assertion["driving_torque"]["value"] == 2.0
    assert by_assertion["row_total_pressure_rise"]["value"] == 10.0
    assert by_assertion["row_total_pressure_rise"]["row"] == "bladeRow"


def test_a_rotating_surface_the_fluid_never_touches_is_reported_absent_not_failed(tmp_path):
    info, result = _smoke_measurements(tmp_path)
    info["patches"]["hubCavityWall"] = "rotating_wall"
    (tmp_path / "constant/polyMesh").mkdir(parents=True)
    (tmp_path / "constant/polyMesh/boundary").write_text(
        "3\n(\n    inlet\n    {\n        type patch;\n        nFaces 4;\n        startFace 10;\n    }\n"
        "    outlet\n    {\n        type patch;\n        nFaces 4;\n        startFace 14;\n    }\n"
        "    bladeWall\n    {\n        type wall;\n        nFaces 8;\n        startFace 18;\n    }\n)\n"
    )
    checks = {(c["assertion"], c.get("patch")): c for c in openfoam.smoke_checks(tmp_path, info, result, {})}
    assert all(c["ok"] for c in checks.values())
    assert checks[("wall_velocity", "hubCavityWall")]["absent"] is True
    assert checks[("wall_velocity", "bladeWall")]["value"] == 0.0  # a meshed rotating wall is still measured


@pytest.mark.parametrize(
    "fault, assertion",
    [
        ("stationary_wall", "wall_velocity"),
        ("negative_row", "row_total_pressure_rise"),
        ("missing_row", "row_total_pressure_rise"),
        ("negative_torque", "driving_torque"),
        ("imbalance", "mass_balance"),
        ("malformed_wall", "wall_velocity"),
        ("stale_wall", "wall_velocity"),
        ("stale_row", "row_total_pressure_rise"),
    ],
)
def test_smoke_checks_name_failed_patch_or_row_and_record_measured_values(tmp_path, fault, assertion):
    info, result = _smoke_measurements(tmp_path)
    row = tmp_path / "postProcessing/smokeRow_bladeRow_down/0/surfaceFieldValue.dat"
    if fault == "stationary_wall":
        (tmp_path / "postProcessing/smokeWall_bladeWall/150/U_bladeWall.raw").write_text("1 0 0 0 0 0\n")
    elif fault == "negative_row":
        row.write_text("150 90\n")
    elif fault == "missing_row":
        row.unlink()
    elif fault == "negative_torque":
        result["moment_nm"] = [0.0, 0.0, 2.0]
    elif fault == "imbalance":
        result["patch_flow_m3s"]["outlet"] = 1.03
    elif fault == "malformed_wall":
        (tmp_path / "postProcessing/smokeWall_bladeWall/150/U_bladeWall.raw").write_text("broken data\n")
    elif fault == "stale_wall":
        import shutil

        shutil.rmtree(tmp_path / "postProcessing/smokeWall_bladeWall/150")
    elif fault == "stale_row":
        row.write_text("100 110\n")
    failed = [check for check in openfoam.smoke_checks(tmp_path, info, result, {}) if not check["ok"]]
    assert len(failed) == 1 and failed[0]["assertion"] == assertion
    assert "value" in failed[0]
    if fault == "stationary_wall":
        assert failed[0]["patch"] == "bladeWall" and failed[0]["moving_fraction"] == 0.0
    elif "row" in fault:
        assert failed[0]["row"] == "bladeRow"
        assert failed[0]["value"] == (-10.0 if fault == "negative_row" else None)
