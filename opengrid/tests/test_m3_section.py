from __future__ import annotations

import gc
import hashlib
import json
import statistics
import time
from copy import deepcopy
from pathlib import Path

import numpy as np
import opengrid
import pytest
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1]
CASE_PATH = ROOT / "cases/synthetic-cascade/case.json"
QUALIFICATION_CASE_PATH = ROOT / "cases/synthetic-cascade/qualification-case.json"
CAMBER_CASE_PATH = ROOT / "cases/synthetic-cascade/camber-case.json"
CASE = json.loads(CASE_PATH.read_text())
QUALIFICATION_CASE = json.loads(QUALIFICATION_CASE_PATH.read_text())
CAMBER_CASE = json.loads(CAMBER_CASE_PATH.read_text())
SPEC = json.loads((ROOT / "cases/synthetic-cascade/mesh-spec.json").read_text())
LS89_CASE = json.loads((ROOT / "cases/ls-89/vane.json").read_text())
LS89_SPEC = json.loads((ROOT / "cases/ls-89/mesh-spec.json").read_text())
LS89_FOAM_SPEC = json.loads((ROOT / "cases/ls-89/mesh-spec-openfoam.json").read_text())
PIPELINE_STAGES = [
    "py_boundary",
    "normalize",
    "wall",
    "ring",
    "plan",
    "passage",
    "smooth_2d",
    "audit_independent",
    "audit_exact",
]


def foam(spec: dict) -> dict:
    """The spec's S-foam configuration: first layer 1.25 x the D32 minimum, openfoam profile."""
    spec = deepcopy(spec)
    spec["profile"] = "openfoam"
    spec["spacing"]["first_layer_rule"] = {"kind": "d32_margin", "margin": 1.25}
    return spec


def test_planar_wall_deviation_refines_only_on_request() -> None:
    encoded = CAMBER_CASE_PATH.read_text()
    sampled = json.loads(opengrid.sample_synthetic_cascade(encoded, 257))["sample"]["section_points_m"]
    points = np.array([[p["x"], p["y"]] for p in sampled])
    cut = dict(
        name="Manufactured cambered section",
        sources=[("camber-case.json", hashlib.sha256(encoded.encode()).hexdigest(), "test")],
        plane=([0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]),
        authority="synthetic cascade", extractor="native sampling",
    )
    loop = opengrid.planar_loop_case(points, "m", 0.08, **cut)
    spec = deepcopy(SPEC)
    spec["stations"] = {"kind": "explicit", "inlet_m": -0.105, "outlet_m": 0.205}
    spec["section"]["extrusion_thickness_m"] = 0.001
    spec["budget"]["wall_s"] = 120

    def prediction() -> dict:
        return json.loads(opengrid.predict_section(loop, json.dumps(spec)))

    original = opengrid.mesh_section(loop, json.dumps(spec))
    assert "wall_deviation" not in prediction()
    spec["section"]["wall_deviation"] = {"kind": "absolute", "metres": 0.01}
    loose = opengrid.mesh_section(loop, json.dumps(spec))
    np.testing.assert_array_equal(original.points, loose.points)
    np.testing.assert_array_equal(original.connectivity, loose.connectivity)
    before = prediction()["wall_deviation"]
    height = spec["spacing"]["first_layer_m"]
    assert before["correction_rounds"] == 0 and before["maximum_m"] > height

    spec["section"]["wall_deviation"] = {"kind": "first_layer", "fraction": 1.0}
    corrected = prediction()
    report = corrected["wall_deviation"]
    assert report["basis"] == "canonical_planar_polyline_at_equal_arclength"
    assert report["correction_rounds"] > 0 and 0 < report["maximum_m"] <= report["limit_m"] == height
    mesh = opengrid.mesh_section(loop, json.dumps(spec))
    assert len(mesh.connectivity) == corrected["prediction"]["cells"] > len(original.connectivity)
    packet = json.loads(mesh.to_json())["mesh"]
    assert packet["wall_deviation"] == report
    edges = mesh.points[np.asarray(packet["boundaries"]["blade"])]
    starts, directions = edges[:, 0], edges[:, 1] - edges[:, 0]
    lengths_squared = np.sum(directions * directions, axis=1)
    # The raw cut includes the separately recorded intake deviation from its canonical sides.
    offsets = points[:, None, :] - starts
    fraction = np.clip(np.sum(offsets * directions, axis=2) / lengths_squared, 0.0, 1.0)
    nearest = np.linalg.norm(offsets - fraction[:, :, None] * directions, axis=2).min(axis=1)
    landmarks = packet["source"]["landmarks"]
    intake_error = max(landmarks["canonical_deviation_m"], landmarks["closure_offset_m"])
    assert nearest.max() <= report["maximum_m"] + intake_error + 1e-12
    spec["section"]["wall_deviation"] = {"kind": "absolute", "metres": height}
    assert prediction()["wall_deviation"] == report
    np.testing.assert_array_equal(opengrid.mesh_section(loop, json.dumps(spec)).points, mesh.points)
    spacing = spec["spacing"]
    cascade_args = (points, "m", -0.105, 0.205, 0.08, (
        1e3 * height, 1e3 * spacing["core_m"], spacing["growth"],
        1e3 * spacing["le_te_m"], 1e3 * spacing["inlet_outlet_m"],
    ))
    cascade = opengrid.mesh_cascade(*cascade_args, **cut, wall_s=120, wall_deviation_m=height)
    assert json.loads(cascade.quality_json())["wall_deviation"] == report
    with pytest.raises(ValueError, match="only one"):
        opengrid.mesh_cascade(*cascade_args, **cut, wall_deviation_m=height, wall_deviation_first_layer=1.0)

    foam_spec = foam(spec)
    foam_spec["section"]["wall_deviation"] = {"kind": "first_layer", "fraction": 0.25}
    foam_plan = json.loads(opengrid.predict_section(loop, json.dumps(foam_spec)))
    assert foam_plan["wall_deviation"]["limit_m"] == 0.25 * foam_plan["first_layer_m"]
    assert foam_plan["wall_deviation"]["maximum_m"] <= foam_plan["wall_deviation"]["limit_m"]

    with pytest.raises(ValueError, match="sealed planar-loop"):
        opengrid.predict_section(encoded, json.dumps(spec))
    spec["budget"]["max_cells"] = len(original.connectivity)
    with pytest.raises(ValueError, match="exceed the budget"):
        prediction()
    spec["budget"]["wall_s"] = 1e-12
    with pytest.raises(ValueError, match="wall-time budget"):
        prediction()
    spec["section"]["wall_deviation"] = {"kind": "first_layer", "fraction": 0.0}
    with pytest.raises(ValueError, match="positive"):
        prediction()


def test_m3_generated_schemas_validate_authority_inputs() -> None:
    for name, instance in [
        ("SyntheticCascade", CASE),
        ("SyntheticCascade", QUALIFICATION_CASE),
        ("SyntheticCascade", CAMBER_CASE),
        ("MeshSpec", SPEC),
        ("MeshSpec", LS89_SPEC),
        ("MeshSpec", LS89_FOAM_SPEC),
        ("MeshSpec", foam(SPEC)),
    ]:
        schema = json.loads((ROOT / f"schemas/{name}.json").read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(instance)
    schema = json.loads((ROOT / "schemas/MeshSpec.json").read_text())
    assert {"profile", "spacing", "stations", "periodic", "section"} <= set(schema["required"])
    assert schema["properties"]["schema_version"]["minimum"] == 0
    assert not Draft202012Validator(schema).is_valid({**SPEC, "profile": "fluent"})
    assert not Draft202012Validator(schema).is_valid({**SPEC, "topology": "CH"})
    section_schema = json.loads((ROOT / "schemas/SectionMesh.json").read_text())
    Draft202012Validator.check_schema(section_schema)
    assert not (ROOT / "cases/synthetic-cascade/h-mesh-spec.json").exists()


def test_synthetic_authorities_are_frozen_and_sampled_by_rust() -> None:
    assert hashlib.sha256(CASE_PATH.read_bytes()).hexdigest() == (
        "2184fda188a3c9b1797fcde43722e19e1168ec199758c9e068f1528cb60dcac3"
    )
    assert CASE["semantic_sha256"] == (
        "3ca514d35fc47cd31a6580e9705964e82321905b1f7952de3894dac92282dfc1"
    )
    assert QUALIFICATION_CASE["semantic_sha256"] == (
        "3786ef28b20eca5d3dff5341f82abebfd876a9bc649f912f96626f7044561357"
    )
    assert hashlib.sha256(QUALIFICATION_CASE_PATH.read_bytes()).hexdigest() == (
        "e779af85b25a60d706d1b6878db96b17d83be6855255e0bee72691b512cb6768"
    )
    assert CAMBER_CASE["semantic_sha256"] == (
        "f52bb2d15ac932232fb53e5ec3fb79c6082d0d395286f1a2c3f2bd315aac1a2e"
    )

    for case in (CASE, QUALIFICATION_CASE, CAMBER_CASE):
        encoded = json.dumps(case)
        opengrid.validate_synthetic_cascade(encoded)
        assert opengrid.synthetic_cascade_semantic_sha256(encoded) == case["semantic_sha256"]
        assert json.loads(opengrid.seal_synthetic_cascade(encoded)) == case
        report = json.loads(opengrid.sample_synthetic_cascade(encoded, 129))
        sample = report["sample"]
        assert len(sample["section_points_m"]) == 129
        assert len(sample["closed_loop_points_m"]) == 130
        assert sample["closed_loop_points_m"][-1] == sample["section_points_m"][0]
        assert report["geometry"]["simple"] is True
        assert report["geometry"]["clockwise"] is True
        assert report["geometry"]["pressure_side_is_lower"] is True
        assert report["geometry"]["suction_side_is_upper"] is True

    geometry = json.loads(opengrid.sample_synthetic_cascade(json.dumps(QUALIFICATION_CASE), 129))[
        "geometry"
    ]
    assert geometry["analytic_trailing_edge_thickness_m"] == pytest.approx(0.000252, abs=1e-15)
    assert geometry["endpoint_separation_m"] == pytest.approx(0.000252, abs=1e-15)
    assert geometry["closure_flatness_error_m"] <= 1e-15
    assert geometry["inlet_offset_m"] >= QUALIFICATION_CASE["chord_m"]
    assert geometry["outlet_offset_m"] >= QUALIFICATION_CASE["chord_m"]


def test_prediction_is_made_before_generation_and_matches_the_build() -> None:
    result = json.loads(
        opengrid.predict_section(json.dumps(QUALIFICATION_CASE), json.dumps(SPEC))
    )
    assert [stage["name"] for stage in result["perf"]["stages"]] == [
        "py_boundary",
        "normalize",
        "wall",
        "ring",
        "plan",
    ]
    prediction = result["prediction"]
    assert prediction["cells"] == prediction["ring_cells"] + prediction["passage_cells"]
    assert result["d32"] is None
    mesh = opengrid.mesh_section(json.dumps(QUALIFICATION_CASE), json.dumps(SPEC))
    assert mesh.cell_count == prediction["cells"] == 15854
    assert mesh.point_count == prediction["points"]
    assert mesh.block_count == 5


def test_ls89_legacy_spacing_is_refused_under_openfoam_and_meshed_under_su2() -> None:
    case_json = json.dumps(LS89_CASE)
    with pytest.raises(opengrid.InfeasibleSpecError) as refused:
        opengrid.predict_section(case_json, json.dumps(LS89_SPEC), profile="openfoam")
    message = str(refused.value)
    assert message.startswith("D32: planned tangential wall spacing")
    assert "would pass" in message and " at (" in message
    assert issubclass(opengrid.InfeasibleSpecError, ValueError)
    with pytest.raises(opengrid.InfeasibleSpecError):
        opengrid.mesh_section(case_json, json.dumps(LS89_SPEC), profile="openfoam")

    su2 = json.loads(opengrid.predict_section(case_json, json.dumps(LS89_SPEC)))
    assert su2["profile"] == "su2"
    assert su2["first_layer_m"] == 2.0e-6

    feasible = json.loads(opengrid.predict_section(case_json, json.dumps(LS89_FOAM_SPEC)))
    d32 = feasible["d32"]
    assert d32["feasible"] is True and d32["margin_m"] > 0.0
    assert feasible["first_layer_m"] == pytest.approx(1.25 * d32["min_first_layer_m"], rel=1e-12)
    with pytest.raises(ValueError, match="unknown quality profile"):
        opengrid.predict_section(case_json, json.dumps(LS89_SPEC), profile="fluent")


def test_cell_budget_and_bad_specs_are_refused() -> None:
    small = deepcopy(SPEC)
    small["budget"]["max_cells"] = 1000
    with pytest.raises(ValueError, match="exceed the budget"):
        opengrid.predict_section(json.dumps(QUALIFICATION_CASE), json.dumps(small))
    stale = {**SPEC, "schema_version": 1}
    with pytest.raises(ValueError, match="schema version"):
        opengrid.predict_section(json.dumps(QUALIFICATION_CASE), json.dumps(stale))
    wrong_pitch = deepcopy(SPEC)
    wrong_pitch["periodic"] = {"kind": "translational", "pitch_m": 0.09}
    with pytest.raises(ValueError, match="does not reproduce"):
        opengrid.predict_section(json.dumps(QUALIFICATION_CASE), json.dumps(wrong_pitch))


def test_section_mesh_check_and_writers(tmp_path: Path) -> None:
    mesh = opengrid.mesh_section(json.dumps(QUALIFICATION_CASE), json.dumps(SPEC))
    metadata = json.loads(mesh.metadata_json())
    assert [stage["name"] for stage in metadata["perf"]["stages"]] == PIPELINE_STAGES
    smoothing = metadata["smoothing"]
    assert smoothing["converged"] is True and smoothing["termination"] == "converged"
    assert len(smoothing["residual_history_sha256"]) == 64
    quality = metadata["quality"]
    assert quality["profile"] == "su2"
    assert quality["verdict"] != "FAIL"
    assert quality["quad"]["nonpositive_count"] == 0
    assert quality["periodic_mismatch_m"] <= 1e-12
    assert quality["d32"] is None

    checked = json.loads(opengrid.check_section(mesh))
    assert checked["quality"] == quality
    openfoam = json.loads(opengrid.check_section(mesh, profile="openfoam"))["quality"]
    assert openfoam["verdict"] == "FAIL"
    assert openfoam["d32"]["feasible"] is False

    foam_record = json.loads(opengrid.write_section_openfoam(mesh, tmp_path / "polyMesh"))
    assert foam_record["write"]["format"] == "openfoam-ascii-v2412"
    parsed = opengrid.read_poly_mesh(tmp_path / "polyMesh")
    assert parsed.cells == mesh.cell_count
    su2 = json.loads(opengrid.write_section_su2(mesh, tmp_path / "mesh.su2", tmp_path / "config.cfg"))
    assert su2["write"]["format"] == "su2-ascii-8.5"
    assert "MARKER_PERIODIC" in (tmp_path / "config.cfg").read_text()
    cgns = json.loads(
        opengrid.write_section_cgns(mesh, tmp_path / "mesh.cgns", tmp_path / "mesh-blocks.cgns")
    )
    assert set(cgns["write"]["files"]) == {"mesh.cgns", "mesh-blocks.cgns"}

    serialized = json.loads(mesh.to_json())
    assert serialized["mesh"]["semantic_sha256"] == mesh.semantic_sha256
    assert len(serialized["mesh"]["quads"]) == mesh.cell_count
    assert [block["name"] for block in serialized["mesh"]["blocks"]] == [
        "ring",
        "inlet",
        "lower",
        "upper",
        "outlet",
    ]


def test_s_foam_synthetic_mesh_records_d32_and_passes_openfoam_gates() -> None:
    mesh = opengrid.mesh_section(json.dumps(CAMBER_CASE), json.dumps(foam(SPEC)))
    metadata = json.loads(mesh.metadata_json())
    quality = metadata["quality"]
    assert quality["profile"] == "openfoam"
    assert quality["verdict"] in ("PASS", "PASS_WITH_NOTES")
    assert all(gate["passed"] for gate in quality["hard_gates"])
    d32 = metadata["d32"]
    assert d32 == quality["d32"]
    assert d32["feasible"] is True
    assert metadata["law"]["first_layer_m"] == pytest.approx(1.25 * d32["min_first_layer_m"], rel=1e-12)


def test_meshes_are_deterministic_and_translation_equals_large_radius_rotation() -> None:
    case_json = json.dumps(QUALIFICATION_CASE)
    first = opengrid.mesh_section(case_json, json.dumps(SPEC))
    second = opengrid.mesh_section(case_json, json.dumps(SPEC))
    assert first.semantic_sha256 == second.semantic_sha256
    np.testing.assert_array_equal(first.points, second.points)
    np.testing.assert_array_equal(first.connectivity, second.connectivity)

    radius = 1000.0
    rotated = deepcopy(SPEC)
    rotated["periodic"] = {"kind": "rotational", "radius_m": radius, "angle_rad": 0.08 / radius}
    rotation = opengrid.mesh_section(case_json, json.dumps(rotated))
    assert radius / QUALIFICATION_CASE["chord_m"] >= 10_000
    np.testing.assert_array_equal(rotation.connectivity, first.connectivity)
    assert float(np.abs(rotation.points - first.points).max()) <= 1e-6 * QUALIFICATION_CASE["chord_m"]


def test_section_mesh_views_are_zero_copy_read_only_and_owner_backed() -> None:
    mesh = opengrid.mesh_section(json.dumps(QUALIFICATION_CASE), json.dumps(SPEC))
    points = mesh.points
    connectivity = mesh.connectivity
    assert points.shape == (mesh.point_count, 2)
    assert connectivity.shape == (mesh.cell_count, 4)
    assert points.ctypes.data == mesh.points_address
    assert connectivity.ctypes.data == mesh.connectivity_address
    assert points.flags.writeable is False
    assert connectivity.flags.writeable is False

    first_point = points[0].copy()
    first_cell = connectivity[0].copy()
    del mesh
    gc.collect()
    np.testing.assert_array_equal(points[0], first_point)
    np.testing.assert_array_equal(connectivity[0], first_cell)


def test_writer_bindings_are_reexported() -> None:
    for name in ("HexMesh", "write_su2_zones", "write_section_cgns"):
        assert name in opengrid.__all__
        assert getattr(opengrid, name) is getattr(opengrid._opengrid, name)


@pytest.mark.perf
def test_release_wheel_python_boundary_overhead_is_below_five_percent() -> None:
    overheads: dict[str, float] = {}
    for label, case, spec in [
        ("synthetic f2", QUALIFICATION_CASE, {**SPEC, "refinement_factor": 2.0}),
        ("ls89", LS89_CASE, LS89_SPEC),
    ]:
        case_json = json.dumps(case)
        spec_json = json.dumps(spec)
        warm = opengrid.mesh_section(case_json, spec_json)
        assert json.loads(warm.metadata_json())["perf"]["build"]["profile"] == "release"
        del warm
        samples = []
        for _ in range(7):
            started = time.perf_counter()
            mesh = opengrid.mesh_section(case_json, spec_json)
            python_wall_s = time.perf_counter() - started
            perf = json.loads(mesh.metadata_json())["perf"]
            boundary = next(stage for stage in perf["stages"] if stage["name"] == "py_boundary")
            outside = python_wall_s - perf["total_wall_s"]
            samples.append((outside + boundary["wall_s"]) / perf["total_wall_s"])
            del mesh
        overheads[label] = statistics.median(samples)
    print(f"Python boundary median overheads: {overheads}")
    assert all(value <= 0.05 for value in overheads.values()), overheads
