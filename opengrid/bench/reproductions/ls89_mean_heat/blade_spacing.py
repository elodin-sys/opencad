"""Compare the four native U101 MUR235 wall heat profiles on signed physical blade arclength."""

import argparse
import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import itertools

from ls89_mean_heat.crossed_grid import profile_measurements

FIXTURE = Path(__file__).with_name("blade-spacing-137.json.gz")
SHA = "26a5c5fcbcf560e06b85bbdad7acb0a90c0a609e2e8f57ad10e21bba5381deae"
ROLES = ("m_coarser", "m_finer", "f_coarser", "f_finer")


def load():
    raw = gzip.decompress(FIXTURE.read_bytes())
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("Unexpected U101 blade-spacing fixture")
    return json.loads(raw)


def split_crossings(x, *curves):
    """Insert roots of continuous piecewise-linear series on a shared knot vector."""
    extra = []
    for y in curves:
        i = np.flatnonzero(((y[:-1] < 0) & (y[1:] > 0)) | ((y[:-1] > 0) & (y[1:] < 0)))
        extra.extend(x[i] + (x[i + 1] - x[i]) * (-y[i] / (y[i + 1] - y[i])))
    return np.unique(np.r_[x, extra])


def aligned(roles, lo, hi):
    all_x = np.unique(np.concatenate([np.array([lo, hi]), *[r["arc_mm"] for r in roles.values()]]))
    x = all_x[(all_x >= lo) & (all_x <= hi)]
    if any(r["arc_mm"][0] > lo or r["arc_mm"][-1] < hi for r in roles.values()):
        raise ValueError("All four native curves must cover the reported arclength")
    return x, {name: np.interp(x, r["arc_mm"], r["htc_W_m2K"]) for name, r in roles.items()}


def strip_gaps(roles):
    x, curves = aligned(roles, 11.765, 19.605)
    results = {}
    for name, left, right in (
        ("original", "m_coarser", "f_finer"),
        ("both_fine_cap", "m_finer", "f_finer"),
        ("both_middle_cap", "m_coarser", "f_coarser"),
    ):
        delta = curves[left] - curves[right]
        knots = split_crossings(x, delta)
        results[name] = float(np.trapezoid(abs(np.interp(knots, x, delta)), knots) / (knots[-1] - knots[0]))
    return results


def regions(x, middle, fine):
    """Length and magnitude of same-sign response, allowing unequal native sampling."""
    knots = split_crossings(x, middle, fine, middle - fine)
    m = np.interp(knots, x, middle)
    f = np.interp(knots, x, fine)
    scores = np.minimum(abs(m), abs(f))
    groups = []
    totals = {"increase": 0.0, "decrease": 0.0, "opposite_or_zero": 0.0}
    for i, (lo, hi) in enumerate(itertools.pairwise(knots)):
        a, b = (m[i] + m[i + 1]) / 2, (f[i] + f[i + 1]) / 2
        signo = "increase" if min(a, b) > 0 else "decrease" if max(a, b) < 0 else "opposite_or_zero"
        length = hi - lo
        totals[signo] += float(length)
        if not groups or groups[-1]["direction"] != signo:
            groups.append(
                {
                    "direction": signo,
                    "lo": float(lo),
                    "hi": float(hi),
                    "a": 0.0,
                    "b": 0.0,
                    "shared": 0.0,
                    "peak_W_m2K": 0.0,
                    "peak_mm": float(lo),
                }
            )
        row = groups[-1]
        row["hi"] = float(hi)
        row["a"] += a * length
        row["b"] += b * length
        if signo != "opposite_or_zero":
            row["shared"] += length * (scores[i] + scores[i + 1]) / 2
            k = i + int(scores[i + 1] > scores[i])
            if scores[k] > row["peak_W_m2K"]:
                row["peak_W_m2K"] = float(scores[k])
                row["peak_mm"] = float(knots[k])
    spans = []
    for g in groups:
        if g["direction"] == "opposite_or_zero":
            continue
        length = g["hi"] - g["lo"]
        spans.append(
            {
                "direction": g["direction"],
                "start_mm": g["lo"],
                "end_mm": g["hi"],
                "length_mm": length,
                "middle_mean_delta_W_m2K": float(g["a"] / length),
                "fine_mean_delta_W_m2K": float(g["b"] / length),
                "shared_magnitude_integral_W_mm_m2K": float(g["shared"]),
                "peak_shared_magnitude_W_m2K": g["peak_W_m2K"],
                "peak_shared_position_mm": g["peak_mm"],
            }
        )
    if not math.isclose(sum(totals.values()), knots[-1] - knots[0], rel_tol=2e-14):
        raise ValueError("Sign intervals failed to cover the physical side")
    return {
        "compared_length_mm": float(knots[-1] - knots[0]),
        "length_mm": totals,
        "common_sign_regions": sorted(spans, key=lambda g: -g["shared_magnitude_integral_W_mm_m2K"]),
    }


def compare(packet):
    roles = packet["roles"]
    if set(roles) != set(ROLES) or packet["updates"] != 101 or packet["ranks"] != 15:
        raise ValueError("Expected the four matched 101-update, 15-rank native returns")
    if len({r["mesh_sha256"] for r in roles.values()}) != 4 or any(
        len({r[key] for r in roles.values()}) != 1 for key in ("elf_sha256", "deck_sha256")
    ):
        raise ValueError("Mesh and solver identities do not match the four-arm design")
    for group, nom, alt in (("m", "coarser", "finer"), ("f", "finer", "coarser")):
        a, b = (roles[group + "_" + key] for key in (nom, alt))
        if not (a["initial_sha256"] == a["donor_sha256"] == b["donor_sha256"] != b["initial_sha256"]):
            raise ValueError("Transferred and ordinary warm starts lost their shared donor")
    measured = {}
    for name, r in roles.items():
        values = profile_measurements(r["arc_mm"], r["htc_W_m2K"])
        core, spacing = name.split("_")
        original_name = ("middle" if core == "m" else "fine") + "_core_" + spacing + "_blade"
        for point, key in (("suction_15", "suction_15_W_m2K"), ("pressure_minus21_55", "pressure_minus21_55_W_m2K")):
            if not math.isclose(values[key], packet["original_probes"][point][original_name], abs_tol=1e-6, rel_tol=0):
                raise ValueError("Native chart changed a registered wall position")
        if not math.isclose(
            r["signed_heat_W_m"], packet["original_probes"]["heat_W_m"][original_name], abs_tol=1e-8, rel_tol=0
        ):
            raise ValueError("Signed blade heat differs from the registered return")
        measured[name] = dict(values, signed_heat_W_m=r["signed_heat_W_m"])
    strip = strip_gaps(roles)
    if any(abs(value - packet["original_strip_abs_gaps"][key]) > 1e-6 for key, value in strip.items()):
        raise ValueError("Original suction strip no longer reproduces")
    sides = {}
    for side, lo, hi in (
        ("pressure", max(r["arc_mm"][0] for r in roles.values()), 0.0),
        ("suction", 0.0, min(r["arc_mm"][-1] for r in roles.values())),
    ):
        x, c = aligned(roles, lo, hi)
        sides[side] = regions(x, c["m_finer"] - c["m_coarser"], c["f_finer"] - c["f_coarser"])
    return {
        "terminal_measurements": measured,
        "suction_strip_mean_abs_gap_W_m2K": strip,
        "by_side": sides,
        "original_native_seconds": {s: r["native_s"] for s, r in roles.items()},
        "original_host_seconds": {s: r["host_s"] for s, r in roles.items()},
        "new_solver_updates": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true", help="Include all measured arms and contiguous same-sign intervals."
    )
    args = parser.parse_args()
    result = compare(load())
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print("Finer-minus-coarser blade spacing after 101 native updates")
        for side, stats in result["by_side"].items():
            lengths = stats["length_mm"]
            print(
                f"{side.capitalize()} side, {stats['compared_length_mm']:.2f} mm: both increase {lengths['increase']:.2f}, "
                f"both decrease {lengths['decrease']:.2f}, other {lengths['opposite_or_zero']:.2f} mm."
            )
            for sign in ("increase", "decrease"):
                group = next((g for g in stats["common_sign_regions"] if g["direction"] == sign), None)
                if group:
                    print(
                        f"  Largest shared {sign} by integrated magnitude, {group['start_mm']:.2f} to {group['end_mm']:.2f} mm. "
                        f"Middle/fine mean changes {group['middle_mean_delta_W_m2K']:+.2f}/{group['fine_mean_delta_W_m2K']:+.2f} W/(m² K)."
                    )
