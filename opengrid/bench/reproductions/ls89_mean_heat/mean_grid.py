"""Compare public MUR235 whole-blade mean HTC across measured 2-D grid checkpoints."""

import argparse
import hashlib
import json
import math
from collections.abc import Mapping
from numbers import Integral, Real
from pathlib import Path
import sys

from opencad.sim import study

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat.spatial import read_fixture, rows_and_curves


HISTORICAL_LIMIT = 0.05
ENGINEERING_LIMIT = 0.06
SPREAD_LIMIT = 0.005
COMPARISONS_SHA = "8a86d08e3175281a0bab1a75128a97e3988d7687b69a21734e5544dd9b406e53"
PHASE_SHA = "11cee00f7797432121fdb471b684a872f13e051e402c56bf957cab17da00b21b"
MIDDLE_SHA = "537dcf4135cc9c951ed8812fa86015d622c16d86c016db386d9edb35bf5e141c"
FINE_SHA = "ecbeb8005739d185bbbae688b400e5294d34dd2f81bce3a50e108bd9f3421683"
ARCHIVE = (Path(__file__).resolve().parents[4] / "results/_spikes/opengrid/_recovery-review"
           / "m9-takeover/failure-reproductions-20261129/ls89/mur235-grid-04096-paired-phase/comparisons.json")


def _integer(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, Integral) or value <= 0:
        raise ValueError("expected a positive integer cell count or one-based update")
    return int(value)


def _number(value, *, allow_zero=False):
    if (isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value)
            or value < 0 or (value == 0 and not allow_zero)):
        raise ValueError("expected a finite positive mean or factor, or nonnegative iteration statistic")
    return float(value)


def _grid(grid):
    if not isinstance(grid, Mapping) or not isinstance(grid.get("checkpoints"), Mapping):
        raise ValueError("expected grid metadata and checkpoints keyed by update")
    if (grid.get("chart", "canonical") not in ("canonical", "canonical_CAD")
            or grid.get("unit", "W/(m2 K)") not in ("W/(m2 K)", "W/(m²·K)")):
        raise ValueError("expected full canonical-blade HTC in W/(m²·K)")
    factor, cells = _number(grid.get("factor")), _integer(grid.get("cells"))
    freeze = grid.get("first_frozen_update")
    freeze = None if freeze is None else _integer(freeze)
    rows = {}
    for update, sample in grid["checkpoints"].items():
        update = _integer(update)
        if update in rows:
            raise ValueError(f"duplicate checkpoint at update {update}")
        sample = sample if isinstance(sample, Mapping) else {"mean_W_m2K": sample}
        row = {"factor": factor, "cells": cells, "dim": 2, "label": str(factor),
               "value": _number(sample.get("mean_W_m2K"))}
        for key in ("u_iteration", "drift", "last"):
            if sample.get(key) is not None:
                row[key] = _number(sample[key], allow_zero=key != "last")
        rows[update] = row
    return factor, cells, freeze, rows


def assess_mean_grid(coarse, middle, fine):
    """Compare every middle/fine checkpoint against one fixed coarse observation.

    Each grid supplies factor, cells, optional first_frozen_update, and checkpoints mapping
    one-based updates to measured full canonical-blade means in W/(m²·K). A checkpoint may
    instead supply mean_W_m2K and the ordinary study's optional u_iteration, drift and last.
    """
    cf, cn, _, c = _grid(coarse)
    mf, mn, mfreeze, m = _grid(middle)
    ff, fn, ffreeze, f = _grid(fine)
    if not (cf > mf > ff and cn < mn < fn) or len(c) != 1:
        raise ValueError("expected one fixed coarse field and three successively finer 2-D grids")
    coarse_update, coarse_row = next(iter(c.items()))
    comparisons = []
    for mi in sorted(m):
        for fi in sorted(f):
            elapsed_middle = mi - mfreeze + 1 if mfreeze is not None else 0
            elapsed_fine = fi - ffreeze + 1 if ffreeze is not None else 0
            same_phase = elapsed_middle > 0 and elapsed_middle == elapsed_fine
            pairing = "same_update" if mi == fi else "same_post_freeze_count" if same_phase else "unpaired"
            result = {"middle_update": mi, "fine_update": fi, "pairing": pairing,
                      "matched_post_freeze_updates": elapsed_middle if same_phase else None}
            for name, limit in (("engineering", ENGINEERING_LIMIT), ("historical", HISTORICAL_LIMIT)):
                result[name] = study([coarse_row, m[mi], f[fi]], expected=3, formal_order=2,
                                     tolerance=limit, mesh_spread_limit=SPREAD_LIMIT)
            comparisons.append(result)
    paired = [r for r in comparisons if r["pairing"] != "unpaired"]
    return {"scope": "public MUR235 whole-blade mean HTC only", "coarse_update": coarse_update,
            "paired_count": len(paired), "diagnostic_count": len(comparisons) - len(paired),
            "engineering_passed": bool(paired) and all(r["engineering"]["resolved"] for r in paired),
            "historical_passed": bool(paired) and all(r["historical"]["resolved"] for r in paired),
            "comparisons": comparisons}


def _pinned(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest.lower():
        raise ValueError(f"SHA-256 mismatch for {path}")
    return json.loads(data)


def replay_archive(comparisons_path=ARCHIVE, sha256=COMPARISONS_SHA):
    """Replay #124 from the pinned comparison, earlier measured means and limiter phases."""
    path = Path(comparisons_path)
    report = _pinned(path, sha256)
    surfaces = _pinned(path.parent / "main/readback.json", FINE_SHA)["surfaces"]
    originals = path.parent.parent / "mur235-middle-grid-u4500"
    phase = _pinned(originals / "phase.json", PHASE_SHA)
    middle = _pinned(originals / "readback.json", MIDDLE_SHA)["middle_means_W_m2K"]
    levels = ("0.64", "0.512", "0.4096")
    rows, _ = rows_and_curves(read_fixture()["profiles"], levels, "canonical")
    grids = []
    for level, row in zip(levels, rows):
        freeze = phase["first_frozen_update_one_based"][level]
        if freeze != phase["historical_limiter_last_recomputed_index"][level] + 2:
            raise ValueError("inconsistent first frozen update")
        grids.append({"factor": row["factor"], "cells": row["cells"], "first_frozen_update": freeze,
                      "checkpoints": {12500 if level == levels[0] else 2501: row["value"]}})
    if not report["coarse_U12500_all_comparisons"]:
        raise ValueError("expected the original fixed coarse reference")

    def verify_mean(first, second):
        if not math.isclose(first, second, rel_tol=1e-12):
            raise ValueError("inconsistent canonical whole-blade means")

    mid, fine = grids[1]["checkpoints"], grids[2]["checkpoints"]
    verify_mean(mid[2501], middle["U2501"]["canonical"])
    mid[4500] = middle["U4500"]["canonical"]
    if set(report["fine_snapshots"]) != set(surfaces):
        raise ValueError("finest checkpoint set differs from the native return")
    for key, snapshot in report["fine_snapshots"].items():
        update = _integer(key)
        if snapshot["state_sha"] != surfaces[key]["surface_sha"]:
            raise ValueError("finest surface identity differs from the native return")
        value = snapshot["independent_side_integrals"]["canonical_CAD"]
        verify_mean(value, snapshot["fine_mean"])
        verify_mean(value, surfaces[key]["means"]["canonical_CAD"]["mean_W_m2_K"])
        if update in fine:
            verify_mean(value, fine[update])
        fine[update] = value
    expected_pairs = {f"middle_{mi}_fine_{fi}" for mi in mid for fi in fine}
    if set(report["pairs"]) != expected_pairs:
        raise ValueError("incomplete archived checkpoint combinations")
    for key, pair in report["pairs"].items():
        mi, fi = pair["middle_updates"], pair["fine_updates"]
        if key != f"middle_{mi}_fine_{fi}":
            raise ValueError("inconsistent archived checkpoint indices")
        measured = [rows[0]["value"], mid[mi], fine[fi]]
        for a, b in zip(measured, pair["canonical"]["full"]["mean_W_m2K"], strict=True):
            verify_mean(a, b)
    return assess_mean_grid(*grids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparisons", type=Path, default=ARCHIVE, help="archived #124 comparisons.json")
    parser.add_argument("--sha256", default=COMPARISONS_SHA, help="SHA-256 of the comparisons.json bytes")
    args = parser.parse_args()
    try:
        result = replay_archive(args.comparisons, args.sha256)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["engineering_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
