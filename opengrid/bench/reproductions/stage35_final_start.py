"""Check the first 26 updates of a Stage 35 fine peak at 100 kPa."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "public-stage35-final-start.csv.gz"
NATIVE_SHA256 = "1969a6791f645dfe41fe69600b42d4d116aaccb294e8240d0c6e0b2ec9398f8a"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="A candidate's uncompressed native CSV from the same operating condition.")
    parser.add_argument("--rows", type=int, choices=range(1, 27), default=26,
                        metavar="1..26", help="Compare the healthy 25-reading prefix or the full first excursion.")
    args = parser.parse_args()
    check = runpy.run_path(str(HERE / "stage35_pressure_window.py"))["check"]
    try:
        if args.history:
            with args.history.open(newline="") as stream:
                result = check(stream, 0, args.rows)
        else:
            data = gzip.decompress(FIXTURE.read_bytes())
            if hashlib.sha256(data).hexdigest() != NATIVE_SHA256:
                raise ValueError("The first 26 native updates differ from the authenticated solver return.")
            result = check(io.StringIO(data.decode("ascii")), 0, args.rows)
    except (OSError, ValueError, EOFError, csv.Error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["pressure_window_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
