import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat.mean_grid import assess_mean_grid


def grids(middle, fine, coarse=215):
    return (
        {"factor": 1.0, "cells": 100, "checkpoints": {40: coarse}},
        {"factor": 0.5, "cells": 400, "first_frozen_update": 9, "checkpoints": middle},
        {"factor": 0.25, "cells": 1600, "first_frozen_update": 14, "checkpoints": fine},
    )


@pytest.mark.parametrize(
    "coarse,middle,gci,historical,engineering",
    [(200, 140, 0.05, True, True), (210, 142, 17 / 300, False, True),
     (215, 143, 0.06, False, True), (220, 144, 19 / 300, False, False)],
)
def test_exact_limits_on_monotone_second_order_grid(coarse, middle, gci, historical, engineering):
    # Each mesh halves the edge length. Each refinement quarters the error.
    result = assess_mean_grid(*grids({7: middle}, {7: 125}, coarse))
    pair, = result["comparisons"]
    assert pair["engineering"]["gci"] == pytest.approx(gci)
    assert result["historical_passed"] is historical
    assert result["engineering_passed"] is engineering
    assert result["scope"] == "public MUR235 whole-blade mean HTC only"


def test_every_matched_pair_counts_and_unmatched_bad_checkpoint_is_diagnostic():
    middle = {7: 143, 9: 143}
    fine = {7: 126, 8: 100, 14: 126}
    result = assess_mean_grid(*grids(middle, fine))
    pairs = {(p["middle_update"], p["fine_update"]): p for p in result["comparisons"]}
    assert (result["paired_count"], result["diagnostic_count"]) == (2, 4)
    assert pairs[7, 7]["pairing"] == "same_update"
    assert pairs[9, 14]["pairing"] == "same_post_freeze_count"
    assert pairs[7, 8]["pairing"] == "unpaired"  # Neither mesh has frozen yet.
    assert not pairs[7, 8]["engineering"]["resolved"]
    assert result["engineering_passed"]

    fine[14] = 124
    worse = assess_mean_grid(*grids(middle, fine))
    assert any(p["engineering"]["resolved"] for p in worse["comparisons"])
    assert not worse["engineering_passed"]


@pytest.mark.parametrize("fine", [{8: 125}, {}])
def test_no_matched_evidence_cannot_pass(fine):
    result = assess_mean_grid(*grids({7: 143}, fine))
    assert result["paired_count"] == 0
    assert not result["engineering_passed"] and not result["historical_passed"]


@pytest.mark.parametrize(
    "coarse,middle,fine,reason",
    [(100.4, 99.85, 100, "oscillatory"),
     (215, 143, {"mean_W_m2K": 126, "drift": 0.02}, "iteration mean"),
     (215, 143, {"mean_W_m2K": 126, "u_iteration": 12.6}, "iteration spread")],
)
def test_small_gci_still_requires_original_study_guards(coarse, middle, fine, reason):
    result = assess_mean_grid(*grids({7: middle}, {7: fine}, coarse))
    study = result["comparisons"][0]["engineering"]
    assert study["gci"] < 0.06
    assert any(reason in msg for msg in study["unresolved_because"])
    assert not result["engineering_passed"]


@pytest.mark.parametrize(
    "index,change",
    [(0, {"checkpoints": {40: 215, 41: 214}}), (1, {"cells": 100}),
     (2, {"chart": "polyline"}), (2, {"unit": "W/m"}),
     (2, {"checkpoints": {7: {"HF": 125}}}), (2, {"checkpoints": {7: float("nan")}}),
     (2, {"checkpoints": {7: 125, "7": 124}})],
)
def test_invalid_grid_or_chart_cannot_be_scored(index, change):
    ladder = grids({7: 143}, {7: 125})
    ladder[index].update(change)
    with pytest.raises(ValueError):
        assess_mean_grid(*ladder)
