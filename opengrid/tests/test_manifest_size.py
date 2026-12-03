"""NFR-5 (order 054): every manifest is at most 1 MB, each failed or noted set in it is a count, the
SHA-256 of its canonical encoding (labels ascending, each a little-endian u64) and a few worst
members, and the full sets are optional bulk evidence beside the manifest, referenced by file and
hash. Every fixture's manifest validates against the generated schemas."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import opengrid
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
LIMIT = 1_000_000
SCHEMAS = {
    name: Draft202012Validator(json.loads((ROOT / f"schemas/{name}.json").read_text()))
    for name in ("Manifest", "SectionQuality", "RowQuality")
}
POLY_MESHES = [
    "order-097",
    "order-004-2d-determinant",
    "order-038-oracle/jitter-0.45",
    "order-038-oracle/swap-nodes",
    "order-038-oracle/twist-face",
]
SECTIONS = [
    ("synthetic", ROOT / "cases/synthetic-cascade/case.json", ROOT / "cases/synthetic-cascade/mesh-spec.json"),
    ("ls-89-loop", FIXTURES / "ls-89-legacy-loop/loop.json", FIXTURES / "ls-89-legacy-loop/mesh-spec.json"),
]


def canonical(labels: np.ndarray) -> str:
    return hashlib.sha256(np.sort(labels.astype("<u8")).tobytes()).hexdigest()


@pytest.fixture(scope="session")
def cli() -> Path:
    subprocess.run(["cargo", "build", "-q", "-p", "opengrid-cli"], cwd=ROOT, check=True, timeout=1800)
    return Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target")) / "debug/opengrid"


def run(cli: Path, *arguments: str) -> None:
    result = subprocess.run([str(cli), *arguments], cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert result.returncode in (0, 1), result.stderr


def row_spec(spec: str, factor: float, **row) -> str:
    value = json.loads((ROOT / spec).read_text())
    value["refinement_factor"] = factor
    value["row"].update(row)
    return json.dumps(value)


@pytest.fixture(scope="module")
def gap_row() -> opengrid.RowMesh:
    case = (ROOT / "cases/rotor-37/rotor.json").read_text()
    return opengrid.mesh_row(case, row_spec("cases/rotor-37/rotor-legacy-su2-3d.json", 0.5, clearance={"kind": "gap"}))


@pytest.fixture(scope="module")
def manifests(cli, gap_row, tmp_path_factory) -> dict[str, dict]:
    """Every fixture's manifest: the polyMesh checks, the section and cascade pipelines, a stacked row
    (both profiles) and a clearance-gap row."""
    root = tmp_path_factory.mktemp("manifests")
    out = {}
    for name in POLY_MESHES:
        path = root / f"{name.replace('/', '-')}.json"
        run(cli, "check", str(FIXTURES / name), "--output", str(path))
        out[f"poly_mesh {name}"] = json.loads(path.read_text())
    for name, case, spec in SECTIONS:
        run(cli, "mesh", "--case", str(case), "--spec", str(spec), "--output", str(root / name))
        out[f"section {name}"] = json.loads((root / name / "manifest.json").read_text())
    fixture = FIXTURES / "ls-89-legacy-loop"
    loop = json.loads((fixture / "loop.json").read_text())
    cascade = opengrid.mesh_cascade(
        np.load(fixture / "loop-mm.npy"),
        "mm",
        -55.0,
        103.0,
        57.5,
        (0.002, 1.0, 1.18, 0.05, 2.0),
        name=loop["name"],
        sources=[(s["path"], s["sha256"], s["role"]) for s in loop["provenance"]["sources"]],
        plane=([0.0, 0.0, 50.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]),
        authority=loop["provenance"]["authority"],
        extractor=loop["provenance"]["extractor"],
    )
    out["cascade ls-89"] = json.loads(cascade.manifest_json())
    s1 = (ROOT / "cases/lsrr/s1.json").read_text()
    for config in ("foam", "su2"):
        mesh = opengrid.mesh_row(s1, row_spec(f"cases/lsrr/s1-{config}-3d.json", 0.5))
        out[f"row lsrr-s1 S-{config}-3d"] = json.loads(mesh.manifest_json())
    out["gap row r37 S-su2-3d"] = json.loads(gap_row.manifest_json())
    return out


def test_every_fixture_manifest_validates_and_is_at_most_one_megabyte(manifests) -> None:
    assert len(manifests) == len(POLY_MESHES) + len(SECTIONS) + 4
    for name, manifest in manifests.items():
        errors = [error.message for error in SCHEMAS["Manifest"].iter_errors(manifest)]
        assert not errors, (name, errors[:3])
        quality = {"section": "SectionQuality", "row": "RowQuality"}.get(manifest["subject"])
        if quality:
            errors = [error.message for error in SCHEMAS[quality].iter_errors(manifest["quality"])]
            assert not errors, (name, errors[:3])
        size = len(json.dumps(manifest, indent=2, ensure_ascii=False).encode())
        assert size <= LIMIT, (name, size)
        assert "bulk_evidence" not in manifest, name
        for set_name, record in manifest["quality"]["exact_openfoam"]["failed_sets"].items():
            assert set(record) == {"count", "sha256", "worst"}, (name, set_name)
            assert len(record["worst"]) == min(record["count"], 3), (name, set_name)
            if record["count"] == 0:
                assert record["sha256"] == hashlib.sha256(b"").hexdigest()
    # The failing fixtures exercise every kind of set record: cells, faces and their locators.
    gap = manifests["gap row r37 S-su2-3d"]["quality"]
    determinant = gap["exact_openfoam"]["failed_sets"]["underdeterminedCells"]
    assert determinant["count"] > 100_000
    assert determinant["worst"][0]["value"] == gap["exact_openfoam"]["cell_determinant"]["minimum"]
    assert determinant["worst"][0]["cells"][0]["cell"] == determinant["worst"][0]["label"]
    assert {"layer", "eta", "site"} <= set(determinant["worst"][0]["cells"][0])
    faces = gap["exact_openfoam"]["failed_sets"]["lowQualityTetFaces"]["worst"]
    assert faces and all(len(member["cells"]) in (1, 2) for member in faces)
    groups = gap["non_orthogonality_groups"]
    assert len(groups["largest"]) == min(groups["count"], 3)
    section = manifests["section synthetic"]["quality"]
    worst = section["exact_openfoam"]["failed_sets"]["underdeterminedCells"]["worst"]
    assert worst and set(worst[0]["cells"][0]) == {"cell", "block"}
    poly = manifests["poly_mesh order-038-oracle/jitter-0.45"]["quality"]["exact_openfoam"]["failed_sets"]
    assert any(record["count"] for record in poly.values())
    assert all("cells" not in member for record in poly.values() for member in record["worst"])


def check_evidence(directory: Path, manifest: dict, quality: dict) -> int:
    """Every bulk-evidence file re-hashes to its index entry and to the report's set record; returns
    how many there are."""
    index = manifest["bulk_evidence"]
    records = {f"exact_openfoam.{name}": record for name, record in quality["exact_openfoam"]["failed_sets"].items()}
    nonempty = {name for name, record in records.items() if record["count"]}
    assert nonempty <= set(index), nonempty - set(index)
    hashes = {gate["failed_sha256"] for gate in quality["hard_gates"] + quality["reported_gates"] if gate["failed"] and gate["failed_sha256"]}
    assert hashes <= {entry["sha256"] for entry in index.values()}
    for name, entry in index.items():
        assert entry["file"] == f"set-{name}.npy"
        labels = np.load(directory / entry["file"])
        assert labels.dtype == np.dtype("<u8") and labels.shape == (entry["count"],), name
        assert np.all(np.diff(labels.astype(np.int64)) > 0), name
        assert hashlib.sha256(labels.tobytes()).hexdigest() == canonical(labels) == entry["sha256"], name
        if name in records:
            assert (records[name]["count"], records[name]["sha256"]) == (entry["count"], entry["sha256"])
    return len(index)


def test_bulk_evidence_round_trips_through_the_cli(cli, tmp_path) -> None:
    case, spec = SECTIONS[0][1:]
    run(cli, "mesh", "--case", str(case), "--spec", str(spec), "--output", str(tmp_path / "plain"))
    run(cli, "mesh", "--case", str(case), "--spec", str(spec), "--output", str(tmp_path / "evidence"), "--bulk-evidence")
    plain = json.loads((tmp_path / "plain/manifest.json").read_text())
    manifest = json.loads((tmp_path / "evidence/manifest.json").read_text())
    assert manifest["semantic_sha256"] == plain["semantic_sha256"]
    assert not list((tmp_path / "plain").glob("set-*"))
    assert check_evidence(tmp_path / "evidence", manifest, manifest["quality"]) >= 2
    assert "exact_openfoam.underdeterminedCells" in manifest["bulk_evidence"]
    poly = tmp_path / "poly"
    poly.mkdir()
    run(cli, "check", str(FIXTURES / "order-038-oracle/jitter-0.45"), "--output", str(poly / "manifest.json"), "--bulk-evidence")
    manifest = json.loads((poly / "manifest.json").read_text())
    assert check_evidence(poly, manifest, manifest["quality"]) >= 1


def test_bulk_evidence_round_trips_through_the_python_option(gap_row, tmp_path) -> None:
    plain = json.loads(gap_row.write_manifest(tmp_path / "plain"))
    assert "bulk_evidence" not in plain and not list((tmp_path / "plain").glob("set-*"))
    assert json.loads((tmp_path / "plain/manifest.json").read_text()) == plain
    written = json.loads(gap_row.write_manifest(tmp_path / "evidence", bulk_evidence=True))
    assert written["semantic_sha256"] == plain["semantic_sha256"] == gap_row.manifest_semantic_sha256
    stored = json.loads((tmp_path / "evidence/manifest.json").read_text())
    assert stored == written
    assert check_evidence(tmp_path / "evidence", stored, json.loads(gap_row.quality_json())) >= 3
    determinant = np.load(tmp_path / "evidence" / stored["bulk_evidence"]["exact_openfoam.underdeterminedCells"]["file"])
    worst = stored["quality"]["exact_openfoam"]["failed_sets"]["underdeterminedCells"]["worst"]
    assert {member["label"] for member in worst} <= set(determinant.tolist())
