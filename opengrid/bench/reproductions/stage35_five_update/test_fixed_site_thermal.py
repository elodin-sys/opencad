import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import fixed_site_thermal as thermal


def test_conservative_probe_temperature_uses_velocity_difference():
    # Equal and opposite velocities disappear in the interpolated mean momentum.
    monitors = {str(i): {"prefix": f"W{i}"} for i in (1, 2)}
    sites = {"center": {"nodes": [1, 2], "weights": [0.5, 0.5]}}
    row = {}
    for i, v in ((1, -100), (2, 100)):
        values = dict(R=1, T=100, U=v, V=0, W=0, K=1e-8, O=1)
        row.update({f"W{i}_{k}": str(a) for k, a in values.items()})
    fixed, direct = thermal.temperatures(row, monitors, sites)
    assert fixed["center"] == pytest.approx((100 + 10000 * 0.2 / 287.058, 100))
    assert direct == {1: 100, 2: 100}
    row["W2_R"] = "nan"
    with pytest.raises(ValueError, match="operand"):
        thermal.temperatures(row, monitors, sites)


def test_history_must_use_the_observed_native_vertex():
    monitors = {"5": {"prefix": "W5"}}
    log = "\n".join(f"Probe W5_{key} is using global point 5, distance from target location is 0"
                    for key in thermal.VARIABLES)
    thermal.verify_log(log, monitors)
    for bad in (log.replace("point 5", "point 4", 1), log.replace("location is 0", "location is 0.2", 1),
                "\n".join(log.splitlines()[:-1]), log + "\n" + log.splitlines()[0]):
        with pytest.raises(ValueError, match="probe"):
            thermal.verify_log(bad, monitors)
