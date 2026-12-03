"""Check the two aggregate SU2 loss outputs for a single axial compressor rotor."""
import argparse
import csv
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check import rows

FIXTURE_SHA = "7081eac1071347f55655e34ad8e89c78562f2e758ed80530c971d0ab187af7fd"
LOSSES = ("KELC", "TPLC")


def check_losses(deck, history):
    keys = {"TURBO_PERF_KIND", "TURBOMACHINERY_KIND", "MARKER_TURBOMACHINERY", "CONFIG_LIST"}
    settings = {}
    for line in deck.splitlines():
        name, _, value = line.split("%", 1)[0].partition("=")
        key = name.strip().upper()
        if key in keys:
            if key in settings:
                raise ValueError(f"Ambiguous repeated {key}")
            settings[key] = value.strip().strip("()").replace(",", " ").split()
    stations = settings.get("MARKER_TURBOMACHINERY", [])
    if (settings.get("TURBO_PERF_KIND") != ["COMPRESSOR"] or settings.get("TURBOMACHINERY_KIND") != ["AXIAL"]
            or len(stations) != 2 or stations[0] == stations[1] or "CONFIG_LIST" in settings):
        raise ValueError("Supply a single axial compressor-row deck with one inlet and one outlet")
    columns, data = rows(history, "single-rotor history")
    for name in LOSSES:
        expected = {name + "_all", name + "_1"}
        if {c for c in columns if re.fullmatch(name + r"_(?:all|[0-9]+)", c)} != expected:
            raise ValueError(f"Expected one blade row and its aggregate for {name}")
    first, counts = None, {name: 0 for name in LOSSES}
    for i, row in enumerate(data):
        for name in LOSSES:
            blade, stage = row[name + "_1"], row[name + "_all"]
            if Decimal(blade) != Decimal(stage):
                counts[name] += 1
                if first is None:
                    first = {"row": i, "coefficient": name, "blade": blade, "stage": stage}
    return {"matched": first is None, "rows": len(data), "first_difference": first, "mismatched_rows": counts}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", choices=("original", "repaired"))
    source.add_argument("--deck", type=Path)
    p.add_argument("--history", type=Path)
    args = p.parse_args()
    try:
        if args.example:
            if args.history:
                raise ValueError("Supply either an example or a paired deck and history")
            raw = gzip.decompress((HERE / "single-row-losses.json.gz").read_bytes())
            if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
                raise ValueError("The captured two-rank fixture changed")
            archive = json.loads(raw)
            deck, history = archive["deck"], archive[args.example]
        else:
            if args.history is None:
                raise ValueError("Supply the history emitted by the single-row case")
            deck, history = args.deck.read_text(), args.history.read_text()
        result = check_losses(deck, history)
        code = int(not result["matched"])
    except (OSError, EOFError, ValueError, csv.Error) as exc:
        result, code = {"status": "unavailable", "reason": str(exc)}, 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
