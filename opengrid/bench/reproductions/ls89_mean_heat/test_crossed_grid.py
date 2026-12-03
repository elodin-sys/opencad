import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import crossed_grid as crossed


def test_two_paths_agree_with_native_endpoints():
    packet = crossed.load_fixture()
    for update in (65, 3951):
        metrics = crossed.compare(packet, update)
        for observation in metrics.values():
            nominal = observation["nominal_change"]
            assert observation["layer_at_middle"] + observation["other_at_thin"] == pytest.approx(nominal)
            assert observation["other_at_wide"] + observation["layer_at_fine"] == pytest.approx(nominal)
            assert observation["mean_other_contribution"] + observation["mean_layer_contribution"] == pytest.approx(nominal)
            assert observation["other_at_thin"] - observation["other_at_wide"] == pytest.approx(observation["interaction"])
    stock = crossed.compare(packet,3951)
    assert stock["suction_15_W_m2K"]["values"]["m_wide"] == pytest.approx(848.919712467)
    suction = stock["suction_15_W_m2K"]
    assert suction["nominal_change"] == pytest.approx(-49.8817, abs=0.001)
    assert suction["layer_at_middle"] == pytest.approx(3.954535, abs=0.0001)
    assert suction["layer_at_fine"] == pytest.approx(17.1414, abs=0.001)
    assert stock["signed_wall_heat_W_m"]["values"]["m_wide"] == pytest.approx(10636.4471408)


def test_comparisons_refuse_unmatched_wall_deck_or_time():
    source = crossed.load_fixture()
    for change in ("coordinates", "deck", "arc", "phase", "height", "warm_start", "unmatched_update"):
        packet = copy.deepcopy(source)
        arm = packet["roles"]["f_wide"]
        field = arm["phases"]["3951"]
        if change == "coordinates":
            arm["ordered_wall_xy_sha256"]["top"] = "1" * 64
        elif change == "deck":
            field["deck_sha256"] = "2" * 64
        elif change == "arc":
            field["canonical_arc_mm"][2] += 0.000001
        elif change == "phase":
            del arm["phases"]["3951"]
        elif change == "height":
            arm["first_height_um"] *= 1.1
        elif change == "warm_start":
            field["cold_start"] = False
        else:
            field["update_count"] -= 1
        with pytest.raises((KeyError, ValueError)):
            crossed.compare(packet,3951)


def test_missing_arm_or_uncovered_station_fails():
    packet = crossed.load_fixture()
    del packet["roles"]["m_thin"]
    with pytest.raises(ValueError):
        crossed.compare(packet,3951)
    with pytest.raises(ValueError):
        crossed.profile_measurements([-1,0,1],[620,640,660])
