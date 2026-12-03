"""Screen initial signed blade heat per metre of span for public MUR235 warm starts."""

import argparse
import hashlib
import json
import math
from collections.abc import Mapping, Set
from numbers import Real
from pathlib import Path


PILOT_HEAT_LIMIT = 0.05
EQUIVALENT_HEAT_LIMIT = 0.01


def _positive_heat(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("expected a positive finite heat in W/m")
    try:
        heat = float(value)
    except OverflowError as exc:
        raise ValueError("heat is outside the representable range") from exc
    if not math.isfinite(heat) or heat <= 0:
        raise ValueError("expected a positive finite heat in W/m")
    return heat


def assess_initial_heat(donor_W_m, candidate_bounds_W_m):
    """Compare both ends of a candidate heat interval to measured donor heat in W/m."""
    donor = _positive_heat(donor_W_m)
    if isinstance(candidate_bounds_W_m, (str, bytes, bytearray, Mapping, Set)):
        raise ValueError("expected two ordered candidate heat bounds in W/m")
    try:
        low, high = candidate_bounds_W_m
    except (TypeError, ValueError) as exc:
        raise ValueError("expected two ordered candidate heat bounds in W/m") from exc
    low, high = _positive_heat(low), _positive_heat(high)
    if low > high:
        raise ValueError("candidate heat bounds are reversed")
    worst = max(abs(low - donor), abs(high - donor)) / donor
    if not math.isfinite(worst):
        raise ValueError("fractional heat difference is outside the representable range")

    def within(limit):
        # Compare in W/m, so an inclusive boundary is rounded only in the input units.
        allowance = donor * limit
        return low >= donor - allowance and high <= donor + allowance

    return {"donor_W_m": donor, "candidate_bounds_W_m": [low, high],
            "worst_fractional_error": worst, "pilot_heat_passed": within(PILOT_HEAT_LIMIT),
            "equivalent_heat_passed": within(EQUIVALENT_HEAT_LIMIT)}


def _read_pinned(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest.lower():
        raise ValueError(f"SHA-256 mismatch for {path}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return data


def _report_operands(report, donor_report):
    if "mapped_measurements" in report:  # #112 has reconstructed donor heat only.
        if donor_report is None:
            raise ValueError("the stock mapping needs the separately pinned native donor report")
        source = donor_report["source_sha256"]
        level = "sim/cascadeRans/level-0.64/"
        if (source[level + "mesh.su2"] != report["inputs"]["source_mesh_sha256"]
                or source[level + "MUR235/restart.dat"] != report["inputs"]["donor_restart_sha256"]
                or donor_report["units"] != "per metre of span"):
            raise ValueError("native MUR235 donor mesh, restart or units differ")
        donor = donor_report["cases"]["MUR235"]["0.64"]["wall"]["signed_native_W_m"]
        measurements = report["mapped_measurements"]
    else:
        if donor_report is not None:
            raise ValueError("this report already contains its measured donor heat")
        if "thermodynamics_and_ports" in report:  # #114
            donor = report["source_native_heat_W_m"]
            measurements = report["thermodynamics_and_ports"]
        else:  # #116
            donor = report["donor_native_signed_heat_W_m"]
            measurements = report["candidate_full_measurement"]
    return donor, measurements["wall"]["conductivity_bounded_wall_W_m"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--sha256", "--report-sha256", required=True)
    parser.add_argument("--donor-report", type=Path, help="native whole-passage donor report for #112")
    parser.add_argument("--donor-sha256")
    args = parser.parse_args()
    if (args.donor_report is None) != (args.donor_sha256 is None):
        parser.error("--donor-report and --donor-sha256 must be supplied together")
    try:
        report = _read_pinned(args.report, args.sha256)
        donor_report = _read_pinned(args.donor_report, args.donor_sha256) if args.donor_report else None
        result = assess_initial_heat(*_report_operands(report, donor_report))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    result.update(scope="MUR235 heat-screen-only", report_sha256=args.sha256.lower())
    if donor_report is not None:
        result["donor_report_sha256"] = args.donor_sha256.lower()
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["pilot_heat_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
