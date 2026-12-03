import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from opencad import assembly
from opencad.schemas import OperatingCase, Simulation
from opencad.sim import azure_cfd, cli, pressure_search

# Unmodified done.json files from the public coarse peak journals, including the stalled Rotor 37 visit.
JOURNALS = Path(__file__).parent / "fixtures" / "pressure-search"
STAGE = "f77d855cd8676a0f0b67138c495df285c8b39f71ec67c10d2fe9c4f8cd9be4c2"
ROTOR = "6a154eb810c33a30ec83a51683fa0c06a0663c2ac88a02790574dfbf7c940b03"


def saved_search(tmp_path, name, flow, digest):
    level = tmp_path / "sim" / "rans" / "level-1"
    directory = level / "peak"
    directory.mkdir(parents=True)
    original = (JOURNALS / f"{name}-peak.json").read_bytes()
    assert hashlib.sha256(original).hexdigest() == digest
    (directory / "done.json").write_bytes(original)
    issued = {"dir": "peak", "run": True, "target": flow / 36, "tolerance": .002}
    mesh = {"passage": "stage", "zones": [{"blade_count": 36}, {"blade_count": 46}]} if name == "stage-35" else {
        "passage": "rotor", "blade_count": 36}
    (level / "cases.json").write_text(json.dumps({"cases": [issued]}))
    (level / "mesh.json").write_text(json.dumps(mesh))
    return level, {"case": "peak", "label": "1", "reused": True, "result_hashes": {"done.json": digest}}


@pytest.mark.parametrize("name,flow,digest,hits,distinct,pair", [
    ("stage-35", 20.82, STAGE, [0], 1, None),
    ("rotor-37", 20.52, ROTOR, [9], 9, (134809.76658340133, 140530.)),
])
def test_study_prints_and_writes_pressure_support_from_public_journals(tmp_path, monkeypatch, capsys,
                                                                     name, flow, digest, hits, distinct, pair):
    level, run = saved_search(tmp_path, name, flow, digest)
    sim = Simulation(id="rans", physics="cfd_steady", solver="su2", cases=["peak"], refinement=[1.],
                     settings={"passage": "stage" if name == "stage-35" else "rotor"})
    case = OperatingCase(id="peak", values={"massFlowKgs": flow})
    contract = SimpleNamespace(simulations=[sim], observables=[], operating_cases=[case])
    monkeypatch.setattr(assembly.AsmCtx, "load", lambda *a, **k: SimpleNamespace(contract=contract, results_dir=tmp_path))
    monkeypatch.setattr(azure_cfd, "dispatch", lambda *args, **kwargs: {"status": "ok", "runs": [run.copy()]})
    args = ["study", name, "rans", "--case", "peak"]

    def report(*overrides):
        assert cli.main([*args, *overrides]) == 0
        result = json.loads((level.parent / "study-peak.json").read_bytes())["result"]["runs"][0]
        assert result["result_hashes"] == {"done.json": digest}
        assert hashlib.sha256((level / "peak" / "done.json").read_bytes()).hexdigest() == digest
        return result["pressure_search"]

    observed = report()
    assert observed["status"] == "observed" and observed["in_band_step_indices"] == hits
    assert observed["settled_distinct_pressures"] == distinct and observed["target_kg_s"] == flow
    bracket = observed["pressure_bracket"]
    output = capsys.readouterr().out
    if pair:
        assert (bracket["lower_pressure_pa"], bracket["higher_pressure_pa"]) == pair
        assert bracket["low_pressure_min_flow_minus_drift_kg_s"] == pytest.approx(20.5693857809952)
        assert bracket["high_pressure_max_flow_plus_drift_kg_s"] == pytest.approx(19.8254639751712)
        assert "134809.767 to 140530 Pa" in output
    else:
        assert bracket is None and "1 distinct settled pressure, recorded outlet 100000 Pa" in output
        assert "No pressure bracket observed" in output
    assert report("--set", "mass_flow_tolerance=0.01")["status"] == "unknown"
    case.values["massFlowKgs"] = flow + .01
    assert report()["status"] == "unknown"
    run.pop("label")
    assert report()["reason"] == "original mesh level is unavailable"
    assert cli.main([*args, "--set", "passage=cascade"]) == 0
    assert "pressure_search" not in json.loads((level.parent / "study-peak.json").read_bytes())["result"]["runs"][0]


@pytest.mark.parametrize("change", ["missing", "replaced", "unissued", "ambiguous", "mesh", "invalid"])
def test_unknown_when_original_evidence_is_unavailable(tmp_path, change):
    level, run = saved_search(tmp_path, "stage-35", 20.82, STAGE)
    path = level / "cases.json"
    cases = json.loads(path.read_text())["cases"]
    if change == "missing":
        path.unlink()
    elif change == "replaced":
        (level / "peak" / "done.json").write_text('{"steps": []}')
    elif change == "unissued":
        cases[0]["run"] = False
        path.write_text(json.dumps({"cases": cases}))
    elif change == "ambiguous":
        path.write_text(json.dumps({"cases": cases + cases}))
    elif change == "mesh":
        (level / "mesh.json").write_text("{}")
    else:
        path.write_text("broken JSON")
    assert pressure_search.observation(level, "peak", run, 20.82, .002)["status"] == "unknown"


def test_pressure_pairs_require_the_correct_physical_direction_and_agreement_on_repeats():
    def step(p, flow=10., drift=.1, **fields):
        return {"code": 0, "settled": True, "stalled": False, "p": p, "mass_flow": flow, "drift": drift, **fields}

    def check(*rows):
        return pressure_search._support(rows, 10., .01, 1)["pressure_bracket"]

    high_flow, low_flow = step(100, 11), step(120, 9)
    reverse_visits = check(low_flow, high_flow, step(110, 11))
    assert (reverse_visits["lower_pressure_pa"], reverse_visits["higher_pressure_pa"]) == (110, 120)
    assert check(step(120, 11), step(100, 9)) is None
    assert check(high_flow, low_flow, step(100, 9.9)) is None
    assert check(high_flow, low_flow, step(120, 10.2)) is None
    assert check(high_flow, step(120, 9, 1.)) is None
    assert check(high_flow, step(120, 9, stalled=True), step(120, 9, settled=False), step(120, 9, code=1),
                 step(120, 9, code=False), step(120, float("nan")), step(120, "9"), step(120, 9, -1), {}, None) is None
