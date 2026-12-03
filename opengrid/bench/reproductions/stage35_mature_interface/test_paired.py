import csv
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
PAIR = runpy.run_path(str(HERE / "paired.py"))
PINS = {"early": "c94709ae9534722f61a79a57f60c519ef9239d3b22fabfad11d716b2d92825b6",
        "mature": "304089b56e16e8597d7704131fa5282d343408ec94b0862cab15e8d5950f6daa"}


def public(manifest):
    p = subprocess.run([sys.executable, "-IB", str(HERE.parent / "run.py"), "--candidate", str(manifest),
                        "--case", "stage-35", "--control", "paired-interface"], capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


def test_attempt55_station_pair_matches_native_receipts():
    code, report = public(HERE / "attempt55.json")
    assert code == 1 and report["failed"] == ["stage-35/paired-interface"]
    evidence = report["cases"]["stage-35"]["controls"]["paired-interface"]["evidence"]
    assert evidence["failed_states"] == ["early"] and not evidence["unavailable_states"]
    assert "Absolute and relative temperature guards" in evidence["unassessed"]
    for state, row in evidence["states"].items():
        assert row["candidate_sha256"] == PINS[state]
        assert row["original_sha256"] == PAIR["ORIGINALS"][state][1]
    early, mature = evidence["states"]["early"], evidence["states"]["mature"]
    assert not early["resolved_station_response"] and early["mass_within_limit"] and early["energy_within_limit"]
    assert early["momentum_guards"] == {"axial": False, "tangential": True}
    assert early["momentum_relative_ceilings"] == {"axial": 0.0016, "tangential": 0.0026}
    assert mature["momentum_relative_ceilings"] == {"axial": 0.001, "tangential": 0.0012}
    assert mature["passed"] and mature["resolved_station_response"] and all(mature["momentum_guards"].values())
    assert early["candidate"]["energy_gap_W"] == pytest.approx(-9188.329658277333)
    assert mature["candidate"]["energy_gap_W"] == pytest.approx(6553.624326555058)
    assert not report["full_release_assessed"]


@pytest.mark.parametrize("missing_value", [None, "absent.csv"])
def test_missing_companion_retains_observed_failure(tmp_path, missing_value):
    pair = {"early": str(HERE / "attempt55-early.csv")}
    if missing_value:
        pair["mature"] = missing_value
    manifest = tmp_path / "partial.json"
    manifest.write_text(json.dumps({"controls": {"stage-35": {"paired-interface": pair}}}))
    code, report = public(manifest)
    control = report["cases"]["stage-35"]["controls"]["paired-interface"]
    assert code == 2 and control["status"] == "unavailable"
    assert control["evidence"]["passed"] is None
    assert control["evidence"]["failed_states"] == ["early"] and control["evidence"]["unavailable_states"] == ["mature"]


def manufactured(state, mass_reduction=None, energy_reduction=None, bad_momentum=False):
    raw = (HERE / PAIR["ORIGINALS"][state][0]).read_bytes()
    values = PAIR["SINGLE"]["station_row"](raw)
    original = PAIR["station"](raw)
    mass = 36 * float(values["MassFlowOut_1[1]"])
    power = mass * float(values["TotalEnthalpyOut_1[1]"])
    gap_mass = 0.0 if mass_reduction is None else original["mass_gap_kg_s"] - mass_reduction
    gap_energy = 0.0 if energy_reduction is None else original["energy_gap_W"] - energy_reduction
    values["MassFlowIn_2[1]"] = (mass - gap_mass) / 46
    values["TotalEntahalpyIn_2[1]"] = (power - gap_energy) / (mass - gap_mass)
    for field in ("Pressure", "Density", "NormalVelocity", "TangentialVelocity"):
        values[field + "In_2[1]"] = values[field + "Out_1[1]"]
    if bad_momentum:
        values["TangentialVelocityIn_2[1]"] = -float(values["TangentialVelocityIn_2[1]"])
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerows([list(values), list(values.values())])
    return text.getvalue().encode("ascii")


@pytest.mark.parametrize("state", ["early", "mature"])
def test_exact_balance_and_independent_momentum_guard(state):
    assert PAIR["assess"](state, manufactured(state))["passed"]
    result = PAIR["assess"](state, manufactured(state, bad_momentum=True))
    assert result["resolved_station_response"] and not result["momentum_guards"]["tangential"] and not result["passed"]


def test_mature_direction_is_distinct_from_absolute_targets():
    improvement = PAIR["assess"]("mature", manufactured("mature", 2e-6, 2))
    assert improvement["resolved_station_response"] and improvement["mass_within_limit"] and improvement["energy_within_limit"]
    assert not all(improvement["momentum_guards"].values()) and not improvement["passed"]
    smaller = PAIR["assess"]("mature", manufactured("mature", 0.5e-6, 0.8))
    assert smaller["energy_within_limit"] and not smaller["resolved_station_response"] and not smaller["passed"]


def test_bad_original_or_candidate_must_not_be_assessed(tmp_path, monkeypatch):
    module = PAIR["assess"].__globals__
    monkeypatch.setitem(module, "HERE", tmp_path)
    (tmp_path / "early-original.csv").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Registered early"):
        PAIR["assess"]("early", b"candidate")
    with pytest.raises((ValueError, KeyError)):
        PAIR["station"](b"wrong\n0\n")


def test_one_good_station_file_cannot_fill_both_roles(tmp_path):
    link = tmp_path / "early.csv"
    link.symlink_to(HERE / "attempt55-mature.csv")
    pair = {"early": str(link), "mature": str(HERE / "attempt55-mature.csv")}
    manifest = tmp_path / "twice.json"
    manifest.write_text(json.dumps({"controls": {"stage-35": {"paired-interface": pair}}}))
    code, report = public(manifest)
    evidence = report["cases"]["stage-35"]["controls"]["paired-interface"]["evidence"]
    assert code == 2 and evidence["unavailable_states"] == ["early", "mature"]


def test_both_healthy_station_returns_pass_without_a_thermal_claim(tmp_path):
    names = {}
    for state in ("early", "mature"):
        path = tmp_path / f"{state}.csv"
        path.write_bytes(manufactured(state))
        names[state] = path.name
    manifest = tmp_path / "healthy.json"
    manifest.write_text(json.dumps({"controls": {"stage-35": {"paired-interface": names}}}))
    code, report = public(manifest)
    assert code == 0 and report["selected_checks_passed"] and not report["full_release_assessed"]
    results = report["cases"]["stage-35"]["controls"]["paired-interface"]["evidence"]
    assert results["passed"] and "Absolute and relative temperature guards" in results["unassessed"]


def test_attempt70_qualifies_only_the_early_start():
    code, report = public(HERE / "attempt70.json")
    assert code == 1 and report["failed"] == ["stage-35/paired-interface"]
    pair = report["cases"]["stage-35"]["controls"]["paired-interface"]["evidence"]
    assert pair["failed_states"] == ["mature"] and not pair["unavailable_states"]
    early, mature = pair["states"]["early"], pair["states"]["mature"]
    assert early["candidate_sha256"] == "e369c3cf4657287ab921d0d4af2a9431e141afb9935229086a8c2680b1073316"
    assert mature["candidate_sha256"] == "7d8ed731af19f7c81fc1051fed2d128e6d3992873b2da496d735a7f0163d5466"
    assert early["passed"] and early["momentum_relative_ceilings"]["axial"] == 0.0016
    assert mature["mass_within_limit"] and mature["energy_within_limit"]
    assert not mature["resolved_station_response"] and not mature["momentum_guards"]["tangential"]
    assert early["reduction_in_absolute_energy_gap_W"] == pytest.approx(1455.94545538)
    assert mature["reduction_in_absolute_energy_gap_W"] == pytest.approx(-1496.21633244)
