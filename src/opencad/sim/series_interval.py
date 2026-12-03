"""Conservative bounds for the scalar mesh study between native profile stations."""

from fractions import Fraction
from itertools import pairwise
from math import inf, isfinite, log, nextafter, ulp

import numpy as np

from opencad.sim import study


def lower(x):
    return nextafter(x, -inf)


def upper(x):
    return nextafter(x, inf)


def magnitude(lo, hi):
    return (0.0 if lo <= 0 <= hi else min(abs(lo), abs(hi)), max(abs(lo), abs(hi)))


def differences(a, b):
    return lower(a[0] - b[1]), upper(a[1] - b[0])


def order_bound(qlo, qhi, r, other):
    """Bound the original observed-order iterations; an unproved positive lower bound yields no certificate."""
    if not 1 < qlo <= qhi < inf:
        return None
    den = log(r)
    loglo, loghi = lower(log(qlo)), upper(log(qhi))
    p0lo, p0hi = lower(loglo / den), upper(loghi / den)
    if r == other:
        # The two powers in each update are identical. Their quotient is exactly one when finite and nonzero.
        if r**p0lo > 1 and isfinite(r**p0hi):
            return p0lo
        return None
    # A finite invariant enclosure covers all 100 iterations and every earlier termination.
    # The splits only affect whether a proof can be found. They never weaken the original test.
    for scale in (0.9, 0.6, 0.3):
        lo, hi = scale * p0lo, (2.0 - scale) * p0hi
        if not (0 < lo < hi and isfinite(hi)):
            continue
        for a, b in pairwise(np.linspace(lo, hi, 33).tolist()):
            nlo, nhi = r**a - 1.0, r**b - 1.0
            dlo, dhi = other**a - 1.0, other**b - 1.0
            if not (nlo > 0 and dlo > 0 and isfinite(nhi) and isfinite(dhi)):
                break
            q0, q1 = lower(nlo / dhi), upper(nhi / dlo)
            if q0 <= 0 or not isfinite(q1):
                break
            v0, v1 = magnitude(lower(loglo + lower(log(q0))), upper(loghi + upper(log(q1))))
            if lower(v0 / den) < lo or upper(v1 / den) > hi:
                break
        else:
            return lo
    return None


def certified_box(boxes, changes, ratios, tolerance, order):
    """Try all GCI branches consistent with these native value bounds, including the tight-span and u/value tests."""
    fine = boxes[-1]
    fmin, fmax = magnitude(*fine)
    if not fmax:
        fmin = fmax = 1.0  # original study's exact-zero reference
    if not fmin:
        return False
    d = changes[0]
    dmin, dmax = magnitude(*d)
    if dmax <= lower(1e-12 * fmin):
        return True

    r = ratios[-1]

    def within(fs, delta, exponent):
        denom = lower(r**exponent - 1.0)
        if denom <= 0 or not isfinite(denom):
            return False
        # The production expression multiplies before dividing by finest and its order denominator.
        g = upper(upper(upper(fs * delta) / fmin) / denom)
        return isfinite(g) and g <= tolerance and upper(upper(g * fmax) / fmin) <= tolerance

    if len(boxes) == 2:
        return within(3.0, dmax, order)
    e = changes[1]
    emin, emax = magnitude(*e)
    aligned = (d[0] > 0 and e[0] > 0) or (d[1] < 0 and e[1] < 0)
    only_monotone = aligned and upper(dmax / emin) < 1 and lower(dmin / emax) > 0
    if not only_monotone:
        span = max(dmax, emax, magnitude(*changes[2])[1])
        if upper(span / fmin) >= tolerance / 10 or not within(3.0, max(dmax, emax), order):
            return False
    same_sign_possible = (d[1] > 0 and e[1] > 0) or (d[0] < 0 and e[0] < 0)
    if not same_sign_possible or (emax and lower(dmin / emax) >= 1):
        return True
    # For the monotone branch D must exceed the exact stock early-convergence cutoff.
    mind = max(dmin, lower(1e-12 * fmin))
    if not mind or not dmax:
        return False
    p = order_bound(lower(emin / dmax), upper(emax / mind), r, ratios[-2])
    return p is not None and within(1.25, dmax, max(min(p, order), 1e-6))


def segment_model(segment):
    # Bound NumPy's original native segment about y0 + rounded_slope*(x-x0).
    # Each rounded binary64 operation contributes at most one ulp at its largest possible magnitude.
    xa, xb, ya, yb = segment
    slope = Fraction((yb - ya) / (xb - xa))
    xa, xb, ya, yb = map(Fraction, segment)
    dx = xb - xa

    def error(magnitude):
        return Fraction(ulp(upper(float(magnitude))))

    dx_error = error(dx)
    product = abs(slope) * (dx + dx_error)
    product_rounding = error(product)
    radius = abs(slope) * dx_error + product_rounding + error(abs(ya) + product + product_rounding)
    # At an exact native endpoint NumPy returns its stored value instead of the linear expression.
    return xa, ya, slope, max(radius, abs(yb - ya - slope * dx))


def change_box(first, second, a, b):
    def difference(x):
        return (first[1] + first[2] * (x - first[0])) - (second[1] + second[2] * (x - second[0]))

    l, r = difference(Fraction(a)), difference(Fraction(b))
    radius = first[3] + second[3]
    return lower(float(min(l, r) - radius)), upper(float(max(l, r) + radius))


def covered_interval(curves, rows, start, end, ratios, settings):
    """Cover the representable x between two union knots. An inconclusive bounded search withholds the interval."""
    segments = []
    for x, y in curves:
        i = min(int(np.searchsorted(x, start, side="right")) - 1, len(x) - 2)
        xa, xb, ya, yb = map(float, (x[i], x[i + 1], y[i], y[i + 1]))
        if not xa <= start < end <= xb or not all(map(isfinite, (xb - xa, yb - ya, (yb - ya) / (xb - xa)))):
            return False
        segments.append((xa, xb, ya, yb))
    models = [segment_model(seg) for seg in segments]
    m, f = segments[-2:]
    if m == f or m[2] == m[3] == f[2] == f[3]:
        return True  # finest two use identical interpolation arithmetic, or emit the same constant
    if min(f[2:]) <= 0 <= max(f[2:]):
        return False  # differing source arithmetic cannot certify relative error across the signed zero

    pairs = [(-2, -1)] if len(models) == 2 else [(-2, -1), (-3, -2), (-3, -1)]
    pending = [(start, end)]
    for _ in range(256):
        if not pending:
            return True
        a, b = pending.pop()
        probes = np.unique([a, nextafter(a, b), nextafter(b, a), b])
        # Between native knots NumPy uses one finite fixed slope. Rounded subtract, multiply and add are monotone;
        # include both neighbours because at an exact source knot the library copies the stored value.
        values = np.array([np.interp(probes, x, y) for x, y in curves])
        if not np.isfinite(values).all():
            return False
        boxes = [(float(v.min()), float(v.max())) for v in values]
        changes = []
        for i, j in pairs:
            direct, correlated = differences(boxes[i], boxes[j]), change_box(models[i], models[j], a, b)
            changes.append((max(direct[0], correlated[0]), min(direct[1], correlated[1])))
        if certified_box(boxes, changes, ratios, settings["tolerance"], settings["formal_order"]):
            continue
        # The subdivision can end exactly: cover every representable coordinate in a short interval.
        if len(probes) <= 3 or nextafter(float(probes[1]), b) >= probes[-2]:
            for v in values.T:
                local = [dict(row, value=float(y), u_iteration=0.0, drift=None) for row, y in zip(rows, v, strict=True)]
                try:
                    if not study(local, **settings)["resolved"]:
                        return False
                except (ArithmeticError, ValueError):
                    return False
            continue
        mid = a + 0.5 * (b - a)
        if not a < mid < b:
            return False
        pending.extend(((a, mid), (mid, b)))
    return not pending
