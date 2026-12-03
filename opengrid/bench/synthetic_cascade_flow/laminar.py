"""Check the engineering cascade's laminar SU2 station balance and history of the final 50 updates."""
import argparse
import json
import math
from pathlib import Path

from euler import mesh_stations, records, require

MASS_TOLERANCE = 0.002
WINDOW = 50


def balance_window(history):
    require(history and all(row["Inner_Iter"] == i for i, row in enumerate(history)), "Incomplete native history")
    imbalance = []
    for row in history:
        inlet = row["Avg_Massflow(inlet)"]
        outlet = row["Avg_Massflow(outlet)"]
        require(math.isfinite(inlet) and inlet > 0 and math.isfinite(outlet), "Invalid signed mass history")
        imbalance.append(-(inlet + outlet) / inlet)
    last_outside = max((i for i, f in enumerate(imbalance) if abs(f) > MASS_TOLERANCE), default=-1)
    return len(history) - 1 - last_outside, imbalance[-WINDOW:]


def read(case):
    history = list(records(case / "history.csv"))
    trailing, window = balance_window(history)
    xy, weights = mesh_stations(case / "mesh.su2")
    velocity = {}
    for row in records(case / "restart_flow.csv"):
        i = int(row["PointID"])
        require(i not in velocity and math.dist(xy[i], (row["x"], row["y"])) < 1e-10, "Field point identity")
        u, v, p = row["Velocity_x"], row["Velocity_y"], row["Pressure"]
        require(all(map(math.isfinite, (u, v, p))), "Nonfinite native state")
        velocity[i] = (u, v, p)
    require(set(velocity) == set(xy), "Incomplete native field")
    station = {}
    for name, edges in weights.items():
        samples = []
        for i, length in edges.items():
            u, v, pressure = velocity[i]
            samples.append((length * u, u, v, pressure + 0.5 * (u * u + v * v)))
        flow = math.fsum(flux for flux, _, _, _ in samples)
        require(flow < 0 if name == "inlet" else flow > 0, "Invalid terminal station flow direction")
        u = math.fsum(flux * ux for flux, ux, _, _ in samples) / flow
        v = math.fsum(flux * vy for flux, _, vy, _ in samples) / flow
        p0 = math.fsum(flux * pt for flux, _, _, pt in samples) / flow
        require(abs(flow + history[-1][f"Avg_Massflow({name})"]) <= 1e-5 * abs(flow),
                "Native mass monitor disagrees with the field")
        require(abs(p0 - history[-1][f"Avg_TotalPress({name})"]) <= 1e-5,
                "Native total pressure monitor disagrees with the field")
        station[name] = dict(flow=flow, p0=p0, angle_deg=math.degrees(math.atan2(v,u)))
    inlet, outlet = station["inlet"], station["outlet"]
    signed = (inlet["flow"] + outlet["flow"]) / abs(inlet["flow"])
    mass_pass = abs(signed) <= MASS_TOLERANCE
    native_log = (case / "solve.log").read_text()
    native_converged = "All convergence criteria satisfied" in native_log and "Exit Success (SU2_CFD)" in native_log
    residuals = {k: history[-1][k] for k in ("rms[P]", "rms[U]", "rms[V]")}
    require(all(map(math.isfinite, residuals.values())), "Invalid final residuals")
    passed = native_converged and max(residuals.values()) <= -9 and mass_pass and trailing >= WINDOW
    return dict(passed=passed, native_converged=native_converged, rows=len(history), last_rms=residuals,
                signed_mass_imbalance_fraction=signed, mass_within_tolerance=mass_pass,
                consecutive_rows_in_band=trailing, last_50_range_fraction=[min(window), max(window)],
                turning_deg=outlet["angle_deg"]-inlet["angle_deg"],
                loss_coefficient=2 * (inlet["p0"]-outlet["p0"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("--window-at", type=int, metavar="UPDATE",
                        help="Check only the mass-balance window through this one-based update.")
    args = parser.parse_args()
    if args.window_at is None:
        result = read(args.case)
    else:
        rows = list(records(args.case / "history.csv"))
        require(1 <= args.window_at <= len(rows), "Update outside the recorded history")
        trailing, window = balance_window(rows[:args.window_at])
        result = dict(update=args.window_at, passed=trailing >= WINDOW, consecutive_rows_in_band=trailing,
                      final_signed_fraction=window[-1], last_50_range_fraction=[min(window), max(window)])
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["passed"] else 1)
