import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import phase_refinement as phase


def test_genuine_monitored_endpoints_and_persistence():
    r = phase.replay(phase.read_fixture(), phase.spatial.read_fixture())
    pairs = r["comparisons"]
    earlier = pairs["middle_2501_fine_2501"]
    equal_updates = pairs["middle_4500_fine_4500"]
    equal_phase = pairs["middle_4500_fine_5476"]
    mean = r["whole_blade_mean"]
    assert mean["engineering_passed"] and not mean["historical_passed"]
    assert mean["coarse_update"] == 12500 and mean["unmatched_comparisons"] == 5
    assert [(match["middle_update"], match["fine_update"]) for match in mean["matched_comparisons"]] == [
        (2501, 2501), (4500, 4500), (4500, 5476)]
    assert [m["historical_passed"] for m in mean["matched_comparisons"]] == [True, False, True]
    assert earlier["mean_gci"] == pytest.approx(0.03683891)
    assert pairs["middle_4500_fine_2501"]["mean_gci"] == pytest.approx(0.07771600)
    assert equal_updates["mean_gci"] == pytest.approx(0.05668743)
    assert equal_phase["mean_gci"] == pytest.approx(0.03548068)
    assert pairs["middle_4500_fine_5001"]["mean_gci"] == pytest.approx(0.05082102)
    assert all(not p["profile_resolved"] for p in pairs.values())
    assert (earlier["historical_393_unresolved"], equal_updates["historical_393_unresolved"],
            equal_phase["historical_393_unresolved"]) == (243, 226, 235)
    fine = r["monitors"]["0.4096"]
    assert fine["passing_intervals"] == [[1914, 5476]]
    assert fine["observations"][4500]["passed"] and fine["observations"][5476]["passed"]
    assert fine["stability"]["prior_force_rule_terminal_passed"] is False
    assert fine["stability"]["previous_engineering_terminal_passed"] is True
    assert fine["stability"]["terminal_heat_change_from_first_percent"] == pytest.approx(0.2760413621)
    assert fine["stability"]["max_post_pass_heat_change_fraction"] > phase.stability.HEAT_VARIATION_LIMIT
    assert fine["observations"][5476]["native_cauchy"]["Cauchy[CFy]"] == pytest.approx(1.032148452e-7)
    assert fine["observations"][5476]["heat_movement_percent"] < 0.20
    assert r["monitors"]["0.512"]["passing_intervals"] == [[2299, 4500]]
