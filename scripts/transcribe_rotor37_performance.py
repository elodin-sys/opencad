#!/usr/bin/env python3
"""Transcribe the NASA Rotor 37 100 % speed measurements into the case's truth files.

Usage: python scripts/transcribe_rotor37_performance.py <case-dir>

Reads the pinned TMR spreadsheet (truth/raw/rotor37-exp/Rotor37_exp/rotor 37 exp data.xlsx): the speedline ("map data":
mass flow in lbm/s, total pressure ratio, total temperature ratio, adiabatic efficiency, with the choke, peak-efficiency and
near-stall labels) and the station 4 spanwise profiles ("exit data": peak efficiency and near stall). Writes
truth/performance.yaml (every map point in SI with its propagated standard uncertainty) and one CSV per exit profile.

Uncertainty: NASA TM 107310 (Suder 1996) section 2.3 states mass flow +-0.3 kg/s, flow angle +-1.0 deg, total pressure
+-0.01 N/cm2 and total temperature +-0.6 K as 95 % intervals (Kline and McClintock). Their halves are the standard
uncertainties, propagated to each point's ratios and efficiency with the station 1 total pressure 101325 Pa and total
temperature 288.15 K (the standard-day reference the ratios are corrected to).
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

import openpyxl
import yaml

XLSX = "truth/raw/rotor37-exp/Rotor37_exp/rotor 37 exp data.xlsx"
LBM = 0.45359237
P_REF, T_REF, GAMMA = 101325.0, 288.15, 1.4
U_MDOT, U_P0, U_T0, U_ANGLE = 0.15, 50.0, 0.3, 0.5  # 1 sigma: half the stated 95 % intervals


def uncertainties(pr: float, tr: float, eta: float) -> dict[str, float]:
    k = (GAMMA - 1) / GAMMA
    u_pr = pr * math.hypot(U_P0 / (pr * P_REF), U_P0 / P_REF)
    u_tr = tr * math.hypot(U_T0 / (tr * T_REF), U_T0 / T_REF)
    d_pr = k * pr ** (k - 1) / (tr - 1)
    d_tr = eta / (tr - 1)
    return {"total_pressure_ratio": round(u_pr, 5), "total_temperature_ratio": round(u_tr, 5),
            "isentropic_efficiency": round(math.hypot(d_pr * u_pr, d_tr * u_tr), 4)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir", type=Path)
    case = ap.parse_args().case_dir
    wb = openpyxl.load_workbook(case / XLSX, data_only=True)
    points = []
    for row in wb["map data"].iter_rows(min_row=4, values_only=True):
        if not isinstance(row[1], (int, float)):
            continue
        lbm, pr, tr, eta = (float(x) for x in row[1:5])
        label = (row[5] or "").strip() if isinstance(row[5], str) else ""
        eta_check = ((pr ** ((GAMMA - 1) / GAMMA)) - 1) / (tr - 1)
        points.append({"mass_flow_lbm_s": lbm, "mass_flow_kg_s": round(lbm * LBM, 4), "total_pressure_ratio": pr,
                       "total_temperature_ratio": tr, "isentropic_efficiency": eta, "efficiency_from_ratios": round(eta_check, 4),
                       **({"label": label} if label else {}), "uncertainty_1sigma": {"mass_flow_kg_s": U_MDOT, **uncertainties(pr, tr, eta)}})
    profiles = {}
    ws = wb["exit data"]
    current = None
    for row in ws.iter_rows(values_only=True):
        if isinstance(row[0], str) and row[0].strip() in ("peak efficiency", "near stall"):
            current = row[0].strip().replace(" ", "-")
            profiles[current] = []
        elif current and isinstance(row[0], (int, float)) and isinstance(row[1], (int, float)):
            profiles[current].append({"span_pct": float(row[1]), "total_pressure_ratio": float(row[2]),
                                      "total_temperature_ratio": float(row[3]), "absolute_flow_angle_deg": float(row[5]),
                                      "adiabatic_efficiency": float(row[6])})
    for name, rows in profiles.items():
        with (case / "truth" / f"exit-{name}.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["span_pct", "total_pressure_ratio", "total_temperature_ratio", "absolute_flow_angle_deg", "adiabatic_efficiency"])
            for r in rows:
                w.writerow([f"{r['span_pct']:.3f}", f"{r['total_pressure_ratio']:.5f}", f"{r['total_temperature_ratio']:.5f}",
                            f"{r['absolute_flow_angle_deg']:.3f}", f"{r['adiabatic_efficiency']:.5f}"])
    doc = {
        "source": ("NASA Turbulence Modeling Resource, Rotor 37 package (rotor37-exp.zip): 'rotor 37 exp data.xlsx', 100 % speed "
                   "(17188.7 rpm) speedline and station 4 exit profiles; Suder K. L. (1996) NASA TM 107310, Suder and Celestina "
                   "(1994) NASA TM 106711"),
        "definitions": ("ratios of station 4 (z = 106.7 mm) to station 1 (z = -41.9 mm, the standard-day reference 101325 Pa, "
                        "288.15 K); total temperatures mass averaged; total pressures energy averaged (converted to their "
                        "enthalpy equivalents and mass averaged, TM 107310 section 2.3); efficiency adiabatic total to total"),
        "uncertainty": ("TM 107310 section 2.3, 95 % intervals: mass flow +-0.3 kg/s, flow angle +-1.0 deg, total pressure "
                        "+-0.01 N/cm2, total temperature +-0.6 K; uncertainty_1sigma halves them and propagates them to each "
                        "point (the efficiency's is dominated by the temperature rise); the rig resets within these intervals "
                        "(TM 107310 Appendix A.1)"),
        "speed_rpm": 17188.7,
        "points": points,
        "exit_profiles": {name: f"truth/exit-{name}.csv" for name in profiles},
        "exit_profile_uncertainty_1sigma": {**{k: v for k, v in uncertainties(2.1, 1.27, 0.88).items() if k != "isentropic_efficiency"},
                                            "absolute_flow_angle_deg": U_ANGLE,
                                            "note": "propagated at pressure ratio 2.1 and temperature ratio 1.27, the profiles' mid values"},
    }
    (case / "truth" / "performance.yaml").write_text(yaml.safe_dump(doc, sort_keys=False, width=120))
    worst = max(abs(p["efficiency_from_ratios"] - p["isentropic_efficiency"]) for p in points)
    print(f"{len(points)} map points; exit profiles {', '.join(f'{k} ({len(v)})' for k, v in profiles.items())}; "
          f"efficiency from the ratios within {worst:.4f} of the tabulated")
    return 0 if worst < 0.005 else 1


if __name__ == "__main__":
    sys.exit(main())
