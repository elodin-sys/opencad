#!/usr/bin/env python3
"""Transcribe the VKI LS89 reference series (TN 174, Appendix 1 and 2) into the case's truth CSVs.

Usage: python scripts/transcribe_ls89_series.py <case-dir>

Blade isentropic Mach number, MUR43 and MUR47: the pinned pavanakumar/LS89 tables (a transcription of TN 174 Appendix 1),
every value cross-checked against the pinned OCR text of TN 174. Wall heat-transfer coefficient, MUR235 and MUR129: read from the OCR
text of Appendix 2 (lines quoted in the table below), each coefficient checked against its own heat flux, H = q / (T01 - Tw),
and the two gauges the report lists as 0.0 (failed) left out. Surface distance S is measured from the leading edge (TN 174
Tables 2 and 3); the CSV's signed s is +S on the suction side and -S on the pressure side.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

RAW = "truth/raw"
OCR = f"{RAW}/VKI-TN-174-text.txt"
P01_BAR = {"MUR43": 1.435, "MUR47": 1.596}  # TN 174 Appendix 1 free-stream conditions

# MUR235 (TN 174 Appendix 2, OCR lines 1330-1351): gauge positions S (mm, Table 3), heat flux q (W/cm2), coefficient H (W/m2/K)
MUR235_T01, MUR235_TW = 413.30, 301.15
MUR235_SUCTION = [
    (0.000, 8.666, 772.7), (1.521, 7.762, 692.1), (3.506, 7.198, 641.8), (6.002, 6.550, 584.0), (9.410, 6.536, 582.8),
    (12.810, 6.156, 548.9), (16.220, 5.445, 485.5), (19.630, 4.751, 423.6), (23.042, 3.793, 338.2), (26.440, 3.371, 300.6),
    (29.849, 3.426, 305.5), (33.261, 3.327, 296.7), (36.659, 3.150, 280.9), (40.068, 3.290, 293.4), (43.478, 3.439, 306.6),
    (46.879, 3.487, 310.9), (50.291, 3.660, 326.3), (53.699, 3.822, 340.8), (57.098, 4.103, 365.8), (60.510, 5.001, 445.9),
    (63.921, 7.220, 643.8), (67.330, 9.354, 834.1), (70.730, 9.006, 803.0), (74.140, 8.671, 773.2), (77.548, 8.390, 748.1),
    (80.948, 8.220, 732.9), (84.360, 7.756, 691.6),
]
MUR235_PRESSURE = [
    (1.515, 8.467, 755.0), (3.500, 5.668, 505.4), (6.000, 4.670, 416.4), (9.821, 4.065, 362.5), (13.641, 3.794, 338.3),
    (17.460, 3.711, 330.9), (21.279, 3.664, 326.7), (25.101, 0.0, 0.0), (28.920, 3.897, 347.5), (32.741, 4.100, 365.6),
    (36.559, 4.283, 381.9), (40.380, 4.479, 399.4), (44.200, 4.627, 412.6), (48.019, 4.759, 424.3), (51.841, 0.0, 0.0),
    (55.661, 4.873, 434.5), (59.480, 4.738, 422.5), (63.299, 4.316, 384.8),
]

# MUR129 (TN 174 Appendix 2, OCR lines 1800-1856; free-stream conditions at lines 1756-1797): T01 409.20 K, Tw 297.75 K. OCR
# misreadings resolved by Table 3's gauge positions and by H = q / (T01 - Tw): suction S 0 prints "':.000 0.0" (a failed gauge,
# 0.0 as the report prints for failed gauges), pressure S "4A.010" is 48.019 and the row ":; ' 3.051 273.8" is S 51.841.
MUR129_T01, MUR129_TW = 409.20, 297.75
MUR129_SUCTION = [
    (0.000, 0.0, 0.0), (1.521, 6.423, 576.3), (3.506, 5.959, 534.7), (6.002, 5.452, 489.2), (9.410, 5.554, 498.3),
    (12.810, 5.364, 481.3), (16.220, 4.854, 435.5), (19.630, 4.310, 386.7), (23.042, 3.435, 308.2), (26.440, 3.030, 271.9),
    (29.849, 2.947, 264.4), (33.261, 2.759, 247.6), (36.659, 2.479, 222.4), (40.068, 2.384, 213.9), (43.478, 2.268, 203.5),
    (46.879, 2.074, 186.1), (50.291, 1.891, 169.7), (53.699, 1.818, 163.1), (57.098, 1.688, 151.5), (60.510, 1.521, 136.5),
    (63.921, 1.377, 123.6), (67.330, 1.306, 117.2), (70.730, 1.322, 118.6), (74.140, 1.540, 138.2), (77.548, 3.070, 275.5),
    (80.948, 6.470, 580.5), (84.360, 8.019, 719.5),
]
MUR129_PRESSURE = [
    (1.515, 6.999, 628.0), (3.500, 4.415, 396.1), (6.000, 3.475, 311.8), (9.821, 2.886, 259.0), (13.641, 2.596, 232.9),
    (17.460, 2.440, 218.9), (21.279, 2.325, 208.6), (25.101, 2.269, 203.6), (28.920, 2.310, 207.3), (32.741, 2.397, 215.1),
    (36.559, 2.494, 223.8), (40.380, 2.676, 240.1), (44.200, 2.811, 252.2), (48.019, 2.958, 265.4), (51.841, 3.051, 273.8),
    (55.661, 3.084, 276.7), (59.480, 3.007, 269.8), (63.299, 2.914, 261.5),
]
HEAT = {"MUR235": (MUR235_T01, MUR235_TW, MUR235_SUCTION, MUR235_PRESSURE),
        "MUR129": (MUR129_T01, MUR129_TW, MUR129_SUCTION, MUR129_PRESSURE)}


def read_dat(path: Path) -> list[tuple[float, float, float, float, float]]:
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 5:
            try:
                rows.append(tuple(float(x) for x in parts))
            except ValueError:
                continue
    return rows


def sides(rows: list[tuple[float, ...]]) -> tuple[list[tuple[float, ...]], list[tuple[float, ...]]]:
    """The table runs from the leading edge along the suction side to the trailing edge, then back along the pressure side
    to the leading edge (repeated at the end)."""
    te = max(range(len(rows)), key=lambda i: rows[i][2])
    suction = rows[: te + 1]
    pressure = [r for r in rows[te + 1:] if r[2] > 0]
    return suction, pressure


def ocr_block(text: str, start: str, nxt: str) -> str:
    a = text.index(start)
    b = text.index(nxt, a + 1)
    return re.sub(r"\s*([.:])\s*", ".", text[a:b])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir", type=Path)
    case = ap.parse_args().case_dir
    text = (case / OCR).read_text()
    report: dict[str, object] = {}
    # the OCR reads the MUR47 table header as "MUM 7"; it ends where the MUR49 table starts
    blocks = {"MUR43": ocr_block(text, "Test number MUR43", "Test number MUR45"), "MUR47": ocr_block(text, "MUM 7", "MUR49")}
    for test, folder in (("MUR43", "mur43"), ("MUR47", "mur47")):
        rows = read_dat(case / RAW / "pavanakumar-LS89" / folder / "pressureDistribution.dat")
        suction, pressure = sides(rows)
        out = [(r[2], r[4], "suction", r[2], r[3]) for r in suction] + [(-r[2], r[4], "pressure", r[2], r[3]) for r in pressure]
        out.sort(key=lambda r: r[0])
        block = blocks[test]
        missing = [[r[0], r[1]] for r in out if f"{r[1]:.3f}" not in block]
        p01 = P01_BAR[test]
        from_p = [max(0.0, 5.0 * ((p01 / r[4]) ** (0.4 / 1.4) - 1.0)) ** 0.5 for r in out]
        # below M 0.3 a 0.0005 bar rounding of the printed pressure moves the Mach number by up to 0.005
        report[test] = {"points": len(out), "suction": len(suction), "pressure": len(pressure),
                        "mach_values_found_in_ocr": len(out) - len(missing), "not_in_ocr_s_mach": missing,
                        "max_abs_mach_vs_tabulated_pressure": max(abs(m - r[1]) for m, r in zip(from_p, out) if r[1] >= 0.3),
                        "max_abs_mach_vs_tabulated_pressure_below_0_3": max(abs(m - r[1]) for m, r in zip(from_p, out) if r[1] < 0.3)}
        with (case / "truth" / f"{test.lower()}-isentropic-mach.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["s_mm", "isentropic_mach", "side", "S_mm", "p_bar"])
            for r in out:
                w.writerow([f"{r[0]:.3f}", f"{r[1]:.3f}", r[2], f"{r[3]:.3f}", f"{r[4]:.3f}"])
    worst = 0.0
    for test, (t01, tw, suction_tab, pressure_tab) in HEAT.items():
        dt = t01 - tw
        pts, dropped = [], 0
        for side, sign, table in (("suction", 1.0, suction_tab), ("pressure", -1.0, pressure_tab)):
            for s, q, h in table:
                if q == 0.0 and h == 0.0:
                    dropped += 1
                    continue  # a failed gauge (the report prints 0.0)
                worst = max(worst, abs(q * 1e4 / dt - h) / h)
                pts.append((sign * s, h, side, s, q))
        pts.sort(key=lambda r: r[0])
        report[test] = {"points": len(pts), "failed_gauges_dropped": dropped,
                        "max_relative_h_vs_q_over_dT": max(abs(r[4] * 1e4 / dt - r[1]) / r[1] for r in pts)}
        with (case / "truth" / f"{test.lower()}-heat-transfer.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["s_mm", "heat_transfer_coefficient", "side", "S_mm", "q_W_cm2"])
            for r in pts:
                w.writerow([f"{r[0]:.3f}", f"{r[1]:.1f}", r[2], f"{r[3]:.3f}", f"{r[4]:.3f}"])
    # the Table 1 profile as one closed loop (suction side leading to trailing edge, then the pressure side back), for profile2d
    prof = [r for r in csv.reader((case / "truth" / "ls89-profile.csv").read_text().splitlines()) if r and not r[0].startswith("#")]
    head, body = prof[0], prof[1:]
    ix, iy = head.index("x_mm"), head.index("y_mm")
    suc = [(float(r[ix]), float(r[iy])) for r in body if r[0] == "suction"]
    pre = [(float(r[ix]), float(r[iy])) for r in body if r[0] == "pressure"][::-1]
    loop = suc + [p for p in pre if p != suc[-1] and p != suc[0]]
    with (case / "truth" / "ls89-profile-loop.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["x_mm", "y_mm"])
        for x, y in loop:
            w.writerow([f"{x:.3f}", f"{y:.3f}"])
    report["profile_loop"] = {"points": len(loop), "suction": len(suc), "pressure": len(pre)}
    print(json.dumps(report, indent=1))
    ok = worst < 0.005 and all(v["mach_values_found_in_ocr"] >= 0.6 * v["points"] and v["max_abs_mach_vs_tabulated_pressure"] < 0.003
                               for k, v in report.items() if k in P01_BAR)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
