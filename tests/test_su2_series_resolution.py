"""A resolved SU2 profile must satisfy the normal ladder at the same physical stations."""

from copy import deepcopy

import numpy as np
import pytest

from opencad.sim import study
from opencad.sim.series_resolution import series_study

KW = {"expected": 3, "tolerance": 0.02, "formal_order": 2}
LABELS = ("coarse", "middle", "fine")


def ladder(amplitude=0.0):
    x = np.linspace(0, 1, 65)
    hs = (1.0, 0.5, 0.25)
    profiles = {
        label: {"x": x.tolist(), "y": (1 + amplitude * h * h * np.cos(2 * np.pi * x)).tolist()}
        for label, h in zip(LABELS, hs, strict=True)
    }
    rows = [
        {
            "label": label,
            "factor": h,
            "cells": n,
            "regions": {},
            "dim": 2,
            "value": float(np.trapezoid(profiles[label]["y"], x)),
            "u_iteration": 0.0,
            "drift": None,
        }
        for label, h, n in zip(LABELS, hs, (1024, 4096, 16384), strict=True)
    ]
    return rows, profiles


def test_positive_and_negative_errors_cancel_in_mean_but_fail_the_curve_ladder():
    rows, profiles = ladder(0.8)
    frozen = deepcopy(profiles)
    mean, actual = study(rows, **KW), series_study(rows, profiles, **KW)
    assert mean["resolved"] and mean["u_numerical"] == actual["u_numerical"] == 0
    assert not actual["resolved"] and actual["series_discretisation"]["unresolved_stations"] == 51
    assert profiles == frozen


def test_resolved_profiles_preserve_mean_drift_and_uncertainty():
    rows, profiles = ladder(0.04)
    resolved = series_study(rows, profiles, **KW)
    assert resolved["resolved"] and resolved["series_discretisation"]["status"] == "qualified"
    rows[-1].update(drift=0.1)
    mean = study(rows, **KW)
    assert not mean["resolved"]
    timed = series_study(rows, profiles, **KW)
    assert timed["resolved"] is False
    assert timed["unresolved_because"] == mean["unresolved_because"]
    assert timed["series_discretisation"]["status"] == "qualified"


def test_native_breakpoints_include_coarse_interior_knot_only_inside_finest_support():
    rows, _ = ladder()
    profiles = {k: {"x": [0.0, 1.0], "y": [1.0, 1.0]} for k in LABELS}
    # A coarse native knot missing from the finest grid contains the error.
    profiles["coarse"] = {"x": [-1.0, 0.0, 0.4, 1.0, 2.0], "y": [1.0, 1.0, 1.8, 1.0, 1.0]}
    profiles["middle"] = {"x": [0.0, 0.4, 1.0], "y": [1.0, 1.2, 1.0]}
    result = series_study(rows, profiles, **KW)
    assert not result["resolved"]
    assert result["series_discretisation"]["x"] == [0.0, 0.4, 1.0]
    assert result["series_discretisation"]["resolved"] == [True, False, True]


@pytest.mark.parametrize(
    "bad",
    [
        "left",
        "right",
        "duplicate_station",
        "disordered_station",
        "nan",
        "bad_array",
        "missing_y",
        "missing_level",
        "foreign_level",
        "duplicate_level",
        "reversed_grids",
        "unknown_factor",
        "inconsistent_cells",
        "stationary_cells",
        "regional",
        "invalid_dim",
    ],
)
def test_invalid_curve_ladders_never_establish_spatial_resolution(bad):
    rows, profiles = ladder()
    coarse = profiles["coarse"]
    if bad in ("left", "right"):
        i = 0 if bad == "left" else -1
        for key in ("x", "y"):
            coarse[key].pop(i)
    elif bad == "duplicate_station":
        coarse["x"][1] = coarse["x"][0]
    elif bad == "disordered_station":
        coarse["x"][2] = coarse["x"][0]
    elif bad == "nan":
        coarse["y"][5] = float("nan")
    elif bad == "bad_array":
        coarse["x"] = [["x"]]
    elif bad == "missing_y":
        del coarse["y"]
    elif bad == "missing_level":
        del profiles["middle"]
    elif bad == "foreign_level":
        profiles["extra"] = coarse
    elif bad == "duplicate_level":
        rows[1]["label"] = rows[0]["label"]
    elif bad == "reversed_grids":
        rows.reverse()
    elif bad == "unknown_factor":
        del rows[0]["factor"]
    elif bad == "inconsistent_cells":
        rows[0]["cells"] = rows[-1]["cells"] * 2
    elif bad == "stationary_cells":
        rows[0]["cells"] = rows[1]["cells"]
    elif bad == "regional":
        rows[0]["factor"] = rows[1]["factor"]
    elif bad == "invalid_dim":
        rows[0]["dim"] = 0.5
    result = series_study(rows, profiles, **KW)
    assert result["resolved"] is False and result["series_discretisation"]["status"] == "unavailable"


def test_one_unestimated_mesh_and_partly_missing_ladder_retain_the_raw_values():
    rows, profiles = ladder()
    for n, expected in ((1, 1), (2, 3)):
        selected = {r["label"]: profiles[r["label"]] for r in rows[:n]}
        result = series_study(rows[:n], selected, **{**KW, "expected": expected})
        assert result["resolved"] is False and result["series_discretisation"]["status"] == "unavailable"
        assert result["values"] == [r["value"] for r in rows[:n]]
    assert study(rows[:1], **{**KW, "expected": 1})["resolved"] is None


def test_legacy_global_factors_without_cell_counts_and_valid_two_grid_pair():
    rows, profiles = ladder()
    for r in rows:
        del r["cells"]
    assert series_study(rows, profiles, **KW)["resolved"]
    trimmed = {r["label"]: profiles[r["label"]] for r in rows[-2:]}
    assert series_study(rows[-2:], trimmed, **{**KW, "expected": 2})["resolved"]


def test_positive_curves_which_resolve_at_native_knots_can_fail_between_them():
    rows, _ = ladder()
    settings = {**KW, "tolerance": 0.05}
    endpoints = [[0.91, 1.21], [0.97, 1.03], [1.0, 1.0]]
    profiles = {}
    point = []
    for r, y in zip(rows, endpoints, strict=True):
        profiles[r["label"]] = {"x": [0.0, 1.0], "y": y}
        r["value"] = sum(y) / 2
        point.append({**r, "value": float(np.interp(0.3, [0.0, 1.0], y))})
    assert study(rows, **settings)["resolved"]
    at_tap = study(point, **settings)
    assert at_tap["convergence"] == "oscillatory" and not at_tap["resolved"]
    assert [r["value"] for r in point] == pytest.approx([1.0, 0.988, 1.0])
    actual = series_study(rows, profiles, **settings)
    assert actual["series_discretisation"]["resolved"] == [True, True]
    # the oscillation between the knots stays reported, but |fine - medium| <= 0.03 is inside the engineering bound
    assert actual["series_discretisation"]["intervals_certified"] == [False]
    assert actual["series_discretisation"]["intervals_resolved"] == [True] and actual["resolved"] is True
    # a manufactured hidden error well above the bound (fine - medium 0.06 > max(5 % of 1, 0.005)): both knots pass their own
    # three-level study, the interval certificate fails and the engineering test cannot rescue it
    hidden = {LABELS[0]: [0.70, 1.54], LABELS[1]: [0.94, 1.06], LABELS[2]: [1.0, 1.0]}
    for r in rows:
        r["value"] = sum(hidden[r["label"]]) / 2
    big = series_study(rows, {k: {"x": [0.0, 1.0], "y": y} for k, y in hidden.items()}, **settings, absolute_floor=0.005)
    assert big["series_discretisation"]["resolved"] == [True, True]
    assert big["series_discretisation"]["intervals_resolved"] == [False] and big["resolved"] is False


def test_displaced_zero_of_signed_profile_cannot_receive_a_relative_certificate():
    rows, _ = ladder()
    profiles = {
        r["label"]: {"x": [-1.0, 1.0], "y": [-1.0 + 0.001 * r["factor"] ** 2, 1.0 + 0.001 * r["factor"] ** 2]}
        for r in rows
    }
    actual = series_study(rows, profiles, **KW)
    assert actual["series_discretisation"]["resolved"] == [True, True]
    assert not actual["resolved"]
    exact = {r["label"]: {"x": [-1.0, 1.0], "y": [-1.0, 1.0]} for r in rows}
    assert series_study(rows, exact, **KW)["resolved"]


@pytest.mark.parametrize("ratios", [(2.0, 2.0), (1.2, 1.26), (1.26, 1.2), (1.8, 1.12)])
def test_interval_certificates_bound_the_scalar_study_on_unequal_and_equal_grids(ratios):
    from opencad.sim import gci
    from opencad.sim.series_interval import covered_interval

    rng = np.random.default_rng(3198)
    yes = no = 0
    for _ in range(80):
        # Mix monotone, oscillatory and crossing trajectories. The scalar operator is the independent oracle.
        anchor = rng.uniform(0.55, 1.45, 2)
        amplitude = 10.0 ** rng.uniform(-5.0, -0.7)
        d = rng.uniform(-amplitude, amplitude, 2)
        e = d * rng.uniform(0.5, 5.0) if rng.random() < 0.5 else rng.uniform(-amplitude, amplitude, 2)
        v = np.array([anchor + d + e, anchor + d, anchor])
        native = [(np.array([0.0, 1.0]), y) for y in v]
        local = [
            {"label": str(i), "factor": h, "regions": {}, "value": 0.0}
            for i, h in enumerate([ratios[0] * ratios[1], ratios[1], 1.0])
        ]
        if not covered_interval(native, local, 0.0, 1.0, ratios, {"expected": 3, "tolerance": 0.05, "formal_order": 2}):
            no += 1
            continue
        yes += 1
        for q in np.linspace(0.0, 1.0, 83):
            ys = ((1 - q) * v[:, 0] + q * v[:, 1]).tolist()
            g = gci(ys, ratios, 2)
            assert g["gci"] <= 0.05
            assert g["convergence"] not in ("oscillatory", "divergent") or (max(ys) - min(ys)) / abs(ys[-1]) < 0.005
    assert yes and no


@pytest.mark.parametrize("kind", ["different_zero_anchors", "positive_rounding_cutoff"])
def test_binary64_interpolation_is_checked_around_zero_and_the_actual_convergence_cutoff(kind):
    rows, _ = ladder()
    settings = {**KW, "tolerance": 0.05}
    if kind == "different_zero_anchors":
        profiles = {k: {"x": [0.0, 3.0, 4.0], "y": [-1.0, 1.0, 1.0]} for k in LABELS}
        profiles["fine"] = {"x": [0.0, 1.0, 3.0, 4.0], "y": [-1.0, float(2 / 3) - 1, 1.0, 1.0]}
        at = np.nextafter(1.5, np.inf)
    else:
        m = 1 + 4503 * 2.0**-52
        profiles = {
            k: {"x": [0.0, 1.0], "y": y} for k, y in zip(LABELS, ([0.9, 1.8], [m, 2 * m], [1.0, 2.0]), strict=True)
        }
        at = 2.0**-53
    tap = []
    for row in rows:
        p = profiles[row["label"]]
        row["value"] = np.trapezoid(p["y"], p["x"]) / (p["x"][-1] - p["x"][0])
        tap.append({**row, "value": float(np.interp(at, p["x"], p["y"]))})
    assert study(rows, **settings)["resolved"]
    assert not study(tap, **settings)["resolved"]
    actual = series_study(rows, profiles, **settings)
    assert all(actual["series_discretisation"]["resolved"])
    assert not all(actual["series_discretisation"]["intervals_certified"])  # the strict certificate still sees it
    if kind == "different_zero_anchors":  # a sign change: the engineering test cannot bound the interval
        assert not actual["resolved"] and not all(actual["series_discretisation"]["intervals_resolved"])
    else:  # a rounding-level oscillation, far inside the engineering bound
        assert actual["resolved"]
        scaled = {**profiles, "middle": {"x": [0.0, 1.0], "y": [0.9, 2 * m]}}  # fine - medium 0.1 at x = 0: far above the bound
        assert not series_study(rows, scaled, **settings, absolute_floor=0.005)["resolved"]


def test_a_small_smooth_healthy_curve_on_an_unequal_measured_ladder_can_be_certified():
    rows, _ = ladder()
    ys = np.array([0.9, 1.0, 1.1])
    profiles = {}
    for row, h, n in zip(rows, [1.0, 0.8, 0.63], [10_000, 15_625, 25_195], strict=True):
        row["factor"], row["cells"] = h, n
        y = ys + 0.002 * h * h
        row["value"] = float(np.trapezoid(y, [0.0, 0.5, 1.0]))
        profiles[row["label"]] = {"x": [0.0, 0.5, 1.0], "y": y.tolist()}
    assert series_study(rows, profiles, **KW)["resolved"]


def test_a_nonmonotone_low_mach_knot_passes_the_absolute_floor_and_is_reported():
    rows, _ = ladder()
    stagnation = {"coarse": 0.100, "middle": 0.094, "fine": 0.098}  # nonmonotone: the three-level GCI is ill-conditioned
    profiles = {}
    for row in rows:
        h2 = 0.02 * row["factor"] ** 2  # the rest of the curve converges, so the curve mean stays monotone
        y = np.array([stagnation[row["label"]], 0.6 + h2, 0.9 + h2])
        row["value"] = float(np.trapezoid(y, [0.0, 0.5, 1.0]))
        profiles[row["label"]] = {"x": [0.0, 0.5, 1.0], "y": y.tolist()}
    strict = series_study(rows, profiles, **KW)  # |0.098 - 0.094| > 2 % of 0.098 and no floor: a miss
    assert not strict["resolved"] and strict["series_discretisation"]["unresolved_stations"] == 1
    floored = series_study(rows, profiles, **KW, absolute_floor=0.005)
    sd = floored["series_discretisation"]
    assert sd["unresolved_stations"] == 0 and sd["engineering_accepted"] == [True, False, False]
    assert floored["resolved"] and len(sd["u_discretisation"]) == 3  # the local GCI stays reported beside the acceptance
    far = {**profiles, "fine": {**profiles["fine"], "y": [0.104, *profiles["fine"]["y"][1:]]}}  # 0.010 apart: beyond the floor
    assert not series_study(rows, far, **KW, absolute_floor=0.005)["resolved"]
