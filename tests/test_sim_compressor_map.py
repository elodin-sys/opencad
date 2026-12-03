import json
from pathlib import Path

import pytest
import yaml

from opencad.sim import compressor_map, measurement

IMAGE = "opencadhpc65eca3.azurecr.io/su2:8.5.0-oc1-amd64-v3"
DIGEST = "sha256:62eecea38c9a53a311b27dd0ac96a2b3932e104ae971c960aad0b344a03b990a"
QUANTITIES = (
    "corrected_mass_flow_kgs",
    "total_pressure_ratio",
    "isentropic_efficiency",
    "numerical_stall_proxy_flow",
)


def _band(kind: str, value: float, goal: float, release: float, band: str, model: float) -> dict:
    return {
        "correction": {"kind": kind, "value": value, "reason": "fixture"},
        "goal_half_width": goal,
        "release_half_width": release,
        "band_kind": band,
        "model_form_half_width": model,
    }


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    rig = tmp_path / "rig.yaml"
    rig.write_text("stations: [inlet, outlet]\n")
    operator = measurement.OperatorSpec(
        id="rig-rake", version=1, source=(str(rig),), stations=("inlet", "outlet"), reduction="fixture rake"
    )
    monkeypatch.setitem(measurement.OPERATORS, "rig-rake@1", operator)
    calibration = tmp_path / "calibration.yaml"
    calibration.write_text(
        yaml.safe_dump(
            {
                "id": "map-calibration",
                "version": 1,
                "status": "frozen-for-development",
                "frozen_at": "2026-11-15",
                "scope": "compressor-map fixture",
                "method_identity": {
                    "image": f"{IMAGE}@{DIGEST}",
                    "mesh_rev": "6",
                    "oh_rev": "oh-3",
                    "solve_rev": "1",
                    "turbulence": "SST-2003m",
                    "measurement_operator": "rig-rake@1",
                    "measurement_operator_file": str(rig),
                },
                "rules": {"uncertainty_never_manufactures_pass": True},
                "quantities": {
                    "total_pressure_ratio": _band("multiplicative", 1.0, 0.03, 0.05, "relative", 0.05),
                    "isentropic_efficiency": _band("additive", 0.0, 0.02, 0.03, "absolute", 0.03),
                    "numerical_stall_proxy_flow": _band("multiplicative", 1.0, 0.05, 0.05, "relative", 0.05),
                    "corrected_mass_flow": _band("multiplicative", 1.0, 0.01, 0.02, "relative", 0.01),
                },
                "known_interface_limitation": {
                    "mass_defect_max": 0.01,
                    "total_enthalpy_defect_max": 0.03,
                    "axial_momentum_defect_max": 0.03,
                    "treatment": "fixture",
                    "truth_policy_unchanged": True,
                },
                "evidence": [],
            }
        )
    )
    return {
        "design_speed_rpm": 44000.0,
        "design_flow_kgs": 2.3,
        "required_speeds_pct": [30.0, 40.0, 50.0],
        "minimum_stable_points": 4,
        "calibration": str(calibration),
        "operator": "rig-rake@1",
        "uncertainty": {
            "input": {name: {"relative": 0.001} for name in QUANTITIES},
            "operator": {name: {"relative": 0.001} for name in QUANTITIES},
        },
    }


def _run(case: str, order: int, speed: float, level: float, *, bad: bool = False) -> dict:
    flow = [3.0, 2.99, 2.6, 2.3][order]
    pr = [1.10, 1.11, 1.30, 1.50][order]
    if bad and order == 2:
        flow = 3.1
    refinement = 0.001 * level
    return {
        "case": case,
        "level": level,
        "label": str(level),
        "cells": round(100000 / level**3),
        "status": "ok",
        "branch_status": "stable",
        "converged": True,
        "conditions": {
            "speed_rpm": speed / 100.0 * 44000.0,
            "inlet_total_pressure_pa": 101325.0,
            "inlet_total_temperature_k": 288.15,
        },
        "values": {
            "mass_flow": flow + refinement,
            "total_pressure_ratio": pr + refinement,
            "total_temperature_ratio": 1.0 + 0.12 * (pr - 1.0) + refinement,
            "isentropic_efficiency": 0.84 - 0.01 * abs(order - 2) + refinement,
            "exit_flow_angle": 0.0,
        },
        "inlet": {"p0": 101325.0, "t0": 288.15, "mass_flow": flow},
        "outlet": {"p0": 101325.0 * pr, "t0": 300.0, "mass_flow": flow, "angle": 0.0},
        "numerical": {
            name: {"u_iteration": 1e-5, "drift": 1e-5}
            for name in (
                "mass_flow",
                "total_pressure_ratio",
                "total_temperature_ratio",
                "isentropic_efficiency",
                "exit_flow_angle",
            )
        },
        "interface_conservation": [
            {"mass": 0.001, "total_enthalpy": 0.002, "axial_momentum": 0.002, "tangential_momentum": 0.002}
        ],
        "row_reductions": [{"row": 1, "total_pressure_ratio": pr}],
        "station_reductions": [{"id": "station2"}, {"id": "station3"}],
        "outlet_pressure": 100000.0 + 1000.0 * order,
    }


def _fixture(config: dict, *, bad: bool = False) -> tuple[dict, list[dict], dict]:
    simulations = {}
    definitions = []
    for speed in (30.0, 40.0, 50.0):
        sim_id = f"map{int(speed)}"
        cases = [f"p{k}" for k in range(4)] + ["boundary"]
        runs = [
            _run(case, order, speed, level, bad=bad)
            for order, case in enumerate(cases[:4])
            for level in (1.0, 0.8, 0.64)
        ]
        runs.append(
            {
                "case": "boundary",
                "level": 0.64,
                "label": "0.64",
                "status": "failed",
                "branch_status": "numerical_stall",
                "conditions": {
                    "speed_rpm": speed / 100.0 * 44000.0,
                    "inlet_total_pressure_pa": 101325.0,
                    "inlet_total_temperature_k": 288.15,
                },
                "search_boundary": {"pressure_pa": 105000.0, "mass_flow": 2.25},
            }
        )
        simulations[sim_id] = {
            "status": "ok",
            "solver": {"name": "su2", "image": IMAGE, "digest": DIGEST},
            "method_identity": {
                "image": IMAGE,
                "digest": DIGEST,
                "mesh_rev": "6",
                "oh_rev": "oh-3",
                "solve_rev": "1",
                "turbulence": "SST-V2003m",
            },
            "runs": runs,
        }
        definitions.append(
            {
                "id": sim_id,
                "solver": "su2",
                "settings": {"compressor_map": config, "map_speed_pct": speed},
                "cases": cases,
                "level_count": 3,
            }
        )
    return simulations, definitions, config


def test_hash_bound_map_writes_all_artifacts_and_passes_quality(tmp_path: Path, config: dict):
    simulations, definitions, config = _fixture(config)
    result = compressor_map.build(tmp_path, simulations, definitions, config)
    artifact = json.loads((tmp_path / "compressor-map.json").read_text())

    assert result["decision"] == "PASS"
    assert artifact["quality"]["ok"] and artifact["identity"]["ok"]
    assert [line["speed_pct"] for line in artifact["speedlines"]] == [30.0, 40.0, 50.0]
    assert all(line["stable_points"] == 4 and line["choke"]["ok"] for line in artifact["speedlines"])
    assert artifact["cycle_map"] is None and "design speedline" in artifact["cycle_map_deferred_because"]
    assert (tmp_path / "compressor-map.csv").is_file()
    assert (tmp_path / "map.html").is_file()
    assert (tmp_path / "calibration.json").is_file()
    assert (tmp_path / f"compressor-map-{result['map_hash'][:12]}.json").is_file()

    repeated = compressor_map.build(tmp_path, simulations, definitions, config)
    assert repeated["map_hash"] == result["map_hash"]
    simulations["map30"]["runs"][0]["seconds"] = 999.0
    runtime_only = compressor_map.build(tmp_path, simulations, definitions, config)
    assert runtime_only["map_hash"] == result["map_hash"]
    simulations["map30"]["runs"][0]["values"]["mass_flow"] += 0.01
    changed = compressor_map.build(tmp_path, simulations, definitions, config)
    assert changed["map_hash"] != result["map_hash"]


def test_nonmonotone_speedline_fails_map_quality(tmp_path: Path, config: dict):
    simulations, definitions, config = _fixture(config, bad=True)
    result = compressor_map.build(tmp_path, simulations, definitions, config)

    assert result["decision"] == "FAIL"
    assert result["quality"]["checks"]["ordered_throttle"] is False


def test_map_settings_name_a_calibration_and_a_known_operator(tmp_path: Path, config: dict):
    simulations, definitions, config = _fixture(config)
    for settings in (
        {k: v for k, v in config.items() if k != "calibration"},
        {k: v for k, v in config.items() if k != "operator"},
        {**config, "operator": "unknown-rake@1"},
    ):
        with pytest.raises(ValueError, match="calibration file and a measurement operator"):
            compressor_map.build(tmp_path, simulations, definitions, settings)


def test_terminal_qualification_and_its_evidence_are_bound_to_the_map(tmp_path, config):
    simulations, definitions, config = _fixture(config)

    def build():
        result = compressor_map.build(tmp_path, simulations, definitions, config)
        artifact = json.loads((tmp_path / f"compressor-map-{result['map_hash'][:12]}.json").read_bytes())
        peak = next(p for p in artifact["speedlines"][0]["points"] if p["case"] == "p2")
        return result, peak

    legacy, original = build()
    assert legacy["decision"] == "PASS"
    definition = definitions[0]
    definition["settings"]["adaptive_terminal_case"] = "p2"
    definition["level_labels"] = ["1.0", "0.8", "0.64"]
    missing, peak = build()
    assert missing["decision"] == "FAIL" and peak["classification"] == "censored"
    assert peak["studies"]["total_pressure_ratio"]["mesh_resolved"]
    assert not peak["studies"]["total_pressure_ratio"]["resolved"]
    assert missing["map_hash"] != legacy["map_hash"]

    rows = [r for r in simulations["map30"]["runs"] if r["case"] == "p2"]
    for row in rows:
        row["terminal_admission"] = {"status": "admitted", "reason": "final physical and density checks passed"}
    healthy, peak = build()
    assert healthy["decision"] == "PASS" and peak["classification"] == "stable"
    assert peak["values"] == original["values"]
    artifact = tmp_path / f"compressor-map-{healthy['map_hash'][:12]}.json"
    original_bytes = artifact.read_bytes()
    rows[0]["terminal_admission"]["status"] = "unverified"
    failed, peak = build()
    assert failed["decision"] == "FAIL" and peak["classification"] == "censored"
    assert not failed["quality"]["checks"]["adaptive_terminal_cases"]
    assert peak["values"] == original["values"] and peak["studies"]["total_pressure_ratio"]["mesh_resolved"]
    assert len({r["map_hash"] for r in (legacy, missing, healthy, failed)}) == 4
    assert artifact.read_bytes() == original_bytes
    rows[0]["terminal_admission"]["status"] = "admitted"
    rows[0]["label"] = rows[1]["label"]
    incomplete, peak = build()
    assert incomplete["decision"] == "FAIL" and not peak["studies"]["total_pressure_ratio"]["resolved"]
    rows[0]["label"] = definition["level_labels"][0]
    definition["settings"]["adaptive_terminal_case"] = "missing-operating-case"
    no_case, _ = build()
    assert no_case["decision"] == "FAIL" and not no_case["quality"]["checks"]["adaptive_terminal_cases"]

    del definition["settings"]["adaptive_terminal_case"]
    del definition["level_labels"]
    for row in rows:
        del row["terminal_admission"]
    assert build()[0]["map_hash"] == legacy["map_hash"]
