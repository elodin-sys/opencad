#!/usr/bin/env python3
"""Derive the SPLEEN C1 cascade case (VKI, Zenodo 13712768, database v5, CC-BY-4.0): blade, profile and mid-span references.

Usage: python scripts/derive_spleen_c1.py <case-dir>          (e.g. truth/cases/spleen-c1)

Reads only the database files pinned under <case-dir>/truth/raw (each with its sha256 in <case-dir>/provenance.yaml) and the
published airfoil table (<case-dir>/truth/SPLEENC1_Geometry_Airfoil_2D_v1.xlsx, authoritative per the database's v2 update
note). Writes the blade, inputs/spleen-c1-blade.step (copied to truth/): one periodic interpolating cubic through all 2000
unique table points (suction side LE to TE, then the pressure side back; no fit, no smoothing), extruded straight along +z over
the 165 mm span, in the table's frame (mm, x axial, y pitchwise, LE at the origin); and inputs/spleen-c1-profile.csv, the
table points per side with their cumulative polyline distance S from the LE. Then, per operating point:

- truth/<case>-isentropic-mach.csv: blade isentropic Mach number at mid-span (pneumatic taps, Blade/PT file s4970, z/H 0.497)
  against the signed surface distance from the leading edge in mm (+ suction side, - pressure side). S = (S/S_l) x S_l, S_l the
  side's length along the published 1001-point polyline (pressure side 57.694 mm, suction side 66.091 mm). M_is from the
  tabulated Ps/P01 with gamma 1.4; the stagnation tap (Ps/P01 = 1.0004, above 1 within its uncertainty) is written as 0.
Prints the scalar references at mid-span of Plane 06 (x = 1.5 C_ax; L5HP pitchwise mass-averaged, the *_MeshOD_pa row at
z/H 0.49997): P06/P01, deviation d and exit flow angle 53.8 + d, and the inlet incidence at Plane 02 (*_C5HP_pa), and checks
every tap's tabulated x/C_ax against the polyline point at its S (max difference printed)."""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import numpy as np
import openpyxl

CASES = {"Re70M090": "Re70_M090", "Re70M070": "Re70_M070", "Re120M090": "Re120_M090", "Re70M095": "Re70_M095"}
CAX = 47.6144470215
G = 1.4


def rows(path: Path) -> list[tuple]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    return [r for r in wb[wb.sheetnames[0]].iter_rows(values_only=True) if r and r[0] is not None]


def mach(ratio: float) -> float:
    return math.sqrt(max(2 / (G - 1) * (ratio ** (-(G - 1) / G) - 1), 0.0))


def polyline(case: Path) -> dict[str, np.ndarray]:
    wb = openpyxl.load_workbook(case / "truth/SPLEENC1_Geometry_Airfoil_2D_v1.xlsx", read_only=True, data_only=True)
    a = np.array([[float(v) for v in r[:4]] for r in list(wb["SPLEENC1_Coord"].iter_rows(values_only=True))[2:] if r[0] is not None]) * 1000
    out = {}
    for side, xy in (("pressure", a[:, :2]), ("suction", a[:, 2:4])):
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
        out[side] = np.column_stack([xy, s])
    return out


SPAN = 165.0


def blade(case: Path, poly: dict[str, np.ndarray]) -> None:
    import shutil

    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire, BRepBuilderAPI_NurbsConvert
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TCollection import TCollection_HAsciiString
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.gp import gp_Pnt, gp_Vec

    loop = np.vstack([poly["suction"][:, :2], poly["pressure"][-2:0:-1, :2]])
    pts = TColgp_HArray1OfPnt(1, len(loop))
    for i, (x, y) in enumerate(loop, 1):
        pts.SetValue(i, gp_Pnt(float(x), float(y), 0.0))
    interp = GeomAPI_Interpolate(pts, True, 1e-9)
    interp.Perform()
    face = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(interp.Curve()).Edge()).Wire(), True).Face()
    shape = BRepBuilderAPI_NurbsConvert(BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, SPAN)).Shape(), True).Shape()
    assert BRepCheck_Analyzer(shape).IsValid()
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-7)  # adaptive: fixed Gauss points miss most of a 2000-pole periodic B-spline
    x, y = loop.T
    area = 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))
    print(f"blade: {len(loop)} points, volume {props.Mass():.2f} mm3 ({props.Mass() / SPAN:.3f} mm2 x {SPAN}; table polygon {area:.3f} mm2)")
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPControl_Writer()
    assert w.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
    h = APIHeaderSection_MakeHeader(w.Model())
    h.SetName(TCollection_HAsciiString("spleen-c1-blade.step"))
    h.SetTimeStamp(TCollection_HAsciiString("2022-10-30T00:00:00"))  # fixed (the table's release) so reruns are byte-identical
    h.SetAuthorValue(1, TCollection_HAsciiString("VKI SPLEEN C1 table; derive_spleen_c1.py"))
    h.SetOrganizationValue(1, TCollection_HAsciiString("opencad"))
    h.Apply(w.Model())
    (case / "inputs").mkdir(exist_ok=True)
    step = case / "inputs/spleen-c1-blade.step"
    assert w.Write(str(step)) == IFSelect_RetDone
    shutil.copyfile(step, case / "truth/spleen-c1-blade.step")
    with (case / "inputs/spleen-c1-profile.csv").open("w", newline="") as f:
        f.write("# Source: VKI SPLEEN C1 database v5 (Zenodo 13712768, CC-BY-4.0), SPLEENC1_Geometry_Airfoil_2D_v1.xlsx; mm.\n"
                "# Frame: x axial, y pitchwise; LE (0,0), TE (47.614,-21.600); span 165 mm along +z.\n"
                "# S: cumulative polyline distance from the LE along each side (pressure 57.694 mm, suction 66.091 mm to the TE).\n")
        cw = csv.writer(f, lineterminator="\n")
        cw.writerow(["side", "x_mm", "y_mm", "S_mm"])
        for side in ("suction", "pressure"):
            for x, y, s in poly[side]:
                cw.writerow([side, f"{x:.6f}", f"{y:.6f}", f"{s:.6f}"])


def main(case: Path) -> int:
    raw = case / "truth/raw"
    poly = polyline(case)
    sl = {k: float(v[-1, 2]) for k, v in poly.items()}
    print(f"side lengths: pressure {sl['pressure']:.3f} mm, suction {sl['suction']:.3f} mm")
    blade(case, poly)
    for cid, tag in CASES.items():
        pt = rows(raw / f"SPLEEN_C1_NC_St000_{tag}_Blade_PT_s4970.xlsx")[1:]
        out, worst = [], 0.0
        for z, xc, sf, r in pt:
            side = "pressure" if sf < 0 else "suction"
            s_mm = abs(sf) * sl[side]
            p = poly[side]
            x_poly = float(np.interp(s_mm, p[:, 2], p[:, 0]))
            worst = max(worst, abs(x_poly / CAX - abs(xc)))
            out.append((math.copysign(s_mm, sf) if sf != 0 else 0.0, mach(min(r, 1.0)), side if sf != 0 else "leading_edge", sf, xc, r, z))
        out.sort(key=lambda t: t[0])
        dst = case / f"truth/{cid.lower()}-isentropic-mach.csv"
        with dst.open("w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["s_mm", "isentropic_mach", "side", "S_over_Sl", "x_over_cax", "ps_over_p01", "z_over_h"])
            for s, m, side, sf, xc, r, z in out:
                w.writerow([f"{s:.3f}", f"{m:.4f}", side, f"{sf:.6f}", f"{xc:.6f}", f"{r:.6f}", f"{z:.6f}"])
        pa = rows(raw / f"SPLEEN_C1_NC_St000_{tag}_PL06_L5HP_MeshOD_pa.xlsx")
        mid = [r for r in pa[1:] if abs(float(r[0]) - 0.5) < 1e-3][0]
        _, _, d, pitch, p06, ps6, ksi = (float(v) for v in mid[:7])
        inc = rows(raw / f"SPLEEN_C1_NC_St000_{tag}_PL02_C5HP_pa.xlsx")[1]
        ratios = [r for *_, r, _ in out]
        print(f"{cid}: {len(out)} taps -> {dst.name}; tap x/Cax vs polyline max diff {worst:.4f}; min Ps/P01 {min(ratios):.4f}"
              f" (M {mach(min(ratios)):.4f}); PL06 mid-span: P06/P01 {p06:.6f}, d {d:.4f} deg, exit angle {53.8 + d:.4f} deg,"
              f" Ps6/P01 {ps6:.6f}, ksi {ksi:.6f}; PL02 incidence {float(inc[2]):.4f} deg (inlet angle {37.3 + float(inc[2]):.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
