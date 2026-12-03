"""Check physical units, cached cascade markers and solver mesh ownership at the SU2 entry point."""

import hashlib
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import opengrid
from opencad.schemas import Simulation
from opencad.sim import su2


def test_readback_recovers_analytic_arclength_and_preserves_legacy_fields():
    theta = np.linspace(np.pi, 0, 9)
    upper = 0.02 * np.column_stack([np.cos(theta), np.sin(theta)])
    upper[[0, -1], 1] = 0
    xy = np.vstack([upper, upper[1:-1] * [1, -1]])
    rows = {"bottom": np.arange(9), "top": np.r_[0, np.arange(9, 16), 8]}
    mesh = SimpleNamespace(
        points=xy,
        blade_rows=rows,
        semantic_sha256="1" * 64,
        case_semantic_sha256="2" * 64,
        blade_distance_m={side: (0.02 * (np.pi - theta)).tolist() for side in rows},
    )
    meta = {"mesh_semantic_sha256": mesh.semantic_sha256, **su2._blade_coordinate_record(mesh)}
    surf = {"x": xy[:, 0], "y": xy[:, 1], "Pressure": 90000 - 100000 * xy[:, 1], "Heat_Flux": 120 + 100 * xy[:, 0]}

    def run(info):
        return su2.blade_series(surf, info, xy, rows, 101325, 300, 250, {"gamma": 1.4})

    new, old = run(meta), run({})
    for quantity in new:
        assert new[quantity]["y"] == old[quantity]["y"]
        np.testing.assert_allclose(new[quantity]["x"], np.linspace(-20 * np.pi, 20 * np.pi, 17), rtol=0, atol=1e-13)
    assert old["isentropic_mach"]["x"][-1] < new["isentropic_mach"]["x"][-1] - 0.3
    copied = json.loads(json.dumps(meta))
    copied["blade_coordinate"]["distance_m"]["top"][3] += 1e-6
    with pytest.raises(ValueError, match="does not match"):
        run(copied)


@pytest.fixture
def manufactured_cascade(tmp_path, monkeypatch):
    case = Path(__file__).resolve().parents[1] / "opengrid/cases/synthetic-cascade/case.json"
    sample = json.loads(opengrid.sample_synthetic_cascade(case.read_text(), 257))["sample"]
    loop = np.array([[p["x"], p["y"]] for p in sample["section_points_m"]]) * 1000
    if np.allclose(loop[-1], loop[0], rtol=0, atol=1e-11):
        loop = loop[:-1]
    source = {
        "name": "manufactured",
        "sources": [(case.name, hashlib.sha256(case.read_bytes()).hexdigest(), "section")],
        "plane": ([0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]),
        "authority": "public analytic control",
        "extractor": "sample_synthetic_cascade",
    }
    monkeypatch.setattr(su2, "cascade_section", lambda *a: loop)
    monkeypatch.setattr(su2, "cascade_provenance", lambda *a: source)
    monkeypatch.setattr(su2, "_boundary_position", lambda geom, fluid, role, *a: -105 if role == "inlet" else 205)
    geom = SimpleNamespace(
        contract=SimpleNamespace(part=lambda name: SimpleNamespace(role="fluid" if name == "air" else "solid")),
        step=lambda name: case,
        work_dir=lambda sid: tmp_path / sid,
        previous_dir=lambda sid: tmp_path / "absent" / sid,
    )
    job = Simulation.model_validate(
        {
            "id": "sample",
            "physics": "cfd_compressible",
            "solver": "su2",
            "bodies": ["air", "vane"],
            "cases": ["test"],
            "refinement": [1.4, 1.0],
            "settings": {
                "passage": "cascade",
                "pitch_mm": 80.0,
                "wall_um": 3.137,
                "hmax_mm": 1.568,
                "le_mm": 0.0784,
                "inlet_mm": 3.137,
            },
        }
    )
    obs = [SimpleNamespace(id="mach", quantity="isentropic_mach", unit="-", case="test", line=None)]
    cases = {
        "test": SimpleNamespace(
            id="test",
            values={
                "inletTotalPressurePa": 143500.0,
                "inletTotalTemperatureK": 420.0,
                "outletStaticPressurePa": 90400.0,
            },
        )
    }
    return job, obs, geom, cases


def test_run_checks_native_geometry_and_mixed_cached_coordinates_before_launch(tmp_path, monkeypatch, manufactured_cascade):
    job, obs, geom, cases = manufactured_cascade

    def run():
        return su2.run(job, obs, geom, cases, dry_root=tmp_path)

    first, cached = run(), run()
    assert first["status"] == cached["status"] == "dry-run"
    assert [m["built"] for m in first["meshes"]] == [True, True]
    assert [m["built"] for m in cached["meshes"]] == [False, False]
    assert all(m["blade_coordinate_basis"] == su2.BLADE_COORDINATE for m in cached["meshes"])
    folder = tmp_path / "sample" / "level-1"
    path = folder / "mesh.json"
    original = json.loads(path.read_text())
    mixed = dict(original)
    for key in ("blade_coordinate", "case_semantic_sha256"):
        mixed.pop(key)
    path.write_text(json.dumps(mixed))
    assert "different section identities or coordinate bases" in run()["error"]
    monkeypatch.setattr(su2.runtime, "detect", lambda: "test")
    monkeypatch.setattr(su2.runtime, "has_image", lambda *args: True)
    monkeypatch.setattr(su2.runtime, "run", lambda *args, **kwargs: pytest.fail("solver launched before preflight"))
    assert "different section identities or coordinate bases" in su2.run(job, obs, geom, cases)["error"]
    coarse = tmp_path / "sample" / "level-1.4" / "mesh.json"
    coarse_original = json.loads(coarse.read_text())
    coarse_legacy = {
        key: value for key, value in coarse_original.items() if key not in ("blade_coordinate", "case_semantic_sha256")
    }
    coarse.write_text(json.dumps(coarse_legacy))
    legacy = run()
    assert [m["blade_coordinate_basis"] for m in legacy["meshes"]] == ["mesh-polyline-arclength/1"] * 2
    coarse.write_text(json.dumps(coarse_original))
    path.write_text(json.dumps(original))
    marker = folder / "blade_rows.json"
    rows = json.loads(marker.read_text())
    rows["bottom"][2:4] = rows["bottom"][2:4][::-1]
    marker.write_text(json.dumps(rows))
    assert "stored blade marker" in run()["error"]
    marker.write_text(json.dumps(original["blade_rows"]))
    with (folder / "mesh.su2").open("ab") as output:
        output.write(b"\n")
    assert "saved SU2 mesh" in run()["error"]


def test_wall_deviation_validation_is_limited_to_planar_cascade():
    assert su2._spacing(SimpleNamespace(settings={"wall_deviation_m": "1e-6"}), planar_cascade=True).cascade_wall_deviation == {"wall_deviation_m": 1e-6}
    for settings in ({"wall_deviation_m": -1.}, {"wall_deviation_m": float("nan")}, {"wall_deviation_m": "wide"},
                     {"wall_deviation_first_layer": 0}, {"wall_deviation_first_layer": True},
                     {"wall_deviation_first_layer": float("inf")}, {"wall_deviation_m": 1., "wall_deviation_first_layer": 1.}):
        with pytest.raises(ValueError, match="wall_deviation"):
            su2._spacing(SimpleNamespace(settings=settings), planar_cascade=True)
    # OpenFOAM's row spec and the SU2 rotor/stage follow this ordinary shared-spacing path.
    with pytest.raises(ValueError, match="only for the SU2 planar cascade"):
        su2._spacing(SimpleNamespace(settings={"wall_deviation_m": 1.e-6}))


def test_wall_deviation_requires_the_measured_basis_and_bound():
    sp = su2._spacing(SimpleNamespace(settings={"wall_deviation_first_layer": 2.}), planar_cascade=True)
    expected = 2.e-6  # 2 µm at level one, scaled by 0.5, times two
    report = {"basis": "canonical_planar_polyline_at_equal_arclength", "limit_m": expected, "maximum_m": expected}
    su2._check_cascade_wall_deviation(report, sp, .5)
    for bad in (None, {}, {**report, "basis": "raw_cut"}, {**report, "limit_m": 1.e-6},
                {**report, "maximum_m": np.nextafter(expected, np.inf).item()}, {**report, "maximum_m": float("nan")}):
        with pytest.raises(ValueError):
            su2._check_cascade_wall_deviation(bad, sp, .5)


def test_native_wall_deviation_settings_and_cached_evidence(tmp_path, manufactured_cascade):
    job, obs, geom, cases = manufactured_cascade
    def run():
        return su2.run(job, obs, geom, cases, dry_root=tmp_path)

    def cached_meta():
        return json.loads((tmp_path / "sample/level-1/mesh.json").read_text())

    baseline = run()
    assert baseline["status"] == "dry-run" and "wall_deviation" not in cached_meta()
    default_key = cached_meta()["key"]
    job.settings["wall_deviation_m"] = None
    assert all(not m["built"] for m in run()["meshes"]) and cached_meta()["key"] == default_key
    job.settings["wall_deviation_first_layer"] = 1.
    controlled = run()
    if "wall_deviation_first_layer" not in inspect.signature(opengrid.mesh_cascade).parameters:
        assert controlled["status"] == "failed" and "does not accept the requested wall_deviation_first_layer" in controlled["error"]
        return
    assert controlled["status"] == "dry-run", controlled
    assert all(m["built"] for m in controlled["meshes"])
    fraction_key = cached_meta()["key"]
    assert fraction_key != default_key
    for m in controlled["meshes"]:
        measured = m["wall_deviation"]
        assert measured["basis"] == "canonical_planar_polyline_at_equal_arclength"
        assert measured["limit_m"] == pytest.approx(3.137e-6 * m["factor"], abs=0)
        assert 0 <= measured["maximum_m"] <= measured["limit_m"]
    assert all(not m["built"] for m in run()["meshes"])
    job.settings.pop("wall_deviation_first_layer")
    job.settings["wall_deviation_m"] = 3.137e-6
    absolute = run()
    assert absolute["status"] == "dry-run" and all(m["built"] for m in absolute["meshes"])
    assert cached_meta()["key"] not in (default_key, fraction_key)
    assert all(m["wall_deviation"]["limit_m"] == pytest.approx(3.137e-6, abs=0) for m in absolute["meshes"])
    meta = cached_meta()
    meta.pop("wall_deviation")
    (tmp_path / "sample/level-1/mesh.json").write_text(json.dumps(meta))
    assert "wall-deviation checkpoint" in run()["error"]
