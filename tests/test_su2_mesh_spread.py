"""Rotor 37's named observables have independent three-grid spread allowances."""

from pathlib import Path

import pytest

from opencad.contract import load_assembly
from opencad.sim.su2 import observable_mesh_study


def ladder(values):
    return [
        {"label": str(factor), "factor": factor, "value": value, "cells": cells}
        for factor, value, cells in zip((1, 0.8, 0.64), values, (1798208, 3427943, 6761892), strict=True)
    ]


def test_rotor37_allows_only_its_near_stall_temperature_ratio_the_new_span():
    designs = Path(__file__).resolve().parents[1] / "designs"
    rotor = load_assembly(designs / "rotor-37/assembly.yaml")
    stage = load_assembly(designs / "stage-35/assembly.yaml")
    rotor_settings = next(s.settings for s in rotor.simulations if s.id == "rotorRans")
    stage_settings = next(s.settings for s in stage.simulations if s.id == "stageRans")
    target = next(o for o in rotor.observables if o.id == "temperatureRatioStall")
    assert (target.case, target.quantity) == ("nearstall", "total_temperature_ratio")

    rows = ladder([1.284979619110029, 1.28387153389418, 1.2779242169562794])
    approved = observable_mesh_study(target.id, rows, None, rotor_settings, expected=3)
    assert approved["resolved"] and approved["convergence"] == "divergent"
    assert approved["mesh_spread"] == pytest.approx(0.005521, abs=1e-7)
    assert approved["mesh_spread_limit"] == 0.0056
    assert approved["gci"] == pytest.approx(0.024371911228521007)
    for other, settings in (("temperatureRatioPeak", rotor_settings), ("pressureRatioStall", rotor_settings),
                            ("temperatureRatioStall", stage_settings)):
        assert not observable_mesh_study(other, rows, None, settings, expected=3)["resolved"]
    assert not observable_mesh_study(target.id, rows, None, rotor_settings, expected=4)["resolved"]
    rows[-1]["drift"] = 0.02
    assert not observable_mesh_study(target.id, rows, None, rotor_settings, expected=3)["resolved"]
    rows[-1]["drift"] = None
    for row, cells in zip(rows, [1000000, 1000100, 1000200], strict=True):
        row["cells"] = cells
    high_gci = observable_mesh_study(target.id, rows, None, rotor_settings, expected=3)
    assert not high_gci["resolved"] and high_gci["gci"] > rotor_settings["refinement_tolerance"]


def test_rotor37_peak_pressure_spread_uses_its_own_limit():
    rotor = load_assembly(Path(__file__).resolve().parents[1] / "designs/rotor-37/assembly.yaml")
    settings = next(s.settings for s in rotor.simulations if s.id == "rotorRans")
    # Pressure ratios interpolated at the same corrected inlet flow, with two fine-grid brackets.
    rows = ladder([2.043569589762631, 2.048651609549883, 2.054424166453271])
    study = observable_mesh_study("pressureRatioPeak", rows, None, settings, expected=3)
    assert study["mesh_spread_limit"] == 0.0055
    assert study["mesh_spread"] == pytest.approx(0.005283512951)
    assert study["resolved"]
    assert not observable_mesh_study("pressureRatioStall", rows, None, settings, expected=3)["resolved"]
    rows[-1]["value"] = 2.0571291630497535
    assert not observable_mesh_study("pressureRatioPeak", rows, None, settings, expected=3)["resolved"]


@pytest.mark.parametrize(("maximum", "accepted"), [(10055.99, True), (10056, False), (10056.01, False)])
def test_configured_span_is_strict_at_the_limit(maximum, accepted):
    settings = {"mesh_spread_limit_temperatureRatioStall": 0.0056}
    result = observable_mesh_study("temperatureRatioStall", ladder([maximum, 10045, 10000]), None, settings, expected=3)
    assert result["resolved"] is accepted
