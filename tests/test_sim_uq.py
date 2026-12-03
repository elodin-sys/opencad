"""Formal CFD uncertainty and branch semantics."""

import math

import numpy as np
import pytest

from opencad.sim import uq

PRIORS = "cfd/cfd-priors.yaml"


def _prior():
    return uq.load_prior(PRIORS, "rotor-37", "hub_leakage")


def _records(x, y, output="eta"):
    prior = _prior()
    return [
        uq.RunRecord(
            id=str(i),
            inputs={variable.name: float(value) for variable, value in zip(prior.variables, row)},
            outputs={output: float(value_out)},
            classification=uq.RunClass.STABLE,
        )
        for i, (row, value_out) in enumerate(zip(x, y))
    ]


def _endpoint_pairs(output="eta", ranges=(0.12, 0.06, 0.03)):
    prior = _prior()
    centres = {variable.name: sum(variable.bounds) / 2 for variable in prior.variables}
    pairs = {}
    for index, (variable, output_range) in enumerate(zip(prior.variables, ranges, strict=True)):
        arms = []
        for side, bound, value in (
            ("low", variable.bounds[0], 1.0 - output_range / 2),
            ("high", variable.bounds[1], 1.0 + output_range / 2),
        ):
            arms.append(
                uq.RunRecord(
                    id=f"{variable.name}-{side}",
                    inputs={**centres, variable.name: bound},
                    outputs={output: value},
                    classification=uq.RunClass.STABLE,
                    provenance={"solve_key": f"solve-{index}-{side}", "endpoint": side},
                )
            )
        pairs[variable.name] = tuple(arms)
    return pairs


def test_prior_registry_is_source_bound_and_never_contains_truth_residuals():
    prior = _prior()
    assert len(prior.registry_hash) == 64
    assert prior.salib_problem()["bounds"] == [[0.001, 0.00333], [600.0, 1200.0], [25.0, 90.0]]
    assert "may not" in prior.policy.lower() and "truth-case residual" in prior.policy.lower()


def test_morris_design_and_indices_rank_the_dominant_input():
    prior = _prior()
    design = uq.morris_design(prior, 8, seed=4)
    lo, hi = np.asarray(prior.salib_problem()["bounds"]).T
    assert design.shape[1] == 3 and np.all(design >= lo) and np.all(design <= hi)
    scaled = (design - lo) / (hi - lo)
    values = 10 * scaled[:, 0] + scaled[:, 1] + 0.1 * scaled[:, 2]
    indices = uq.morris_indices(prior, design, values, seed=4)
    assert indices["mass_fraction_of_choke"]["mu_star"] > indices["whirl_angular_velocity"]["mu_star"]
    assert indices["whirl_angular_velocity"]["mu_star"] > indices["meridional_angle_from_downstream_axis"]["mu_star"]


def test_stability_classifier_separates_physics_execution_failure_and_censoring():
    stable = np.r_[np.linspace(1.0, 1.01, 80), np.full(40, 1.01)]
    periodic = 1.0 + 0.01 * np.sin(np.linspace(0, 16 * np.pi, 120))
    unstable = 1.0 + np.linspace(0, 0.2, 120) * np.sin(np.linspace(0, 12 * np.pi, 120))
    stalled = np.r_[np.ones(80), np.linspace(1.0, 0.5, 40)]
    assert uq.classify_history(stable)[0] == uq.RunClass.STABLE
    assert uq.classify_history(periodic)[0] == uq.RunClass.PERIODIC
    assert uq.classify_history(unstable)[0] == uq.RunClass.UNSTABLE
    assert uq.classify_history(stalled)[0] == uq.RunClass.STALLED
    assert uq.classify_history(stable, exit_code=137)[0] == uq.RunClass.NUMERICAL_FAILURE


def test_branch_specific_gp_and_pce_fit_smooth_stable_data():
    prior = _prior()
    rng = np.random.default_rng(8)
    bounds = np.asarray(prior.salib_problem()["bounds"], float)
    x = rng.uniform(bounds[:, 0], bounds[:, 1], (30, 3))
    z = (x - bounds[:, 0]) / (bounds[:, 1] - bounds[:, 0])
    y = 0.84 + 0.02 * z[:, 0] - 0.01 * z[:, 1] + 0.005 * z[:, 2]
    records = _records(x, y)
    gp = uq.fit_gp(records[:12], prior, "eta")
    assert gp.loo_nrmse < 0.1
    assert gp(x[12]) == pytest.approx(y[12], abs=0.01)
    pce = uq.fit_pce(records, prior, "eta")
    assert pce.loo_nrmse < 0.01 and pce(x[12]) == pytest.approx(y[12], abs=1e-5)
    sobol = uq.pce_sobol(pce, prior)
    assert sobol["mass_fraction_of_choke"]["first"] > sobol["whirl_angular_velocity"]["first"]
    bad = [*records, uq.RunRecord(id="stall", inputs=records[0].inputs, classification=uq.RunClass.STALLED)]
    with pytest.raises(ValueError, match="smooth stable"):
        uq.fit_pce(bad, prior, "eta")


def test_linear_shapley_handles_dependent_inputs_and_sums_to_one():
    effects = uq.shapley_linear(np.array([2.0, 1.0]), np.array([[1.0, 0.6], [0.6, 1.0]]))
    assert effects.sum() == pytest.approx(1.0)
    independent = uq.shapley_linear(np.array([2.0, 1.0]), np.eye(2))
    assert independent == pytest.approx([0.8, 0.2])


def test_equips_is_six_unweighted_epistemic_scenarios_not_a_probability():
    scenarios = uq.equips_scenarios()
    assert [row["id"] for row in scenarios] == ["baseline", "1c", "2c", "3c", "p1c1", "p1c2"]
    assert all(row["weight"] is None and row["epistemic"] for row in scenarios)
    assert scenarios[1]["settings"]["sst_options"] == "UQ"
    interval = uq.epistemic_interval({row["id"]: float(i) for i, row in enumerate(scenarios)})
    assert interval == {"min": 0.0, "max": 5.0, "baseline": 0.0}
    with pytest.raises(ValueError, match="all five"):
        uq.epistemic_interval({"baseline": 1.0})


def test_uniform_endpoint_pairs_attach_input_uncertainty_and_source_provenance():
    prior = _prior()
    pairs = _endpoint_pairs()
    predictions = {"eta": {"status": "ok", "value": 0.86, "unit": "-", "u_numerical": 0.004}}
    attached = uq.attach_paired_input_uncertainty(predictions, prior, pairs)
    expected_contributions = {
        variable.name: output_range / math.sqrt(12)
        for variable, output_range in zip(prior.variables, (0.12, 0.06, 0.03), strict=True)
    }
    expected = math.sqrt(sum(value * value for value in expected_contributions.values()))
    eta = attached["eta"]
    assert eta["value"] == 0.86 and eta["u_numerical"] == 0.004
    assert eta["u_input"] == pytest.approx(expected)
    assert eta["u_input_contributions"] == pytest.approx(expected_contributions)
    assert eta["input_uncertainty_method"] == uq.PAIR_UNCERTAINTY_METHOD
    assert eta["input_uncertainty_prior"] == {
        "case": "rotor-37",
        "group": "hub_leakage",
        "registry_hash": prior.registry_hash,
        "source": prior.source,
    }
    mass = eta["input_uncertainty_contributions"]["mass_fraction_of_choke"]
    assert mass["output_range"] == pytest.approx(0.12)
    assert mass["u_input"] == pytest.approx(0.12 / math.sqrt(12))
    assert [endpoint["input"] for endpoint in mass["endpoints"]] == list(prior.variables[0].bounds)
    assert mass["endpoints"][0]["provenance"]["solve_key"] == "solve-0-low"
    assert predictions["eta"].get("u_input") is None  # attachment does not mutate the nominal result


@pytest.mark.parametrize("classification", [uq.RunClass.NUMERICAL_FAILURE, uq.RunClass.CENSORED, uq.RunClass.MISSING])
def test_failed_censored_and_missing_pair_arms_leave_u_input_unavailable_without_using_incidental_outputs(classification):
    prior = _prior()
    pairs = _endpoint_pairs()
    name = prior.variables[0].name
    low, high = pairs[name]
    pairs[name] = (
        low,
        high.model_copy(update={"classification": classification, "reason": "arm did not qualify", "outputs": {"eta": 999.0}}),
    )
    eta = uq.attach_paired_input_uncertainty({"eta": {"status": "ok", "value": 0.86, "unit": "-"}}, prior, pairs)["eta"]
    assert eta["u_input"] is None
    assert eta["u_input_contributions"][name] is None
    assert classification.value in " ".join(eta["input_uncertainty_errors"])
    assert eta["input_uncertainty_contributions"][name]["status"] == "unavailable"
    assert "endpoints" not in eta["input_uncertainty_contributions"][name]


def test_absent_pairs_or_endpoint_outputs_report_reasons_instead_of_fabricating_zero():
    prior = _prior()
    missing_pair = _endpoint_pairs()
    absent = prior.variables[-1].name
    del missing_pair[absent]
    eta = uq.attach_paired_input_uncertainty(
        {"eta": {"status": "ok", "value": 0.86, "unit": "-"}}, prior, missing_pair
    )["eta"]
    assert eta["u_input"] is None and eta["u_input_contributions"][absent] is None
    assert any("exactly two endpoint arms" in reason for reason in eta["input_uncertainty_errors"])

    missing_output = _endpoint_pairs()
    name = prior.variables[1].name
    low, high = missing_output[name]
    missing_output[name] = (low, high.model_copy(update={"outputs": {}}))
    eta = uq.attach_paired_input_uncertainty(
        {"eta": {"status": "ok", "value": 0.86, "unit": "-"}}, prior, missing_output
    )["eta"]
    assert eta["u_input"] is None and eta["u_input_contributions"][name] is None
    assert "endpoint output" in eta["input_uncertainty_contributions"][name]["reason"]
    assert all("output" not in endpoint for endpoint in eta["input_uncertainty_contributions"][name]["endpoints"])


def test_unavailable_nominal_prediction_stays_valueless_and_pair_misuse_is_explained():
    prior = _prior()
    attached = uq.attach_paired_input_uncertainty(
        {"eta": {"status": "unavailable", "unit": "-", "reason": "mesh did not settle"}},
        prior,
        _endpoint_pairs(),
    )["eta"]
    assert "value" not in attached and attached["status"] == "unavailable" and attached["u_input"] is None
    assert attached["input_uncertainty_errors"][-1] == "eta: nominal prediction is unavailable"

    pairs = _endpoint_pairs()
    name, other = prior.variables[0].name, prior.variables[1].name
    low, high = pairs[name]
    changed_inputs = {**high.inputs, other: high.inputs[other] + 1.0}
    pairs[name] = (low, high.model_copy(update={"inputs": changed_inputs}))
    eta = uq.paired_uniform_input_uncertainty(prior, pairs, ["eta"])["eta"]
    assert eta["u_input"] is None
    assert any(f"{other} changes across the pair" in reason for reason in eta["input_uncertainty_errors"])
