import pytest

import rotor37_decision_replay as replay


@pytest.mark.parametrize(("z", "expected"), [(2, True), (2.1, False)])
def test_newly_resolved_scalar_uses_existing_comparison_and_uncertainty(z, expected):
    uncertainty = {"gci": .02, "u_iteration": .001, "u_discretisation": .02, "u_numerical": .021}
    old = {**uncertainty, "resolved": False}
    current = {**old, "resolved": True, "unresolved_because": []}
    row = {**old, "id": "test", "z": z, "z_max": 2, "status": "unresolved", "ok": None}
    checked = replay.decision(row, old, current)
    assert checked["status"] == "scored" and checked["ok"] is expected
    assert row["ok"] is None and row["resolved"] is False
    with pytest.raises(ValueError, match="Different numerical uncertainty"):
        replay.decision(row, old, {**current, "u_numerical": .03})


def test_incomplete_or_changed_edition_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError):
        replay.replay(tmp_path)
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="Archived bytes changed"):
        replay.replay(tmp_path)
    with pytest.raises(ValueError, match="outside the sealed"):
        replay.rake_audit(tmp_path, tmp_path / "output")


def test_signed_edition_distinguishes_resolved_legacy_and_shadow():
    archive = replay.ROOT / replay.EDITION
    if not (archive / "manifest.json").is_file():
        pytest.skip("The original scored archive is held separately from this checkout")
    record = replay.replay(archive)
    rows = record["required_scalars"]
    assert record["complete_original_returns"] == 9 and record["targeted_final_inlets_checked"] == 6
    assert record["original_native_mesh_check"] and record["archived_rake_inputs_different_from_solved_files"] == 15
    assert record["original_official_verdict"] == "FAIL" and record["new_score_issued"] is False
    changed = {key: row for key, row in rows.items() if row["original_resolved"] != row["current_mesh_resolved"]}
    assert set(changed) == {"temperatureRatioStall"}
    target = changed["temperatureRatioStall"]
    assert target["current_legacy_pass"] and target["original_shadow"] == target["current_shadow"] == "HOLD"
    assert {key for key, row in rows.items() if not row["current_mesh_resolved"]} == {"pressureRatioPeak", "pressureRatioStall"}
