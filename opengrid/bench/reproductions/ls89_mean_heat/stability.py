"""Assess the final MUR235 blade-mean heat window from a completed native SU2 history."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import zlib
from collections import deque
from collections.abc import Mapping
from numbers import Real
from pathlib import Path


WINDOW = 1000
START_INDEX = 1500
NATIVE_LIMIT = 1e-7
MASS_FORCE_LIMIT = 2e-7
HEAT_VARIATION_LIMIT = 0.0025
PRIOR_FORCE_RULE_HEAT_LIMIT = 0.002
PREVIOUS_FORCE_LIMIT = 1.05e-7
PREVIOUS_HEAT_LIMIT = 0.0025
SIGNALS = ("Avg_Massflow", "CFx", "CFy", "HF")
MONITORS = tuple(f"Cauchy[{signal}]" for signal in SIGNALS)
INDICES = ("Time_Iter", "Outer_Iter", "Inner_Iter")
REQUIRED = INDICES + SIGNALS + MONITORS


def _number(row, key):
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (Real, str)):
        raise ValueError(f"missing or invalid {key}")
    try:
        value = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"invalid {key}") from exc
    if not math.isfinite(value):
        raise ValueError(f"nonfinite {key}")
    return value


def assess_stability(rows):
    """Assess observed windows, with one-based updates and fractional changes.

    ``passed`` records whether any completed window passed. ``terminal_passed``
    rates the last window and determines the standalone checker's exit.
    These retrospective measurements place no bound on future heat drift.
    The maximum drift follows the heat from its first pass to the end.
    """
    try:
        rows = iter(rows)
    except TypeError as exc:
        raise ValueError("expected native history rows") from exc
    previous = None
    windows = [deque(maxlen=WINDOW) for _ in SIGNALS]
    first = strict_first = first_heat = first_variation = max_drift = heat_variation = None
    terminal_passed = prior_force_rule_terminal_passed = previous_engineering_terminal_passed = False
    passing_updates = 0
    passing_intervals = []
    count = 0
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError("expected a native history row mapping")
        time, outer, inner = (_number(row, key) for key in INDICES)
        if not (time.is_integer() and outer.is_integer() and min(time, outer) >= 0 and inner == index):
            raise ValueError(f"invalid iteration sequence at update {index + 1}")
        if index == 0:
            fixed_indices = (time, outer)
        if (time, outer) != fixed_indices:
            raise ValueError("time or outer iteration changed within the steady history")

        current = tuple(_number(row, key) for key in SIGNALS)
        monitor = tuple(_number(row, key) for key in MONITORS)
        if current[-1] <= 0 or min(monitor) < 0:
            raise ValueError("expected positive blade heat and nonnegative Cauchy monitors")
        if "Avg_Massflow(outlet)" in row and _number(row, "Avg_Massflow(outlet)") != current[0]:
            raise ValueError("surface mass flow differs from the single outlet marker")

        if previous is not None:
            for signal, new, old, reported, window in zip(SIGNALS, current, previous, monitor, windows):
                change = abs(new - old) / max(abs(new), 0.1)
                if not math.isfinite(change) or (new != old and reported == 0):
                    raise ValueError(f"invalid {signal} Cauchy value at update {index + 1}")
                window.append(change)
                if index >= WINDOW:
                    total = math.fsum(window)
                    # SU2 prints ten significant digits but computes Cauchy on the original values.
                    if ((reported == 0 and total > 0)
                            or not math.isclose(reported, total / WINDOW, rel_tol=2e-8, abs_tol=2e-9)):
                        raise ValueError(f"{signal} Cauchy disagrees with the native history at update {index + 1}")
                    if signal == "HF":
                        heat_variation = total
        previous = current
        count = index + 1
        if index < START_INDEX:
            continue
        force_cauchy = max(monitor[1:3])
        terminal_passed = max(monitor[:3]) <= MASS_FORCE_LIMIT and heat_variation <= HEAT_VARIATION_LIMIT
        prior_force_rule_terminal_passed = max(monitor[:3]) < NATIVE_LIMIT and heat_variation <= PRIOR_FORCE_RULE_HEAT_LIMIT
        previous_engineering_terminal_passed = (monitor[0] < NATIVE_LIMIT and force_cauchy <= PREVIOUS_FORCE_LIMIT
                                                and heat_variation <= PREVIOUS_HEAT_LIMIT)
        if strict_first is None and all(value < NATIVE_LIMIT for value in monitor):
            strict_first = count
        if terminal_passed:
            passing_updates += 1
            if passing_intervals and passing_intervals[-1][1] == count - 1:
                passing_intervals[-1][1] = count
            else:
                passing_intervals.append([count, count])
            if first is None:
                first, first_heat, max_drift = count, current[-1], 0.0
                first_variation = heat_variation
        if first is not None:
            max_drift = max(max_drift, abs(current[-1] - first_heat) / first_heat)

    if previous is None:
        raise ValueError("empty native history")
    end_heat = previous[-1]
    drift = (end_heat - first_heat) / first_heat if first is not None else None
    return {"scope": "MUR235 blade-mean heat stability only", "rows": count,
            "eligible": count > START_INDEX, "passed": first is not None, "first_passing_update": first,
            "passing_updates": passing_updates, "passing_intervals": passing_intervals, "terminal_passed": terminal_passed,
            "prior_force_rule_terminal_passed": prior_force_rule_terminal_passed,
            "previous_engineering_terminal_passed": previous_engineering_terminal_passed,
            "window_limits": {"engineering_mass_cauchy_inclusive": MASS_FORCE_LIMIT,
                              "engineering_force_cauchy_inclusive": MASS_FORCE_LIMIT,
                              "engineering_heat_variation_inclusive": HEAT_VARIATION_LIMIT,
                              "native_four_field_cauchy_exclusive": NATIVE_LIMIT},
            "prior_force_rule_limits": {"mass_and_force_cauchy_exclusive": NATIVE_LIMIT,
                                        "heat_variation_inclusive": PRIOR_FORCE_RULE_HEAT_LIMIT},
            "previous_engineering_limits": {"mass_cauchy_exclusive": NATIVE_LIMIT,
                                            "force_cauchy_inclusive": PREVIOUS_FORCE_LIMIT,
                                            "heat_variation_inclusive": PREVIOUS_HEAT_LIMIT},
            "first_heat_W_m": first_heat, "terminal_heat_W_m": end_heat,
            "first_heat_variation_fraction": first_variation,
            "terminal_heat_variation_fraction": heat_variation,
            "terminal_heat_change_from_first_fraction": drift,
            "terminal_heat_change_from_first_percent": 100 * drift if drift is not None else None,
            "max_post_pass_heat_change_fraction": max_drift,
            "strict_passed": strict_first is not None, "strict_first_passing_update": strict_first}


def load_history(path, sha256):
    """Verify SHA-256 of the uncompressed native CSV bytes, for both plain and .gz files."""
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == ".gz":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError, zlib.error) as exc:
            raise ValueError("invalid gzip history") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if not isinstance(sha256, str) or digest != sha256.lower():
        raise ValueError("native CSV SHA-256 mismatch")
    # SU2 pads the closing quotes of its header fields with spaces before each comma.
    reader = csv.reader(io.StringIO(raw.decode(), newline=""), skipinitialspace=True)
    header = [column.strip() for column in next(reader, [])]
    if len(header) != len(set(header)) or not set(REQUIRED).issubset(header):
        raise ValueError("missing or duplicate native monitor columns")
    result = assess_stability(dict(zip(header, row, strict=True)) for row in reader)
    result["history_sha256"] = digest
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, required=True, help="native CSV or CSV.gz")
    parser.add_argument("--sha256", required=True, help="SHA-256 of the uncompressed native CSV bytes")
    args = parser.parse_args()
    try:
        result = load_history(args.history, args.sha256)
    except (OSError, OverflowError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["terminal_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
