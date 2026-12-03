"""Prospective shadow policy, method freeze and untouched-benchmark custody."""

import json
from pathlib import Path

import pytest
import yaml

from opencad.truth import policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "cfd" / "validation-policy.yaml"


def _row(**values):
    return {
        "id": "efficiencyPeak",
        "quantity": "isentropic_efficiency",
        "required": True,
        "status": "scored",
        "resolved": True,
        "prediction": 0.87,
        "reference": 0.879,
        "u_meas": 0.005,
        "u_numerical": 0.002,
        **values,
    }


def test_sidak_multiplier_controls_the_whole_required_family():
    p = policy.load_policy(POLICY)
    assert p.status == "shadow" and len(p.policy_hash) == 64
    assert policy.family_multiplier(p, 8) > policy.family_multiplier(p, 1) > 1.9


def test_shadow_decision_is_containment_disjointness_or_hold_not_closest_value():
    p = policy.load_policy(POLICY)
    passed = policy.shadow_row(_row(prediction=0.879, u_numerical=0), p, comparisons=1)
    held = policy.shadow_row(_row(prediction=0.86, u_numerical=0.004), p, comparisons=8)
    failed = policy.shadow_row(_row(prediction=0.80, u_numerical=0.001), p, comparisons=8)
    assert passed["decision"] == "PASS"
    assert held["decision"] == "HOLD" and "overlap" in held["reason"]
    assert failed["decision"] == "FAIL" and "disjoint" in failed["reason"]
    unresolved = policy.shadow_row(_row(status="unresolved", resolved=False), p, comparisons=8)
    assert unresolved["decision"] == "HOLD"


def test_shadow_scorecard_preserves_the_legacy_verdict_and_is_never_official(tmp_path):
    card = {
        "case": "rotor-37", "arm": "supplied-cad", "backend": "build123d", "verdict": "FAIL",
        "checks": [{"required": True, "ok": True}],
        "performance": [_row(prediction=0.879, u_numerical=0)],
    }
    card_path = tmp_path / "scorecard.json"
    card_path.write_text(json.dumps(card))
    out = policy.write_shadow(card_path, POLICY, tmp_path / "shadow.json")
    shadow = json.loads(out.read_text())
    assert shadow["legacy_verdict"] == "FAIL" and shadow["shadow_decision"] == "PASS"
    assert not shadow["official"] and json.loads(card_path.read_text()) == card
    assert "policy_status" in shadow["confidence_release"]["blockers"]


def test_method_freeze_is_content_bound_and_refuses_open_gates(tmp_path):
    source = tmp_path / "source.py"
    source.write_text("x = 1\n")
    evidence = {
        "policy_adopted": False,
        "all_required_resolved": True,
        "independent_solver_converged": False,
    }
    first = policy.build_freeze([source], identities={"image": "sha256:a"}, evidence=evidence, out=tmp_path / "freeze.json")
    assert not first["frozen"] and first["blockers"] == ["policy_adopted", "independent_solver_converged"]
    source.write_text("x = 2\n")
    second = policy.build_freeze([source], identities={"image": "sha256:a"}, evidence=evidence, out=tmp_path / "freeze2.json")
    assert first["freeze_sha256"] != second["freeze_sha256"]


def test_quarantined_holdout_cannot_run_until_registry_and_freeze_match(tmp_path):
    docs = tmp_path / "cfd"
    docs.mkdir()
    registry = {
        "benchmarks": {
            "rotor-67": {"status": "quarantined", "release_freeze_sha256": None},
        },
    }
    (docs / "holdout-registry.yaml").write_text(yaml.safe_dump(registry))
    with pytest.raises(PermissionError, match="quarantined"):
        policy.assert_holdout_access("rotor-67", tmp_path)
    policy.assert_holdout_access("another-case", tmp_path)
    registry["benchmarks"]["rotor-67"] = {"status": "released", "release_freeze_sha256": "abc"}
    (docs / "holdout-registry.yaml").write_text(yaml.safe_dump(registry))
    (docs / "method-freeze.json").write_text(json.dumps({"freeze_sha256": "abc"}))
    policy.assert_holdout_access("rotor-67", tmp_path)


def test_a_machine_run_of_a_quarantined_holdout_is_refused_before_anything_runs(monkeypatch, tmp_path):
    from opencad.truth import machine

    docs = tmp_path / "cfd"
    docs.mkdir()
    (docs / "holdout-registry.yaml").write_text(
        yaml.safe_dump({"benchmarks": {"rotor-67": {"status": "quarantined", "release_freeze_sha256": None}}})
    )
    monkeypatch.setattr(machine, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(machine, "_reset", lambda *a, **k: pytest.fail("reset before the holdout check"))
    with pytest.raises(PermissionError, match="quarantined"):
        machine.run_machine("rotor-67", None, "supplied-cad", force=True)
