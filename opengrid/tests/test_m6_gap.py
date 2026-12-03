"""The clearance gap through the Python API (ARCHITECTURE.md §7.4): a Rotor 37 tip-gap row with the hub
split and the hub-leak strip given to the call, its counts, patches, record and manifest, the
writers' markers, and the fail-closed refusals."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import opengrid
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CASE = (ROOT / "cases/rotor-37/rotor.json").read_text()
SPEC = json.loads((ROOT / "cases/rotor-37/rotor-legacy-su2-3d.json").read_text())
SPEC["row"]["clearance"] = {"kind": "gap"}
HUB_ROTATING = [(-0.005, 0.07)]
HUB_LEAK = (-0.005, 7.5e-4)
PATCHES = [
    "inlet",
    "outlet",
    "blade",
    "blade_tip",
    "hub_leak",
    "hub",
    "hub_static",
    "shroud",
    "periodic1",
    "periodic2",
]


def at(factor: float) -> str:
    spec = json.loads(json.dumps(SPEC))
    spec["refinement_factor"] = factor
    return json.dumps(spec)


@pytest.fixture(scope="module")
def mesh() -> opengrid.RowMesh:
    return opengrid.mesh_row(CASE, at(0.5), hub_rotating=HUB_ROTATING, hub_leak=HUB_LEAK)


def test_the_gap_row_has_its_counts_patches_and_exact_periodics(mesh) -> None:
    counts = mesh.counts
    assert counts["gap_layers"] >= 2
    assert mesh.cell_count == counts["cells"] == counts["blade_cells"] + counts["gap_cells"]
    assert counts["gap_cells"] == counts["gap_layers"] * (counts["cells_2d"] + counts["footprint_quads"])
    levels = counts["spans"] + counts["gap_layers"]
    footprint_points = (counts["gap_layers"] + 1) * counts["footprint_nodes"]
    assert mesh.point_count == levels * counts["points_2d"] + footprint_points
    patches = mesh.patches
    assert list(patches) == PATCHES
    assert patches["blade_tip"].shape == (counts["footprint_quads"], 4)
    assert patches["shroud"].shape[0] == counts["cells_2d"] + counts["footprint_quads"]
    hub = sum(patches[name].shape[0] for name in ["hub_leak", "hub", "hub_static"])
    assert hub == counts["cells_2d"]
    # Rotating hub faces have their centroid inside the stated range, the static ones outside.
    points = mesh.points
    z = points[patches["hub"]][:, :, 2].mean(axis=1)
    assert np.all((z >= -0.005) & (z <= 0.07))
    z = points[patches["hub_static"]][:, :, 2].mean(axis=1)
    assert np.all((z < -0.005) | (z > 0.07))
    # Every periodic2 node is the exact rotation of a periodic1 node, gap levels included.
    angle = 2.0 * np.pi / 36
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    lower = points[np.unique(patches["periodic1"])]
    upper = points[np.unique(patches["periodic2"])]
    assert lower.shape == upper.shape
    assert np.allclose(np.sort((lower[:, :2] @ rotation.T)[:, 0]), np.sort(upper[:, 0]), atol=1e-12)
    record = json.loads(mesh.record_json())
    gap = record["gap"]
    assert gap["end"] == "tip" and gap["gap_m"] == 0.000356
    assert gap["layers"] == counts["gap_layers"] == len(gap["fractions"]) - 1
    assert gap["fractions"][0] == 0.0 and gap["fractions"][-1] == 1.0
    assert gap["footprint"]["quads"] == counts["footprint_quads"]
    assert gap["footprint"]["nonpositive"] == 0
    leak = record["hub_leak"]
    assert leak["free_area_m2"] >= leak["gap_area_m2"] > 0.0
    assert leak["band_m"][1] < -0.005


def test_the_manifest_carries_the_gap_its_stages_and_its_patches(mesh) -> None:
    manifest = json.loads(mesh.manifest_json())
    schema = json.loads((ROOT / "schemas/Manifest.json").read_text())
    Draft202012Validator(schema).validate(manifest)
    stack = manifest["stack"]
    assert stack["clearance_treatment"] == {"kind": "gap"}
    assert stack["clearance"] == {"kind": "tip", "gap_m": 0.000356}
    assert stack["gap"]["layers"] == mesh.counts["gap_layers"]
    assert stack["hub_rotating_m"] == [list(r) for r in HUB_ROTATING]
    assert stack["hub_leak"]["nodes"] > stack["hub_leak"]["free_nodes"] > 0
    assert stack["periodic_mismatch_m"] == 0.0
    assert [p["name"] for p in manifest["patches"]] == PATCHES
    types = {p["name"]: p["patch_type"] for p in manifest["patches"]}
    assert types["blade_tip"] == "wall" and types["hub_leak"] == "patch"
    assert [b["name"] for b in manifest["blocks"]] == ["ring", "passage", "footprint"]
    assert sum(b["cells"] for b in manifest["blocks"]) == mesh.cell_count
    stages = {stage["name"] for stage in manifest["perf"]["stages"]}
    assert {"plan_gap", "butterfly", "assemble_gap", "py_boundary"} <= stages
    quality = json.loads(mesh.quality_json())
    assert quality["hexahedra"]["nonpositive_volume"] == 0
    # QT-6 on every wall patch beside the blade, each against its own threshold: the tip and the
    # casing take the tip section's chord, the hub pieces the root section's.
    walls = {wall["patch"]: wall for wall in quality["walls"]}
    assert list(walls) == ["blade_tip", "hub_leak", "hub", "hub_static", "shroud"]
    for wall in walls.values():
        assert wall["node_max_m"] <= 1e-12, wall
        assert wall["chordal_max_m"] <= wall["chordal_threshold_m"], wall
    assert walls["blade_tip"]["local_chord_m"] == walls["shroud"]["local_chord_m"]
    assert walls["hub"]["local_chord_m"] == walls["hub_static"]["local_chord_m"]
    gates = {gate["gate"]: gate for gate in quality["hard_gates"]}
    assert gates["wall_fidelity_node"]["passed"] and gates["wall_fidelity_chordal"]["passed"]
    assert quality["footprint_adjacency"]["ratio"] >= 1.0


def test_predict_plans_the_gap_before_any_coordinate(mesh) -> None:
    prediction = json.loads(opengrid.predict_row(CASE, at(0.5)))
    assert prediction["counts"]["cells"] == mesh.cell_count
    assert prediction["counts"]["gap"]["layers"] == mesh.counts["gap_layers"]
    assert prediction["gap"]["footprint"]["quads"] == mesh.counts["footprint_quads"]
    assert prediction["gap"]["sliver"] is None


def test_the_writers_carry_the_gap_patches(mesh, tmp_path) -> None:
    mesh.write_su2(tmp_path / "mesh.su2", tmp_path / "config.cfg")
    config = (tmp_path / "config.cfg").read_text()
    assert "MARKER_EULER= ( blade, blade_tip, hub, hub_static, shroud )" in config
    assert "MARKER_FAR= ( inlet, outlet, hub_leak )" in config
    mesh.write_openfoam(tmp_path / "constant/polyMesh")
    boundary = (tmp_path / "constant/polyMesh/boundary").read_text()
    for name in PATCHES:
        assert f"    {name}\n" in boundary, name
    info = opengrid.read_poly_mesh(str(tmp_path / "constant/polyMesh"))
    assert info.cells == mesh.cell_count


def test_gap_refusals_fail_closed() -> None:
    placeholder = json.loads(at(0.5))
    placeholder["row"]["clearance"] = {"kind": "gap", "layers": 16}
    with pytest.raises(ValueError, match="layers"):
        opengrid.mesh_row(CASE, json.dumps(placeholder))
    with pytest.raises(opengrid.InfeasibleSpecError) as refused:
        opengrid.mesh_row(CASE, at(0.5), hub_leak=(-0.005, 0.05))
    message, record = refused.value.args
    assert "hub leak" in message
    record = json.loads(record)
    assert record["kind"] == "hub_leak"
    assert record["hub_leak"]["free_area_m2"] < record["hub_leak"]["gap_area_m2"]
