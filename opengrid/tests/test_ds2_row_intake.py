"""The row intake (ARCHITECTURE.md §7.1): a sealed `BladeRowSpec` from opencad's extracted row geometry, on the stored
`rotor_geometry` outputs of Rotor 37 and both Stage 35 rows (no OCC, no CAD): the fixtures' round trip, the sealed
specs and their record, the frame, D36's regularization on the cut polylines, determinism, the refusals and a mesh."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from opengrid.intake import (
    AUTHORITY_KIND,
    FOLD_RULE,
    RowIntakeError,
    intake_fixture,
    read_rotor_geometry,
    row_spec_from_geometry,
)

import opengrid

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/opencad-rows"
ROWS = ["rotor-37-rotor", "stage-35-rotor", "stage-35-stator"]
CLEARANCE = {"rotor-37-rotor": "tip", "stage-35-rotor": "tip", "stage-35-stator": "hub"}
BLADES = {"rotor-37-rotor": 36, "stage-35-rotor": 36, "stage-35-stator": 46}
D36_BOUND_MM = {"stage-35-rotor": 0.396, "stage-35-stator": 0.075}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def intakes() -> dict[str, opengrid.intake.RowIntake]:
    return {row: intake_fixture(FIXTURES / row) for row in ROWS}


def build(geometry: dict, **changes) -> opengrid.intake.RowIntake:
    leak = geometry["hub_leakage"]
    arguments = {"name": geometry["name"], "stations_mm": geometry["stations_mm"], "rotating": geometry["rotates"],
                 "sources": geometry["sources"], "deflection_mm": geometry["deflection_mm"],
                 "extraction": geometry["extraction"],
                 "hub_leak_mm": None if leak is None else (leak["z_mm"], leak["gap_mm"])}
    arguments.update(changes)
    return row_spec_from_geometry(geometry, **arguments)


@pytest.mark.parametrize("row", ROWS)
def test_the_stored_fixture_round_trips_with_its_hashes(row) -> None:
    directory = FIXTURES / row
    provenance = json.loads((directory / "provenance.json").read_text())
    for name, digest in provenance["files"].items():
        assert sha256(directory / name) == digest, name
    geometry = read_rotor_geometry(directory)
    stacked = np.load(directory / "sections-zrt.npy")
    assert hashlib.sha256(stacked.astype("<f8").tobytes()).hexdigest() == provenance["values"]["sections_float64_le_sha256"]
    assert len(geometry["sections"]) == len(geometry["fractions"]) == 26
    assert sum(len(s) for s in geometry["sections"]) == provenance["values"]["section_points"] == len(stacked)
    assert np.all(np.diff(geometry["fractions"]) > 0.0)
    assert geometry["call"]["function"] == "opencad.sim.su2.rotor_geometry"
    bodies = {b["body"]: b for b in provenance["inputs"]["bodies"]}
    assert geometry["extraction"]["blade_body"] in bodies
    assert all(len(b["placed_sha256"]) == 64 and len(b["source_sha256"]) == 64 for b in bodies.values())


@pytest.mark.parametrize("row", ROWS)
def test_each_fixture_row_seals_with_its_record(intakes, row) -> None:
    intake = intakes[row]
    spec, record = intake.spec, intake.record
    opengrid.validate_blade_row_spec(intake.spec_json)
    assert opengrid.blade_row_semantic_sha256(intake.spec_json) == intake.semantic_sha256
    body = {key: value for key, value in record.items() if key != "record_sha256"}
    assert hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest() == record["record_sha256"]
    assert record["spec"]["semantic_sha256"] == intake.semantic_sha256
    assert record["authority_kind"] == AUTHORITY_KIND and spec["provenance"]["authority"].startswith(AUTHORITY_KIND)
    assert spec["provenance"]["extractor_version"] == "opengrid-row-intake-1"
    assert spec["axis"] == {"origin_m": {"x": 0.0, "y": 0.0, "z": 0.0}, "unit": {"x": 0.0, "y": 0.0, "z": 1.0}}
    assert record["frame"]["spec_frame_is_assembly_frame"]
    sections = spec["blade"]["sections"]
    assert len(sections) == 26 and all(len(s["points_m"]) == 1025 for s in sections)
    assert sections[0]["span_fraction"] == 0.0 and sections[-1]["span_fraction"] == 1.0
    assert all(s["points_m"][0] == s["points_m"][-1] for s in sections)  # every TE closed
    geometry = read_rotor_geometry(FIXTURES / row)
    assert spec["blade_count"] == BLADES[row]
    assert spec["clearance"]["kind"] == CLEARANCE[row]
    gap_mm = geometry["clearance"] if CLEARANCE[row] == "tip" else geometry["hub_clearance"]
    assert spec["clearance"]["gap_m"] == pytest.approx(gap_mm * 1e-3, rel=1e-15)
    assert [spec["inlet_m"], spec["outlet_m"]] == pytest.approx([z * 1e-3 for z in geometry["stations_mm"]], rel=1e-15)
    expected_rotating_m = np.asarray(geometry["rotating"]) * 1e-3
    assert np.asarray(intake.hub_rotating_m) == pytest.approx(expected_rotating_m)
    leak = geometry["hub_leakage"]
    assert intake.hub_leak_m == (None if leak is None else pytest.approx((leak["z_mm"] * 1e-3, leak["gap_mm"] * 1e-3)))
    extrapolation = record["spans"]["extrapolation"]
    assert 0.0 < extrapolation["root"] < 0.045 and 0.0 <= extrapolation["tip"] < 0.045
    for section in record["sections"]:
        assert section["on_surface_max_mm"] <= 0.1
        assert section["raw_to_section_max_mm"] < 0.4
    assert record["validation"]["end_gaps"]["tip_cut_to_casing_min_mm"] >= record["validation"]["end_gaps"]["tip_gap_mm"]


def test_d36_is_applied_on_the_cut_polylines_only_where_the_cut_folds(intakes) -> None:
    rotor37 = intakes["rotor-37-rotor"].record
    assert {(s["leading_edge"], s["trailing_edge"]) for s in rotor37["sections"]} == {("round", "round")}
    assert rotor37["regularization"]["windows"] == [] and rotor37["regularization"]["max_deviation_mm"] is None
    rotor = intakes["stage-35-rotor"].record
    assert {(s["leading_edge"], s["trailing_edge"]) for s in rotor["sections"]} == {("sharp", "sharp")}
    assert rotor["regularization"]["sections"] == [24, 25]  # the forked TE above span 0.93
    assert {w["kind"] for w in rotor["regularization"]["windows"]} == {"te-cut-back"}
    for row, bound in D36_BOUND_MM.items():
        regularization = intakes[row].record["regularization"]
        assert regularization["rule"] == FOLD_RULE
        assert 0.0 < regularization["max_deviation_mm"] <= bound, row
        assert FOLD_RULE in intakes[row].spec["provenance"]["authority"]
    stator = intakes["stage-35-stator"].record
    assert stator["regularization"]["sections"][0] == 0  # the hub pleats
    assert all(s["te_closed"] for s in stator["sections"])


def test_source_backed_stage35_edge_circles_preserve_the_apices(intakes) -> None:
    geometry = read_rotor_geometry(FIXTURES / "stage-35-rotor")
    table = {
        "percent_span_from_tip": [0, 5, 10, 15, 30, 50, 70, 85, 90, 95, 100],
        "leading_radius_mm": [0.125, 0.135, 0.14, 0.145, 0.16, 0.185, 0.21, 0.235, 0.24, 0.25, 0.255],
        "trailing_radius_mm": [0.125, 0.135, 0.14, 0.145, 0.16, 0.19, 0.215, 0.235, 0.245, 0.25, 0.255],
        "blend_mm": 2.54,
    }
    rounded = build(geometry, edge_regularization=table)
    original = intakes["stage-35-rotor"]
    assert {(s["leading_edge"], s["trailing_edge"]) for s in rounded.record["sections"]} == {("round", "round")}
    edge = rounded.record["regularization"]["analysis_edges"]
    assert edge["sections"] == list(range(26)) and edge["blend_mm"] == 2.54
    assert 0 < edge["maximum_deviation_mm"] < 0.3
    for before, after in zip(original.spec["blade"]["sections"], rounded.spec["blade"]["sections"], strict=True):
        k = before["leading_edge_index"]
        xyz = lambda point: np.array([point["x"], point["y"], point["z"]])
        assert np.allclose(xyz(before["points_m"][k]), xyz(after["points_m"][k]), atol=1e-14)
        assert np.allclose(xyz(before["points_m"][0]), xyz(after["points_m"][0]), atol=1e-14)
        assert before["points_m"][0] == before["points_m"][-1] and after["points_m"][0] == after["points_m"][-1]
    assert rounded.semantic_sha256 != original.semantic_sha256


def test_the_spec_frame_maps_back_to_the_assembly_frame() -> None:
    geometry = read_rotor_geometry(FIXTURES / "rotor-37-rotor")
    turned = copy.deepcopy(geometry)
    # The same blade in a frame whose axis is +x through (10, 20, 30) mm: (z, r, theta) unchanged.
    turned["origin"], turned["axis"] = [10.0, 20.0, 30.0], [1.0, 0.0, 0.0]
    turned["u"], turned["v"] = [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]
    intake = build(turned)
    frame = intake.record["frame"]
    assert not frame["spec_frame_is_assembly_frame"]
    assert intake.spec["axis"]["unit"] == {"x": 0.0, "y": 0.0, "z": 1.0}
    k = 12
    zrt = geometry["sections"][k]
    raw = (np.asarray(turned["origin"]) + np.outer(zrt[:, 1] * np.cos(zrt[:, 2]), turned["u"])
           + np.outer(zrt[:, 1] * np.sin(zrt[:, 2]), turned["v"]) + np.outer(zrt[:, 0], turned["axis"])) * 1e-3
    section = np.array([[p["x"], p["y"], p["z"]] for p in intake.spec["blade"]["sections"][k]["points_m"]])
    back = intake.to_assembly(section)
    a, b = raw, np.vstack([raw[1:], raw[:1]])
    ab = b - a
    t = np.clip(np.einsum("pij,ij->pi", back[:, None, :] - a[None], ab) / np.einsum("ij,ij->i", ab, ab), 0.0, 1.0)
    distance = np.linalg.norm(back[:, None, :] - (a[None] + t[..., None] * ab[None]), axis=2).min(axis=1)
    assert distance.max() < 1e-5  # the cut is projected onto its stream surface and simplified at 2.5 µm
    # Turning the frame about the axis turns the stored sections by the same angle.
    spun = copy.deepcopy(geometry)
    angle = 0.3
    spun["u"] = [-np.sin(angle), np.cos(angle), 0.0]
    spun["v"] = [-np.cos(angle), -np.sin(angle), 0.0]
    first = np.array([[p["x"], p["y"], p["z"]] for p in build(geometry).spec["blade"]["sections"][k]["points_m"]])
    second = np.array([[p["x"], p["y"], p["z"]] for p in build(spun).spec["blade"]["sections"][k]["points_m"]])
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0.0], [np.sin(angle), np.cos(angle), 0.0], [0.0, 0.0, 1.0]])
    assert np.allclose(first @ rotation.T, second, atol=1e-12)


def test_the_intake_is_deterministic(intakes) -> None:
    again = intake_fixture(FIXTURES / "stage-35-stator")
    first = intakes["stage-35-stator"]
    assert again.semantic_sha256 == first.semantic_sha256
    assert again.record["record_sha256"] == first.record["record_sha256"]
    assert bytes(opengrid.canonical_blade_row_spec_without_telemetry(again.spec_json)) == \
        bytes(opengrid.canonical_blade_row_spec_without_telemetry(first.spec_json))


def refusal(geometry: dict, **changes) -> str:
    with pytest.raises(RowIntakeError) as refused:
        build(geometry, **changes)
    assert str(refused.value).startswith(refused.value.reason + ": ")
    return refused.value.reason


def test_refusals_name_their_reason() -> None:
    base = read_rotor_geometry(FIXTURES / "rotor-37-rotor")

    def changed(edit) -> dict:
        geometry = copy.deepcopy(base)
        edit(geometry)
        return geometry

    def swap(g):
        g["fractions"] = list(g["fractions"])
        g["fractions"][3], g["fractions"][4] = g["fractions"][4], g["fractions"][3]

    assert refusal(changed(swap)) == "fractions"
    assert refusal(changed(lambda g: g["flowpath"].update(hub_r=np.asarray(g["flowpath"]["hub_r"]) + 100.0))) == "flowpath"
    assert refusal(changed(lambda g: g.update(hub_clearance=0.5))) == "clearance"
    assert refusal(changed(lambda g: g.update(u=[1.0, 0.0, 0.0]))) == "frame"
    assert refusal(changed(lambda g: g.update(axis=[0.0, 0.0, 2.0]))) == "frame"

    def off_surface(g):
        g["sections"] = [s * np.array([1.0, 1.001, 1.0]) for s in g["sections"]]

    assert refusal(changed(off_surface)) == "section-surface"

    def opened(g):
        g["sections"] = list(g["sections"])
        g["sections"][7] = g["sections"][7][: int(0.9 * len(g["sections"][7]))]

    assert refusal(changed(opened)) == "section-open"

    def crossed(g):
        g["sections"] = list(g["sections"])
        s = g["sections"][7].copy()
        third = len(s) // 3
        s[third:2 * third] = s[third:2 * third][::-1].copy()
        g["sections"][7] = s

    assert refusal(changed(crossed)) in {"section-simple", "section-edges"}

    def short(g):
        g["fractions"] = list(g["fractions"])[2:]
        g["sections"] = list(g["sections"])[2:]

    assert refusal(changed(short)) == "end-extrapolation"
    assert refusal(base, stations_mm=[106.7, -41.9]) == "stations"
    assert refusal(base, deflection_mm=0.0) == "extraction"
    assert refusal(base, sources=[]) == "provenance"


def test_the_intake_spec_meshes_through_the_row_api(intakes) -> None:
    """Factor 1 at the spacing opencad's rotor adapter maps (its `rotorRans` settings); at the diagnostic
    factor 0.5 (D47) the loft through the cuts sits 3 µm over the blade's 55.6 µm chordal threshold."""
    intake = intakes["rotor-37-rotor"]
    spec = json.loads((ROOT / "cases/rotor-37/rotor-legacy-su2-3d.json").read_text())
    spec["row"]["clearance"] = {"kind": "gap"}
    text = json.dumps(spec)
    prediction = json.loads(opengrid.predict_row(intake.spec_json, text))
    mesh = opengrid.mesh_row(intake.spec_json, text, hub_rotating=intake.hub_rotating_m, hub_leak=intake.hub_leak_m)
    assert mesh.cell_count == prediction["counts"]["cells"]
    assert mesh.case_semantic_sha256 == intake.semantic_sha256
    quality = json.loads(mesh.quality_json())
    assert [gate["gate"] for gate in quality["hard_gates"] if not gate["passed"]] == []
    # The rotating tip's corners pass 150°, which su2 only reports; its short edges clear the gate.
    corner = next(gate for gate in quality["reported_gates"] if gate["gate"] == "moving_wall_corner_angle")
    moving = {patch["patch"]: patch["maximum_deg"] for patch in quality["wall_corner_angles"]["patches"] if patch["moving"]}
    assert moving["blade"] < 150.0
    assert moving["blade_tip"] == pytest.approx(161.54802680937618)
    assert not corner["passed"] and corner["worst"] == pytest.approx(moving["blade_tip"])
    short = next(gate for gate in quality["hard_gates"] if gate["gate"] == "moving_wall_short_edge")
    assert short["passed"] and short["worst"] == pytest.approx(quality["wall_short_edges"]["worst_moving"]["ratio"])
    assert short["worst"] > 0.037
    assert {"blade_tip", "hub_leak", "hub", "hub_static", "shroud"} <= set(mesh.patches)
    record = json.loads(mesh.record_json())
    assert record["stations_m"] == pytest.approx([-0.0419, 0.1067])
