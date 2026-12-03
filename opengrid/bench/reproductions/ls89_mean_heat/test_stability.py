"""Check the MUR235 blade-heat stability decision on native-format histories."""

import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat.stability import assess_stability, load_history, main


def history(*, count=1501, initial=None, changes=None):
    fields = {"Avg_Massflow": -5.3, "CFx": 1.0, "CFy": 2.0, "HF": 1000.0}
    fields.update(initial or {})
    events = {field: [] for field in fields}
    rows = []
    for index in range(count):
        for field, new_value in (changes or {}).get(index, {}).items():
            relative_change = abs(new_value - fields[field]) / max(abs(new_value), 0.1)
            events[field].append((index, relative_change))
            fields[field] = new_value
        row = {"Time_Iter": 0, "Outer_Iter": 0, "Inner_Iter": index, **fields}
        for field, deltas in events.items():
            window_sum = sum(delta for update, delta in deltas if update > index - 1000)
            row[f"Cauchy[{field}]"] = float(f"{window_sum / 1000:.10g}") if index else 1.0
        rows.append(row)
    return rows


@pytest.mark.parametrize("initial_heat, passes", [(997.51, True), (997.5, True), (997.49, False)])
def test_only_blade_heat_gets_the_inclusive_cumulative_allowance(initial_heat, passes):
    rows = history(initial={"HF": initial_heat}, changes={1100: {"HF": 1000}})
    result = assess_stability(rows)
    assert result["eligible"] is True
    assert result["terminal_passed"] is passes
    assert result["passed"] is passes
    assert result["first_passing_update"] == (1501 if passes else None)
    assert result["terminal_heat_variation_fraction"] == pytest.approx(abs(1000 - initial_heat) / 1000)
    assert result["strict_passed"] is False
    assert result["scope"] == "MUR235 blade-mean heat stability only"


def test_heat_oscillation_counts_even_when_it_returns_to_its_starting_value():
    rows = history(changes={1100: {"HF": 1001.5}, 1101: {"HF": 1000.0}})
    result = assess_stability(rows)
    assert result["terminal_heat_variation_fraction"] > 0.0025
    assert result["passed"] is False


@pytest.mark.parametrize("field", ["Avg_Massflow", "CFx", "CFy", "HF"])
def test_native_stop_requires_all_four_below_its_exclusive_limit(field):
    sign = -1 if field == "Avg_Massflow" else 1
    rows = history(initial={field: sign * 9999}, changes={1100: {field: sign * 10000}})
    assert rows[-1][f"Cauchy[{field}]"] == 1e-7
    result = assess_stability(rows)
    assert result["strict_passed"] is False and result["strict_first_passing_update"] is None
    assert result["terminal_passed"] is True
    assert result["prior_force_rule_terminal_passed"] is (field == "HF")
    assert result["previous_engineering_terminal_passed"] is (field != "Avg_Massflow")


@pytest.mark.parametrize("field", ["Avg_Massflow", "CFx", "CFy"])
@pytest.mark.parametrize("step, passes", [(199.999, True), (200.0, True), (200.001, False)])
def test_engineering_mass_and_each_force_have_their_own_inclusive_limit(field, step, passes):
    rows = history(initial={field: 1_000_000 - step}, changes={1100: {field: 1_000_000}})
    result = assess_stability(rows)
    assert rows[-1][f"Cauchy[{field}]"] == pytest.approx(step / 1e9, rel=1e-9, abs=0)
    assert result["terminal_passed"] is passes
    assert result["prior_force_rule_terminal_passed"] is False
    assert result["previous_engineering_terminal_passed"] is False
    assert result["strict_passed"] is False
    assert result["window_limits"] == {"engineering_mass_cauchy_inclusive": 2e-7,
                                       "engineering_force_cauchy_inclusive": 2e-7,
                                       "engineering_heat_variation_inclusive": 0.0025,
                                       "native_four_field_cauchy_exclusive": 1e-7}


@pytest.mark.parametrize("force_step, heat_step, original, previous",
                         [(99, 2, True, True), (99, 2.1, False, True), (100, 2, False, True),
                          (105, 2.5, False, True), (105.001, 2.5, False, False)])
def test_earlier_engineering_comparisons_keep_their_original_limits(force_step, heat_step, original, previous):
    rows = history(initial={"CFx": 1_000_000 - force_step, "HF": 1000 - heat_step},
                   changes={1100: {"CFx": 1_000_000, "HF": 1000}})
    result = assess_stability(rows)
    assert result["terminal_passed"] is True
    assert result["prior_force_rule_terminal_passed"] is original
    assert result["previous_engineering_terminal_passed"] is previous


@pytest.mark.parametrize("count, intervals, exit_code",
                         [(1503, [[1501, 1501]], 1), (2503, [[1501, 1501], [2503, 2503]], 0)])
def test_cli_rates_last_window_and_preserves_earlier_pass_and_drift(tmp_path, monkeypatch, capsys, count, intervals, exit_code):
    rows = history(count=count, changes={1501: {"HF": 1004.0}, 1502: {"HF": 1000.0}})
    path = tmp_path / "history.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(sys, "argv", ["stability", "--history", str(path), "--sha256", hashlib.sha256(path.read_bytes()).hexdigest()])
    assert main() == exit_code
    result = json.loads(capsys.readouterr().out)
    assert result["passed"] and result["first_passing_update"] == 1501
    assert result["strict_passed"] and result["strict_first_passing_update"] == 1501
    assert result["passing_intervals"] == intervals
    assert result["passing_updates"] == sum(end - start + 1 for start, end in intervals)
    assert result["terminal_passed"] is (exit_code == 0)
    assert result["terminal_heat_change_from_first_fraction"] == 0.0
    assert result["max_post_pass_heat_change_fraction"] == pytest.approx(0.004)


def test_short_steady_history_and_invalid_update_order():
    rows = history(count=65)
    result = assess_stability(rows)
    assert result["eligible"] is False and result["passed"] is False
    for broken in (rows[:5] + rows[6:], [rows[1], rows[0], *rows[2:]]):
        with pytest.raises(ValueError):
            assess_stability(broken)


@pytest.mark.parametrize("field, value", [("HF", math.nan), ("Cauchy[HF]", 0.0)])
def test_nonfinite_heat_and_forged_zero_monitor_are_rejected(field, value):
    rows = history(changes={1100: {"HF": 1020.0}})
    rows[1100][field] = value
    with pytest.raises(ValueError):
        assess_stability(rows)


def test_real_cold_prefix_is_ineligible_and_requires_its_history_hash(tmp_path):
    # First two updates from the #122 cold control, in native monitor order.
    fields = ["Avg_Massflow", "CFx", "CFy", "HF"]
    header = ["Time_Iter", "Outer_Iter", "Inner_Iter", *fields, *(f"Cauchy[{k}]" for k in fields)]
    rows = [
        (0, 0, 0, -2.071992749, 0.7201360325, 0.2139019565, 482650.4007, 1, 1, 1, 1),
        (0, 0, 1, -2.071969943, 1.868293282, 0.7179281083, 440591.6978,
         1.375895922e-06, 0.07681859029, 0.08775707241, 0.01193244876),
    ]
    path = tmp_path / "history.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = load_history(path, digest)
    assert result["history_sha256"] == digest
    assert result["eligible"] is False and result["passed"] is False
    with pytest.raises(ValueError):
        load_history(path, "0" * 64)
