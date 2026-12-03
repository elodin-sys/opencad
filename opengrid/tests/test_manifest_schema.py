import json
from pathlib import Path

from jsonschema import Draft202012Validator


ROOT = Path(__file__).parents[1]


def test_generated_manifest_schema_is_valid_and_carries_the_fr19_record() -> None:
    schema = json.loads((ROOT / "schemas/Manifest.json").read_text())
    Draft202012Validator.check_schema(schema)
    required = set(schema["required"])
    assert {
        "schema_version",
        "opengrid_version",
        "semantic_sha256",
        "subject",
        "versions",
        "inputs",
        "mesh_semantic_sha256",
        "counts",
        "blocks",
        "patches",
        "cell_zones",
        "face_zones",
        "profile",
        "verdict",
        "quality",
        "writes",
        "budget",
        "perf",
    } <= required
    optional = set(schema["properties"]) - required
    assert {"native", "spec", "poly_mesh_sha256", "case_semantic_sha256"} <= optional
    assert [variant["const"] for variant in schema["$defs"]["ManifestSubject"]["oneOf"]] == [
        "poly_mesh",
        "section",
        "row",
    ]
    assert not (ROOT / "schemas/SectionManifest.json").exists()
