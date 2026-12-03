import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import crossed_warm


def test_real_paired_native_warm_returns():
    result = crossed_warm.replay(crossed_warm.read_packet())
    pairs = result["paired_warm_starts"]
    assert all(p["first_update_within_1pct_through_101"] == 9 for p in pairs.values())
    assert pairs["fine"]["whole_heat_difference_percent_at_101"] == pytest.approx(-0.6736175)
    fine = pairs["fine"]["local_changes_W_m2K"]["suction_15"]
    assert fine["initial"] == pytest.approx(-26.8374)
    assert fine["at_101"] == pytest.approx(-14.91647)
    changes = result["terminal_mesh_effects"]["suction_15_W_m2K"]
    assert changes["other_at_wide"] == pytest.approx(-69.89451)
    assert changes["other_at_thin"] == pytest.approx(-61.11759)


def test_rejects_unrelated_donor_and_shortened_native_history():
    for change in ("donor", "history", "mesh"):
        packet = crossed_warm.read_packet()
        arm = packet["roles"]["middle-crossed"]
        if change == "donor":
            arm["donor_sha256"] = "f" * 64
        elif change == "history":
            arm["native_heat_W_m"].pop()
        else:
            arm["mesh_sha256"] = packet["roles"]["middle-control"]["mesh_sha256"]
        with pytest.raises(ValueError):
            crossed_warm.replay(packet)
