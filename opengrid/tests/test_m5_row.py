"""The stacked blade row through the Python API (ARCHITECTURE.md §7.3): zero-copy owner-backed views, the
manifest of subject `row`, the stage telemetry with `py_boundary`, and the fail-closed refusals."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import opengrid
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CASE = (ROOT / "cases/lsrr/s1.json").read_text()
SPEC = json.loads((ROOT / "cases/lsrr/s1-foam-3d.json").read_text())


def at(factor: float, **changes) -> str:
    spec = json.loads(json.dumps(SPEC))
    spec["refinement_factor"] = factor
    for key, value in changes.items():
        spec[key] = value
    return json.dumps(spec)


@pytest.fixture(scope="module")
def mesh() -> opengrid.RowMesh:
    return opengrid.mesh_row(CASE, at(0.5))


def test_the_row_api_returns_zero_copy_read_only_views(mesh) -> None:
    counts = mesh.counts
    assert mesh.cell_count == counts["cells"] == 104160
    points, cells = mesh.points, mesh.cells
    assert points.shape == (mesh.point_count, 3) and cells.shape == (104160, 8)
    assert points.ctypes.data == mesh.points_address
    assert cells.ctypes.data == mesh.cells_address
    assert not points.flags.writeable and not cells.flags.writeable
    assert counts["points"] == counts["spans"] * counts["points_2d"]
    assert cells.max() < mesh.point_count
    patches = mesh.patches
    assert list(patches) == ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"]
    assert patches["periodic1"].shape == patches["periodic2"].shape
    assert patches["hub"].shape == (counts["cells_2d"], 4)
    etas = mesh.span_fractions
    assert etas.shape == (counts["spans"],) and etas[0] == 0.0 and etas[-1] == 1.0
    assert np.all(np.diff(etas) > 0)
    # The periodic2 nodes are the exact rotation of their periodic1 mates by 2π/22 about +z.
    angle = 2.0 * np.pi / 22
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    lower = points[np.unique(patches["periodic1"])]
    upper = points[np.unique(patches["periodic2"])]
    assert np.allclose(np.sort((lower[:, :2] @ rotation.T)[:, 0]), np.sort(upper[:, 0]), atol=1e-12)
    assert "lsrr-s1" in repr(mesh)


def test_the_manifests_semantic_hash_ignores_extraction_telemetry_and_follows_the_inputs(mesh) -> None:
    case = json.loads(CASE)
    case["provenance"]["telemetry"] = {
        "python_ocp_extraction_wall_s": 99.0,
        "rust_surface_evaluation_us_per_point": 7.0,
        "evaluated_points": 1,
    }
    reextracted = opengrid.mesh_row(json.dumps(case, indent=1), at(0.5))
    assert reextracted.manifest_semantic_sha256 == mesh.manifest_semantic_sha256
    renamed = dict(case, provenance=dict(case["provenance"], branch_id=case["provenance"]["branch_id"] + "-b"))
    relabelled = opengrid.mesh_row(opengrid.seal_blade_row_spec(json.dumps(renamed)), at(0.5))
    assert relabelled.manifest_semantic_sha256 != mesh.manifest_semantic_sha256
    budget = dict(SPEC["budget"], wall_s=SPEC["budget"]["wall_s"] + 1.0)
    rebudgeted = opengrid.mesh_row(CASE, at(0.5, budget=budget))
    assert rebudgeted.manifest_semantic_sha256 != mesh.manifest_semantic_sha256


def test_the_manifest_records_the_row_its_stages_and_its_verdict(mesh) -> None:
    manifest = json.loads(mesh.manifest_json())
    schema = json.loads((ROOT / "schemas/Manifest.json").read_text())
    Draft202012Validator(schema).validate(manifest)
    assert manifest["subject"] == "row"
    assert manifest["semantic_sha256"] == mesh.manifest_semantic_sha256
    assert manifest["mesh_semantic_sha256"] == mesh.semantic_sha256
    assert manifest["verdict"]["verdict"] == mesh.verdict == "PASS_WITH_NOTES"
    assert manifest["cell_zones"] == {"lsrr-s1": 104160}
    cyclic = [p for p in manifest["patches"] if p["patch_type"] == "cyclic"]
    assert [p["name"] for p in cyclic] == ["periodic1", "periodic2"]
    stack = manifest["stack"]
    assert stack["clearance_treatment"] == {"kind": "excluded"}
    assert stack["refusal_confirmation"] is True
    assert stack["periodic_mismatch_m"] == 0.0
    assert stack["sector"]["half_annulus_passages"] == 11
    assert stack["sector"]["half_annulus_cells"] == 11 * 104160
    stages = {stage["name"]: stage for stage in manifest["perf"]["stages"]}
    for name in [
        "py_boundary",
        "plan_3d_row",
        "plan_3d_layout",
        "plan_3d_probes",
        "plan_3d_first_layer",
        "section",
        "plan_span",
        "passage",
        "smooth_2d",
        "stack",
        "sliver",
        "record",
        "audit_independent",
        "audit_fidelity",
        "audit_exact",
    ]:
        assert name in stages, name
    assert "project" not in stages
    assert stages["smooth_2d"]["rates"]["ns_per_node_sweep"] > 0
    assert stages["smooth_2d"]["work"]["spans"] == mesh.counts["spans"]
    total = manifest["perf"]["total_wall_s"]
    assert stages["py_boundary"]["wall_s"] <= 0.05 * total
    quality = json.loads(mesh.quality_json())
    assert quality["fidelity"]["node_max_m"] <= 1e-6
    assert quality["hexahedra"]["nonpositive_jacobian"] == 0
    assert quality["hexahedra"]["su2_distorted"] == 0


def test_predict_and_check_agree_with_the_mesh(mesh) -> None:
    prediction = json.loads(opengrid.predict_row(CASE, at(0.5)))
    assert prediction["counts"]["cells"] == mesh.cell_count
    assert prediction["first_layers"]["kind"] == "bound"
    assert prediction["first_layer_rounds"]
    check = json.loads(opengrid.check_row(mesh))
    assert check["quality"]["verdict"] == "PASS_WITH_NOTES"
    su2 = json.loads(opengrid.check_row(mesh, "su2"))
    assert su2["quality"]["profile"] == "su2"


def test_the_writers_and_the_stored_record(mesh, tmp_path) -> None:
    for name, call in [
        ("write_openfoam", lambda: mesh.write_openfoam(tmp_path / "constant/polyMesh")),
        ("write_su2", lambda: mesh.write_su2(tmp_path / "mesh.su2", tmp_path / "config.cfg")),
        ("write_cgns", lambda: mesh.write_cgns(tmp_path / "mesh.cgns")),
        ("write_record", lambda: mesh.write_record(tmp_path / "record")),
    ]:
        report = json.loads(call())
        assert report["perf"]["stages"][0]["name"] == name
        assert report["write"]["bytes"] > 0
    boundary = (tmp_path / "constant/polyMesh/boundary").read_text()
    assert "transform rotational;" in boundary and "rotationAxis" in boundary
    assert "MARKER_PERIODIC= ( periodic1, periodic2" in (tmp_path / "config.cfg").read_text()
    stored = np.load(tmp_path / "record/points.npy")
    assert np.array_equal(stored, mesh.points)
    assert np.array_equal(np.load(tmp_path / "record/cells.npy"), mesh.cells.astype(np.int64))
    info = opengrid.read_poly_mesh(str(tmp_path / "constant/polyMesh"))
    assert info.cells == mesh.cell_count


def test_refusals_fail_closed_with_their_record() -> None:
    law = json.loads(at(0.5))
    law["spacing"]["first_layer_rule"] = {"kind": "spacing"}
    law["row"]["endwall_first_layer"] = {"kind": "blade"}
    with pytest.raises(opengrid.InfeasibleSpecError) as refused:
        opengrid.mesh_row(CASE, json.dumps(law))
    message, record = refused.value.args
    assert "3-D D32" in message
    record = json.loads(record)
    assert record["kind"] == "d32_first_layer"
    assert record["first_layer"]["blade"]["min_first_layer_m"] > law["spacing"]["first_layer_m"] / 0.5
