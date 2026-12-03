"""Check startup heat admission and donor equivalence independently."""

import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat.warm_start import assess_initial_heat


@pytest.mark.parametrize(
    "bounds, pilot_passes, equivalent",
    [
        ([1000, 1000], True, True),
        ([990, 1002], True, True),
        ([998, 1010], True, True),
        ([990.1, 1002], True, True),
        ([989.9, 1002], True, False),
        ([998, 1009.9], True, True),
        ([998, 1010.1], True, False),
        ([950, 1002], True, False),
        ([998, 1050], True, False),
        ([950.1, 1002], True, False),
        ([949.9, 1002], False, False),
        ([998, 1049.9], True, False),
        ([998, 1050.1], False, False),
    ],
)
def test_worst_endpoint_controls_each_inclusive_limit(bounds, pilot_passes, equivalent):
    result = assess_initial_heat(1000, bounds)
    assert result["pilot_heat_passed"] is pilot_passes
    assert result["equivalent_heat_passed"] is equivalent


@pytest.mark.parametrize(
    "excess_percent, pilot_passes",
    [(4.314, True), (5.369, False), (22.2, False)],
)
def test_reported_transfer_biases(excess_percent, pilot_passes):
    donor = 1000
    candidate = donor * (1 + excess_percent / 100)
    result = assess_initial_heat(donor, [candidate, candidate])
    assert result["pilot_heat_passed"] is pilot_passes
    assert result["equivalent_heat_passed"] is False


@pytest.mark.parametrize("donor", [0, -1, math.nan, math.inf, -math.inf, None, "invalid"])
def test_donor_must_be_finite_and_positive(donor):
    with pytest.raises(ValueError):
        assess_initial_heat(donor, [1000, 1000])


@pytest.mark.parametrize(
    "bounds",
    [
        None,
        1000,
        [],
        [1000],
        [990, 1000, 1010],
        [1010, 990],
        [0, 1000],
        [-1, 1000],
        [math.nan, 1000],
        [1000, math.nan],
        [-math.inf, 1000],
        [1000, math.inf],
        [1000, "invalid"],
    ],
)
def test_bounds_must_be_an_ordered_pair_of_finite_positive_values(bounds):
    with pytest.raises(ValueError):
        assess_initial_heat(1000, bounds)
