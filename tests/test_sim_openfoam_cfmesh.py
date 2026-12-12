"""The OpenFOAM adapter's general mesher (cfMesh cartesianMesh) without a container: the mesher setting, the meshDict written
from the labelled fluid STL (cell sizes, patch levels, refinement regions, layers, patch types), the mesh key, the case script, a
remote batch through the cfMesh route, and the smoke's rotating-wall precheck on that route."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest
from test_sim_openfoam import _case, _duct, _runnable_duct, _write_mock_solve

from opencad.sim import openfoam, openfoam_cfmesh


def simulation(**settings):
    return SimpleNamespace(id="sim", settings=settings, bodies=["fluid", "rotor"])


def test_the_mesher_follows_blade_rows_and_the_general_mesher_is_the_default():
    assert openfoam.mesher(simulation()) == "cfmesh"
    assert openfoam.mesher(simulation(mesher="cfmesh")) == "cfmesh"  # naming it is allowed, and changes nothing
    assert openfoam.mesher(simulation(blade_rows="rotor")) == "opengrid"
    with pytest.raises(ValueError, match="remove the mesher setting"):
        openfoam.mesher(simulation(blade_rows="rotor", mesher="cfmesh"))
    for name in ("snappy", "opengrid", "gmsh"):
        with pytest.raises(ValueError, match="snappyHexMesh is retired; remove the mesher setting"):
            openfoam.mesher(simulation(mesher=name))


@pytest.mark.parametrize("name", openfoam.SNAPPY_SETTINGS)
def test_the_retired_snappy_settings_are_refused(tmp_path, name):
    with pytest.raises(ValueError, match="retired snappyHexMesh route"):
        openfoam.mesher(simulation(**{name: 1}))
    assert openfoam.mesher(simulation(blade_rows="rotor", **{name: 1})) == "opengrid"  # OpenGrid never read them
    sim, geom = _duct(tmp_path, **{name: 1})
    with pytest.raises(ValueError, match="retired snappyHexMesh route"):
        _case(tmp_path, sim, geom, cell_mm=4.0)


def test_cfmesh_writes_a_mesh_dict_from_the_labelled_surface_and_no_snappy_inputs(tmp_path):
    sim, geom = _duct(tmp_path, mesher="cfmesh", surface_level=1, level_inlet=0, level_walls=3)
    geom.contract.boundaries.append(SimpleNamespace(name="amiR", role="interface", body="air", select="mesh_patch"))
    info = _case(tmp_path, sim, geom, cell_mm=4.0)
    case = tmp_path / "case"
    text = (case / "system" / "meshDict").read_text()
    assert not (case / "system" / "snappyHexMeshDict").exists() and not (case / "system" / "blockMeshDict").exists()
    assert (case / "constant" / "triSurface" / "fluid.stl").read_text().count("\nsolid ") == 2
    assert 'surfaceFile "constant/triSurface/fluid.fms";' in text
    assert "maxCellSize 0.004;" in text and "boundaryCellSize 0.002;" in text and "minCellSize 0.0005;" in text
    assert "inlet { cellSize 0.004; }" in text and "walls { cellSize 0.0005; }" in text
    assert "outlet { cellSize" not in text  # at the surface level: boundaryCellSize
    assert "inlet { newName inlet; type patch; }" in text and "walls { newName walls; type wall; }" in text
    assert "amiR" not in text and "boundaryLayers" not in text
    assert info["mesher"] == "cfmesh" and info["wall_cell_mm"] == 2.0
    assert info["patch_cell_mm"] == {"inlet": 4.0, "outlet": 2.0, "walls": 0.5}
    assert info["cells_estimate"] > 1000000 / 64  # the 1e6 mm3 duct at 4 mm, plus the walls
    assert "MRF1" not in (case / "constant" / "MRFProperties").read_text()


def test_cfmesh_rotating_walls_keep_one_more_level(tmp_path):
    sim, geom = _duct(tmp_path, mesher="cfmesh", surface_level=1)
    geom.contract.boundaries[2].role = "rotating_wall"
    info = _case(tmp_path, sim, geom, cell_mm=4.0)
    assert info["patch_cell_mm"]["walls"] == 1.0
    assert "walls { cellSize 0.001; }" in (tmp_path / "case" / "system" / "meshDict").read_text()


def test_cfmesh_regions_become_object_refinements_past_the_finest_wall_size(tmp_path, monkeypatch):
    from opencad.schemas import RefinementRegion

    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), mesher="cfmesh", surface_level=1, level_walls=2)
    sim.regions = [
        SimpleNamespace(name="tip", shape="rotor_tip", body=None, inside_mm=2.0, outside_mm=2.0, axial_margin_mm=1.0),
        RefinementRegion(name="row", shape="box", min=[10, 0, 0], max=[30, 50, 50], surface_level=3),
        RefinementRegion(name="pipe", shape="cylinder", point1=[0, 25, 25], point2=[100, 25, 25], radius=5),
    ]
    monkeypatch.setattr(
        openfoam, "tip_band", lambda *a: (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]), 15.0, 20.0, 80.0)
    )
    info = _case(tmp_path, sim, geom, cell_mm=8.0, regions={"tip": 1, "row": 2, "pipe": 1})
    text = (tmp_path / "case" / "system" / "meshDict").read_text()
    # finest surface: walls at level 2 -> 2 mm; tip one past it, pipe one past it, row absolute level 3 below 8 mm
    assert (
        "tip { type hollowCone; cellSize 0.001; p0 (0.019 0.025 0.025); p1 (0.081 0.025 0.025); "
        "radius0_Inner 0.013; radius0_Outer 0.017; radius1_Inner 0.013; radius1_Outer 0.017; }" in text
    )
    assert "row { type box; cellSize 0.001; centre (0.02 0.025 0.025); lengthX 0.02; lengthY 0.05; lengthZ 0.05; }" in text
    assert "pipe { type cone; cellSize 0.001; p0 (0 0.025 0.025); p1 (0.1 0.025 0.025); radius0 0.005; radius1 0.005; }" in text
    assert info["refinement_regions"]["tip"]["radii_mm"] == [13.0, 17.0]
    assert info["refinement_regions"]["row"]["cell_mm"] == pytest.approx(1.0)
    without = _case(tmp_path / "plain", sim, geom, cell_mm=8.0)
    assert info["cells_estimate"] > without["cells_estimate"]


def test_cfmesh_layers_go_on_walls_only(tmp_path):
    sim, geom = _duct(tmp_path, mesher="cfmesh", layers=3, first_layer_mm=0.1, layer_expansion=1.3)
    _case(tmp_path, sim, geom, cell_mm=4.0)
    text = (tmp_path / "case" / "system" / "meshDict").read_text()
    assert "nLayers 0;" in text
    assert "walls { nLayers 3; thicknessRatio 1.3; maxFirstLayerThickness 0.0001; allowDiscontinuity 0; }" in text
    assert "inlet { nLayers" not in text and "outlet { nLayers" not in text


def test_cfmesh_mesh_key_tracks_the_mesh_dict(tmp_path):
    sim, geom = _duct(tmp_path)
    info = openfoam.write_case(
        tmp_path / "case", sim=sim, geom=geom, fluid="air", rotor=None, cell_mm=4.0, flow_m3s=0.01, omega=0.0,
        probes=[], iterations=10, procs=8,
    )
    case = tmp_path / "case"
    assert "mesh_processes" not in info and not (case / "system" / "decomposeParDict.mesh").exists()
    key = openfoam._mesh_key(case)
    sim.settings["feature_angle_deg"] = 30
    openfoam.write_case(
        case, sim=sim, geom=geom, fluid="air", rotor=None, cell_mm=4.0, flow_m3s=0.01, omega=0.0, probes=[],
        iterations=10, procs=8,
    )
    assert openfoam._mesh_key(case) != key


def test_the_cfmesh_mesh_key_is_unchanged_by_the_snappy_retirement(tmp_path):
    """The key before snappyHexMesh left: its dictionaries' slots (absent from a cfMesh case, so they added nothing), the surface,
    the mesh-rank dictionary (absent), meshDict and the retries. Recorded cfMesh meshes keep their keys."""
    sim, geom = _duct(tmp_path)
    _case(tmp_path, sim, geom, cell_mm=4.0)
    case, system = tmp_path / "case", tmp_path / "case" / "system"
    files = (
        [system / "blockMeshDict", system / "snappyHexMeshDict", case / "constant/triSurface/fluid.stl"]
        + [system / "meshDict"]
        + sorted(system.glob("meshDict.retry*"))
    )
    assert len(files) == 6 and openfoam._mesh_key(case) == openfoam._digest(case, files)


def test_cfmesh_script_meshes_with_cartesian_mesh_then_checks_and_decomposes():
    text = openfoam.script(368, settings={"mesh_threads": 24, "feature_angle_deg": 40})
    mesh = text[text.index("if ! cmp -s mesh.key mesh.request") : text.index("\nelse\n")]
    assert "surfaceFeatureEdges -angle 40 constant/triSurface/fluid.stl constant/triSurface/fluid.fms" in mesh
    assert "OMP_NUM_THREADS=24 taskset -c 0-$((mesh_cpus - 1)) cartesianMesh" in mesh and "mesh_cpus=24" in mesh
    assert "cartesian > log.cartesianMesh" in mesh and "cartesian > ../log.cartesianMesh.retry$retry" in mesh
    assert mesh.index("cartesian > log.cartesianMesh") < mesh.index("checkMesh >") < mesh.index("topoSet >") < mesh.index("cp mesh.request")
    assert "for retry in 1 2; do" in mesh and "echo $attempt > mesh.attempt" in mesh
    assert "decomposePar -force -copyZero" in mesh
    assert "snappyHexMesh" not in text and "blockMesh" not in text
    assert "cartesianMesh" in openfoam.script(8) and "cartesianMesh" not in openfoam.script(8, native=True)


def test_remote_batch_runs_the_cfmesh_route(tmp_path, monkeypatch):
    import opencad.sim as sim_package

    sim, geom, obs, cases = _runnable_duct(tmp_path, memory_cap_gb=0.0, mesher="cfmesh")
    monkeypatch.setenv("OPENCAD_REMOTE", "azure:eastus:Standard_HB368rs_v5")
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: None)
    batches = []

    def run_many(jobs, spec):
        batches.append(jobs)
        for job in jobs:
            allrun = (job["case_dir"] / "Allrun").read_text()
            assert "cartesianMesh" in allrun and "snappyHexMesh" not in allrun
            assert (job["case_dir"] / "system" / "meshDict").is_file()
        return [{**_write_mock_solve(job["case_dir"]), "host": "mock"} for job in jobs]

    stub = SimpleNamespace(run_many=run_many, AZURE_CORES=368)
    monkeypatch.setitem(sys.modules, "opencad.sim.remote", stub)
    monkeypatch.setattr(sim_package, "remote", stub, raising=False)
    result = openfoam.run(sim, obs, geom, cases)
    assert result["status"] == "ok", result
    assert [r["mesher"] for r in result["runs"]] == ["cfmesh"] * 3 and len(batches) == 1


def test_cfmesh_smoke_still_checks_rotating_walls_against_the_mrf_zone(tmp_path, monkeypatch):
    sim, geom = _duct(tmp_path, size=(100.0, 50.0, 50.0), cell_mm=5.0, fluid="air", rotor="hub", processes=2,
                      mesher="cfmesh")
    geom.contract.boundaries[2].role = "rotating_wall"
    geom.joint_of = lambda _: SimpleNamespace(name="spin", rotates=True, drive=SimpleNamespace(speed=1000.0))
    geom.joint_axis = lambda _: (np.array([0.0, 25.0, 25.0]), np.array([1.0, 0.0, 0.0]))
    geom.radial_extent = lambda _: (0.0, 10.0)
    geom.bbox = lambda _: (np.array([40.0, 15.0, 15.0]), np.array([60.0, 35.0, 35.0]))
    geom.work_dir = lambda name: tmp_path / "sim" / name
    geom.previous_dir = lambda name: tmp_path / "sim.prev" / name
    sim.inputs["flowRate"] = SimpleNamespace(value=0.01)
    sim.bodies, sim.cases, sim.regions = ["air", "hub"], [], []
    sim.levels = lambda: [SimpleNamespace(factor=1.0, label="1", regions={}, iterations=None)]
    monkeypatch.setattr(openfoam, "blade_bands", lambda *a: [])
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: "container")
    monkeypatch.setattr(openfoam.runtime, "has_image", lambda *a: True)
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    calls = []
    monkeypatch.setattr(openfoam.runtime, "run", lambda *a, **kw: calls.append(kw) or {"code": 0})
    result = openfoam.run(sim, [], geom, {})
    assert result["status"] == "failed" and "walls" in result["error"] and calls == []
    assert (geom.work_dir(sim.id) / "case-smoke" / "system" / "meshDict").is_file()


def test_cfmesh_module_names_its_logs_and_defaults():
    assert openfoam_cfmesh.NAME == "cfmesh"
    assert openfoam_cfmesh.mesh_threads({}) == openfoam_cfmesh.MESH_THREADS
    assert openfoam_cfmesh.feature_angle({}) == openfoam_cfmesh.FEATURE_ANGLE_DEG


def _stl(path, triangles):
    lines = []
    for label, tris in triangles.items():
        lines.append(f"solid {label}")
        for tri in tris:
            lines += ["  facet normal 0 0 0", "    outer loop", *(f"      vertex {x:.9e} {y:.9e} {z:.9e}" for x, y, z in tri),
                      "    endloop", "  endfacet"]
        lines.append(f"endsolid {label}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _tetra(eps=0.0):
    """A closed tetrahedron whose apex is written twice, the second time eps away (a seam tessellated twice), plus the
    sliver triangle that joins the two copies to the base edge."""
    o, a, b, c = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    c2 = (eps, 0.0, 1.0)
    return {"walls": [(o, b, a), (o, a, c), (a, b, c2), (o, c2, b)] + ([(o, c, c2)] if eps else []),
            "inlet": [(o, c2, c)] if eps else []}


def test_weld_is_an_exact_no_op_without_close_points(tmp_path):
    _duct(tmp_path)
    path = tmp_path / "boundaries" / "air.stl"
    before = path.read_bytes()
    record = openfoam_cfmesh.weld(path, 1e-5)
    assert path.read_bytes() == before
    assert record == {"tolerance_mm": 0.01, "pairs": 0, "merged_points": 0, "dropped_triangles": 0}


def test_weld_merges_micrometre_pairs_and_drops_collapsed_triangles(tmp_path):
    path = tmp_path / "s.stl"
    _stl(path, _tetra(eps=1e-6))
    record = openfoam_cfmesh.weld(path, 1e-5)
    assert record["pairs"] == 1 and record["merged_points"] == 1 and record["dropped_triangles"] == 2
    assert record["triangles"] == {"walls": 4, "inlet": 0}
    text = path.read_text()
    assert text.count("endfacet") == 4 and "solid inlet" in text and "1.000000000e-06" not in text
    assert openfoam_cfmesh.weld(path, 1e-5)["pairs"] == 0  # welded once is welded


def test_weld_refuses_only_a_weld_that_adds_open_edges(tmp_path):
    """A surface that already has cracks (one-face edges) is welded when the weld adds none."""
    path = tmp_path / "s.stl"
    tris = _tetra(eps=1e-6)
    tris["walls"].append(((5.0, 5.0, 5.0), (6.0, 5.0, 5.0), (5.0, 6.0, 5.0)))  # a loose triangle: three open edges
    _stl(path, tris)
    record = openfoam_cfmesh.weld(path, 1e-5)
    # the twin apex leaves the tetrahedron cracked before the weld; after it only the loose triangle's three edges are open
    assert record["open_edges_before"] > record["open_edges_after"] == 3 and record["dropped_triangles"] == 2


def _two_tetrahedra():
    """Two closed tetrahedra whose edges lie a micrometre apart: welded, that edge would carry four faces (a knife edge)."""
    tris = _tetra()
    a, b, f, g = (1.0 + 1e-6, 0.0, 0.0), (0.0, 1.0 + 1e-6, 0.0), (1.0, 1.0, -1.0), (0.5, 0.5, -2.0)
    tris["walls"] += [(a, b, f), (a, f, g), (b, g, f), (a, g, b)]
    return tris


def test_weld_refuses_a_surface_it_would_open(tmp_path):
    path = tmp_path / "s.stl"
    tris = _two_tetrahedra()
    tris["walls"].append(((5.0, 5.0, 5.0), (6.0, 5.0, 5.0), (5.0, 6.0, 5.0)))  # a loose triangle: the surface is open
    _stl(path, tris)
    assert openfoam_cfmesh._open_edges(np.arange(24).reshape(-1, 3) % 24) > 0  # helper sanity: unshared edges are open
    with pytest.raises(ValueError, match="without exactly two faces"):
        openfoam_cfmesh.weld(path, 1e-5)


def test_weld_leaves_a_closed_surface_as_it_is(tmp_path):
    """A closed surface (as the domains stage writes it) is used byte for byte: its close pairs are a knife edge's sides."""
    path = tmp_path / "s.stl"
    _stl(path, _two_tetrahedra())
    before = path.read_bytes()
    record = openfoam_cfmesh.weld(path, 1e-5)
    assert path.read_bytes() == before
    assert record["pairs"] == 2 and record["skipped"] == "closed surface" and record["merged_points"] == 0


def test_cfmesh_case_records_the_weld(tmp_path):
    sim, geom = _duct(tmp_path, mesher="cfmesh")
    info = _case(tmp_path, sim, geom, cell_mm=4.0)
    assert info["weld"] == {"tolerance_mm": 0.01, "pairs": 0, "merged_points": 0, "dropped_triangles": 0}
    sim.settings["weld_mm"] = 0
    assert _case(tmp_path, sim, geom, cell_mm=4.0)["weld"]["tolerance_mm"] == 0


def test_cfmesh_writes_retry_dictionaries_that_the_mesh_key_covers(tmp_path):
    sim, geom = _duct(tmp_path, mesher="cfmesh", surface_level=1)
    _case(tmp_path, sim, geom, cell_mm=4.0)
    system = tmp_path / "case" / "system"
    first = (system / "meshDict").read_text()
    retry1, retry2 = (system / "meshDict.retry1").read_text(), (system / "meshDict.retry2").read_text()
    assert retry1.startswith(first) and retry1.endswith("meshQualitySettings { maxNonOrthogonality 55; maxSkewness 1; }\n")
    assert retry2.startswith(first) and retry2.endswith("minCellSize 0.001;\n")  # half the 2 mm finest wall size
    key = openfoam._mesh_key(tmp_path / "case")
    (system / "meshDict.retry2").write_text(retry2 + "// changed\n")
    assert openfoam._mesh_key(tmp_path / "case") != key


@pytest.mark.parametrize("passes_at, kept, settings", [
    (0, "0", {}), (1, "1", {}), (2, "2", {}), (9, "2", {}), (9, "2", {"require_mesh_ok": False}),
])
def test_cfmesh_mesh_script_retries_until_checkmesh_passes(tmp_path, passes_at, kept, settings):
    """The Allrun mesh step against stub tools: cartesianMesh records which dictionary built the mesh, checkMesh passes only
    the mesh of attempt `passes_at`; the step keeps the first passing attempt, or the last one tried. With require_mesh_ok
    (the default) a mesh no attempt passes stops the Allrun (exit 4) before the mesh key is written; an explicitly
    exploratory run (require_mesh_ok false) goes on."""
    import os
    import subprocess

    sim, geom = _duct(tmp_path, mesher="cfmesh")
    _case(tmp_path, sim, geom, cell_mm=4.0)
    case = tmp_path / "case"
    (case / "mesh.request").write_text("key\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "cartesianMesh": 'mkdir -p constant/polyMesh; n=$(grep -o "retry [0-9]" system/meshDict | cut -c7); echo "${n:-0}" > constant/polyMesh/attempt',
        "checkMesh": f'if [ "$(cat constant/polyMesh/attempt)" = "{passes_at}" ]; then echo "Mesh OK."; else echo "Failed 1 mesh checks."; fi',
        "surfaceFeatureEdges": "true",
        "topoSet": "true",
        "decomposePar": "true",
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    body = "set -e\nprogress() { :; }\n" + openfoam_cfmesh.mesh_script(1, settings)
    r = subprocess.run(["bash", "-c", body], cwd=case, env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
                       capture_output=True, text=True)
    stops = passes_at > 2 and settings.get("require_mesh_ok", True)
    assert r.returncode == (4 if stops else 0), r.stderr
    assert ("not solving (require_mesh_ok)" in r.stderr) == bool(stops)
    assert (case / "mesh.attempt").read_text().strip() == kept
    assert (case / "constant/polyMesh/attempt").read_text().strip() == kept
    assert (case / "mesh.key").exists() != bool(stops) and not (case / ".cfmesh-retry").exists()
    if not stops:
        assert (case / "mesh.key").read_text() == "key\n"
    assert ("Mesh OK." in (case / "log.checkMesh").read_text()) == (passes_at <= 2)
    assert len(list(case.glob("log.checkMesh.attempt*"))) == int(kept)
