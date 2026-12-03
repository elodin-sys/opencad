"""Run one observed public failure per machine with standard Python."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import runpy
import time
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLES = HERE / "public-flow-samples.json.gz"
SAMPLES_SHA256 = "213b1cadb35d01152b88a80f3ccab210e5369e88d8960aef8aec6eff38ebc10a"
CASES = ("stage-35", "rotor-37", "ls-89")
LEVELS = ("1", "0.8", "0.64")
MESH_TOLERANCE = 0.05
INLET_TOTAL_PRESSURE_PA = 143500


def original_samples():
    data = gzip.decompress(SAMPLES.read_bytes())
    if hashlib.sha256(data).hexdigest() != SAMPLES_SHA256:
        raise ValueError("Original public samples failed their identity check.")
    return json.loads(data)


def positive(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError("Expected a finite positive physical value.")
    return value


def ladder(packet, case, condition):
    if packet["case"] != case or packet["condition"] != condition:
        raise ValueError("The case or operating condition differs from the requested screen.")
    levels = packet["levels"]
    if tuple(row["level"] for row in levels) != LEVELS:
        raise ValueError("Expected the complete coarse, middle and fine ladder in order.")
    cells = [positive(row["cells"]) for row in levels]
    if any(type(n) is not int for n in cells) or not cells[0] < cells[1] < cells[2]:
        raise ValueError("Each level must refine the mesh.")
    return levels


def configured_peak_spread():
    """Read the Rotor 37 peak setting used by an ordinary OpenCAD mesh study."""
    from opencad.contract import load_assembly

    design = HERE.parents[2] / "designs/rotor-37/assembly.yaml"
    study, = [s for s in load_assembly(design).simulations if s.id == "rotorRans"]
    default = float(study.settings.get("refinement_tolerance", MESH_TOLERANCE)) / 10
    return positive(float(study.settings.get("mesh_spread_limit_pressureRatioPeak", default)))


def rotor37(packet, tight_range=MESH_TOLERANCE / 10):
    """The production study's specific growing/oscillating change outside the tight range."""
    levels = ladder(packet, "rotor-37", "peak")
    ratios = [positive(row["outlet_total_pressure_pa"]) / positive(row["inlet_total_pressure_pa"]) for row in levels]
    if not all(math.isfinite(r) and r > 0 for r in ratios):
        raise ValueError("Total-pressure ratios must be finite and positive.")
    first, last = ratios[1] - ratios[0], ratios[2] - ratios[1]
    relative_span = (max(ratios) - min(ratios)) / ratios[2]
    if not math.isfinite(relative_span):
        raise ValueError("Invalid range of pressure ratios.")
    if abs(last) <= 1e-12 * ratios[2]:
        trend = "converged"
    elif first and last / first < 0:
        trend = "oscillatory"
    elif first and 0 < last / first < 1:
        trend = "shrinking"
    else:
        trend = "divergent"
    failed = trend in {"divergent", "oscillatory"} and relative_span >= tight_range
    return {
        "screen": "Peak pressure ratio changes across three meshes",
        "ratios": ratios,
        "successive_changes": [first, last],
        "relative_span": relative_span,
        "tight_range": tight_range,
        "trend": trend,
        "screen_passed": not failed,
    }


def ls89(packet, experiment):
    levels = ladder(packet, "ls-89", "MUR43")
    measured = list(zip(experiment["mach"], experiment["graphical_mach_radius"], strict=True))
    if len(measured) != 24:
        raise ValueError("The original public downstream panel must have 24 measurements.")
    results = {}
    for row in levels:
        positions, pressure = row["position_in_pitch"], row["static_pressure_pa"]
        if (
            len(positions) < 2
            or len(positions) != len(pressure)
            or not all(type(x) in (float, int) and math.isfinite(x) for x in positions)
            or abs(positions[0]) > 1e-8
            or abs(positions[-1] - 1) > 1e-8
            or any(b <= a for a, b in pairwise(positions))
        ):
            raise ValueError("The station must cover one ordered, complete pitch.")
        if any(positive(p) > INLET_TOTAL_PRESSURE_PA for p in pressure):
            raise ValueError("Station static pressure exceeds the public inlet total pressure.")
        mach = [math.sqrt(5 * math.expm1((2 / 7) * math.log(INLET_TOTAL_PRESSURE_PA / p))) for p in pressure]
        lo, hi = min(mach), max(mach)
        results[row["level"]] = {
            "station_samples": len(pressure),
            "mach_range": [lo, hi],
            "measurements_outside": sum(m + rad < lo or m - rad > hi for m, rad in measured),
        }
    return {
        "screen": "Public MUR43 downstream range at x = 53 mm",
        "published_measurements": len(measured),
        "levels": results,
        "screen_passed": all(not row["measurements_outside"] for row in results.values()),
    }


def stage35(candidate):
    module = runpy.run_path(str(HERE / "stage35_pressure_window.py"))
    if candidate is None:
        data = gzip.decompress(module["FIXTURE"].read_bytes())
        if hashlib.sha256(data).hexdigest() != module["NATIVE_SHA256"]:
            raise ValueError("Original Stage 35 history failed its identity check.")
        stream = io.StringIO(data.decode("ascii"))
    else:
        stream = candidate.open(newline="")
    with stream:
        result = module["check"](stream, 8339, 44)
    return {
        "screen": "Stator outlet pressure across the original 44-update window",
        "first_bad_row": next((r["outer"] for r in result["out_of_band"]), None),
        "outside_band": len(result["out_of_band"]),
        "screen_passed": result["pressure_window_passed"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, help="Run only one machine's check.")
    parser.add_argument(
        "--candidate", type=Path, help="Screen a candidate directory, or one CSV/JSON file with --case."
    )
    parser.add_argument("--operating-point", action="store_true",
                        help="Replay the Rotor 37 single-row pressure controller and terminal flow admission.")
    parser.add_argument("--design-limits", action="store_true",
                        help="Use the current OpenCAD design for a candidate Rotor 37 pressure screen.")
    args = parser.parse_args()
    if args.design_limits and (args.case != "rotor-37" or args.candidate is None or args.operating_point):
        parser.error("--design-limits requires a Rotor 37 pressure candidate.")
    if args.operating_point and args.case != "rotor-37":
        parser.error("--operating-point requires --case rotor-37.")
    bundle = args.candidate is not None and args.candidate.is_dir()
    if args.candidate and not args.case and not bundle:
        parser.error("Supply a directory to screen all three machines, or select --case for a file.")
    started = time.monotonic()
    output = {}
    for name in (args.case,) if args.case else CASES:
        try:
            sample_path = args.candidate
            if bundle:
                suffix = ".csv" if name == "stage-35" else ".json"
                sample_path = args.candidate / (name + suffix)
            if args.operating_point:
                result = runpy.run_path(str(HERE / "rotor37_operating_point.py"))["check"](args.candidate)
            elif name == "stage-35":
                result = stage35(sample_path)
            else:
                original = original_samples()
                candidate = json.loads(sample_path.read_bytes()) if sample_path else original[name]
                if name == "rotor-37":
                    limit = configured_peak_spread() if args.design_limits else MESH_TOLERANCE / 10
                    result = rotor37(candidate, limit)
                else:
                    result = ls89(candidate, original["MUR43_experiment"])
            output[name] = result
        except (ValueError, KeyError, TypeError, OSError, EOFError, OverflowError, csv.Error, ImportError, RuntimeError, AssertionError) as exc:
            output[name] = {"unavailable": str(exc)}
    code = (
        2
        if any("unavailable" in row for row in output.values())
        else int(any(not row["screen_passed"] for row in output.values()))
    )
    print(
        json.dumps(
            {
                "source": "candidate supplied by caller" if args.candidate else "original public data",
                "selected_screens_passed": code == 0,
                "official_score_assessed": False,
                "cases": output,
                "elapsed_seconds": round(time.monotonic() - started, 5),
            },
            indent=2,
            allow_nan=False,
        )
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
