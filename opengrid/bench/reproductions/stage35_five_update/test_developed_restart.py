import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import developed_restart


def test_developed_restart_reproduces_the_failure_and_the_matched_repair():
    result = developed_restart.replay()
    stock, changed = result["arms"]["stock"], result["arms"]["relocated"]
    assert stock["first_cold_fixed"] == {"2406162": 3, "2406416": 6}
    assert changed["first_cold_fixed"] == changed["first_cold_monitored_vertex"] == {}
    assert not stock["thermal_passed"] and changed["thermal_passed"]
    assert stock["operating_point_passed"] and changed["operating_point_passed"]
    assert [zone["cold_points"] for zone in stock["zones"]] == [1, 0]
    assert [zone["cold_points"] for zone in changed["zones"]] == [0, 0]
    effect = result["fixed_location_comparison"]["2406162"]
    assert math.isclose(effect["starting_offset_K"], 13.62975, abs_tol=1e-5)
    assert math.isclose(effect["terminal_change_after_starting_offset_K"], 121.8522, abs_tol=0.0002)
