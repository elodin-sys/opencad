"""Compare successive rows from a steady SU2 restart to an uninterrupted history."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path


HERE = Path(__file__).resolve().parent
FIXTURE_SHA = "05766af7b828d886c97ae04cb86e4393c616d81ba71442ce6a8c2eae3a6e8b55"
COUNTER = "Inner_Iter"


def rows(text, name):
    # SU2 pads quoted column names with spaces before the next comma.
    reader = csv.reader(io.StringIO(text), skipinitialspace=True)
    columns = [s.strip() for s in next(reader, [])]
    if (not {"Time_Iter", "Outer_Iter", COUNTER} <= set(columns) or len(columns) < 4
            or "" in columns or len(columns) != len(set(columns))):
        raise ValueError(f"{name}: missing, empty or duplicate SU2 column")
    records = []
    for index, values in enumerate(reader):
        if len(values) != len(columns):
            raise ValueError(f"{name}: incomplete row {index}")
        row = dict(zip(columns, (s.strip() for s in values)))
        if any(not math.isfinite(float(v)) for v in row.values()):
            raise ValueError(f"{name}: nonfinite row {index}")
        if (int(row["Time_Iter"]), int(row["Outer_Iter"]), int(row[COUNTER])) != (0, 0, index):
            raise ValueError(f"{name}: wrong steady or local counter at row {index}")
        records.append(row)
    if not records:
        raise ValueError(f"{name}: no native rows")
    return columns, records


def compare(reference, segments, first, updates):
    if first < 0 or updates < 1:
        raise ValueError("The first global index must be nonnegative and the update count positive")
    columns, original = rows(reference, "uninterrupted history")
    if first + updates > len(original):
        raise ValueError("The uninterrupted history does not cover the requested global rows")
    returned = []
    for number, segment in enumerate(segments, 1):
        header, part = rows(segment, f"restart segment {number}")
        if header != columns:
            raise ValueError(f"restart segment {number}: the native output columns changed")
        returned.extend(part)
    if len(returned) != updates:
        raise ValueError(f"Expected {updates} returned updates, received {len(returned)}")
    columns = [c for c in columns if c != COUNTER]
    differences = {}
    first_difference = None
    for index, row in enumerate(returned, first):
        for col in columns:
            expected, actual = original[index][col], row[col]
            if expected == actual:
                continue
            if first_difference is None:
                first_difference = dict(global_index=index, column=col, reference=expected, restart=actual)
            differences[col] = differences.get(col, 0) + 1
    return dict(matched=not differences, first_global_index=first, last_global_index=first + updates - 1,
                updates=updates, compared_columns=len(columns), first_difference=first_difference,
                differences_per_column=differences)


def example(which):
    data = gzip.decompress((HERE / "manufactured.json.gz").read_bytes())
    if hashlib.sha256(data).hexdigest() != FIXTURE_SHA:
        raise ValueError("The retained manufactured histories changed")
    fixture = json.loads(data)
    names = ["ramped-plain12"] if which == "original" else [f"ramped-planned{i}" for i in range(3)]
    return fixture["ramped-ref32"], [fixture[n] for n in names], 20, 12


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--example", choices=("original", "restored"))
    group.add_argument("--reference", type=Path, help="Uninterrupted steady, single-zone SU2 history CSV")
    p.add_argument("--segment", type=Path, action="append", help="Restart CSV, in the order in which it ran")
    p.add_argument("--first-update", type=int, help="Zero-based index of the first returned row in the reference")
    p.add_argument("--updates", type=int, help="Number of updates the restart must contain across all segments")
    args = p.parse_args()
    try:
        if args.example:
            if args.segment or args.first_update is not None or args.updates is not None:
                raise ValueError("Choose an example or supply the complete external comparison")
            inputs = example(args.example)
        else:
            if not args.segment or args.first_update is None or args.updates is None:
                raise ValueError("Supply --reference, --segment, --first-update and --updates together")
            inputs = (args.reference.read_text(), [f.read_text() for f in args.segment], args.first_update, args.updates)
        report = compare(*inputs)
        status = 0 if report["matched"] else 1
    except (OSError, EOFError, ValueError, csv.Error) as exc:
        report, status = {"status": "unavailable", "reason": str(exc)}, 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
