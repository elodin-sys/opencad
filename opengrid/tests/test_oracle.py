from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORDER_097 = FIXTURES / "order-097"
ORDER_107 = FIXTURES / "order-107"
POLY_MESH_FILES = ("points", "faces", "owner", "neighbour", "boundary", "cellZones")
FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _poly_mesh_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for name in POLY_MESH_FILES:
        digest.update(name.encode("ascii"))
        digest.update(b"\0")
        with (root / name).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def _labels(path: Path) -> list[int]:
    text = path.read_text(encoding="ascii")
    match = re.search(r"(?m)^(\d+)\s*\n^\(\s*$", text)
    if match is None:
        raise AssertionError(f"no OpenFOAM label list in {path}")
    count = int(match.group(1))
    end = text.find("\n)", match.end())
    if end < 0:
        raise AssertionError(f"unterminated OpenFOAM label list in {path}")
    values = [int(value) for value in text[match.end() : end].split()]
    assert len(values) == count, (path, count, len(values))
    return values


def _canonical_label_sha256(values: list[int]) -> str:
    digest = hashlib.sha256()
    for value in sorted(values):
        digest.update(struct.pack("<q", value))
    return digest.hexdigest()


def _required(pattern: str, text: str, description: str) -> re.Match[str]:
    match = re.search(pattern, text, re.DOTALL | re.MULTILINE)
    if match is None:
        raise AssertionError(f"checkMesh output has no {description}")
    return match


def parse_check_mesh(text: str) -> dict[str, Any]:
    non_ortho = _required(
        rf"Mesh non-orthogonality Max:\s*({FLOAT}).*?"
        r"Number of severely non-orthogonal \(> 70 degrees\) faces:\s*(\d+)",
        text,
        "non-orthogonality summary",
    )
    skew = _required(
        rf"Max skewness\s*=\s*({FLOAT}),\s*(\d+)\s+highly skew faces",
        text,
        "skewness summary",
    )
    determinant = _required(
        rf"Cell determinant \(wellposedness\)\s*:\s*minimum:\s*({FLOAT}).*?"
        r"Cells with small determinant \(< 0\.001\) found, number of cells:\s*(\d+)",
        text,
        "cell-determinant summary",
    )
    weight = _required(
        rf"Face interpolation weight\s*:\s*minimum:\s*({FLOAT}).*?"
        r"Faces with small interpolation weight \(< 0\.05\) found, number of faces:\s*(\d+)",
        text,
        "interpolation-weight summary",
    )
    failed = _required(r"Failed\s+(\d+)\s+mesh checks", text, "failed-check count")
    return {
        "mesh_ok": bool(re.search(r"(?m)^Mesh OK\.\s*$", text)),
        "failed_checks": int(failed.group(1)),
        "categories": {
            "skewness": {
                "count": int(skew.group(2)),
                "maximum": float(skew.group(1)),
            },
            "cell_determinant": {
                "count": int(determinant.group(2)),
                "minimum": float(determinant.group(1)),
            },
            "interpolation_weight": {
                "count": int(weight.group(2)),
                "minimum": float(weight.group(1)),
            },
            "non_orthogonality": {
                "count_over_70": int(non_ortho.group(2)),
                "maximum_degrees": float(non_ortho.group(1)),
            },
        },
    }


def _assert_native_summary(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    assert actual["mesh_ok"] is expected["mesh_ok"]
    assert actual["failed_checks"] == expected["failed_checks"]
    for category, actual_values in actual["categories"].items():
        expected_values = expected["categories"][category]
        for key, value in actual_values.items():
            if isinstance(value, float):
                assert value == pytest.approx(expected_values[key], rel=1e-12, abs=1e-15)
            else:
                assert value == expected_values[key]


def _verify_order_097_files() -> dict[str, Any]:
    expected = _load(ORDER_097 / "expected.json")
    root = ORDER_097 / "constant/polyMesh"
    for name, digest in expected["poly_mesh"]["file_sha256"].items():
        assert _sha256(root / name) == digest
    assert _poly_mesh_sha256(root) == expected["poly_mesh"]["sha256"]
    return expected


def _detect_runtime() -> str | None:
    preferred = os.environ.get("OPENGRID_CONTAINER") or os.environ.get("OPENCAD_CONTAINER")
    candidates = [preferred] if preferred else ["container", "docker"]
    for runtime in candidates:
        if runtime == "container" and shutil.which(runtime):
            status = subprocess.run(
                [runtime, "system", "status"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if status.returncode == 0:
                return runtime
        if runtime == "docker" and shutil.which(runtime):
            status = subprocess.run(
                [runtime, "info"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if status.returncode == 0:
                return runtime
    return None


def _image_digest(runtime: str, image: str) -> str | None:
    if runtime == "container":
        result = subprocess.run(
            [runtime, "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode:
            return None
        data = json.loads(result.stdout)
        first = data[0] if isinstance(data, list) else data
        configuration = first.get("configuration", {})
        return configuration.get("descriptor", {}).get("digest") or first.get("id")

    result = subprocess.run(
        [runtime, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        return None
    first = json.loads(result.stdout)[0]
    repo_digests = first.get("RepoDigests") or []
    if repo_digests:
        return repo_digests[0].rsplit("@", 1)[-1]
    return first.get("Id")


def _run_check_mesh(runtime: str, case: Path, image: str) -> subprocess.CompletedProcess[str]:
    command = [runtime, "run", "--rm"]
    if runtime == "container":
        command += [
            "--mount",
            f"type=bind,source={case.resolve()},target=/case",
            "-w",
            "/case",
            "-c",
            "2",
            "-m",
            "8g",
        ]
    else:
        command += [
            "--mount",
            f"type=bind,source={case.resolve()},target=/case",
            "-w",
            "/case",
            "--cpus",
            "2",
            "--memory",
            "8g",
        ]
    command += [
        image,
        "bash",
        "-lc",
        "source /usr/lib/openfoam/openfoam2412/etc/bashrc"
        " && cd /case"
        " && checkMesh -constant -allGeometry -allTopology -writeSets vtk -noFunctionObjects",
    ]
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_golden_fixture_integrity_and_recorded_oracle() -> None:
    expected_097 = _verify_order_097_files()
    recorded = (ORDER_097 / "checkMesh.stdout.txt").read_text(encoding="utf-8")
    _assert_native_summary(parse_check_mesh(recorded), expected_097["native"])

    expected_107 = _load(ORDER_107 / "expected.json")
    for name, record in expected_107["fields"].items():
        assert _sha256(ORDER_107 / "constant" / name) == record["sha256"]
    for name, record in expected_107["sets"].items():
        path = ORDER_107 / "constant/polyMesh/sets" / name
        assert _sha256(path) == record["raw_sha256"]
        values = _labels(path)
        assert len(values) == record["count"]
        assert _canonical_label_sha256(values) == record["canonical_label_sha256"]

    order_000 = _load(FIXTURES / "order-000/evidence-summary.json")
    assert order_000["architecture_verdict"] == "NO-GO"
    assert order_000["smallest_next_dependency"].startswith(
        "surface-parameter-aware spanwise correspondence"
    )


@pytest.mark.native
def test_order_097_native_oracle(tmp_path: Path) -> None:
    expected = _verify_order_097_files()
    solver_images = _load(FIXTURES / "solver-images.json")
    image = solver_images["openfoam"]["image"]
    allowed_digests = {
        solver_images["openfoam"]["oci_index_digest"],
        solver_images["openfoam"]["platform_manifest_digest"],
    }

    runtime = _detect_runtime()
    if runtime is None:
        pytest.skip("no Apple container or Docker runtime is running")
    digest = _image_digest(runtime, image)
    if digest is None:
        pytest.skip(f"pinned image {image} is not available")
    if not digest.startswith("sha256:"):
        digest = f"sha256:{digest}"
    assert digest in allowed_digests

    case = tmp_path / "order-097"
    shutil.copytree(ORDER_097 / "constant", case / "constant")
    shutil.copytree(ORDER_097 / "system", case / "system")
    result = _run_check_mesh(runtime, case, image)
    transcript = result.stdout + "\n" + result.stderr
    assert result.returncode == expected["native"]["exit_status"], transcript
    _assert_native_summary(parse_check_mesh(transcript), expected["native"])

    sets = case / "constant/polyMesh/sets"
    for name, raw_digest in expected["native"]["raw_set_sha256"].items():
        path = sets / name
        assert _sha256(path) == raw_digest
        values = _labels(path)
        category = next(
            record
            for record in expected["native"]["categories"].values()
            if record["set"] == name
        )
        count = category.get("count", category.get("count_over_70"))
        assert len(values) == count
        assert (
            _canonical_label_sha256(values)
            == expected["native"]["canonical_label_sha256"][name]
        )


# --- M4 exporters (order 032): stock solvers accept every written mesh ---

M4_SCHEMA = json.loads((FIXTURES.parent.parent / "schemas/Manifest.json").read_text())
# OpenGrid metric -> the set `checkMesh -writeSets` writes for it (absent when empty).
CHECK_MESH_SETS = {
    "cell_determinant": "underdeterminedCells",
    "interpolation_weight": "lowWeightFaces",
    "skewness": "skewFaces",
    "non_orthogonality": "nonOrthoFaces",
    "face_pyramids": "wrongOrientedFaces",
    "face_tets": "lowQualityTetFaces",
    "concave_cells": "concaveCells",
    "volume_ratio": "lowVolRatioFaces",
    "face_concavity": "concaveFaces",
    "face_flatness": "warpedFaces",
}
EMPTY_SET_SHA256 = _canonical_label_sha256([])


@pytest.fixture(scope="session")
def opengrid_cli() -> Path:
    root = FIXTURES.parent.parent
    subprocess.run(
        ["cargo", "build", "--release", "-q", "-p", "opengrid-cli"],
        cwd=root,
        check=True,
        timeout=1800,
    )
    return Path(os.environ.get("CARGO_TARGET_DIR", root / "target")) / "release/opengrid"


def _require_runtime() -> None:
    if _detect_runtime() is None:
        pytest.skip("no Apple container or Docker runtime is running")


def _cli_check(
    cli: Path, path: Path, output: Path, transcript: Path, bulk_evidence: bool = False
) -> dict[str, Any]:
    result = subprocess.run(
        [str(cli), "check", str(path), "--native", "--output", str(output), "--transcript", str(transcript)]
        + (["--bulk-evidence"] if bulk_evidence else []),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return _load(output)


def _validate_manifest(manifest: dict[str, Any]) -> None:
    from jsonschema import Draft202012Validator

    errors = list(Draft202012Validator(M4_SCHEMA).iter_errors(manifest))
    assert not errors, errors[0].message


def _evidence(name: str, value: Any) -> None:
    root = os.environ.get("OPENGRID_EVIDENCE_DIR")
    if root:
        Path(root).mkdir(parents=True, exist_ok=True)
        (Path(root) / name).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _keep_transcript(name: str, transcript: Path) -> None:
    root = os.environ.get("OPENGRID_EVIDENCE_DIR")
    if root:
        target = Path(root) / "transcripts" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(transcript, target)


def _cascades(root: Path) -> list[tuple[str, Path]]:
    import opengrid
    from opengrid import _opengrid as og

    repository = FIXTURES.parent.parent / "cases/synthetic-cascade"
    case = (repository / "case.json").read_text()
    cases = []
    for factor in (1.0, 1.41, 2.0):
        # S-foam: the openfoam-feasible configuration (S-su2 fails the determinant by design).
        spec = json.loads((repository / "mesh-spec.json").read_text())
        spec["profile"] = "openfoam"
        spec["spacing"]["first_layer_rule"] = {"kind": "d32_margin", "margin": 1.25}
        spec["refinement_factor"] = factor
        mesh = opengrid.mesh_section(case, json.dumps(spec))
        target = root / f"cascade-f{factor:.2f}"
        opengrid.write_section_openfoam(mesh, target / "constant/polyMesh")
        opengrid.write_section_su2(mesh, target / "mesh.su2", target / "config.cfg")
        og.write_section_cgns(mesh, target / "mesh.cgns", target / "mesh-blocks.cgns")
        cases.append((target.name, target))
    return cases


def _set_rows(manifest: dict[str, Any], directory: Path) -> dict[str, Any]:
    """OpenGrid's failed set beside checkMesh's for every set both write: the manifest's count and
    hash, and the labels of its bulk evidence hashed here."""
    import numpy as np

    metrics = manifest["verdict"]["metrics"]
    records = manifest["quality"].get("exact_openfoam", {}).get("failed_sets", {})
    evidence = manifest.get("bulk_evidence", {})
    rows = {}
    for metric, name in CHECK_MESH_SETS.items():
        if metric not in metrics:
            continue
        native = manifest["native"]["sets"].get(name, {"count": 0, "canonical_label_sha256": EMPTY_SET_SHA256})
        entry = evidence.get(f"exact_openfoam.{name}")
        labels = np.load(directory / entry["file"]).tolist() if entry else []
        rows[name] = {
            "opengrid": records[name]["count"],
            "native": native["count"],
            "equal": metrics[metric]["failed_set_sha256"] == native["canonical_label_sha256"]
            and records[name]["sha256"] == native["canonical_label_sha256"]
            and len(labels) == records[name]["count"]
            and _canonical_label_sha256(labels) == native["canonical_label_sha256"],
        }
    return rows


def _native_row(cli: Path, name: str, case: Path) -> dict[str, Any]:
    manifest = _cli_check(cli, case, case / "manifest.json", case / "checkMesh.log", bulk_evidence=True)
    _validate_manifest(manifest)
    _keep_transcript(f"{name}.checkMesh.log", case / "checkMesh.log")
    transcript = (case / "checkMesh.log").read_text()
    return {
        "fixture": name,
        "opengrid_verdict": manifest["verdict"]["verdict"],
        "opengrid_failed_gates": manifest["verdict"]["failed_gates"],
        "native_mesh_ok": manifest["native"]["mesh_ok"],
        "native_failed_checks": manifest["native"]["failed_checks"],
        "native_failures": [line.strip() for line in transcript.splitlines() if line.strip().startswith("***")],
        "native_reports": [line.strip() for line in transcript.splitlines() if line.strip().startswith("*There")],
        "literal_mesh_ok": bool(re.search(r"(?m)^Mesh OK\.\s*$", transcript)),
        "transcript_sha256": manifest["native"]["transcript_sha256"],
        "cells": manifest["counts"]["cells"],
        "sets": _set_rows(manifest, case),
        # checkMesh writes the errors into nonOrthoFaces and prints their count.
        "non_orthogonality_errors": {
            "opengrid": manifest["verdict"]["metrics"]["non_orthogonality_errors"]["count_failed"]
            if "non_orthogonality_errors" in manifest["verdict"]["metrics"]
            else None,
            "native": manifest["native"]["metrics"].get("non_orthogonality_errors", {}).get("count", 0),
        },
    }


@pytest.mark.native
def test_m4_written_meshes_pass_check_mesh_and_su2_dry_runs(tmp_path: Path, opengrid_cli: Path) -> None:
    _require_runtime()
    import _m4_fixtures as fx
    from opengrid import _opengrid as og

    cases = _cascades(tmp_path)
    sector = fx.sector("annular-sector")
    cases.append((sector.name, sector.write(tmp_path / sector.name)))
    annulus = tmp_path / "ami-annulus"
    fx.two_region_annulus().write_openfoam(annulus / "constant/polyMesh")
    cases.append(("ami-annulus", annulus))
    rows = [_native_row(opengrid_cli, name, case) for name, case in cases]
    for row in rows:
        assert row["native_mesh_ok"] and row["literal_mesh_ok"], row
    ami = next(row for row in rows if row["fixture"] == "ami-annulus")
    assert ami["opengrid_verdict"] == "NOT_EVALUATED"
    ami_transcript = (annulus / "checkMesh.log").read_text()
    assert "Calculating AMI weights between owner patch: interface_inner" in ami_transcript

    multizone = tmp_path / "multizone"
    og.write_su2_zones(
        fx.annulus_zone_meshes(),
        multizone / "mesh.su2",
        multizone / "config.cfg",
        ["hub", "shroud"],
        ["inlet_inner", "outlet_inner", "inlet_outer", "outlet_outer"],
        [("interface_inner", "interface_outer")],
    )
    su2 = {}
    for name, config in [
        ("cascade-f1.00", tmp_path / "cascade-f1.00/config.cfg"),
        ("annular-sector", tmp_path / "annular-sector/config.cfg"),
        ("multizone-annulus", multizone / "config.cfg"),
    ]:
        report = _cli_check(opengrid_cli, config, config.with_suffix(".json"), config.with_suffix(".log"))
        _keep_transcript(f"{name}.su2.log", config.with_suffix(".log"))
        assert report["image_digest"] in {
            _load(FIXTURES / "solver-images.json")["su2"]["oci_index_digest"],
            _load(FIXTURES / "solver-images.json")["su2"]["platform_manifest_digest"],
        }
        assert report["accepted"] and report["volume_elements_oriented"], report
        su2[name] = {
            key: report[key]
            for key in ("accepted", "exit_status", "zones_read", "periodic", "surface_reorientations", "errors")
        }
    for name in ("cascade-f1.00", "annular-sector"):
        [match] = su2[name]["periodic"]
        assert match["max_distance_m"] <= 1e-12
        assert su2[name]["surface_reorientations"] == []
        assert su2[name]["zones_read"] == 1
    assert su2["multizone-annulus"]["zones_read"] == 2
    _evidence("acceptance.json", {"check_mesh": rows, "su2": su2})


@pytest.mark.native
def test_m4_check_mesh_and_opengrid_agree_on_verdicts_and_failed_sets(
    tmp_path: Path, opengrid_cli: Path
) -> None:
    _require_runtime()
    import _m4_fixtures as fx

    cases = _cascades(tmp_path)
    notes = {}
    for fixture in fx.verdict_fixtures():
        cases.append((fixture.name, fixture.write(tmp_path / fixture.name)))
        notes[fixture.name] = fixture.note
    rows = []
    for name, case in cases:
        row = _native_row(opengrid_cli, name, case)
        row["note"] = notes.get(name, "2-D synthetic cascade, section path")
        row["agree"] = (row["opengrid_verdict"] != "FAIL") == row["native_mesh_ok"]
        rows.append(row)
    unequal = [(row["fixture"], name) for row in rows for name, value in row["sets"].items() if not value["equal"]]
    _evidence(
        "verdict-agreement.json",
        {"rows": rows, "agree": sum(row["agree"] for row in rows), "total": len(rows), "unequal_sets": unequal},
    )
    assert len(rows) >= 30
    assert [row["fixture"] for row in rows if not row["agree"]] == []
    assert unequal == []
    assert all(len(row["sets"]) == len(CHECK_MESH_SETS) for row in rows)
    errors = [
        (row["fixture"], row["non_orthogonality_errors"])
        for row in rows
        if row["non_orthogonality_errors"]["opengrid"] != row["non_orthogonality_errors"]["native"]
    ]
    assert errors == []
    by_name = {row["fixture"]: row for row in rows}
    # Self-intersecting faces, whose triangle normals cancel.
    swapped = by_name["fail-swapped-nodes"]
    assert "non_orthogonality_errors" in swapped["opengrid_failed_gates"], swapped
    assert swapped["non_orthogonality_errors"]["native"] > 0
    assert swapped["sets"]["nonOrthoFaces"]["native"] > 0
    # Every new row fails on purpose, and a fixture beside it passes literally.
    for gate, failure, near in [
        ("face_pyramids", "fail-inverted-pyramid", "pass-near-inverted-pyramid"),
        ("face_tets", "fail-face-tets-warped", "pass-near-face-tets-warped"),
        ("face_tets", "fail-cyclic-face-tets", "pass-near-cyclic-face-tets"),
        ("concave_cells", "fail-concave-cell", "pass-near-concave-cell"),
        ("concave_cells", "fail-2d-concave-cell", "pass-2d-near-concave-cell"),
    ]:
        assert gate in by_name[failure]["opengrid_failed_gates"], by_name[failure]
        assert not by_name[failure]["native_mesh_ok"]
        assert by_name[near]["native_mesh_ok"] and by_name[near]["opengrid_verdict"] != "FAIL", by_name[near]
    # A volume ratio just above 0.01 needs a layer that already fails the weight.
    for fixture in ("fail-low-volume-ratio", "fail-cyclic-volume-ratio"):
        assert "volume_ratio" in by_name[fixture]["opengrid_failed_gates"], by_name[fixture]
    near_ratio = by_name["near-volume-ratio"]
    assert "volume_ratio" not in near_ratio["opengrid_failed_gates"]
    assert near_ratio["sets"]["lowVolRatioFaces"]["native"] == 0
    # A face-tet failure that is not inverted, a concave cell that is not folded,
    # and warped faces checkMesh only reports.
    assert by_name["fail-face-tets-warped"]["sets"]["wrongOrientedFaces"]["native"] == 0
    assert by_name["fail-concave-cell"]["opengrid_failed_gates"] == ["concave_cells"]
    warped = by_name["note-warped-faces"]
    assert warped["native_mesh_ok"] and warped["sets"]["warpedFaces"]["native"] > 0
    assert warped["opengrid_verdict"] == "PASS_WITH_NOTES"
    assert by_name["pass-near-warped-faces"]["sets"]["warpedFaces"]["native"] == 0
    failures = {row["fixture"] for row in rows if not row["native_mesh_ok"]}
    assert {"fail-skewed-face-set", "fail-low-determinant", "fail-inverted-cell", "fail-folded-cell", "fail-random-45pct"} <= failures


@pytest.mark.native
def test_m4_repeat_hashes_and_section_manifest_validate(tmp_path: Path, opengrid_cli: Path) -> None:
    root = FIXTURES.parent.parent
    output = tmp_path / "repeat"
    result = subprocess.run(
        [
            str(opengrid_cli),
            "repeat",
            "--case",
            str(root / "cases/synthetic-cascade/case.json"),
            "--spec",
            str(root / "cases/synthetic-cascade/mesh-spec.json"),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    report = _load(output / "repeat.json")
    assert report["identical"] is True
    assert report["file_sha256_a"] == report["file_sha256_b"]
    golden = _load(FIXTURES / "devset-golden.json")["meshes"]
    assert report["mesh_semantic_sha256_a"] == report["mesh_semantic_sha256_b"]
    assert len(report["mesh_semantic_sha256_a"]) == 64
    assert golden["syn-sharp/S-su2"]["cells"] == _load(output / "a/mesh.json")["counts"]["cells"]
    assert report["poly_mesh_semantic_sha256_a"] == report["poly_mesh_semantic_sha256_b"]
    assert {"mesh.cgns", "mesh-blocks.cgns", "mesh.su2"} <= set(report["file_sha256_a"])
    for run in ("a", "b"):
        manifest = _load(output / run / "manifest.json")
        _validate_manifest(manifest)
        assert manifest["subject"] == "section"
        writes = manifest["writes"]
        assert set(writes) == {"openfoam", "su2", "cgns"}
        stages = {stage["name"]: stage for stage in manifest["perf"]["stages"]}
        for writer, stage in [("openfoam", "write_openfoam"), ("su2", "write_su2"), ("cgns", "write_cgns")]:
            assert stages[stage]["work"]["bytes"] == writes[writer]["bytes"]
            assert stages[stage]["rates"]["mb_per_s"] > 0.0

    def diff(first: Path, second: Path, *options: str) -> tuple[int, dict[str, Any]]:
        run = subprocess.run(
            [str(opengrid_cli), "diff", str(first), str(second), *options],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert run.returncode in (0, 1), run.stderr
        return run.returncode, json.loads(run.stdout)

    code, same = diff(output / "a", output / "b")
    assert code == 0 and same["identical"] and same["points"]["max_distance_m"] == 0.0
    code, views = diff(output / "a/mesh.json", output / "b/constant/polyMesh")
    assert code == 0 and views["semantic_sha256_a"] == views["semantic_sha256_b"]
    moved = tmp_path / "moved"
    shutil.copytree(output / "a/constant/polyMesh", moved)
    lines = (moved / "points").read_text().splitlines()
    first = next(index for index, line in enumerate(lines) if line.startswith("(") and len(line) > 2)
    x, y, z = (float(value) for value in lines[first].strip("()").split())
    lines[first] = f"({x + 1e-6:.17e} {y:.17e} {z:.17e})"
    (moved / "points").write_text("\n".join(lines) + "\n")
    code, changed = diff(output / "a", moved)
    assert code == 1 and not changed["identical"] and changed["cells"]["only_a"] > 0
    code, loose = diff(output / "a", moved, "--tolerance-m", "1e-5")
    assert code == 0 and loose["identical"]
    _evidence("repeat-f1.00.json", report)
    _evidence("diff.json", {"repeat_a_b": same, "mesh_json_vs_poly_mesh": views, "moved_point": changed, "moved_point_tolerance_1e-5": loose})
