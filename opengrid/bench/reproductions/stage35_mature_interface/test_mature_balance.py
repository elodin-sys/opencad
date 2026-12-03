import hashlib
import json
import math
import runpy
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
CHECK = runpy.run_path(str(HERE / "check.py"))
HEADER = b"Outer_Iter,MassFlowOut_1[1],MassFlowIn_2[1],TotalEnthalpyOut_1[1],TotalEntahalpyIn_2[1]\n"


def test_one_face_transport_and_changed_record(tmp_path):
    replay = runpy.run_path(str(HERE / "one_face.py"))["replay"]
    result = replay()
    assert result["native_face_cases_verified"] == 8
    assert result["stationary_full_enthalpy_Roe"]["kg_s"] == pytest.approx(-0.168563306662)
    assert result["stationary_split"] == {"kg_s": 0.0, "W": 0.0}
    assert result["turbulence_energy_W"] == {"forward": 4800.0, "reverse": -19200.0}
    assert result["gas_jump_constant_k"]["signed_difference_W"] == pytest.approx(-413.68139412727)
    source = HERE / "one-face"
    (tmp_path / "provenance.json").write_bytes((source / "provenance.json").read_bytes())
    (tmp_path / "flux.csv").write_bytes((source / "flux.csv").read_bytes().replace(b"-19200", b"19200"))
    with pytest.raises(ValueError, match="SHA-256 mismatch for flux.csv"):
        replay(tmp_path)


def test_half_target_passes_mature_but_fails_startup(tmp_path):
    replay = runpy.run_path(str(HERE / "frozen_half.py"))["replay"]
    result = replay()
    assert not result["both_starts_passed"] and not result["coupled_validation_assessed"]
    mature, startup = (result["states"][key] for key in ("mature", "startup"))
    assert mature["passed"] and not startup["passed"]
    for mode, mature_w, startup_w in (("initial_k", 1764.628159, -11162.054585),
                                      ("predictor_k", 1765.715586, -11162.688446)):
        m, s = mature["modes"][mode], startup["modes"][mode]
        assert m["signed_gaps"][0] == pytest.approx(0.00375172451)
        assert s["signed_gaps"][0] == pytest.approx(-0.02882413724)
        assert m["signed_gaps"][4] == pytest.approx(mature_w, abs=1e-6)
        assert s["signed_gaps"][4] == pytest.approx(startup_w, abs=1e-6)
        assert m["guards"] == dict(mass=True, energy=True, axial=True, tangential=True)
        assert s["guards"] == dict(mass=True, energy=True, axial=False, tangential=False, recovered_1_W=False)
    assert startup["modes"]["predictor_k"]["reduction_in_absolute_energy_gap_W"] == pytest.approx(-4000.950612)
    truncated = tmp_path / "stations.json"
    truncated.write_bytes((HERE / "frozen-half-target.json").read_bytes()[:-1])
    with pytest.raises(ValueError, match="fixture has changed"):
        replay(truncated)


@pytest.mark.parametrize("axis, donor, expected", [
    ("axial", 0.0008, 0.001), ("axial", 0.001, 0.001),
    ("tangential", -0.00092752, 0.0012), ("tangential", -0.0012, 0.0012),
    ("axial", 0.0015686680983808367, 0.0016), ("tangential", -0.002537196215942881, 0.0026),
    ("tangential", 0.0051, 0.0051), ("axial", math.nextafter(0.0016, math.inf), 0.0017),
])
def test_momentum_regression_ceiling(axis, donor, expected):
    assert CHECK["momentum_regression_ceiling"](axis, donor) == expected


def test_frozen_momentum_comparison_includes_ceiling_and_preserves_absolute_limit():
    assess = runpy.run_path(str(HERE / "frozen_half.py"))["assess"]
    original = {"axial_fraction": -0.0015686680983808367, "tangential_fraction": 0.0011, "power_gap_W": 0.0}
    rotor = [10000, 10000, 10000, 1, 10000, 1]
    stator = [10000, 9984, 9988, 1, 10000, 1]
    sides = {"rotor_out": rotor, "stator_in": stator}
    assert assess(sides, original, startup=False)["passed"]
    stator[1] = math.nextafter(9984.0, 0.0)
    stator[2] = math.nextafter(9988.0, 0.0)
    result = assess(sides, original, startup=False)
    assert not result["guards"]["axial"] and not result["guards"]["tangential"]


def test_portable_replay_matches_stage35_design():
    design = yaml.safe_load((HERE.parents[3] / "designs/stage-35/assembly.yaml").read_text())
    settings = next(sim["settings"] for sim in design["simulations"] if sim["id"] == "stageRans")
    assert CHECK["RELATIVE_LIMITS"] == {
        "mass": settings["interface_mass_tolerance"],
        "energy": settings["interface_total_enthalpy_tolerance"],
    }
    assert CHECK["MOMENTUM_LIMITS"] == {
        "axial": settings.get("interface_conservation_tolerance", 0.001),
        "tangential": settings["interface_tangential_momentum_tolerance"],
    }


def test_original_matches_independent_full_field_integration():
    raw = (HERE / "original.csv").read_bytes()
    result = CHECK["balance"](raw)
    assert hashlib.sha256(raw).hexdigest() == CHECK["ORIGINAL_SHA256"]
    assert result["mass_kg_s"]["signed_gap"] == pytest.approx(0.02143765229440575, abs=2e-9)
    assert result["enthalpy_flow_W"]["signed_gap"] == pytest.approx(9760.537529635243, abs=0.001)
    assert result["passed"]


@pytest.mark.parametrize(("row", "mass_ok", "energy_ok"), [
    (b"0,46,36,1000,1000\n", True, True),
    (b"0,46,36,1010,1000\n", True, False),
    (b"0,46,36,10000,9980\n", True, True),    # Exactly 0.20% energy mismatch.
    (b"0,46,36,10000,9979.99\n", True, False),
    (b"0,460000,359280,1,1\n", True, True),   # Exactly 0.20% in both flows.
    (b"0,460000,359279,1,1\n", False, False),
    (b"0,92,36,500,1000\n", False, True),
])
def test_independent_limits(row, mass_ok, energy_ok):
    result = CHECK["balance"](HEADER + row)
    assert result["mass_kg_s"]["within_limit"] is mass_ok
    assert result["enthalpy_flow_W"]["within_limit"] is energy_ok
    assert result["passed"] is (mass_ok and energy_ok)


@pytest.mark.parametrize("row", [b"", b"1,46,36,1,1\n", b"0,46,36,nan,1\n", b"0,46,-36,1,1\n",
                                  b"0,46,36,1\n", b"0,1e-300,1e-300,1e-300,1e-300\n",
                                  b"0,46,36,1,1\n0,46,36,1,1\n"])
def test_invalid_native_record(row):
    with pytest.raises(ValueError):
        CHECK["balance"](HEADER + row)


def test_unambiguous_inlet_enthalpy_spelling():
    corrected = HEADER.replace(b"TotalEntahalpyIn", b"TotalEnthalpyIn")
    assert CHECK["balance"](corrected + b"0,46,36,1000,1000\n")["passed"]
    duplicate = HEADER.rstrip() + b",TotalEnthalpyIn_2[1]\n"
    with pytest.raises(ValueError):
        CHECK["balance"](duplicate + b"0,46,36,1000,1000,999\n")


def test_returned_receiver_fix_clears_both_station_limits():
    raw = (HERE / "candidate.csv").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "e870e06251e5aa02c58bc1d9f7b512ca3dbbde43c4b6c75728ceb433ad32117e"
    result = CHECK["balance"](raw)
    assert result["passed"]
    assert result["mass_kg_s"]["relative_gap"] == pytest.approx(0.00067870536)
    assert result["enthalpy_flow_W"]["relative_gap"] == pytest.approx(0.00065238957)


MATCHED = runpy.run_path(str(HERE / "matched_thermal.py"))
FIELD_REPORT = HERE / "attempt45-fields.json"
FIELD_SHA = "dfd7c66fef78fc4b29c7c815cc2fc773248d539c78f0c89258391c294d544ebe"


def zone(minimum, wall, cold=None):
    return {"points": 10, "min_K": Decimal(minimum), "intersection_min_K": Decimal(wall),
            "physical": [1, 2], "cold_K": {k: Decimal(v) for k, v in (cold or {}).items()}}


@pytest.mark.parametrize("before, minimum, wall, expected", [
    ("100.001", "100.000", "249.999", True),      # Both healthy minima cool exactly 0.001 K.
    ("100", "99.999999999", "250", False),         # Even sub-1e-8 K cooling cannot cross the floor.
    ("100.001", "100", "249.998999999", False),  # The wall alone exceeds its allowance.
    ("245.001", "244.999999999", "250", False),  # The whole zone alone exceeds its allowance.
])
def test_healthy_zone_and_wall_bounds(before, minimum, wall, expected):
    cold = {"1": minimum} if Decimal(minimum) < 100 else {}
    result = MATCHED["compare_zone"](zone(before, "250"), zone(minimum, wall, cold))
    assert result["passed"] is expected


def test_cold_sites_wall_and_floor_crossings_are_independent():
    base = zone("40", "100", {"1": "40", "4": "75"})
    result = MATCHED["compare_zone"](base, zone("39.99999999", "100", {"1": "39.99999999", "4": "74.99999999"}))
    assert result["passed"] and result["whole_zone"]["allowance_K"] == 1e-8
    # The old global minimum is unchanged but a second old site cooled, and a new site became cold.
    result = MATCHED["compare_zone"](base, zone("40", "100", {"1": "40", "4": "74.999999989", "9": "90"}))
    assert result["further_cooled_cold_ids"] == [4] and result["new_cold_ids"] == [9] and not result["passed"]
    assert not MATCHED["compare_zone"](base, zone("40", "99.999999999", {"1": "40", "4": "75"}))["passed"]
    assert MATCHED["compare_zone"](base, zone("40", "100", {"1": "40"}))["passed"]  # Site 4 warmed.
    cold_wall = zone("40", "75", {"1": "40", "4": "75"})
    assert not MATCHED["compare_zone"](cold_wall, zone("40", "74.99999998", {"1": "40", "4": "74.99999998"}))["passed"]


def comparison_cli(monkeypatch, capsys, path=FIELD_REPORT, digest=FIELD_SHA, stock="original.csv"):
    monkeypatch.setattr(sys, "argv", ["check.py", "--history", str(HERE / "candidate.csv"), "--stock-history",
                                      str(HERE / stock), "--comparison", str(path), "--comparison-sha256", digest])
    status = CHECK["main"]()
    return status, json.loads(capsys.readouterr().out)


def test_attempt45_passes_directional_comparison_with_two_unresolved_rotor_points(monkeypatch, capsys):
    status, result = comparison_cli(monkeypatch, capsys)
    assert status == 0 and result["passed"] and result["directional_pass"] and not result["historical_directional_pass"]
    assert result["native_output_sha256"] == json.loads(FIELD_REPORT.read_bytes())["all_output_sha256"]
    assert result["absolute_100K_floor_passed"] == {"rotor": False, "stator": True}
    assert not result["production_eligibility_assessed"] and result["zones"]["rotor"]["cold_candidate"] == 2
    assert result["zones"]["stator"]["whole_zone"]["change_K"] == pytest.approx(-2.396223e-8)
    assert result["zones"]["stator"]["matched_wall"]["change_K"] == pytest.approx(0.00795468)


@pytest.mark.parametrize("keys,value,expected", [
    (("decision", "physical_signed_confirmation"), False, 1),
    (("decision", "axial_and_tangential_not_worse"), False, 1),
    (("installed", "mass_energy_reversals"), 1, 1),
    (("installed", "after_sum", 0), 1e-10, 1),
    (("candidate_thermal",), [], 2),
    (("candidate_thermal", 0, "cold_K"), {}, 2),
    (("candidate_thermal", 0, "cold_K", "2541800"), 90, 2),
    (("stock_signed_relative_fraction",), None, 2),
    (("candidate_thermal", 1, "intersection_min_K"), None, 2),
])
def test_paired_inputs_and_independent_gates(monkeypatch, capsys, tmp_path, keys, value, expected):
    data = json.loads(FIELD_REPORT.read_bytes())
    target = data
    for key in keys[:-1]:
        target = target[key]
    if value is None:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    raw = json.dumps(data).encode()
    path = tmp_path / "independent.json"
    path.write_bytes(raw)
    status, result = comparison_cli(monkeypatch, capsys, path, hashlib.sha256(raw).hexdigest())
    assert status == expected
    if status == 1:
        assert result["directional_checks"]["all_temperature_controls"] and not result["passed"]
    else:
        assert not result["assessed"] and result["status"] == "input_error"


@pytest.mark.parametrize("stock,digest", [("original.csv", "0" * 64), ("candidate.csv", FIELD_SHA)])
def test_incorrect_comparison_or_station_digest(monkeypatch, capsys, stock, digest):
    status, error = comparison_cli(monkeypatch, capsys, digest=digest, stock=stock)
    assert status == 2 and error["status"] == "input_error"
