import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import blade_spacing


def test_native_terminal_profiles_recover_both_sides_and_known_strip():
    result = blade_spacing.compare(blade_spacing.load())
    assert result["suction_strip_mean_abs_gap_W_m2K"] == pytest.approx(
        {"original": 44.972720159, "both_fine_cap": 6.083565024, "both_middle_cap": 8.152293751}
    )
    for side, ends, means in [
        ("suction", (11.184412, 24.019754), (-43.962820, -38.719403)),
        ("pressure", (-33.22, -20.09), (-24.03, -26.61)),
    ]:
        group = result["by_side"][side]["common_sign_regions"][0]
        assert group["direction"] == "decrease"
        assert (group["start_mm"], group["end_mm"]) == pytest.approx(ends, abs=0.006)
        assert (group["middle_mean_delta_W_m2K"], group["fine_mean_delta_W_m2K"]) == pytest.approx(means, abs=0.006)


def test_intervals_and_integrals_split_at_internal_roots_and_shared_magnitude_switch():
    result = blade_spacing.regions(np.array([0.0, 3.0]), np.array([-2.0, 1.0]), np.array([-1.0, 2.0]))
    assert result["length_mm"] == pytest.approx({"increase": 1.0, "decrease": 1.0, "opposite_or_zero": 1.0})
    assert all(g["shared_magnitude_integral_W_mm_m2K"] == pytest.approx(0.5) for g in result["common_sign_regions"])
    result = blade_spacing.regions(np.array([0.0, 2.0]), np.array([-1.0, -3.0]), np.array([-3.0, -1.0]))
    (region,) = result["common_sign_regions"]
    assert region["shared_magnitude_integral_W_mm_m2K"] == pytest.approx(3.0)
    assert region["peak_shared_position_mm"] == pytest.approx(1.0)
