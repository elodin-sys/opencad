"""Replay SU2's first gas update at four Stage 35 blade points against two measured settings."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
OPERANDS_SHA = "aa6158ef8406a10b39517b66d0e1e764840c4ebe002bdac1df9ab9cfac13b3e0"
STOCK_HISTORY_SHA = "e07ce7e26e54eb5333a6a1824e04fc043936b274cc70a26f258d2aca5aaf7afa"
HALF_HISTORY_SHA = "fda4290149dd4566a216ae643954b8a4aecae7702574acde3de4a40bedb0a211"
CV = 287.058 / 0.4


def checked(raw, digest):
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Saved Stage 35 input differs from the enrolled return")
    return raw


def first_row(raw):
    data = csv.DictReader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    return {key.strip(): float(value) for key, value in next(data).items()}


def update(site, cap):
    """Limit density and total-energy increments on the working state, then advance the old state."""
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError("The fractional gas-update cap must be positive and finite")
    alpha = 1.0
    for index in (0, 4):
        fraction = abs(site["direction"][index]) / (abs(site["working"][index]) + 1e-16)
        if fraction > cap:
            alpha = min(alpha, cap / fraction)
    if alpha < 1e-10:
        alpha = 0.0
    state = [base + alpha * dx for base, dx in zip(site["old"], site["direction"], strict=True)]
    rho = state[0]
    if rho <= 0:
        raise ValueError("The proposed increment produced nonpositive density")
    kinetic = sum((momentum / rho) ** 2 for momentum in state[1:4]) / 2
    return alpha, state, (state[4] / rho - kinetic) / CV


def replay(cap=None):
    fixture = json.loads(checked((HERE / "first-gas-update.json").read_bytes(), OPERANDS_SHA))
    with ZipFile(HERE / "warm21-native.zip") as archive:
        original = first_row(checked(archive.read("history_0.csv"), STOCK_HISTORY_SHA))
    half = first_row(checked((HERE / "half-cap-u201/history_0.csv").read_bytes(), HALF_HISTORY_SHA))
    result = {"updated_from": 201, "update": 202, "native_return_sha256": fixture["native_return_sha256"],
              "instrumented_exit": fixture["native_exit"], "instrumented_stage_history_rows": 0,
              "new_solver_updates": 0, "sites": {}}
    for name, site in fixture["sites"].items():
        observations = []
        for fraction, history in ((0.20, original), (0.10, half)):
            alpha, state, temperature = update(site, fraction)
            if fraction == 0.20 and (
                not math.isclose(alpha, site["relaxation"], rel_tol=1e-12)
                or any(not math.isclose(a, b, rel_tol=1e-13, abs_tol=1e-10)
                       for a, b in zip(state, site["accepted"], strict=True))
            ):
                raise ValueError(f"Stock conservative update differs at {name}")
            measured = history[name + "_T"]
            if abs(temperature - measured) > 5e-6:
                raise ValueError(f"Temperature differs from measured U202 at {name} for cap {fraction:g}")
            observations.append({"cap": fraction, "relaxation": alpha, "predicted_K_at_zero_k": temperature,
                                 "independent_measured_K": measured})
        row = {"global_point": site["global_point"], "observations": observations}
        if cap is not None:
            alpha, _, temperature = update(site, cap)
            row["frozen_step_estimate"] = {"cap": cap, "relaxation": alpha, "temperature_K_at_zero_k": temperature}
        result["sites"][name] = row
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cap", type=float, help="Also estimate U202 for a positive fractional cap from the same saved gas direction.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = replay(args.cap)
    except (OSError, ValueError, BadZipFile, KeyError, StopIteration, csv.Error) as error:
        print(f"First-update replay failed: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print("Stage 35 fine grid, U201 to U202. Both measured settings reproduced.")
        print("Point      measured 20% (K)   measured 10% (K)" + ("   frozen estimate (K)" if args.cap is not None else ""))
        for name, row in result["sites"].items():
            stock, half = row["observations"]
            line = f"{name:8} {stock['independent_measured_K']:17.4f} {half['independent_measured_K']:17.4f}"
            if args.cap is not None:
                line += f" {row['frozen_step_estimate']['temperature_K_at_zero_k']:21.4f}"
            print(line)
        print("The instrumented solver exited 137 after the gas update. Stage history rows returned: 0.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
