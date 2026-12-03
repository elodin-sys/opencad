"""Engineering calibration remains separate from truth scoring."""

import pytest
import yaml

from opencad.sim import calibration

CALIBRATION = {
    "id": "compressor-cfd-calibration",
    "version": 1,
    "status": "frozen-for-development",
    "frozen_at": "2026-11-15",
    "scope": "compressor development and rig decisions; never truth scoring",
    "method_identity": {"production_solver": "SU2 8.5", "measurement_operator": "rig-rake@1"},
    "rules": {"conflicting_biases_use_zero_correction": True, "uncertainty_never_manufactures_pass": True},
    "quantities": {
        "total_pressure_ratio": {
            "correction": {"kind": "multiplicative", "value": 1.0, "reason": "pressure-ratio benchmarks are unresolved"},
            "goal_half_width": 0.03,
            "release_half_width": 0.05,
            "band_kind": "relative",
            "model_form_half_width": 0.05,
        },
        "isentropic_efficiency": {
            "correction": {"kind": "additive", "value": 0.0, "reason": "Rotor 37 underpredicts while Stage 35 overpredicts"},
            "goal_half_width": 0.02,
            "release_half_width": 0.03,
            "band_kind": "absolute",
            "model_form_half_width": 0.03,
        },
    },
    "known_interface_limitation": {
        "mass_defect_max": 0.01,
        "total_enthalpy_defect_max": 0.03,
        "axial_momentum_defect_max": 0.03,
        "treatment": "report each raw defect as a separate model-discrepancy component",
        "truth_policy_unchanged": True,
    },
    "evidence": ["truth/calibration-log.yaml"],
}


@pytest.fixture
def data(tmp_path):
    path = tmp_path / "calibration.yaml"
    path.write_text(yaml.safe_dump(CALIBRATION))
    return calibration.load(path)


def test_calibration_is_hash_bound_and_zero_bias_when_benchmarks_disagree(data):
    assert len(data.calibration_hash) == 64
    assert data.quantities["isentropic_efficiency"].correction.value == 0.0
    assert data.known_interface_limitation.truth_policy_unchanged


def test_calibrated_interval_keeps_raw_value_and_discloses_each_component(data):
    row = calibration.calibrated_interval(
        2.2,
        "total_pressure_ratio",
        data,
        u_numerical=0.01,
        u_input=0.005,
        u_operator=0.002,
        interface_defect=0.006,
    )
    assert row["raw"] == row["corrected"] == 2.2
    assert row["components"]["random_coverage"] == pytest.approx(2 * (0.01 ** 2 + 0.005 ** 2 + 0.002 ** 2) ** 0.5)
    assert row["components"]["model_form"] == pytest.approx(0.05 * 2.2)
    assert row["components"]["interface"] == pytest.approx(0.006 * 2.2)
    assert row["interval"][0] < 2.2 < row["interval"][1]


def test_measurement_reconciliation_uses_goal_release_hold_and_fail(data):
    prediction = calibration.calibrated_interval(0.84, "isentropic_efficiency", data)
    goal = calibration.reconcile_measurement(prediction, 0.84, measurement_u=0)
    assert goal["decision"] == "PASS_RELEASE", "the predeclared 3-point model band is larger than the 2-point goal"
    hold = calibration.reconcile_measurement(prediction, 0.79, measurement_u=0.01)
    assert hold["decision"] == "HOLD"
    failed = calibration.reconcile_measurement(prediction, 0.70, measurement_u=0.005)
    assert failed["decision"] == "FAIL"


def test_known_seam_has_a_project_gate_without_relaxing_truth(data):
    accepted = calibration.interface_release({"mass": 0.006, "total_enthalpy": 0.02, "axial_momentum": 0.01}, data)
    rejected = calibration.interface_release({"mass": 0.011, "total_enthalpy": 0.02, "axial_momentum": 0.01}, data)
    assert accepted["ok"] and not rejected["ok"]
    assert accepted["limits"] == {"mass": 0.01, "total_enthalpy": 0.03, "axial_momentum": 0.03}
