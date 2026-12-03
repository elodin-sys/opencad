"""Formal CFD sensitivity, surrogate and model-form uncertainty primitives."""

from __future__ import annotations

import hashlib
import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PriorVariable(Strict):
    name: str
    distribution: Literal["uniform", "normal", "triangular"]
    bounds: tuple[float, float]
    unit: str
    transform: str | None = None
    dependency_group: str | None = None


class PriorSet(Strict):
    case: str
    group: str
    source: dict[str, Any]
    variables: list[PriorVariable]
    fixed: dict[str, float] = Field(default_factory=dict)
    policy: str
    registry_hash: str

    def salib_problem(self) -> dict[str, Any]:
        return {
            "num_vars": len(self.variables),
            "names": [row.name for row in self.variables],
            "bounds": [list(row.bounds) for row in self.variables],
        }


class RunClass(StrEnum):
    STABLE = "stable"
    PERIODIC = "periodic"
    UNSTABLE = "unstable"
    STALLED = "stalled"
    NUMERICAL_FAILURE = "numerical_failure"
    CENSORED = "censored"
    MISSING = "missing"


class RunRecord(Strict):
    id: str
    inputs: dict[str, float]
    outputs: dict[str, float] = Field(default_factory=dict)
    classification: RunClass
    reason: str = ""
    exit_code: int | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


def load_prior(path: Path, case: str, group: str) -> PriorSet:
    raw = Path(path).read_bytes()
    doc = yaml.safe_load(raw)
    data = doc["cases"][case][group]
    variables = []
    for name, row in data["inputs"].items():
        variables.append(PriorVariable(name=name, **row))
    return PriorSet(
        case=case,
        group=group,
        source=data["source"],
        variables=variables,
        fixed=data.get("fixed") or {},
        policy=doc["policy"],
        registry_hash=hashlib.sha256(raw).hexdigest(),
    )


def morris_design(prior: PriorSet, trajectories: int, *, levels: int = 4, seed: int = 0) -> np.ndarray:
    from SALib.sample import morris

    if trajectories < 2 or levels < 4 or levels % 2:
        raise ValueError("Morris needs at least two trajectories and an even number of levels >= 4")
    np.random.seed(seed)
    return np.asarray(morris.sample(prior.salib_problem(), N=trajectories, num_levels=levels, seed=seed), float)


def morris_indices(prior: PriorSet, design: np.ndarray, values: np.ndarray, *, levels: int = 4, seed: int = 0) -> dict[str, Any]:
    from SALib.analyze import morris

    result = morris.analyze(
        prior.salib_problem(), np.asarray(design, float), np.asarray(values, float),
        num_levels=levels, print_to_console=False, seed=seed,
    )
    return {
        name: {"mu": float(result["mu"][i]), "mu_star": float(result["mu_star"][i]),
               "sigma": float(result["sigma"][i]), "mu_star_conf": float(result["mu_star_conf"][i])}
        for i, name in enumerate(prior.salib_problem()["names"])
    }


def classify_history(
    values: np.ndarray,
    *,
    exit_code: int = 0,
    drift_limit: float = 0.01,
    stall_fraction: float = 0.85,
) -> tuple[RunClass, str]:
    """Classify physical response separately from execution failure."""

    y = np.asarray(values, float)
    if exit_code != 0 or len(y) < 8 or not np.isfinite(y).all():
        return RunClass.NUMERICAL_FAILURE, f"exit {exit_code}" if exit_code else "missing/nonfinite history"
    n = max(4, len(y) // 4)
    first, mid, last = float(np.mean(y[:n])), float(np.mean(y[-2 * n:-n])), float(np.mean(y[-n:]))
    if last < stall_fraction * max(abs(first), 1e-30) or np.min(y[-n:]) < 0:
        return RunClass.STALLED, "flow collapsed or reversed"
    scale = max(abs(last), 1e-30)
    drift = abs(last - mid) / scale
    a0, a1 = float(np.ptp(y[-2 * n:-n])), float(np.ptp(y[-n:]))
    if a1 > 1.25 * max(a0, 1e-12) and drift > drift_limit:
        return RunClass.UNSTABLE, "oscillation amplitude and mean drift are growing"
    centred = y[-2 * n:] - np.mean(y[-2 * n:])
    spectrum = np.abs(np.fft.rfft(centred))[1:]
    periodic = len(spectrum) and float(np.max(spectrum)) > 8.0 * max(float(np.mean(spectrum)), 1e-30)
    if drift <= drift_limit and periodic:
        return RunClass.PERIODIC, "bounded periodic response"
    if drift <= drift_limit:
        return RunClass.STABLE, "tail means agree"
    return RunClass.CENSORED, f"finite run ended with relative drift {drift:.4g}"


def stable_xy(records: list[RunRecord], prior: PriorSet, output: str) -> tuple[np.ndarray, np.ndarray]:
    accepted = [row for row in records if row.classification == RunClass.STABLE and output in row.outputs]
    x = np.asarray([[row.inputs[v.name] for v in prior.variables] for row in accepted], float)
    y = np.asarray([row.outputs[output] for row in accepted], float)
    return x, y


PAIR_UNCERTAINTY_METHOD = (
    "independent linear uniform-prior endpoint pairs; each contribution is the full output range/sqrt(12), "
    "combined in quadrature"
)


def paired_uniform_input_uncertainty(
    prior: PriorSet,
    pairs: Mapping[str, Sequence[RunRecord] | None],
    outputs: Iterable[str],
) -> dict[str, dict[str, Any]]:
    """Propagate source-bound, one-input-at-a-time endpoint pairs.

    Every variable in ``prior`` needs two stable records at its declared bounds. The two arms must hold all other prior
    inputs fixed and carry provenance. An unavailable arm leaves ``u_input`` unavailable with reasons; its incidental
    output, if any, is never treated as a value.
    """
    variables = {variable.name: variable for variable in prior.variables}
    if len(variables) != len(prior.variables):
        raise ValueError("prior variables must have unique names")
    unknown = set(pairs) - set(variables)
    if unknown:
        raise ValueError(f"endpoint pairs name variables outside the prior: {sorted(unknown)}")
    nonuniform = [variable.name for variable in prior.variables if variable.distribution != "uniform"]
    if nonuniform:
        raise ValueError(f"linear endpoint propagation requires uniform priors, not {nonuniform}")

    output_names = list(dict.fromkeys(str(output) for output in outputs))
    prior_record = {
        "case": prior.case,
        "group": prior.group,
        "registry_hash": prior.registry_hash,
        "source": dict(prior.source),
    }
    result = {
        output: {
            "u_input": None,
            "u_input_contributions": {},
            "input_uncertainty_contributions": {},
            "input_uncertainty_errors": [],
            "input_uncertainty_method": PAIR_UNCERTAINTY_METHOD,
            "input_uncertainty_prior": prior_record,
        }
        for output in output_names
    }

    def unavailable_contribution(name: str, reason: str) -> None:
        for output in output_names:
            result[output]["u_input_contributions"][name] = None
            result[output]["input_uncertainty_contributions"][name] = {
                "status": "unavailable",
                "reason": reason,
            }
            result[output]["input_uncertainty_errors"].append(f"{name}: {reason}")

    for variable in prior.variables:
        pair = pairs.get(variable.name)
        if pair is None or isinstance(pair, (str, bytes)) or len(pair) != 2:
            unavailable_contribution(variable.name, "need exactly two endpoint arms")
            continue
        low_arm, high_arm = pair
        if not isinstance(low_arm, RunRecord) or not isinstance(high_arm, RunRecord):
            unavailable_contribution(variable.name, "endpoint arms must be RunRecord values")
            continue
        arms = [low_arm, high_arm]
        bad = next((arm for arm in arms if arm.classification != RunClass.STABLE), None)
        if bad is not None:
            detail = f": {bad.reason}" if bad.reason else ""
            unavailable_contribution(variable.name, f"endpoint {bad.id!r} is {bad.classification.value}{detail}")
            continue
        missing_provenance = next((arm for arm in arms if not arm.provenance), None)
        if missing_provenance is not None:
            unavailable_contribution(variable.name, f"endpoint {missing_provenance.id!r} has no provenance")
            continue
        try:
            endpoint_inputs = [float(arm.inputs[variable.name]) for arm in arms]
            if not all(math.isfinite(value) for value in endpoint_inputs):
                raise ValueError("nonfinite endpoint input")
            arms = [arm for _, arm in sorted(zip(endpoint_inputs, arms), key=lambda row: row[0])]
            endpoint_inputs = sorted(endpoint_inputs)
            lo, hi = map(float, variable.bounds)
            scale = max(abs(lo), abs(hi), 1.0)
            if not (
                math.isclose(endpoint_inputs[0], lo, rel_tol=1e-12, abs_tol=1e-12 * scale)
                and math.isclose(endpoint_inputs[1], hi, rel_tol=1e-12, abs_tol=1e-12 * scale)
            ):
                raise ValueError(f"inputs {endpoint_inputs} do not match prior bounds {[lo, hi]}")
            for other in prior.variables:
                values = [float(arm.inputs[other.name]) for arm in arms]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError(f"{other.name} is nonfinite")
                if other.name != variable.name and not math.isclose(values[0], values[1], rel_tol=1e-12, abs_tol=1e-15):
                    raise ValueError(f"{other.name} changes across the pair")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            unavailable_contribution(variable.name, str(exc))
            continue

        endpoint_base = [
            {
                "id": arm.id,
                "input": endpoint_inputs[index],
                "classification": arm.classification.value,
                "provenance": dict(arm.provenance),
            }
            for index, arm in enumerate(arms)
        ]
        for output in output_names:
            try:
                values = [float(arm.outputs[output]) for arm in arms]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError("nonfinite endpoint output")
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                reason = f"endpoint output {output!r} unavailable" + (f": {exc}" if str(exc) else "")
                result[output]["u_input_contributions"][variable.name] = None
                result[output]["input_uncertainty_contributions"][variable.name] = {
                    "status": "unavailable",
                    "reason": reason,
                    "endpoints": endpoint_base,
                }
                result[output]["input_uncertainty_errors"].append(f"{variable.name}: {reason}")
                continue
            output_range = abs(values[1] - values[0])
            contribution = output_range / math.sqrt(12.0)
            endpoints = [{**record, "output": values[index]} for index, record in enumerate(endpoint_base)]
            result[output]["u_input_contributions"][variable.name] = contribution
            result[output]["input_uncertainty_contributions"][variable.name] = {
                "status": "ok",
                "distribution": variable.distribution,
                "input_bounds": [lo, hi],
                "input_unit": variable.unit,
                "output_range": output_range,
                "u_input": contribution,
                "endpoints": endpoints,
            }

    for output in output_names:
        row = result[output]
        if not row["input_uncertainty_errors"]:
            row["u_input"] = math.sqrt(math.fsum(value * value for value in row["u_input_contributions"].values()))
    return result


def attach_paired_input_uncertainty(
    predictions: Mapping[str, Mapping[str, Any]],
    prior: PriorSet,
    pairs: Mapping[str, Sequence[RunRecord] | None],
) -> dict[str, dict[str, Any]]:
    """Return observable predictions with paired-prior ``u_input`` metadata, without manufacturing nominal values."""
    propagated = paired_uniform_input_uncertainty(prior, pairs, predictions)
    attached: dict[str, dict[str, Any]] = {}
    for output, prediction in predictions.items():
        row = dict(prediction)
        uncertainty = dict(propagated[output])
        value = row.get("value")
        nominal_ok = row.get("status") == "ok" and not isinstance(value, bool)
        try:
            nominal_ok = nominal_ok and math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            nominal_ok = False
        if not nominal_ok:
            uncertainty["u_input"] = None
            uncertainty["input_uncertainty_errors"] = [
                *uncertainty["input_uncertainty_errors"],
                f"{output}: nominal prediction is unavailable",
            ]
        row.update(uncertainty)
        attached[output] = row
    return attached


@dataclass
class GPModel:
    metamodel: Any
    bounds: np.ndarray
    loo_nrmse: float

    def __call__(self, x: np.ndarray) -> np.ndarray:
        values = np.asarray(x, float)
        sample = values[None, :] if values.ndim == 1 else values
        normalised = (sample - self.bounds[:, 0]) / (self.bounds[:, 1] - self.bounds[:, 0])
        return np.asarray(self.metamodel(normalised.tolist()), float).ravel()


def _normalise(x: np.ndarray, prior: PriorSet) -> tuple[np.ndarray, np.ndarray]:
    bounds = np.asarray([row.bounds for row in prior.variables], float)
    return (x - bounds[:, 0]) / (bounds[:, 1] - bounds[:, 0]), bounds


def _kriging(x: np.ndarray, y: np.ndarray) -> Any:
    import openturns as ot

    dim = x.shape[1]
    covariance = ot.SquaredExponential([0.25] * dim, [float(np.std(y)) or 1.0])
    algorithm = ot.KrigingAlgorithm(ot.Sample(x.tolist()), ot.Sample(y[:, None].tolist()), covariance,
                                    ot.ConstantBasisFactory(dim).build())
    algorithm.run()
    return algorithm.getResult().getMetaModel()


def fit_gp(records: list[RunRecord], prior: PriorSet, output: str) -> GPModel:
    x, y = stable_xy(records, prior, output)
    if len(x) < len(prior.variables) + 3:
        raise ValueError("GP needs at least dimension + 3 stable runs")
    xn, bounds = _normalise(x, prior)
    predictions = []
    for i in range(len(xn)):
        predictions.append(float(_kriging(np.delete(xn, i, axis=0), np.delete(y, i))(xn[i].tolist())[0]))
    rmse = float(np.sqrt(np.mean((np.asarray(predictions) - y) ** 2)))
    nrmse = rmse / max(float(np.ptp(y)), abs(float(np.mean(y))), 1e-30)
    return GPModel(_kriging(xn, y), bounds, nrmse)


@dataclass
class PCEModel:
    result: Any
    loo_nrmse: float

    def __call__(self, x: np.ndarray) -> np.ndarray:
        values = np.asarray(x, float)
        sample = values[None, :] if values.ndim == 1 else values
        return np.asarray(self.result.getMetaModel()(sample.tolist()), float).ravel()


def _distribution(prior: PriorSet) -> Any:
    import openturns as ot

    marginals = []
    for variable in prior.variables:
        lo, hi = variable.bounds
        if variable.distribution == "uniform":
            marginals.append(ot.Uniform(lo, hi))
        elif variable.distribution == "normal":
            marginals.append(ot.TruncatedDistribution(ot.Normal(0.5 * (lo + hi), (hi - lo) / 6), lo, hi))
        else:
            marginals.append(ot.Triangular(lo, 0.5 * (lo + hi), hi))
    return ot.JointDistribution(marginals)


def fit_pce(records: list[RunRecord], prior: PriorSet, output: str, *, max_nrmse: float = 0.1) -> PCEModel:
    import openturns as ot

    if any(row.classification not in (RunClass.STABLE, RunClass.MISSING) for row in records):
        raise ValueError("PCE is allowed only on a smooth stable branch")
    x, y = stable_xy(records, prior, output)
    if len(x) < 2 * (len(prior.variables) + 1):
        raise ValueError("PCE needs at least twice dimension + 1 stable runs")
    algorithm = ot.FunctionalChaosAlgorithm(ot.Sample(x.tolist()), ot.Sample(y[:, None].tolist()), _distribution(prior))
    algorithm.run()
    result = algorithm.getResult()
    meta = result.getMetaModel()
    predicted = np.asarray(meta(x.tolist()), float).ravel()
    nrmse = float(np.sqrt(np.mean((predicted - y) ** 2))) / max(float(np.ptp(y)), abs(float(np.mean(y))), 1e-30)
    if nrmse > max_nrmse:
        raise ValueError(f"PCE normalized RMSE {nrmse:.3g} exceeds {max_nrmse:g}")
    return PCEModel(result, nrmse)


def pce_sobol(model: PCEModel, prior: PriorSet) -> dict[str, dict[str, float]]:
    import openturns as ot

    indices = ot.FunctionalChaosSobolIndices(model.result)
    return {
        variable.name: {
            "first": float(indices.getSobolIndex(i)),
            "total": float(indices.getSobolTotalIndex(i)),
        }
        for i, variable in enumerate(prior.variables)
    }


def shapley_linear(coefficients: np.ndarray, covariance: np.ndarray) -> np.ndarray:
    """Exact variance Shapley effects for a linear response under dependent Gaussian inputs."""

    beta, cov = np.asarray(coefficients, float), np.asarray(covariance, float)
    n = len(beta)
    total = float(beta @ cov @ beta)
    if cov.shape != (n, n) or total <= 0:
        raise ValueError("coefficients/covariance must define a positive-variance linear response")

    def explained(subset: tuple[int, ...]) -> float:
        if not subset:
            return 0.0
        idx = np.asarray(subset, int)
        cy = cov[idx] @ beta
        return float(cy @ np.linalg.pinv(cov[np.ix_(idx, idx)]) @ cy)

    out = np.zeros(n)
    denom = math.factorial(n)
    for permutation in itertools.permutations(range(n)):
        subset: tuple[int, ...] = ()
        value = 0.0
        for i in permutation:
            nxt = (*subset, i)
            new_value = explained(nxt)
            out[i] += new_value - value
            subset, value = nxt, new_value
    return out / denom / total


EQUIPS = (
    ("baseline", None, None),
    ("1c", 1, False),
    ("2c", 2, False),
    ("3c", 3, False),
    ("p1c1", 1, True),
    ("p1c2", 2, True),
)


def equips_scenarios() -> list[dict[str, Any]]:
    out = []
    for name, component, permute in EQUIPS:
        settings: dict[str, Any] = {}
        if component is not None:
            settings = {"sst_options": "UQ", "uq_component": component, "uq_permute": permute,
                        "uq_urlx": 0.1, "uq_delta_b": 1.0}
        out.append({"id": name, "settings": settings, "weight": None, "epistemic": True})
    return out


def epistemic_interval(values: dict[str, float]) -> dict[str, float]:
    missing = [name for name, _, _ in EQUIPS if name not in values]
    if missing:
        raise ValueError(f"EQUiPS interval needs baseline plus all five perturbations; missing {missing}")
    data = np.asarray([values[name] for name, _, _ in EQUIPS], float)
    return {"min": float(data.min()), "max": float(data.max()), "baseline": float(values["baseline"])}
