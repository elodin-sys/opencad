"""Mesh resolution at the physical stations of a reported SU2 curve."""

from itertools import pairwise
from numbers import Real

import numpy as np

from opencad.sim import study
from opencad.sim.series_interval import covered_interval


ABSOLUTE_FLOOR = {
    "isentropic_mach": 0.005,  # Mach: a relative test is singular at stagnation (calibration log ls-89 a157)
    "exit_flow_angle": 0.5,    # deg: relative test is singular near axial zero-swirl exit (0 deg)
}


def engineering_pass(fine, medium, tolerance, floor, ref_scale=None):
    """The engineering station test: the two finest levels agree within max(tolerance x max(|fine|, ref_scale), floor)."""
    ref = max(abs(fine), float(ref_scale or 0.0))
    return abs(fine - medium) <= max(tolerance * ref, floor or 0.0)


def series_study(rows, profiles, *, expected, tolerance, formal_order, absolute_floor=None, ref_scale=None):
    """Keep the scalar mean study and require spatial resolution at every native knot on the finest interval. A knot (or an
    interval between knots) whose three-level study fails is still accepted when its two finest levels pass
    `engineering_pass`; its ill-conditioned or failed local GCI is reported (`engineering_accepted`), not counted as a miss."""
    settings = {"expected": expected, "tolerance": tolerance, "formal_order": formal_order}
    effective_floor = max(float(absolute_floor or 0.0), float(tolerance) * float(ref_scale or 0.0)) or None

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
        mean = study(rows, **settings, ref_scale=ref_scale)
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
    uncertainty, resolved, accepted = [], [], []
    for values in zip(*interpolants, strict=True):
        # The saved profiles contain a spatial sample per mesh. Keep any temporal test in the mean study.
        local_rows = [dict(r, value=float(v), u_iteration=0.0, drift=None) for r, v in zip(rows, values, strict=True)]
        try:
            local = study(local_rows, **settings, ref_scale=ref_scale)
        except (ArithmeticError, ValueError):
            # An ill-conditioned observed order cannot establish spatial resolution.
            local = {}
        u = local.get("u_discretisation")
        valid = u is not None and np.isfinite(u)
        uncertainty.append(u if valid else None)
        ok = bool(valid and local.get("resolved"))
        engineering = not ok and engineering_pass(float(values[-1]), float(values[-2]), tolerance, absolute_floor,
                                                  ref_scale=ref_scale)
        accepted.append(engineering)
        resolved.append(ok or engineering)
    misses = resolved.count(False)
    mean["series_discretisation"] = {
        "status": "unresolved" if misses else "qualified",
        "x": stations.tolist(),
        "u_discretisation": uncertainty,
        "resolved": resolved,
        "unresolved_stations": misses,
        "engineering_accepted": accepted,
        "engineering_rule": {"tolerance": tolerance, "absolute_floor": effective_floor or absolute_floor},
    }
    if misses:
        mean["resolved"] = False
        mean["unresolved_because"].append(f"curve spatial tolerance missed at {misses} of {len(stations)} stations")
    else:
        intervals, certified = [], []
        fine, medium = interpolants[-1], interpolants[-2]
        for i, (a, b) in enumerate(pairwise(stations)):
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
            certified.append(covered)
            ends = (i, i + 1)
            if not covered and fine[i] * fine[i + 1] > 0:
                # Every level is linear between adjacent union knots, so |fine - medium| peaks at an end: with no sign change
                # the engineering test at both ends holds across the interval. The strict certificate stays reported.
                covered = all(
                    engineering_pass(float(fine[j]), float(medium[j]), tolerance, absolute_floor, ref_scale=ref_scale)
                    for j in ends
                )
            if not covered and effective_floor:  # within the constant floor at both ends: within it across (a stagnation zero)
                covered = all(abs(float(fine[j]) - float(medium[j])) <= effective_floor for j in ends)
            intervals.append(covered)
        mean["series_discretisation"]["intervals_resolved"] = intervals
        mean["series_discretisation"]["intervals_certified"] = certified
        if not all(intervals):
            mean["resolved"] = False
            mean["series_discretisation"]["status"] = "unresolved"
            mean["unresolved_because"].append(
                f"curve spatial tolerance not established between {intervals.count(False)} of {len(intervals)} adjacent station pairs"
            )
    return mean
