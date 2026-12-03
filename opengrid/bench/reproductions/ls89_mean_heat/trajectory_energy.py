"""Signed blade and passage heat from a public MUR235 steady RANS run."""
import argparse
import csv
import json
import math
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import check, history, trajectory, window


STATIONS = ("MassFlowIn_1", "MassFlowOut_1", "TotalEntahalpyIn_1", "TotalEnthalpyOut_1")


def passage_heat(m_in, m_out, h_in, h_out, *, require_forward=True):
    """W per metre of span. Keep the energy carried by unequal throughflows explicit."""
    check.need(all(math.isfinite(v) for v in (m_in, m_out, h_in, h_out)), "Nonfinite passage reading")
    forward = m_in > 0 and m_out > 0
    check.need(forward or not require_forward, "Missing positive passage throughflow")
    return {"advected_in_minus_out_W_m": m_in*h_in - m_out*h_out,
            "at_equal_inlet_flow_W_m": m_in * (h_in - h_out) if forward else None,
            "net_mass_times_outlet_enthalpy_W_m": (m_in - m_out) * h_out}


def wall_heat(points, sides, heat):
    # Both sides run from the same leading edge to the same trailing edge.
    bottom, top = sides["bottom"], sides["top"]
    check.need(bottom[0] == top[0] and bottom[-1] == top[-1], "Blade sides do not close")
    ring = np.r_[bottom, top[-2:0:-1]]
    check.need(len(np.unique(ring)) == len(ring), "Blade loop repeats a vertex")
    perimeter = points[ring]
    # A vertex's boundary normal sums the two incident half-segment normals.
    area = 0.5 * np.linalg.norm(np.roll(perimeter, -1, axis=0) - np.roll(perimeter, 1, axis=0), axis=1)
    check.need((area > 0).all() and np.isfinite(heat[ring]).all(), "Invalid wall heat or geometry")
    return float(area @ heat[ring])


def role(home, source, geom):
    record = check.read(check.checked(home / "return.json", source["return_sha256"]))
    issue = check.read(check.checked(home / "issue.json", source["issue_sha256"]))
    check.need(record["issue"] == source["issue_sha256"] and record["status"] == 0
               and issue["updates"] == 50, "Incomplete heat comparison role")
    files = record["files"]
    path = check.checked(home / "run/history.csv", files["history.csv"])
    with path.open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        header = [name.strip() for name in next(reader, [])]
        columns = [header.index(k) for k in STATIONS]
        rows = list(reader)
    check.need(len(rows) == 50 and history.history_end(path, 50) == 49, "Incomplete terminal station history")
    result = passage_heat(*(float(rows[-1][i]) for i in columns))
    points, sides, _ = geom
    surface, edges = check.su2.read_tecplot_surface(check.checked(home / "run/surface_flow.dat", files["surface_flow.dat"]))
    check.returned_wall(points, sides, surface, edges)
    wall = np.unique(np.concatenate(list(sides.values())))
    lookup = cKDTree(np.column_stack((surface["x"], surface["y"])))
    heat = np.empty(len(points))
    heat[wall] = surface["Heat_Flux"][lookup.query(points[wall])[1]]
    result["signed_blade_heat_W_m"] = wall_heat(points, sides, heat)
    result["return_sha256"] = source["return_sha256"]
    return result


def native(root, packet, candidate_sources=None):
    reference = trajectory.historical()
    issued = root / reference["study_directory"] / "through-fifty/issued-extension/runs"
    grids = {}
    for grid in window.LEVEL_NAMES:
        geom = history.geometry(root / reference["levels"][grid]["chart_directory"])
        arms = packet["levels"][grid]["arms"]
        before = role(issued / (grid + "-off"), arms["stock"], geom)
        if candidate_sources is None:
            after = role(issued / (grid + "-on"), arms["guarded"], geom)
        else:
            source = candidate_sources["native_roles"][grid]
            after = role(root / source["directory"], source, geom)
        change = {key: after[key] - before[key] for key in before if key.endswith("_W_m")}
        grids[grid] = {"stock": before, "comparison": after, "change_from_stock": change}
    return {"update": 50, "units": "W per metre of span", "grids": grids}


def heat_history(deck, station_file):
    """Read the signed integrated heat that SU2 can save without a per-update surface."""
    cfg = check.physical(deck.read_text())
    check.need(cfg["MARKER_MONITORING"].strip(" ()") == "blade", "Expected only the blade in TOTAL_HEATFLUX")
    last = history.history_end(station_file, int(cfg["ITER"]))
    with history.open_history(station_file) as stream:
        csv_rows = csv.reader(stream, skipinitialspace=True)
        header = [col.strip() for col in next(csv_rows)]
        check.need("HF" in header, "History needs the SU2 TOTAL_HEATFLUX field (HF)")
        columns = [header.index(k) for k in STATIONS]
        hf_column = header.index("HF")
        samples = []
        for index, row in enumerate(csv_rows):
            blade = float(row[hf_column])
            check.need(math.isfinite(blade), "Nonfinite signed blade heat")
            m_in, m_out, h_in, h_out = (float(row[i]) for i in columns)
            values = passage_heat(m_in, m_out, h_in, h_out, require_forward=False)
            samples.append({"update": index + 1, "signed_blade_heat_W_m": blade,
                            "inlet_flow_kg_s_m": m_in, "outlet_flow_kg_s_m": m_out,
                            "both_stations_flow_forward": m_in > 0 and m_out > 0, **values})
    check.need(len(samples) == last + 1, "History changed while reading")
    return {"units": "W per metre of span", "samples": samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read the signed blade heat and station energy transport at each MUR235 update.")
    parser.add_argument("--deck", type=Path, required=True, help="the native deck that produced the history")
    parser.add_argument("--history", type=Path, required=True, help="SU2 history with TURBO_PERF and TOTAL_HEATFLUX")
    args = parser.parse_args()
    try:
        print(json.dumps(heat_history(args.deck, args.history), allow_nan=False))
    except (OSError, ArithmeticError, ValueError, KeyError, IndexError, csv.Error) as error:
        parser.exit(2, f"{error}\n")
