"""Replay the one-update public MUR235 blade-pressure control from the middle mesh."""
import argparse
import gzip
import hashlib
import json
import math
from numbers import Integral, Real
from pathlib import Path
import sys


FIXTURE = Path(__file__).with_name("wall-pressure.json.gz")
FIXTURE_SHA256 = "b3c43555fdf1a31a72978ec312cc6693601be5fdb348383469e8dd8478060408"
COLUMNS = ["node", "x_m", "y_m", "initial_pressure_Pa", "stock_pressure_Pa",
           "off_pressure_Pa", "on_pressure_Pa"]
CONTROL = "ls-89/MUR235/one-update-blade-pressure"
POINTWISE_PRESSURE_LIMIT = 0.002


def load_fixture(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("pressure extract failed its SHA-256 check")
    data = json.loads(gzip.decompress(raw))
    if (data.get("schema") != "opengrid.ls89.wall-pressure/1" or data.get("columns") != COLUMNS
            or data.get("grid_level") != 0.8 or data.get("updates") != 1
            or data.get("operating_point") != "MUR235"):
        raise ValueError("wrong case, update, mesh or pressure columns")
    return data


def print_allowance(pressure):
    # Seven significant digits in a native surface pressure, with the original 0.51 margin.
    return 0.51 * 10.0 ** (math.floor(math.log10(pressure)) - 6)


def pointwise_pressure_change(node_ids, stock_pressures, candidate_pressures):
    """Assess matched MUR235 blade pressures using each node's own stock pressure."""
    try:
        samples = zip(iter(node_ids), iter(stock_pressures), iter(candidate_pressures), strict=True)
    except TypeError as error:
        raise ValueError("expected three one-dimensional sequences") from error

    seen = set()
    worst_node = None
    largest = 0.0
    exceeding = 0
    for node, stock, candidate in samples:
        if not isinstance(node, Integral) or isinstance(node, bool) or node < 0 or node in seen:
            raise ValueError("invalid or duplicate native node")
        if any(not isinstance(p, Real) or isinstance(p, bool) or not math.isfinite(p) or p <= 0
               for p in (stock, candidate)):
            raise ValueError("expected finite positive stock and candidate pressures")
        node, stock, candidate = int(node), float(stock), float(candidate)
        seen.add(node)
        fraction = abs(candidate - stock) / stock
        if worst_node is None or fraction > largest:
            largest, worst_node = fraction, node
        # Compare in pressure units so a rounded boundary such as 100.2 Pa is inclusive.
        # The adjacent representable pressure beyond that endpoint still fails.
        change_limit = stock * POINTWISE_PRESSURE_LIMIT
        if candidate < stock - change_limit or candidate > stock + change_limit:
            exceeding += 1
    if worst_node is None:
        raise ValueError("empty blade-pressure comparison")
    return {"limit_fraction": POINTWISE_PRESSURE_LIMIT, "max_relative_change": largest,
            "worst_node": worst_node, "nodes_exceeding": exceeding, "passed": exceeding == 0}


def evaluate(rows, arm, *, historical=False):
    if arm not in ("off", "on"):
        raise ValueError("choose the off or on arm")
    if not isinstance(rows, list) or len(rows) != 316:
        raise ValueError("expected all 316 native blade nodes")
    ids = set()
    locations = set()
    drift = rounding = peak = 0.0
    peak_sites = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(COLUMNS):
            raise ValueError("incomplete blade row")
        node, x, y, initial, stock, off, on = row
        if (type(node) is not int or node < 0 or node in ids or (x, y) in locations
                or not all(math.isfinite(v) for v in row[1:]) or min(row[3:]) <= 0):
            raise ValueError("invalid or duplicate native site or pressure")
        if off != stock:
            raise ValueError("option-off does not reproduce original stock pressure")
        ids.add(node)
        locations.add((x, y))
        candidate = off if arm == "off" else on
        signed = candidate - stock
        drift = max(drift, abs(stock - initial))
        rounding = max(rounding, print_allowance(stock) + print_allowance(candidate))
        if abs(signed) > peak:
            peak = abs(signed)
            peak_sites.clear()
        if peak > 0 and abs(signed) == peak:
            peak_sites.append({"node": node, "x_m": x, "y_m": y, "delta_Pa": signed})

    # The established pressure comparison also includes one microPascal for readout arithmetic.
    rounding += 1e-6
    limit = drift + rounding
    historical_status = "PASS" if peak <= limit else "FAIL"
    candidate_column = COLUMNS.index(f"{arm}_pressure_Pa")
    pointwise = pointwise_pressure_change((row[0] for row in rows),
                                          (row[4] for row in rows),
                                          (row[candidate_column] for row in rows))
    engineering_status = "PASS" if pointwise["passed"] else "FAIL"
    return {"control": CONTROL, "arm": arm, "status": historical_status if historical else engineering_status,
            "criterion": "historical-drift" if historical else "pointwise-pressure",
            "historical_status": historical_status, "pointwise_pressure": pointwise,
            "blade_nodes": len(ids), "stock_drift_Pa": drift, "print_and_arithmetic_Pa": rounding,
            "limit_Pa": limit, "max_abs_change_Pa": peak, "peak_sites": peak_sites}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", required=True, choices=("off", "on"))
    parser.add_argument("--fixture", type=Path, default=FIXTURE, help="path to the pinned historical extract")
    parser.add_argument("--historical", action="store_true", help="use the original drift-plus-print verdict for the exit status")
    args = parser.parse_args(argv)
    try:
        result = evaluate(load_fixture(args.fixture)["rows"], args.arm, historical=args.historical)
    except (OSError, ValueError, EOFError, KeyError, TypeError) as error:
        print(json.dumps({"control": CONTROL, "status": "INVALID", "reason": str(error)}))
        return 2
    print(json.dumps(result, allow_nan=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
