"""Short heat persistence, physical health, custody and a distinct prospective candidate."""

import copy
import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ls89_mean_heat import trajectory, trajectory_candidate as candidates

ORIGINAL_CANDIDATE = HERE / "candidate-106.json"
CANDIDATE_PIN = "b181657bfa4fdd294c3e0f64a51a42cee804f6db2d6a1651e6725b59359929bd"
ROOT = HERE.parents[3]


def saved():
    return json.loads(gzip.decompress(trajectory.FIXTURE.read_bytes()))


def test_six_original_windows_and_controls(capsys):
    assert trajectory.main([]) == 1
    data = json.loads(capsys.readouterr().out)
    arms = data["results"]
    assert data["relative_gci_limit"] == 0.056
    assert [r["passed"] for r in arms["guarded"]["windows"]] == [True, True, False, False, False, False]
    assert [100*r["relative_gci"] for r in arms["guarded"]["windows"]] == pytest.approx(
        [5.54801, 5.55789, 5.88140, 6.24709, 6.48937, 6.85749], abs=0.00001)
    assert not any(r["passed"] for r in arms["stock"]["windows"])
    assert all(all(arms[a]["field_health_passed"].values()) for a in arms)
    assert data["terminal_blade_pressure"]["fine"]["signed_change_at_max_Pa"] == pytest.approx(98.4)


def test_unchanged_historical_prefix_and_missing_or_damaged_input(tmp_path):
    packet = saved()
    packet["levels"]["middle"]["arms"]["guarded"]["mean_heat_W_m2_K"][0] += 1
    with pytest.raises(ValueError, match="Original heat prefix"):
        trajectory.evaluate(packet)
    packet["levels"]["middle"]["arms"]["guarded"]["mean_heat_W_m2_K"].pop()
    with pytest.raises(ValueError, match="Incomplete native heat"):
        trajectory.evaluate(packet)
    assert trajectory.main(["--fixture", str(tmp_path / "missing")]) == 2
    assert trajectory.main(["--sha256", "0"*64]) == 2
    assert trajectory.main(["--candidate", str(ORIGINAL_CANDIDATE)]) == 2


def test_separate_candidate_owns_its_entire_trajectory_and_native_health():
    packet = saved()
    candidate = {}
    for grid, level in packet["levels"].items():
        branch = copy.deepcopy(level["arms"]["guarded"])
        # Independent positive control with its own changed U21 onward and a converged three-grid mean.
        branch["mean_heat_W_m2_K"] = [600.0]*30
        candidate[grid] = {"branch": branch, "terminal_blade_pressure": level["terminal_blade_pressure"]}
    result = trajectory.evaluate(packet, candidate=candidate)["results"]
    assert result["candidate"]["through_fifty_passed"] and not result["stock"]["through_fifty_passed"]
    candidate["fine"]["branch"]["health"]["max_mass_fraction"] = 0.005001
    result = trajectory.evaluate(packet, candidate=candidate)["results"]["candidate"]
    assert all(row["passed"] for row in result["windows"])
    assert not result["field_health_passed"]["fine"] and not result["through_fifty_passed"]


def test_candidate_configuration_allows_numerics_preserves_physics():
    before = {"CFL_NUMBER": "5", "GAS_CONSTANT": "287.058", "ITER": "50"}
    assert candidates.numerical_changes(before, {**before, "CFL_NUMBER": "10"}) == {"CFL_NUMBER": "10"}
    for added in ({"RAMP_OUTLET": "YES"}, {"ITER": "20"}, {"GAS_CONSTANT": "300"}):
        with pytest.raises(ValueError, match="physical, output or unknown"):
            candidates.numerical_changes(before, {**before, **added})


@pytest.mark.parametrize(("pressure_Pa", "expected"), [(100_200.0, 0), (100_300.0, 1)])
def test_candidate_cli_checks_its_own_matched_pressure(tmp_path, monkeypatch, capsys, pressure_Pa, expected):
    from ls89_mean_heat import trajectory_energy, trajectory_pressure, wall_pressure

    candidate = {}
    for grid, level in saved()["levels"].items():
        branch = copy.deepcopy(level["arms"]["guarded"])
        branch["mean_heat_W_m2_K"] = [600.0] * len(trajectory.UPDATES)
        candidate[grid] = {"branch": branch, "terminal_blade_pressure": level["terminal_blade_pressure"]}
    sources = {"manifest_sha256": "c" * 64}
    monkeypatch.setattr(candidates, "measure", lambda *args: (candidate, sources))

    def read_candidate(root, packet, selected_sources):
        assert root == tmp_path and selected_sources is sources
        return wall_pressure.pointwise_pressure_change([10], [100_000.0], [pressure_Pa])

    monkeypatch.setattr(trajectory_pressure, "native", read_candidate)
    def read_energy(root, packet, selected_sources):
        assert root == tmp_path and selected_sources is sources
        return {"update": 50}

    monkeypatch.setattr(trajectory_energy, "native", read_energy)
    code = trajectory.main(["--native-root", str(tmp_path), "--candidate", str(ORIGINAL_CANDIDATE),
                            "--candidate-sha256", sources["manifest_sha256"]])
    result = json.loads(capsys.readouterr().out)
    assert code == expected
    assert result["results"]["candidate"]["through_fifty_passed"]
    assert result["matched_blade_pressure"]["passed"] is (expected == 0)
    assert result["candidate_passed"] is (expected == 0)
    assert result["terminal_passage_heat"] == {"update": 50}
    assert result["exit_criterion"] == "candidate_heat_windows_field_health_and_matched_pressure"


def test_alternate_heat_fixture_does_not_claim_pressure_qualification(tmp_path, capsys):
    packet = saved()
    for level in packet["levels"].values():
        level["arms"]["guarded"]["mean_heat_W_m2_K"][5:] = [600.0] * 25
    path = tmp_path / "heat-only.json.gz"
    raw = gzip.compress(json.dumps(packet).encode())
    path.write_bytes(raw)
    assert trajectory.main(["--fixture", str(path), "--sha256", hashlib.sha256(raw).hexdigest()]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["exit_criterion"] == "heat_windows_and_field_health"
    assert result["matched_blade_pressure"]["passed"] is None
    assert "candidate_passed" not in result


def test_missing_native_candidate_and_independent_digest(tmp_path):
    assert trajectory.main(["--candidate", str(ORIGINAL_CANDIDATE), "--candidate-sha256", "0"*64,
                            "--native-root", str(tmp_path)]) == 2
    assert trajectory.main(["--candidate", str(ORIGINAL_CANDIDATE), "--candidate-sha256", CANDIDATE_PIN,
                            "--native-root", str(tmp_path)]) == 2


def test_actual_native_failing_candidate_and_damaged_return(tmp_path, capsys):
    manifest = json.loads(ORIGINAL_CANDIDATE.read_bytes())
    if not (ROOT / manifest["roles"]["coarse"]["directory"] / "return.json").is_file():
        pytest.skip("Original native return archive required")
    args = ["--native-root", str(ROOT)]
    assert trajectory.main([*args, "--candidate", str(ORIGINAL_CANDIDATE), "--candidate-sha256", CANDIDATE_PIN]) == 1
    result = json.loads(capsys.readouterr().out)
    saved_result = trajectory.evaluate(saved())
    assert result["results"]["candidate"] == saved_result["results"]["guarded"]
    assert result["results"]["stock"] == saved_result["results"]["stock"]
    assert result["terminal_blade_pressure"] == saved_result["terminal_blade_pressure"]
    manifest["roles"]["middle"]["return_sha256"] = "0"*64
    damaged = tmp_path / "damaged.json"
    raw = json.dumps(manifest).encode()
    damaged.write_bytes(raw)
    assert trajectory.main([*args, "--candidate", str(damaged),
                            "--candidate-sha256", hashlib.sha256(raw).hexdigest()]) == 2
    assert "Different bytes" in json.loads(capsys.readouterr().out)["error"]


def test_recorded_role_reuse_requires_identical_selected_roster(tmp_path, capsys):
    manifest = json.loads(ORIGINAL_CANDIDATE.read_bytes())
    if not (ROOT / manifest["roles"]["coarse"]["directory"] / "return.json").is_file():
        pytest.skip("Original native return archive required")
    manifest["registration_sha256"] = "b"*64
    for entry in manifest["roles"].values():
        entry["reuse_106"] = "guarded"
    path = tmp_path / "reuse.json"

    def replay():
        raw = json.dumps(manifest).encode()
        path.write_bytes(raw)
        return trajectory.main(["--native-root", str(ROOT), "--candidate", str(path), "--candidate-sha256",
                                hashlib.sha256(raw).hexdigest()])

    assert replay() == 1
    assert json.loads(capsys.readouterr().out)["results"]["candidate"]["additional_windows_passed"] == 1
    manifest["roles"]["coarse"]["numerical_roster_sha256"] = "0"*64
    assert replay() == 2
    assert "roster differs" in json.loads(capsys.readouterr().out)["error"]
