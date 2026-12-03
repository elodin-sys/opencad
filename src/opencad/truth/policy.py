"""Prospective validation policy, shadow decisions, method freeze and holdout custody."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from statistics import NormalDist
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Adequacy(Strict):
    absolute: float = Field(ge=0)
    relative: float = Field(ge=0)
    unit: str
    basis: str


class ValidationPolicy(Strict):
    id: str
    version: int
    status: Literal["draft", "shadow", "adopted", "retired"]
    effective_after: str | None = None
    family_coverage: float = Field(gt=0, lt=1)
    multiplicity: Literal["sidak", "bonferroni", "none"]
    decision: dict[str, str]
    uncertainty: dict[str, Any]
    quantities: dict[str, Adequacy]
    release_requirements: dict[str, Any]
    migration: dict[str, bool]
    policy_hash: str = ""


def load_policy(path: Path) -> ValidationPolicy:
    raw = Path(path).read_bytes()
    data = yaml.safe_load(raw)
    return ValidationPolicy(**data, policy_hash=hashlib.sha256(raw).hexdigest())


def family_multiplier(policy: ValidationPolicy, comparisons: int) -> float:
    comparisons = max(1, comparisons)
    alpha = 1.0 - policy.family_coverage
    if policy.multiplicity == "sidak":
        per_alpha = 1.0 - (1.0 - alpha) ** (1.0 / comparisons)
    elif policy.multiplicity == "bonferroni":
        per_alpha = alpha / comparisons
    else:
        per_alpha = alpha
    return NormalDist().inv_cdf(1.0 - per_alpha / 2.0)


def _quadrature(row: dict[str, Any]) -> float:
    return math.sqrt(sum(float(row.get(name) or 0.0) ** 2 for name in
                         ("u_numerical", "u_input", "u_measurement_operator", "u_model_form")))


def shadow_row(row: dict[str, Any], policy: ValidationPolicy, *, comparisons: int) -> dict[str, Any]:
    quantity = row.get("quantity")
    base = {"id": row.get("id"), "quantity": quantity, "required": row.get("required"), "legacy": row.get("ok")}
    if not row.get("required"):
        return {**base, "decision": "NOT_REQUIRED", "reason": "optional output does not decide the case"}
    if row.get("status") in ("unresolved", "no-prediction") or row.get("resolved") is False:
        return {**base, "decision": "HOLD", "reason": row.get("note") or row.get("prediction_status") or "incomplete evidence"}
    if row.get("scorable") is False:
        return {**base, "decision": "HOLD", "reason": "diagnostic output is excluded"}
    adequacy = policy.quantities.get(str(quantity))
    if adequacy is None:
        return {**base, "decision": "HOLD", "reason": f"policy has no adequacy region for {quantity}"}
    k = family_multiplier(policy, comparisons)
    u_pred = _quadrature(row)
    if row.get("prediction") is not None and row.get("reference") is not None:
        prediction, reference = float(row["prediction"]), float(row["reference"])
        half_accept = max(adequacy.absolute, adequacy.relative * abs(reference), k * float(row.get("u_meas") or 0.0))
        accept = (reference - half_accept, reference + half_accept)
        predict = (prediction - k * u_pred, prediction + k * u_pred)
        if predict[0] >= accept[0] and predict[1] <= accept[1]:
            decision, reason = "PASS", "qualified prediction interval is contained by adequacy region"
        elif predict[1] < accept[0] or predict[0] > accept[1]:
            decision, reason = "FAIL", "qualified prediction interval is disjoint from adequacy region"
        else:
            decision, reason = "HOLD", "intervals overlap without containment"
        return {**base, "decision": decision, "reason": reason, "prediction_interval": predict,
                "acceptance_region": accept, "k": k, "u_prediction": u_pred, "adequacy_basis": adequacy.basis}
    if row.get("rms_error") is not None:
        error = abs(float(row["rms_error"]))
        half_accept = adequacy.absolute
        error_band = (max(0.0, error - k * u_pred), error + k * u_pred)
        if error_band[1] <= half_accept:
            decision, reason = "PASS", "qualified RMS-error band is inside adequacy limit"
        elif error_band[0] > half_accept:
            decision, reason = "FAIL", "qualified RMS-error band is beyond adequacy limit"
        else:
            decision, reason = "HOLD", "RMS-error band straddles adequacy limit"
        return {**base, "decision": decision, "reason": reason, "error_band": error_band,
                "adequacy_limit": half_accept, "k": k, "u_prediction": u_pred, "adequacy_basis": adequacy.basis}
    return {**base, "decision": "HOLD", "reason": "scorecard lacks a supported scalar or RMS comparison"}


def confidence_blockers(policy: ValidationPolicy, evidence: dict[str, Any]) -> list[str]:
    expected = {
        "policy_status": policy.status == "adopted",
        "every_required_prediction_resolved": bool(evidence.get("every_required_prediction_resolved")),
        "exact_measurement_operator": bool(evidence.get("exact_measurement_operator")),
        "independent_solver_converged": bool(evidence.get("independent_solver_converged")),
        "independent_native_mesh": bool(evidence.get("independent_native_mesh")),
        "method_freeze_hash": bool(evidence.get("method_freeze_hash")),
        "untouched_benchmark_after_freeze": bool(evidence.get("untouched_benchmark_after_freeze")),
    }
    return [name for name, ok in expected.items() if policy.release_requirements.get(name) and not ok]


def shadow_scorecard(card: dict[str, Any], policy: ValidationPolicy, evidence: dict[str, Any] | None = None, *,
                     evidence_record: dict[str, Any] | None = None) -> dict[str, Any]:
    required = [row for row in card.get("performance") or [] if row.get("required")]
    rows = [shadow_row(row, policy, comparisons=len(required)) for row in card.get("performance") or []]
    required_rows = [row for row in rows if row["required"]]
    geometry_failed = any(row.get("required") and row.get("ok") is False for row in card.get("checks") or [])
    if geometry_failed or any(row["decision"] == "FAIL" for row in required_rows):
        decision = "FAIL"
    elif required_rows and all(row["decision"] == "PASS" for row in required_rows):
        decision = "PASS"
    else:
        decision = "HOLD"
    blockers = confidence_blockers(policy, evidence or {})
    out = {
        "schema": 1,
        "case": card.get("case"),
        "arm": card.get("arm"),
        "backend": card.get("backend"),
        "legacy_verdict": card.get("verdict"),
        "policy": {"id": policy.id, "version": policy.version, "status": policy.status, "sha256": policy.policy_hash},
        "shadow_decision": decision,
        "performance": rows,
        "confidence_release": {"ok": not blockers, "blockers": blockers},
        "official": False,
        "note": "shadow output never overwrites or changes the legacy scorecard",
    }
    if evidence_record is not None:
        out["evidence"] = evidence_record
    return out


def write_shadow(card_path: Path, policy_path: Path, out: Path, evidence: dict[str, Any] | None = None, *,
                 evidence_record: dict[str, Any] | None = None) -> Path:
    data = shadow_scorecard(json.loads(Path(card_path).read_text()), load_policy(policy_path), evidence,
                            evidence_record=evidence_record)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return out


def build_freeze(
    paths: list[Path],
    *,
    identities: dict[str, Any],
    evidence: dict[str, Any],
    out: Path,
) -> dict[str, Any]:
    files = {str(path): hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in sorted(map(Path, paths))}
    payload = {"schema": 1, "files": files, "identities": identities}
    freeze_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    blockers = [name for name, ok in evidence.items() if not ok]
    data = {**payload, "freeze_sha256": freeze_hash, "frozen": not blockers, "blockers": blockers}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def assert_holdout_access(case_id: str, repo: Path) -> None:
    registry_path = Path(repo) / "cfd" / "holdout-registry.yaml"
    if not registry_path.is_file():
        return
    registry = yaml.safe_load(registry_path.read_text())
    row = (registry.get("benchmarks") or {}).get(case_id)
    if not row:
        return
    if row.get("status") != "released" or not row.get("release_freeze_sha256"):
        raise PermissionError(f"{case_id} is quarantined until a released method freeze")
    freeze_path = Path(repo) / "cfd" / "method-freeze.json"
    if not freeze_path.is_file() or json.loads(freeze_path.read_text()).get("freeze_sha256") != row["release_freeze_sha256"]:
        raise PermissionError(f"{case_id} release does not match cfd/method-freeze.json")
