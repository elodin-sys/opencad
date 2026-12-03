"""Check all three Stage 35 native histories for the first update after the U1 checkpoint."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import io
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
HISTORIES = ("run.csv", "history_0.csv", "history_1.csv")
COUNTERS = ("Time_Iter", "Outer_Iter", "Inner_Iter")
DATA_SHA256 = "9852ca97354373c4073d7789a7849f486c099a62bee14d2af8d661fecad1cec6"
PROVENANCE_SHA256 = "6af9b28cb897e4ec7ca3144425288ee14ec8e9a833a4048e5c8d68c7f2fbaff8"


def load_fixture():
    raw = gzip.decompress((HERE / "histories.json.gz").read_bytes())
    provenance = (HERE / "provenance.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DATA_SHA256 or hashlib.sha256(provenance).hexdigest() != PROVENANCE_SHA256:
        raise ValueError("The retained histories or their provenance changed")
    samples = json.loads(raw)
    provenance = json.loads(provenance)
    records = provenance["records"]
    for name, sample in samples.items():
        actual = {n: hashlib.sha256(data.encode("ascii")).hexdigest() for n, data in sample.items()}
        if actual != records[name]["histories_sha256"]:
            raise ValueError(f"{name} histories differ from their native receipt")
    return samples, provenance


def fixture():
    return load_fixture()[0]


def parsed(text, name, length):
    reader = csv.reader(io.StringIO(text), skipinitialspace=True)
    columns = [v.strip() for v in next(reader, [])]
    if columns[:3] != list(COUNTERS) or len(columns) <= 3 or "" in columns or len(set(columns)) != len(columns):
        raise ValueError(f"{name} has a missing, repeated or misplaced column")
    rows = []
    for i, raw in enumerate(reader):
        if len(raw) != len(columns):
            raise ValueError(f"{name} has an incomplete row at local update {i}")
        try:
            values = [Decimal(v.strip()) for v in raw]
        except InvalidOperation as exc:
            raise ValueError(f"{name} has a nonnumeric value at local update {i}") from exc
        if any(not v.is_finite() for v in values) or values[:3] != [0, i, 0]:
            raise ValueError(f"{name} has a nonfinite value or wrong iteration counters at local update {i}")
        rows.append(values)
    if len(rows) != length:
        raise ValueError(f"{name} has {len(rows)} rows, expected {length}")
    return columns, rows


def terminal(text, name, length):
    columns, rows = parsed(text, name, length)
    return columns, rows[-1]


def compare(reference, returned, *, self_check=False):
    if set(reference) != set(HISTORIES) or set(returned) != set(HISTORIES):
        raise ValueError("Supply the master, rotor and stator histories for one occurrence")
    reports = {}
    for name in HISTORIES:
        columns, expected = terminal(reference[name], "uninterrupted " + name, 2)
        received, actual = terminal(returned[name], name, 2 if self_check else 1)
        if received != columns:
            raise ValueError(f"{name} columns or column order differ from the uninterrupted reference")
        differences = {
            key: {"reference": str(a), "returned": str(b)}
            for key, a, b in zip(columns[3:], expected[3:], actual[3:]) if a != b
        }
        reports[name] = {"physical_columns": len(columns) - 3, "mismatches": len(differences),
                         "different_values": differences}
    mismatches = sum(r["mismatches"] for r in reports.values())
    return {"scope": "printed histories for one coupled update from Stage 35 U1 to U2",
            "source": "uninterrupted reference self-check" if self_check else "resumed candidate",
            "original_outer_index": 1, "returned_outer_index": 1 if self_check else 0,
            "histories": reports, "physical_columns": sum(r["physical_columns"] for r in reports.values()),
            "mismatches": mismatches, "histories_exact": mismatches == 0, "full_state_assessed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--example", choices=("original", "carried", "reference-self"))
    group.add_argument("--candidate", type=Path, metavar="DIR", help="Directory with the three native one-update CSVs")
    args = parser.parse_args()
    try:
        data = fixture()
        self_check = args.example == "reference-self"
        if args.candidate is not None:
            candidate = {name: (args.candidate / name).read_text(encoding="ascii") for name in HISTORIES}
        else:
            candidate = data["uninterrupted" if self_check else args.example]
        result = compare(data["uninterrupted"], candidate, self_check=self_check)
        if args.example:
            result["example"] = args.example
        status = int(not result["histories_exact"])
    except (OSError, EOFError, ValueError, csv.Error) as exc:
        result = {"status": "unavailable", "reason": str(exc), "full_state_assessed": False}
        status = 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())

