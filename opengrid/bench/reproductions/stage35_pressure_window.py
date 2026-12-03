"""Replay the fine-grid Stage 35 stator outlet pressure screen on consecutive native rows."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import re
import sys
from pathlib import Path

FIXTURE = Path(__file__).with_name("public-stage35-pressure-window.csv.gz")
NATIVE_SHA256 = "9a3635c989d02a3a10038cdcab44574b2ac2f74fcafcdc6c04df85ccc5b15756"
TARGET_PA = 100_000
TOLERANCE_PA = 250


def check(history, first, count):
    reader = csv.reader(history, skipinitialspace=True)
    header = [name.strip() for name in next(reader, [])]
    pressure_columns = [i for i, name in enumerate(header) if re.fullmatch(r"PressureOut_2(?:\[\d+\])?", name)]
    if len(pressure_columns) != 1 or header.count("Outer_Iter") != 1:
        raise ValueError("Expected a unique stator pressure and outer-iteration column.")
    index, pressure_index = header.index("Outer_Iter"), pressure_columns[0]
    failures = []
    worst = 0.0
    seen = 0
    for row in reader:
        if len(row) != len(header):
            raise ValueError("Incomplete native history row.")
        iteration = float(row[index])
        if not iteration.is_integer():
            raise ValueError("Invalid outer iteration.")
        if iteration < first and seen == 0:
            continue
        if iteration != first + seen:
            raise ValueError("The requested native rows are missing, duplicated or out of sequence.")
        pressure = float(row[pressure_index])
        if not math.isfinite(pressure) or pressure <= 0:
            raise ValueError("Invalid native stator outlet pressure.")
        error = pressure - TARGET_PA
        if abs(error) > TOLERANCE_PA:
            failures.append({"outer": int(iteration), "signed_error_Pa": error})
        worst = max(worst, abs(error))
        seen += 1
        if seen == count:
            break
    if seen != count:
        raise ValueError("Incomplete requested native pressure window.")
    return {
        "first_outer": first,
        "last_outer": first + count - 1,
        "native_rows": seen,
        "target_Pa": TARGET_PA,
        "tolerance_Pa": TOLERANCE_PA,
        "pressure_window_passed": not failures,
        "out_of_band": failures,
        "largest_absolute_error_Pa": worst,
        "scientific_score_assessed": False,
    }


def main():
    if sys.argv[1:2] == ["diagnostic"]:
        import runpy

        owner = runpy.run_path(str(Path(__file__).resolve().with_name("stage35_short_pressure.py")))
        return owner["main"](sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="Read an uncompressed native history from the same 100 kPa case.")
    parser.add_argument("--first-outer", type=int, default=8339)
    parser.add_argument("--rows", type=int, default=44, help="Number of consecutive native pressure readings to check.")
    args = parser.parse_args()
    if args.first_outer < 0 or args.rows < 1:
        parser.error("Use a nonnegative first iteration and a positive window size.")
    try:
        if args.history:
            with args.history.open(newline="") as stream:
                result = check(stream, args.first_outer, args.rows)
        else:
            original = gzip.decompress(FIXTURE.read_bytes())
            if hashlib.sha256(original).hexdigest() != NATIVE_SHA256:
                raise ValueError("The original native pressure window differs from its authenticated capture.")
            result = check(io.StringIO(original.decode("ascii")), args.first_outer, args.rows)
    except (OSError, ValueError, EOFError, csv.Error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["pressure_window_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
