import copy
import hashlib
import json
import os
import re
import struct
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator

import opengrid as og
from opengrid.cad import check_blade_sections


ROOT = Path(__file__).parents[1]
REPO = ROOT.parent
CASES = {
    "lsrr/s1": ROOT / "cases/lsrr/s1.json",
    "lsrr/r1": ROOT / "cases/lsrr/r1.json",
    "lsrr/s2": ROOT / "cases/lsrr/s2.json",
    "ls-89/vane": ROOT / "cases/ls-89/vane.json",
    "rotor-37/rotor": ROOT / "cases/rotor-37/rotor.json",
    "stage-35/rotor": ROOT / "cases/stage-35/rotor.json",
    "stage-35/stator": ROOT / "cases/stage-35/stator.json",
    "babyjet-t1/rotor": ROOT / "cases/babyjet-t1/rotor.json",
}


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_generated_blade_row_schema_and_all_required_cases() -> None:
    schema_path = ROOT / "schemas/BladeRowSpec.json"
    schema = json.loads(_text(schema_path))
    generated = json.loads(og.blade_row_spec_schema_json())
    assert schema == generated
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    for name, path in CASES.items():
        assert path.is_file(), name
        spec = json.loads(_text(path))
        validator.validate(spec)
        og.validate_blade_row_spec(_text(path))


def test_case_provenance_and_bundled_source_hashes() -> None:
    for case, path in CASES.items():
        spec = json.loads(_text(path))
        provenance = spec["provenance"]
        assert provenance["schema_version"] == spec["schema_version"] == 1
        assert provenance["branch_id"]
        assert provenance["extractor_version"] == "opengrid-cad-2"
        assert provenance["telemetry"]["python_ocp_extraction_wall_s"] >= 0
        assert provenance["telemetry"]["rust_surface_evaluation_us_per_point"] > 0
        sources = provenance["sources"]
        assert [source["path"] for source in sources] == sorted(
            source["path"] for source in sources
        )
        for source in sources:
            reference = Path(source["path"])
            assert not reference.is_absolute() and ".." not in reference.parts
            assert re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
            if reference.parts[0] == "opengrid":
                path = ROOT / reference.relative_to("opengrid")
                assert path.is_file(), (case, path)
                assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"]


@pytest.mark.authority
def test_external_case_authority_hashes() -> None:
    root = Path(os.environ.get("OPENGRID_AUTHORITY_ROOT", REPO))
    for case, case_path in CASES.items():
        for source in json.loads(_text(case_path))["provenance"]["sources"]:
            reference = Path(source["path"])
            assert not reference.is_absolute() and ".." not in reference.parts
            if reference.parts[0] != "opengrid":
                path = root / reference
                assert path.is_file(), (case, path)
                assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"]


def test_rust_surface_reproduces_every_sampled_knot_checked() -> None:
    for path in CASES.values():
        text = _text(path)
        spec = json.loads(text)
        sections = spec["blade"]["sections"]
        for section in (sections[0], sections[len(sections) // 2], sections[-1]):
            indices = sorted(
                {
                    0,
                    len(section["u"]) // 4,
                    section["leading_edge_index"],
                    3 * len(section["u"]) // 4,
                    len(section["u"]) - 1,
                }
            )
            u = np.asarray([section["u"][index] for index in indices], dtype=np.float64)
            evaluated = og.evaluate_blade_surface(
                text, section["span_fraction"], u
            )
            expected = np.asarray(
                [
                    [
                        section["points_m"][index]["x"],
                        section["points_m"][index]["y"],
                        section["points_m"][index]["z"],
                    ]
                    for index in indices
                ]
            )
            np.testing.assert_array_equal(evaluated, expected)


def test_cases_store_only_authority_section_counts() -> None:
    expected = {
        "lsrr/s1": 5,
        "lsrr/r1": 5,
        "lsrr/s2": 5,
        "ls-89/vane": 2,
        "rotor-37/rotor": 21,
        "stage-35/rotor": 15,
        "stage-35/stator": 24,
        "babyjet-t1/rotor": 3,
    }
    for case, count in expected.items():
        spec = json.loads(_text(CASES[case]))
        assert len(spec["blade"]["sections"]) == count
    for case in (
        "lsrr/s1",
        "rotor-37/rotor",
        "stage-35/rotor",
        "stage-35/stator",
        "babyjet-t1/rotor",
    ):
        spec = json.loads(_text(CASES[case]))
        assert spec["blade"]["representation"]["kind"] == "sampled_span_polynomial"
        assert len(spec["blade"]["sections"]) < 49


def test_stage35_stores_its_table_spans_and_declared_d36_knots_only() -> None:
    """Stage 35 stores the table-count spans k/(n-1) and, beyond them, only the zone edges, fold
    spans and crease entries/exits its provenance declares (ARCHITECTURE.md D36)."""
    for case, table_sections in (("stage-35/rotor", 12), ("stage-35/stator", 10)):
        spec = json.loads(_text(CASES[case]))
        spans = [section["span_fraction"] for section in spec["blade"]["sections"]]
        authority = spec["provenance"]["authority"]
        assert "D36 declared regularization" in authority, case
        declared = [
            float(value)
            for pair in re.findall(r"\[(\d\.\d+), (\d\.\d+)\]", authority)
            for value in pair
        ]
        table = [k / (table_sections - 1) for k in range(table_sections)]
        for value in table:
            assert any(abs(span - value) <= 1.0e-12 for span in spans), (case, value)
        for span in spans:
            assert any(abs(span - value) <= 1.0e-12 for value in table) or any(
                abs(span - value) <= 5.0e-7 for value in declared
            ), (case, span)


def test_every_stored_section_passes_the_section_check() -> None:
    for case, path in CASES.items():
        assert check_blade_sections(json.loads(_text(path))) == [], case


def test_stage35_sections_close_on_the_shared_te_edge() -> None:
    for case in ("stage-35/rotor", "stage-35/stator"):
        for section in json.loads(_text(CASES[case]))["blade"]["sections"]:
            points = section["points_m"]
            assert points[0] == points[-1], (case, section["span_fraction"])


def _ls89() -> dict:
    return json.loads(_text(CASES["ls-89/vane"]))


def _move(spec: dict, section: int, index: int, offset_m: tuple[float, float, float]) -> None:
    point = spec["blade"]["sections"][section]["points_m"][index]
    for axis, value in zip("xyz", offset_m, strict=True):
        point[axis] += value


def test_section_check_rejects_a_notch() -> None:
    spec = _ls89()
    section = spec["blade"]["sections"][0]
    middle = (section["leading_edge_index"] + len(section["points_m"])) // 2
    p = section["points_m"]
    centroid = np.mean([[q["x"], q["y"], q["z"]] for q in p], axis=0)
    here = np.array([p[middle]["x"], p[middle]["y"], p[middle]["z"]])
    inward = (centroid - here) / np.linalg.norm(centroid - here)
    _move(spec, 0, middle, tuple(5.0e-4 * inward))
    messages = check_blade_sections(spec)
    assert any("against its orientation" in message for message in messages), messages


def test_section_check_rejects_a_self_intersection() -> None:
    spec = _ls89()
    points = spec["blade"]["sections"][1]["points_m"]
    points[300], points[303] = points[303], points[300]
    messages = check_blade_sections(spec)
    assert any("not a simple polygon" in message for message in messages), messages


def test_section_check_rejects_a_spurious_te_gap() -> None:
    spec = _ls89()
    section = spec["blade"]["sections"][1]
    leading = section["leading_edge_index"]
    xyz = np.asarray([[p["x"], p["y"], p["z"]] for p in section["points_m"]])
    cut = int(np.argmax(np.linalg.norm(xyz[:leading] - xyz[-1], axis=1) > 2.0e-4))
    old = np.arange(cut, leading + 1, dtype=float)
    new = np.linspace(cut, leading, leading + 1)
    side = np.column_stack([np.interp(new, old, xyz[cut : leading + 1, k]) for k in range(3)])
    for index, point in enumerate(side):
        section["points_m"][index] = dict(zip("xyz", map(float, point), strict=True))
    messages = check_blade_sections(spec)
    assert any("TE gap" in message for message in messages), messages
    assert not any("not a simple polygon" in message for message in messages), messages


def test_semantic_hash_excludes_only_extraction_telemetry() -> None:
    for path in CASES.values():
        original = json.loads(_text(path))
        changed = copy.deepcopy(original)
        changed["provenance"]["telemetry"] = {
            "python_ocp_extraction_wall_s": 999.0,
            "rust_surface_evaluation_us_per_point": 888.0,
            "evaluated_points": 777,
        }
        changed_text = json.dumps(changed, sort_keys=True, separators=(",", ":"))
        assert (
            og.blade_row_semantic_sha256(changed_text)
            == original["semantic_sha256"]
        )
        assert bytes(
            og.canonical_blade_row_spec_without_telemetry(changed_text)
        ) == bytes(
            og.canonical_blade_row_spec_without_telemetry(_text(path))
        )


def _same_floats(expected, actual, where: str) -> int:
    """Asserts two JSON values are equal with every float bit for bit; returns the float count."""
    if isinstance(expected, dict):
        assert expected.keys() == actual.keys(), where
        return sum(_same_floats(expected[key], actual[key], f"{where}/{key}") for key in expected)
    if isinstance(expected, list):
        assert len(expected) == len(actual), where
        return sum(
            _same_floats(left, right, f"{where}[{index}]")
            for index, (left, right) in enumerate(zip(expected, actual, strict=True))
        )
    if isinstance(expected, float):
        assert isinstance(actual, float), where
        assert struct.pack("<d", expected) == struct.pack("<d", actual), (where, expected, actual)
        return 1
    assert expected == actual, where
    return 0


def test_rust_parse_returns_every_python_json_float_bit_for_bit() -> None:
    """D39: every case's floats survive Python `json` -> Rust -> Python `json` unchanged, the path
    the seal takes, so no stored hash depends on serde_json's float parser."""
    for case, path in CASES.items():
        spec = json.loads(_text(path))
        sent = json.dumps(spec, sort_keys=True, separators=(",", ":"))
        returned = json.loads(bytes(og.canonical_blade_row_spec_without_telemetry(sent)))
        del spec["provenance"]["telemetry"]
        assert _same_floats(spec, returned, case) > 0, case
    for path in sorted((ROOT / "cases/synthetic-cascade").glob("*case.json")):
        case = json.loads(_text(path))
        returned = json.loads(og.seal_synthetic_cascade(json.dumps(case)))
        assert _same_floats(case, returned, path.name) > 0, path.name


def test_case_clearances_and_rotation_assignments() -> None:
    expected = {
        "lsrr/s1": (False, "none"),
        "lsrr/r1": (True, "tip"),
        "lsrr/s2": (False, "none"),
        "ls-89/vane": (False, "none"),
        "rotor-37/rotor": (True, "tip"),
        "stage-35/rotor": (True, "tip"),
        "stage-35/stator": (False, "hub"),
        "babyjet-t1/rotor": (True, "tip"),
    }
    for case, path in CASES.items():
        spec = json.loads(_text(path))
        assert (spec["rotating"], spec["clearance"]["kind"]) == expected[case]
        assert spec["units"] == {
            "angle": "rad",
            "angular_velocity": "rad_s",
            "length": "m",
        }
