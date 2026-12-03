"""Replay Rotor 37's first fully commanded pressure window from a steady SU2 history."""
import argparse
import csv
import gzip
import hashlib
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rotor37_history", HERE / "check.py")
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)

FIRST, LAST = 302, 501
TARGET = Decimal("20.52")
SECTORS = 36
NATIVE_SHA = "9559221b47bdf3ee5b57f03044d7b341b8e3385065a16fc5ad3b8220d734e8b9"
PREFIX_SHA = "080f37486d4d4014d87baa496c0e2d2a840c212cd147a52f6a40816ee65665e6"
PREFIX_TOKENS_SHA = "c079370717a53bd2b0932b5c6ba423dd774637302904663b5c1417f1e294fdf2"


def classify(tokens):
    """Tokens start at U302 and retain each native value's last printed decimal place."""
    if len(tokens) > LAST - FIRST + 1:
        raise ValueError("too many samples in the registered window")
    first_below = None
    first_uncertain = None
    for update, token in enumerate(tokens, FIRST):
        value = Decimal(token)
        if not value.is_finite():
            raise ValueError("nonfinite inlet mass flow")
        half = Decimal(5).scaleb(value.as_tuple().exponent - 1)
        lo, hi = SECTORS * (value - half), SECTORS * (value + half)
        sample = {"update": update, "per_passage_token": token,
                  "lower_kg_s": str(lo), "upper_kg_s": str(hi)}
        if hi <= TARGET and first_below is None:
            first_below = sample
        elif lo <= TARGET < hi and first_uncertain is None:
            first_uncertain = sample
    complete = len(tokens) == LAST - FIRST + 1
    if first_below:
        status = "below_target"
    elif first_uncertain:
        status = "rounding_uncertain"
    else:
        status = "full_above_target" if complete else "partial"
    return {"status": status, "first_held_update": FIRST, "held_rows": len(tokens),
            "complete_window": complete, "first_below": first_below, "first_uncertain": first_uncertain}


def replay(raw, *, archived=False):
    digest = hashlib.sha256(raw).hexdigest()
    if archived and digest != NATIVE_SHA:
        raise ValueError("the archived native history was changed")
    if not raw.endswith(b"\n"):
        raise ValueError("truncated final native row")
    columns, rows = history.rows(raw.decode("ascii"), "changed-pressure history")
    if len(columns) != 56 or "MassFlowIn_1" not in columns or not 200 <= len(rows) <= LAST:
        raise ValueError("expected 56 native columns and 200 to 501 consecutive updates")
    # Normalize CSV whitespace only. Compare every column name and every original printed token.
    prefix = [columns, [list(row.values()) for row in rows[:200]]]
    canonical = json.dumps(prefix, separators=(",", ":")).encode("ascii")
    if hashlib.sha256(canonical).hexdigest() != PREFIX_TOKENS_SHA:
        raise ValueError("the independently returned 200-update reference prefix differs")
    raw_prefix = b"".join(raw.splitlines(keepends=True)[:201])
    result = classify([row["MassFlowIn_1"] for row in rows[FIRST - 1:LAST]])
    return {**result, "native_rows": len(rows), "native_history_sha256": digest,
            "original_prefix_bytes_equal": hashlib.sha256(raw_prefix).hexdigest() == PREFIX_SHA,
            "scope": "inlet history only"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="candidate native CSV with the same U1–U200 prefix")
    args = parser.parse_args()
    try:
        raw = args.history.read_bytes() if args.history else gzip.decompress((HERE / "pressure-hold.csv.gz").read_bytes())
        result = replay(raw, archived=args.history is None)
    except (OSError, EOFError, ValueError, ArithmeticError, csv.Error) as error:
        print(str(error), file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2))
    return {"full_above_target": 0, "below_target": 1, "partial": 2, "rounding_uncertain": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
