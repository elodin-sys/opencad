"""Optional MUR43 downstream range check with the published pressure-instrument accuracy."""

import argparse
import json
import math
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPRO = HERE.parent
PUBLIC = runpy.run_path(str(REPRO / "public_cases.py"))
PAPER_SHA = "0c6b349a659350b8e6abf0110af30f2e5a9bc92a2215f8d3c84bbc4625e5c605"
PRESSURE_ERROR = 0.005


def marginal_range(packet, experiment):
    """Allow each observation the complete symbol and separate static and total pressure errors."""
    graphic = PUBLIC["ls89"](packet, experiment)
    centers = experiment["mach"]
    radii = experiment["graphical_mach_radius"]
    positions = experiment["pitch_positions"]
    if (experiment["paper_sha256"] != PAPER_SHA or len(positions) != 24
            or any(not math.isfinite(x) for x in positions)
            or any(b <= a for a, b in zip(positions, positions[1:]))):
        raise ValueError("Unknown MUR43 figure or invalid tap positions")

    expansion = (1 + PRESSURE_ERROR) / (1 - PRESSURE_ERROR)
    intervals = []
    for mach, radius in zip(centers, radii, strict=True):
        if not (math.isfinite(mach) and math.isfinite(radius) and 0 <= radius < mach):
            raise ValueError("Invalid MUR43 Mach reading or symbol radius")
        # In static/total pressure space the interval expands by the two
        # readings' opposite allowed errors. Mach decreases with that ratio.
        lower = (1 + .2 * (mach + radius) ** 2) ** -3.5 / expansion
        upper = min(1.0, (1 + .2 * (mach - radius) ** 2) ** -3.5 * expansion)
        intervals.append((lower, upper))

    def mach_from_ratio(ratio):
        return math.sqrt(5 * math.expm1((-2 / 7) * math.log(ratio)))

    levels = {}
    for row in packet["levels"]:
        level = row["level"]
        pressures = row["static_pressure_pa"]
        lo = min(pressures) / PUBLIC["INLET_TOTAL_PRESSURE_PA"]
        hi = max(pressures) / PUBLIC["INLET_TOTAL_PRESSURE_PA"]
        below, above = [], []
        largest_gap = 0.0
        for i, (low, high) in enumerate(intervals):
            if low > hi:
                below.append(i + 1)
                largest_gap = max(largest_gap, mach_from_ratio(hi) - mach_from_ratio(low))
            if high < lo:
                above.append(i + 1)
                largest_gap = max(largest_gap, mach_from_ratio(high) - mach_from_ratio(lo))
        levels[level] = {
            "cells": row["cells"],
            "graphic_only_outside": graphic["levels"][level]["measurements_outside"],
            "instrument_outside": len(below) + len(above),
            "below_Mach_range_taps": below,
            "above_Mach_range_taps": above,
            "largest_remaining_Mach_gap": largest_gap,
        }
    return {
        "levels": levels,
        "historic_graphic_range_passed": graphic["screen_passed"],
        "necessary_instrument_range_passed": all(row["instrument_outside"] == 0 for row in levels.values()),
        "individual_pressure_fraction": PRESSURE_ERROR,
        "experiment_figure_sha256": PAPER_SHA,
        "official_score_assessed": False,
        "campaign_admission_assessed": False,
    }


def candidate_packet(release_sha, role):
    # This path uses only the selected role's already-collected native records.
    # A genuine graphic-only failure is still valid evidence for this distinct test.
    sys.path.insert(0, str(REPRO))
    import campaign_qualification as gate

    release_path, return_path, return_sha, _ = gate.authority(release_sha)
    release = gate.json_record(release_path, release_sha)
    handback = gate.json_record(return_path, return_sha)
    if (release["schema"] != "opengrid.campaign-short-release/1"
            or handback["schema"] != "opengrid.campaign-short-return/1"
            or handback["release_sha256"] != release_sha):
        raise ValueError("Unrecognized or crossed campaign records")
    machine = release["machines"]["ls-89"]
    plan = machine["controls"]["outlet-station"][role]
    observed = handback["machines"]["ls-89"]["outlet-station"][role]
    if plan["reader"] != "outlet-station":
        raise ValueError("The selected role must supply the MUR43 outlet station")
    graphic_status, _ = gate.verify_role(
        return_path.parent, "ls-89", plan, observed, machine["production"]["components"]
    )
    name = observed["inputs"]["measurements"]
    packet = gate.json_record(return_path.parent / name, observed["files"][name])
    native_sources = {}
    for level, origin in observed["origins"].items():
        native_sources[level] = {
            "native_source_sha256": observed["files"][origin["native_source"]],
            "reduced_station_sha256": observed["files"][origin["native_output"]],
            "issue_sha256": origin["issue"]["sha256"],
            "return_sha256": origin["return"]["sha256"],
        }
    if len({n["native_source_sha256"] for n in native_sources.values()}) != 3:
        raise ValueError("Expected a distinct native source for each mesh")
    return packet, {
        "kind": "coordinator-collected native stations",
        "role": role,
        "campaign_release_sha256": release_sha,
        "independent_return_sha256": return_sha,
        "candidate_measurements_sha256": observed["files"][name],
        "sources": native_sources,
        "verified_historic_graphic_status": graphic_status,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign-release", help="SHA-256 from the coordinator's enrolled release")
    parser.add_argument("--role", choices=("repair", "healthy"))
    args = parser.parse_args(argv)
    if bool(args.campaign_release) != bool(args.role):
        parser.error("--campaign-release and --role must be used together")
    try:
        data = PUBLIC["original_samples"]()
        if args.campaign_release:
            packet, source = candidate_packet(args.campaign_release, args.role)
        else:
            packet = data["ls-89"]
            source = {"kind": "original public reduction", "public_samples_sha256": PUBLIC["SAMPLES_SHA256"]}
        result = marginal_range(packet, data["MUR43_experiment"])
        if args.campaign_release and (
                (source["verified_historic_graphic_status"] == "passed") != result["historic_graphic_range_passed"]):
            raise ValueError("Reopened candidate differs from its independently verified graphic result")
        result["source"] = source
        code = int(not result["necessary_instrument_range_passed"])
    except (AttributeError, ImportError, KeyError, IndexError, OSError, EOFError, ValueError, TypeError, OverflowError) as exc:
        code, result = 2, {"unavailable": str(exc)}
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
