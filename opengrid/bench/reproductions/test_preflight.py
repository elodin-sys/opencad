"""Exercise the public file-only preflight entry and its evidence failure paths."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

RUN = Path(__file__).with_name("run.py")
spec = importlib.util.spec_from_file_location("short_failure_runner", RUN)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def cli(*args):
    return subprocess.run(
        [sys.executable, "-IB", str(RUN), *map(str, args)], capture_output=True, text=True, timeout=20, check=False
    )


@pytest.mark.parametrize(
    "name,original",
    [
        ("rotor37-first-write", runner.HISTORICAL / "rotor37-short-writer-profile/writer.py"),
        (
            "stage35-portable-images",
            runner.PRESSURE / "amd64-short-guest-entry-diagnosis/image-adapter/image_adapter.py",
        ),
    ],
)
def test_real_originals_and_repairs(name, original):
    if not original.parent.is_dir():
        pytest.skip("The original solver and writer evidence is required")
    for args, code, expected in [((), 0, "verified"), (("--implementation", original), 1, "failed")]:
        result = cli("--preflight", name, *args)
        assert result.returncode == code, result.stdout + result.stderr
        report = json.loads(result.stdout)
        assert report["preflights"][name]["status"] == expected
        assert report["short_preflight_clear"] == (code == 0)
        assert not any(
            report[key]
            for key in ("full_release_assessed", "full_length_qualification_assessed", "official_score_assessed")
        )
        assert "release_gate_clear" not in report


def test_uncovered_source_and_bad_usage(tmp_path):
    source = tmp_path / "future.py"
    source.write_text("raise RuntimeError('requested source must only be hashed')")
    missing = cli("--preflight", "rotor37-first-write", "--implementation", source)
    assert missing.returncode == 2
    report = json.loads(missing.stdout)
    assert report["short_preflight_clear"] is False
    decision = report["preflights"]["rotor37-first-write"]
    assert decision["status"] == "unavailable"
    if (runner.HISTORICAL / "rotor37-short-writer-profile").is_dir():
        assert "No source-matched native evidence" in decision["reason"]
    else:
        assert "No such file or directory" in decision["reason"]
    assert cli("--preflight", "invalid").returncode == 2
    assert cli("--preflight", "rotor37-first-write", "--report-only").returncode == 2
    assert cli("--implementation", source).returncode == 2


def test_provider_only_or_partial_native_evidence_cannot_clear(monkeypatch, capsys):
    real = runner.checked_json

    def missing_arm(path, pin):
        packet = real(path, pin)
        if path.name == "single-return-claim.json":
            packet["files"] = {k: v for k, v in packet["files"].items() if not k.startswith("off/")}
        return packet

    monkeypatch.setattr(runner, "checked_json", missing_arm)
    assert runner.short_preflight(["stage35-portable-images"], None) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["preflights"]["stage35-portable-images"]["status"] == "unavailable"
    assert not report["short_preflight_clear"]


def test_original_strict_and_edition_routing(monkeypatch, capsys):
    monkeypatch.setattr(runner, "stage35", lambda: ({"test": True}, ["open native failure"], ["archived score failed"]))

    def valid_edition(name, *args):
        assert name == "stage-35" and args == ("--archive", "sealed", "--manifest-sha256", "pin")
        return {"verdict": "PASS"}, []

    monkeypatch.setattr(runner, "case_score", valid_edition)
    monkeypatch.setattr(sys, "argv", ["run.py", "--case", "stage-35", "--edition", "stage-35", "sealed", "pin"])
    assert runner.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["cases"]["stage-35"]["open"] == ["open native failure"]
    assert not report["release_gate_clear"]


@pytest.mark.parametrize("failed_gates", [[], ["conservation"]])
def test_scientific_pass_preserves_an_independent_assembly_failure(monkeypatch, failed_gates):
    score = {
        "archived_required_geometry": [],
        "required_rows": [],
        "verdict": "PASS",
        "terminal_audit": "PASS",
        "terminal_exit": 0,
        "archive_manifest": "test-manifest",
        "identical_rows": 0,
        "assembly_gates": {"ok": False, "failed": failed_gates, "summary": "test assembly gate"},
        "unresolved_mesh_observables": {},
    }
    monkeypatch.setattr(runner, "run", lambda *args: (score, 0.001))
    measured, pending = runner.case_score("stage-35")
    assert measured["verdict"] == "PASS"
    assert measured["assembly_gates"]["ok"] is False
    assert len(pending) == 1 and pending[0].startswith("Assembly evaluation failed")

def test_candidate_archive_root_limits_what_can_be_relocated(tmp_path):
    archive = tmp_path / "archive"
    evidence = archive / runner.HISTORICAL.relative_to(runner.ROOT)
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    # Pinned historical helpers are allowed, and their digests must still match.
    paths = {
        "prepared-checkpoint": evidence / "stage35-followon-coordinator/admission.py",
        "portable-images": evidence / "stage35-infeasible-ring-control/amd64-short-guest-entry-diagnosis/image-adapter/image_adapter.py",
        "first-write": evidence / "rotor37-short-writer-profile/writer.py",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("raise AssertionError('must check digest before use')")
    (candidate / "source.py").write_text("raise AssertionError('only hash candidate sources')")
    (candidate / "prepared.json").write_text("{}")
    (candidate / "samples.json").write_text(json.dumps({
        "case": "rotor-37", "condition": "peak",
        "levels": [{"level": level, "cells": n, "inlet_total_pressure_pa": 100, "outlet_total_pressure_pa": 190}
                   for level, n in zip(("1", "0.8", "0.64"), (10, 20, 30), strict=True)],
    }))
    # Neither an archive copy of a live reader nor a same-named candidate operand can replace the originals.
    foreign_reader = archive / "opengrid/bench/reproductions/public_cases.py"
    foreign_reader.parent.mkdir(parents=True)
    foreign_reader.write_text("raise AssertionError('live reader must stay in invoking checkout')")
    (archive / "samples.json").write_text("{}")
    manifest = candidate / "case.json"
    manifest.write_text(json.dumps({"controls": {
        "stage-35": {"prepared-checkpoint": {"prepared": "prepared.json", "prepared_sha256": "0" * 64},
                     "portable-images": {"implementation": "source.py"}},
        "rotor-37": {"first-write": {"implementation": "source.py"},
                     "peak-pressure-ladder": {"measurements": "samples.json"}},
    }}))
    args = ["--candidate", manifest, "--archive-root", archive]
    for name in (*paths, "peak-pressure-ladder"):
        args.extend(("--control", name))
    proc = cli(*args)
    assert proc.returncode == 2, proc.stderr
    data = json.loads(proc.stdout)
    assert data["archive_root"] == str(archive)
    stage = data["cases"]["stage-35"]["controls"]
    rotor = data["cases"]["rotor-37"]["controls"]
    assert rotor["peak-pressure-ladder"]["status"] == "passed"
    assert "Ordinary intake implementation changed" in stage["prepared-checkpoint"]["evidence"]["detail"]
    for row, name, role in ((stage, "portable-images", "stage35-portable-images"),
                             (rotor, "first-write", "rotor37-first-write")):
        assert row[name]["status"] == "unavailable"
        assert str(paths[name]) in row[name]["evidence"]["preflights"][role]["reason"]
    assert not data["full_release_assessed"] and not data["spending_authorized"]

