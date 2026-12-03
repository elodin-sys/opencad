import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import matched_spacing as matched


def test_genuine_shared_spacing_is_partial_and_both_monitors_pass_only_in_two_intervals():
    packet = matched.load()
    result = matched.replay(packet["roles"], list(matched.UPDATES))
    assert result["joint_engineering_intervals_inclusive"] == [[3527, 4058], [4496, 4501]]
    assert [v["both_engineering_stable"] for v in result["updates"].values()] == [False, False, False, True]
    assert result["updates"]["101"]["monitors"]["fine"]["eligible"] is False
    last = result["updates"]["4501"]
    assert last["within_5pct_mm"] == pytest.approx(148.953, abs=0.001)
    assert last["outside_5pct_mm"] == pytest.approx(2.869, abs=0.001)
    assert last["mean_absolute_difference_W_m2K"] == pytest.approx(4.56, abs=0.01)
    assert not last["whole_blade_within_5pct"]
    assert not last["monitors"]["fine"]["four_native_cauchy_below_stop_limit"]
    assert not result["three_grid_uncertainty_established"]


def test_splits_crossings_and_includes_exact_5_percent_equality():
    uniform = {"arc_mm": [0.0, 2.0], "htc_W_m2K": [1.0, 1.0]}
    ramp = {"arc_mm": [0.0, 2.0], "htc_W_m2K": [1.0, 1.2]}
    assert matched.coverage(ramp, uniform)["within_5pct_percent"] == pytest.approx(25.0)
    for q in (0.95, 1.05):
        assert matched.coverage(dict(uniform, htc_W_m2K=[q, q]), uniform)["whole_blade_within_5pct"]
    with pytest.raises(ValueError, match="coverage"):
        matched.coverage(dict(ramp, arc_mm=[0.0, 1.0]), uniform)
    with pytest.raises(ValueError, match="Invalid blade"):
        matched.coverage(dict(ramp, htc_W_m2K=[float("nan"), 1.0]), uniform)


def test_native_replacement_requires_both_profile_and_complete_synchronized_history():
    packet = matched.load()
    roles = copy.deepcopy(packet["roles"])
    with pytest.raises(ValueError, match="Wrong mesh"):
        matched.replay({"middle": roles["middle"], "fine": roles["middle"]}, [4501])
    assert matched.replay(roles, [3251])["joint_engineering_intervals_inclusive"] == []
    roles["fine"]["profiles"]["4501"]["update"] = 4499
    with pytest.raises(ValueError, match="Different native surface updates"):
        matched.replay(roles, [4501])
    roles["fine"]["columns"]["Inner_Iter"][3999] = 0
    with pytest.raises(ValueError, match="invalid iteration sequence"):
        matched.replay(roles, [4501])
