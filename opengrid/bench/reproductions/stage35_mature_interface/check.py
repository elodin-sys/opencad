"""Replay the Stage 35 one-update mass and energy check on the coarse peak restart."""

import argparse
import csv
import hashlib
import io
import json
import math
import runpy
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORIGINAL_SHA256 = "47c95a8ca8e139d811ce4966d03b65ab630bfcfb5fe5290141e54522052489a9"
# Stage 35 design limits, mirrored here for the standard-library-only replay.
RELATIVE_LIMITS = {"mass": 0.002, "energy": 0.002}
MOMENTUM_LIMITS = {"axial": 0.001, "tangential": 0.0012}


def momentum_regression_ceiling(axis, donor_gap):
    """The absolute limit applies unless the donor already exceeds it."""
    limit = MOMENTUM_LIMITS[axis]
    donor_gap = abs(donor_gap)
    if donor_gap <= limit:
        return limit
    # 0.01 percentage point is 0.0001 in the native fraction.
    return float(Decimal(str(donor_gap)).quantize(Decimal("0.0001"), rounding=ROUND_CEILING))


def station_row(raw):
    # Native SU2 pads some quoted column names before the next delimiter.
    reader = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    header = [name.strip() for name in next(reader, [])]
    row = next(reader, [])
    if (not header or len(set(header)) != len(header) or len(row) != len(header)
            or next(reader, None) is not None):
        raise ValueError("Expected one complete native row and distinct column names")
    values = dict(zip(header, row, strict=True))
    if float(values["Outer_Iter"]) != 0:
        raise ValueError("Expected the first update after restart")
    return values


def mass_energy(values):
    def positive(key):
        value = float(values[key])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid station measurement in {key}")
        return value

    # The original SU2 inlet column has a spelling error. Both spellings denote total enthalpy.
    inlet_names = [n for n in ("TotalEntahalpyIn_2[1]", "TotalEnthalpyIn_2[1]") if n in values]
    if len(inlet_names) != 1:
        raise ValueError("Expected one stator inlet total enthalpy column")
    rotor_mass = 36 * positive("MassFlowOut_1[1]")
    stator_mass = 46 * positive("MassFlowIn_2[1]")
    rotor_power = rotor_mass * positive("TotalEnthalpyOut_1[1]")
    stator_power = stator_mass * positive(inlet_names[0])

    def compare(rotor, stator, limit):
        if not all(math.isfinite(value) and value > 0 for value in (rotor, stator)):
            raise ValueError("Invalid full-annulus value")
        gap = rotor - stator
        fraction = abs(gap) / max(rotor, stator)
        return {"rotor": rotor, "stator": stator, "signed_gap": gap, "relative_gap": fraction,
                "within_limit": fraction <= limit}

    return (compare(rotor_mass, stator_mass, RELATIVE_LIMITS["mass"]),
            compare(rotor_power, stator_power, RELATIVE_LIMITS["energy"]))


def balance(raw):
    mass, energy = mass_energy(station_row(raw))
    return {"scope": "Stage 35 coarse peak, first update from restart, station measurements only",
            "relative_limits": RELATIVE_LIMITS, "mass_kg_s": mass, "enthalpy_flow_W": energy,
            "passed": mass["within_limit"] and energy["within_limit"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="The candidate's one-row native run.csv from the same donor.")
    parser.add_argument("--stock-history", type=Path, help="Matched stock run.csv for a directional comparison.")
    parser.add_argument("--comparison", type=Path, help="Independently verified attempt-45-format JSON report.")
    parser.add_argument("--comparison-sha256", help="Externally recorded SHA-256 of the independent report.")
    args = parser.parse_args()
    paired = any(value is not None for value in (args.stock_history, args.comparison, args.comparison_sha256))
    try:
        if paired and not all((args.history, args.stock_history, args.comparison, args.comparison_sha256)):
            raise ValueError("Supply both station histories, the independent report and its external SHA-256")
        raw = (args.history or HERE / "original.csv").read_bytes()
        if args.history is None and hashlib.sha256(raw).hexdigest() != ORIGINAL_SHA256:
            raise ValueError("Original solver row has changed")
        result = balance(raw)
        if paired:
            stock = args.stock_history.read_bytes()
            compare = runpy.run_path(str(HERE / "matched_thermal.py"))["compare"]
            result = compare(args.comparison.read_bytes(), args.comparison_sha256, stock, raw, balance(stock), result)
    except (OSError, UnicodeError, csv.Error, KeyError, ValueError, TypeError, ArithmeticError) as exc:
        error = {"assessed": False, "reason": str(exc)}
        if paired:
            error["status"] = "input_error"
        print(json.dumps(error))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
