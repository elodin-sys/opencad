"""Mesh resolution at the physical stations of a reported SU2 curve."""

from itertools import pairwise
from numbers import Real

import numpy as np

from opencad.sim import study
from opencad.sim.series_interval import covered_interval


def series_study(rows, profiles, *, expected, tolerance, formal_order):
    """Keep the scalar mean study and require spatial resolution at every native knot on the finest interval."""
    settings = {"expected": expected, "tolerance": tolerance, "formal_order": formal_order}

    def unavailable(mean, reason):
        return {
            **mean,
            "resolved": False,
            "unresolved_because": [*mean["unresolved_because"], reason],
            "series_discretisation": {"status": "unavailable", "reason": reason},
        }

    def no_ratio(reason):
        mean = study(rows, **{**settings, "expected": 1})
        mean["unresolved_because"] = []
        return unavailable(mean, reason)

    def positive(value):
        return isinstance(value, Real) and not isinstance(value, bool) and np.isfinite(value) and value > 0

    factors = [r.get("factor") for r in rows]
    counts = [r["cells"] for r in rows if r.get("cells") is not None]
    dims = {r.get("dim") or 3 for r in rows}
    if (
        not all(map(positive, factors))
        or not all(map(positive, counts))
        or len(dims) > 1
        or not all(d in (2, 3) for d in dims)
        or any(a <= b for a, b in pairwise(factors))
        or any(a >= b for a, b in pairwise(counts))
    ):
        # No valid ratio exists. Keep the observed mean values and iterative uncertainty without inventing a GCI.
        return no_ratio("curve grids do not refine globally in the supplied order")

    try:
        mean = study(rows, **settings)
    except (ArithmeticError, ValueError):
        return no_ratio("the curve mean has no finite grid-convergence estimate")
    labels = [r["label"] for r in rows]
    if expected < 2 or len(rows) != expected or len(set(labels)) != expected:
        return unavailable(mean, "incomplete or duplicate curve mesh levels")
    if set(labels) != set(profiles):
        return unavailable(mean, "missing or foreign curve levels")
    levels = []
    for label in labels:
        try:
            x = np.asarray(profiles[label]["x"], dtype=float)
            y = np.asarray(profiles[label]["y"], dtype=float)
        except (KeyError, TypeError, ValueError, OverflowError):
            return unavailable(mean, "curve coordinates or values are missing or nonnumeric")
        if (
            x.ndim != 1
            or y.shape != x.shape
            or len(x) < 2
            or not np.isfinite(x).all()
            or not np.isfinite(y).all()
            or not np.all(np.diff(x) > 0)
        ):
            return unavailable(mean, "curve coordinates and values must be finite and coordinates strictly increasing")
        levels.append((x, y))
    left, right = levels[-1][0][[0, -1]]
    if any(x[0] > left or x[-1] < right for x, _ in levels):
        return unavailable(mean, "a coarser curve does not cover the complete finest physical interval")

    stations = np.unique(np.concatenate([x[(x >= left) & (x <= right)] for x, _ in levels]))
    interpolants = [np.interp(stations, x, y) for x, y in levels]
    uncertainty, resolved = [], []
    for values in zip(*interpolants, strict=True):
        # The saved profiles contain a spatial sample per mesh. Keep any temporal test in the mean study.
        local_rows = [dict(r, value=float(v), u_iteration=0.0, drift=None) for r, v in zip(rows, values, strict=True)]
        try:
            local = study(local_rows, **settings)
        except (ArithmeticError, ValueError):
            # An ill-conditioned observed order cannot establish spatial resolution.
            local = {}
        u = local.get("u_discretisation")
        valid = u is not None and np.isfinite(u)
        uncertainty.append(u if valid else None)
        resolved.append(bool(valid and local.get("resolved")))
    misses = resolved.count(False)
    mean["series_discretisation"] = {
        "status": "unresolved" if misses else "qualified",
        "x": stations.tolist(),
        "u_discretisation": uncertainty,
        "resolved": resolved,
        "unresolved_stations": misses,
    }
    if misses:
        mean["resolved"] = False
        mean["unresolved_because"].append(f"curve spatial tolerance missed at {misses} of {len(stations)} stations")
    else:
        intervals = []
        for a, b in pairwise(stations):
            try:
                covered = covered_interval(
                    levels[-3:],
                    rows[-3:],
                    float(a),
                    float(b),
                    mean["ratios"],
                    {**settings, "expected": min(expected, 3)},
                )
            except (ArithmeticError, ValueError):
                covered = False
            intervals.append(covered)
        mean["series_discretisation"]["intervals_resolved"] = intervals
        if not all(intervals):
            mean["resolved"] = False
            mean["series_discretisation"]["status"] = "unresolved"
            mean["unresolved_because"].append(
                f"curve spatial tolerance not established between {intervals.count(False)} of {len(intervals)} adjacent station pairs"
            )
    return mean
