"""The planar-loop authority and the cascade API for opencad's 2-D adapter (ARCHITECTURE.md §7.1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import opengrid
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/ls-89-legacy-loop"
LOOP_MM = np.load(FIXTURE / "loop-mm.npy")
CASE_TEXT = (FIXTURE / "loop.json").read_text()
CASE = json.loads(CASE_TEXT)
PROVENANCE = json.loads((FIXTURE / "provenance.json").read_text())
SPACING = (0.002, 1.0, 1.18, 0.05, 2.0)  # legacy Spacing (wall, hmax, growth, le, inlet), mm
CUT = dict(
    name=CASE["name"],
    sources=[(s["path"], s["sha256"], s["role"]) for s in CASE["provenance"]["sources"]],
    plane=([0.0, 0.0, 50.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]),
    authority=CASE["provenance"]["authority"],
    extractor=CASE["provenance"]["extractor"],
)


def cascade(level: float = 1.0, outlet: float = 103.0, **changes) -> opengrid.CascadeMesh:
    return opengrid.mesh_cascade(
        LOOP_MM, "mm", -55.0, outlet, 57.5, SPACING, level, "su2", **(CUT | changes)
    )


@pytest.fixture(scope="module")
def mesh() -> opengrid.CascadeMesh:
    return cascade()


def test_the_stored_loop_is_the_cut_with_its_provenance() -> None:
    assert hashlib.sha256((FIXTURE / "loop-mm.npy").read_bytes()).hexdigest() == PROVENANCE["loop_mm_npy"]["sha256"]
    assert LOOP_MM.shape == (256, 2) and LOOP_MM.flags["C_CONTIGUOUS"]
    assert hashlib.sha256(LOOP_MM.astype("<f8").tobytes()).hexdigest() == PROVENANCE["loop_mm_npy"]["cut_values_float64_le_sha256"]
    assert PROVENANCE["checks"]["independent_equals_cascade_section_on_placed"] is True
    assert PROVENANCE["checks"]["split_profile_matches_legacy_level_1"] is True
    assert CASE["provenance"]["sources"][0]["sha256"] == PROVENANCE["source"]["sha256"]
    opengrid.validate_planar_loop(CASE_TEXT)
    assert opengrid.planar_loop_semantic_sha256(CASE_TEXT) == CASE["semantic_sha256"]
    resealed = json.loads(opengrid.planar_loop_case(LOOP_MM, "mm", 57.5, **CUT))
    assert resealed == CASE
    schema = json.loads((ROOT / "schemas/PlanarLoop.json").read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(CASE)


def test_the_edge_rule_takes_the_upstream_extreme_and_the_camber_trailing_edge() -> None:
    rule = json.loads(opengrid.planar_loop_landmarks(CASE_TEXT))
    assert rule["rule"] == "planar-loop-edges/1"
    assert [rule["leading_edge"]["kind"], rule["trailing_edge"]["kind"]] == ["round", "round"]
    # The legacy split_profile anchors are the flow extremes: its LE is the rule's.
    assert rule["flow_extremes"] == [1, 112]
    assert rule["leading_edge"]["vertex"] == 1
    assert rule["leading_edge"]["point_m"] == [LOOP_MM[1][0] / 1e3, LOOP_MM[1][1] / 1e3]
    # The TE lies on the VKI TE (36.461, -52.305) mm of cases/ls-89/vane.json, not on split_profile's.
    te = np.array(rule["trailing_edge"]["point_m"]) * 1e3
    assert rule["trailing_edge"]["vertex"] == 101 and rule["trailing_edge"]["converged"]
    assert np.linalg.norm(te - [36.461, -52.305]) < 0.025
    assert np.linalg.norm(te - LOOP_MM[112]) > 0.8
    assert rule["canonical_side_points"] == [513, 513]
    assert rule["canonical_deviation_m"] < 5e-6


def test_the_cascade_api_meshes_the_loop_with_the_legacy_outputs(mesh) -> None:
    assert mesh.cell_count == 20434 == mesh.counts["cells"]
    points, quads = mesh.points, mesh.quads
    assert points.shape == (mesh.point_count, 2) and quads.shape == (20434, 4)
    assert sorted(mesh.markers) == ["blade", "inlet", "outlet", "periodic1", "periodic2"]
    markers = mesh.markers
    assert markers["periodic1"].shape == markers["periodic2"].shape
    assert np.allclose(points[markers["inlet"]][..., 0], -0.055)
    assert np.allclose(points[markers["outlet"]][..., 0], 0.103)
    assert points[np.unique(markers["periodic2"])][:, 1].mean() > points[np.unique(markers["periodic1"])][:, 1].mean()
    rows = mesh.blade_rows
    bottom, top = rows["bottom"], rows["top"]
    rule = json.loads(mesh.landmarks_json())
    le, te = (np.array(rule[k]["point_m"]) for k in ("leading_edge", "trailing_edge"))
    for side in (bottom, top):
        assert np.array_equal(points[side[0]], le) and np.array_equal(points[side[-1]], te)
    # bottom runs on the upper side (toward +pitch), as opencad's cascade markers name it.
    assert points[bottom[len(bottom) // 2]][1] > points[top[len(top) // 2]][1]
    blade = set(np.unique(markers["blade"]).tolist())
    assert set(bottom.tolist()) | set(top.tolist()) == blade
    quality = mesh.quality
    assert (quality["nonpositive"], quality["nonconvex"], quality["distorted"]) == (0, 0, 0)
    assert quality["verdict"] in ("PASS", "PASS_WITH_NOTES") and quality["failed_gates"] == []
    assert quality["min_area_m2"] > 0.0


def test_views_are_zero_copy_read_only_and_owner_backed(mesh) -> None:
    points, quads = mesh.points, mesh.quads
    assert points.ctypes.data == mesh.points_address and quads.ctypes.data == mesh.quads_address
    for array in (points, quads, *mesh.markers.values(), *mesh.blade_rows.values()):
        assert array.flags.writeable is False
        assert array.base is not None


def test_the_manifest_records_the_spacing_mapping_the_edges_and_a_stable_hash(mesh) -> None:
    manifest = json.loads(mesh.manifest_json())
    schema = json.loads((ROOT / "schemas/Manifest.json").read_text())
    Draft202012Validator(schema).validate(manifest)
    assert manifest["semantic_sha256"] == mesh.manifest_semantic_sha256
    assert manifest["mesh_semantic_sha256"] == mesh.semantic_sha256
    assert manifest["case_semantic_sha256"] == CASE["semantic_sha256"]
    assert manifest["spec"]["spacing"] == {
        "first_layer_m": 2e-6, "first_layer_rule": {"kind": "spacing"}, "growth": 1.18,
        "le_te_m": 5e-5, "max_tangential_m": 0.001, "core_m": 0.001, "inlet_outlet_m": 0.002,
    }
    assert manifest["spec"]["stations"] == {"kind": "explicit", "inlet_m": -0.055, "outlet_m": 0.103}
    assert manifest["landmarks"]["trailing_edge"]["vertex"] == 101
    assert {stage["name"] for stage in manifest["perf"]["stages"]} >= {"py_boundary", "normalize", "smooth_2d", "audit_exact"}
    again = cascade(max_tangential_mm=SPACING[1])
    assert again.manifest_semantic_sha256 == mesh.manifest_semantic_sha256
    assert again.semantic_sha256 == mesh.semantic_sha256


def test_max_tangential_mm_changes_wall_spacing_at_fixed_core(mesh) -> None:
    changed = opengrid.mesh_cascade(
        LOOP_MM / 1e3, "m", -0.055, 0.103, 0.0575, SPACING, max_tangential_mm=0.8,
        **(CUT | {"plane": ([0.0, 0.0, 0.05], *CUT["plane"][1:])}),
    )
    expected = json.loads(mesh.manifest_json())["spec"]
    expected["spacing"]["max_tangential_m"] = 0.0008
    assert json.loads(changed.manifest_json())["spec"] == expected
    assert len(changed.markers["blade"]) > len(mesh.markers["blade"])
    direct = opengrid.mesh_section(changed.case_json(), json.dumps(expected))
    assert changed.semantic_sha256 == direct.semantic_sha256

    for invalid in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="spacings must be finite and positive"):
            cascade(max_tangential_mm=invalid)


def test_the_level_factor_is_opengrid_refinement_one_over_f() -> None:
    coarse = cascade(level=2.0, outlet=70.0)
    spec = json.loads(coarse.manifest_json())["spec"]
    assert spec["refinement_factor"] == 0.5
    law = json.loads(coarse.mesh_json())["law"]
    assert law["first_layer_m"] == pytest.approx(2e-6 * 2.0) and law["growth"] == pytest.approx(1.18**2.0)
    assert coarse.quality["nonconvex"] == 0


def test_metre_input_gives_the_same_mesh(mesh) -> None:
    metres = opengrid.mesh_cascade(
        LOOP_MM / 1e3, "m", -0.055, 0.103, 0.0575, SPACING, 1.0, "su2",
        **(CUT | {"plane": ([0.0, 0.0, 0.05], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0])}),
    )
    assert np.array_equal(metres.points, mesh.points) and np.array_equal(metres.quads, mesh.quads)
    assert json.loads(metres.case_json())["provenance"]["input_length_unit"] == "m"


def test_writers_write_su2_openfoam_and_cgns(mesh, tmp_path: Path) -> None:
    record = json.loads(mesh.write_su2(tmp_path / "mesh.su2", tmp_path / "config.cfg"))
    assert record["write"]["bytes"] > 0 and (tmp_path / "mesh.su2").exists()
    assert "MARKER_PERIODIC= ( periodic1, periodic2" in (tmp_path / "config.cfg").read_text()
    json.loads(mesh.write_openfoam(tmp_path / "constant/polyMesh"))
    assert opengrid.read_poly_mesh(tmp_path / "constant/polyMesh").cells == 20434
    json.loads(mesh.write_cgns(tmp_path / "mesh.cgns", tmp_path / "mesh-blocks.cgns"))
    assert (tmp_path / "mesh.cgns").stat().st_size > 0


def test_bad_inputs_are_refused() -> None:
    with pytest.raises(ValueError, match="unit"):
        opengrid.mesh_cascade(LOOP_MM, "in", -55.0, 103.0, 57.5, SPACING, 1.0, **CUT)
    with pytest.raises(ValueError, match="level"):
        opengrid.mesh_cascade(LOOP_MM, "mm", -55.0, 103.0, 57.5, SPACING, 0.0, **CUT)
    with pytest.raises(ValueError):
        opengrid.mesh_cascade(LOOP_MM[:, :1], "mm", -55.0, 103.0, 57.5, SPACING, 1.0, **CUT)
    with pytest.raises(ValueError, match="crosses its neighbour"):
        opengrid.mesh_cascade(LOOP_MM, "mm", -55.0, 103.0, 20.0, SPACING, 1.0, **CUT)
    with pytest.raises(opengrid.InfeasibleSpecError, match="D32"):
        opengrid.mesh_cascade(LOOP_MM, "mm", -55.0, 103.0, 57.5, SPACING, 1.0, "openfoam", **CUT)
