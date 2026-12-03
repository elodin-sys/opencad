"""Engineering calibration bands, separate from immutable truth scoring."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Correction(Strict):
    kind: Literal["additive", "multiplicative"]
    value: float
    reason: str


class QuantityCalibration(Strict):
    correction: Correction
    goal_half_width: float = Field(gt=0)
    release_half_width: float = Field(gt=0)
    band_kind: Literal["absolute", "relative"]
    model_form_half_width: float = Field(ge=0)
    physical_stall_validated: bool | None = None


class InterfaceLimit(Strict):
    mass_defect_max: float
    total_enthalpy_defect_max: float
    axial_momentum_defect_max: float
    treatment: str
    truth_policy_unchanged: bool


class Calibration(Strict):
    id: str
    version: int
    status: str
    frozen_at: str
    scope: str
    supersedes: dict[str, Any] | None = None
    method_identity: dict[str, Any]
    rules: dict[str, bool]
    quantities: dict[str, QuantityCalibration]
    known_interface_limitation: InterfaceLimit
    evidence: list[str]
    calibration_hash: str = ""


def load(path: Path) -> Calibration:
    raw = Path(path).read_bytes()
    return Calibration(**yaml.safe_load(raw), calibration_hash=hashlib.sha256(raw).hexdigest())


def _correct(raw: float, correction: Correction) -> float:
    return raw + correction.value if correction.kind == "additive" else raw * correction.value


def calibrated_interval(
    raw: float,
    quantity: str,
    calibration: Calibration,
    *,
    u_numerical: float = 0.0,
    u_input: float = 0.0,
    u_operator: float = 0.0,
    interface_defect: float = 0.0,
    coverage: float = 2.0,
) -> dict[str, Any]:
    """Independent random terms in quadrature; model/seam discrepancy remains an explicit envelope."""

    row = calibration.quantities[quantity]
    corrected = _correct(float(raw), row.correction)
    random_half = coverage * math.sqrt(u_numerical ** 2 + u_input ** 2 + u_operator ** 2)
    scale = abs(corrected) if row.band_kind == "relative" else 1.0
    model_half = row.model_form_half_width * scale
    seam_half = abs(interface_defect) * scale
    half = random_half + model_half + seam_half
    return {
        "quantity": quantity,
        "raw": float(raw),
        "corrected": corrected,
        "interval": [corrected - half, corrected + half],
        "half_width": half,
        "components": {
            "random_coverage": random_half,
            "model_form": model_half,
            "interface": seam_half,
        },
        "goal_half_width": row.goal_half_width * scale,
        "release_half_width": row.release_half_width * scale,
        "calibration_hash": calibration.calibration_hash,
        "correction": row.correction.model_dump(),
    }


def reconcile_measurement(
    prediction: dict[str, Any],
    measured: float,
    *,
    measurement_u: float,
    coverage: float = 2.0,
) -> dict[str, Any]:
    centre = float(prediction["corrected"])
    pred_half = float(prediction["half_width"])
    error = centre - float(measured)
    total_half = pred_half + coverage * abs(float(measurement_u))
    worst = abs(error) + total_half
    if worst <= float(prediction["goal_half_width"]):
        decision = "PASS_GOAL"
    elif worst <= float(prediction["release_half_width"]):
        decision = "PASS_RELEASE"
    elif abs(error) - total_half > float(prediction["release_half_width"]):
        decision = "FAIL"
    else:
        decision = "HOLD"
    return {
        "decision": decision,
        "error": error,
        "combined_half_width": total_half,
        "worst_abs_error": worst,
        "raw_prediction": prediction["raw"],
        "calibrated_prediction": centre,
        "measurement": float(measured),
    }


def interface_release(defects: dict[str, float], calibration: Calibration) -> dict[str, Any]:
    limits = calibration.known_interface_limitation
    checks = {
        "mass": float(defects["mass"]) <= limits.mass_defect_max,
        "total_enthalpy": float(defects["total_enthalpy"]) <= limits.total_enthalpy_defect_max,
        "axial_momentum": float(defects["axial_momentum"]) <= limits.axial_momentum_defect_max,
    }
    return {"ok": all(checks.values()), "checks": checks, "defects": defects,
            "limits": {"mass": limits.mass_defect_max, "total_enthalpy": limits.total_enthalpy_defect_max,
                       "axial_momentum": limits.axial_momentum_defect_max},
            "treatment": limits.treatment}
