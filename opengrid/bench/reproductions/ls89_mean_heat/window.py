"""Check mesh uncertainty in a five-update LS-89 MUR235 whole-blade heat mean."""

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from opencad.sim import study

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import check, history


CONTROL = "ls-89/MUR235/five-update-mean-heat-mesh-uncertainty"
MEAN_HEAT_GCI_LIMIT = 0.056
ORIGINAL_GCI_LIMIT = 0.05
NONMONOTONE_SPREAD_LIMIT = 0.005  # The original numerical method's separate spread criterion.
FIXTURE = Path(__file__).with_name("window-104.json.gz")
FIXTURE_SHA256 = "cdccf8d5704da2f23ecacb52bbf3ffb8e2b968f2b6b9ab82669d2b7eeb545110"
ARM_NAMES = ("guarded", "stock")
LEVEL_NAMES = ("coarse", "middle", "fine")


def native_profiles(root, level, grid_name, arm_name, updates):
    """Recover the actual signed wall flux and signed arc from each authenticated Tecplot surface."""
    from scipy.spatial import cKDTree

    archive = root / level["chart_directory"]
    arm = level["arms"][arm_name]
    run = root / arm["directory"]
    returned = check.read(check.checked(run / "return.json", arm["return_sha256"]))
    issue = check.read(check.checked(run / "issue.json", returned["issue"]))
    expected_mode = "on" if arm_name == "guarded" else "off"
    check.need(returned["status"] == 0 and (issue["grid"], issue["mode"]) == (grid_name, expected_mode)
               and issue["mesh"] == level["mesh_sha256"] and issue["updates"] >= updates[-1],
               "Wrong native run, mesh or window")
    check.checked(archive / "mesh.su2", issue["mesh"])
    check.checked(run / "mesh.su2", issue["mesh"])
    deck = check.physical(check.checked(run / "run/run.cfg", issue["deck"]).read_text())
    check.need(deck["KIND_TURB_MODEL"] == "SST", "Different MUR235 turbulence model")
    check.need(issue["seed"] == level["seed_sha256"], "Different starting field")
    check.checked(run / "run/initial.dat", issue["seed"])
    points, sides, meta = history.geometry(archive)
    check.need(meta["cells"] == level["cells"], "Different grid size")
    profiles = {}
    for update in updates:
        name = f"surface_flow_{update - 1:06d}.dat"
        pin = arm["surfaces"][str(update)]
        check.need(returned["files"][name] == pin, "Surface differs from the original return")
        surf, edges = check.su2.read_tecplot_surface(check.checked(run / "run" / name, pin))
        check.returned_wall(points, sides, surf, edges)
        ordinary = check.su2.blade_series(surf, meta, points, sides, 182800., 413.3, 301.15, {"gamma": 1.4})
        profile = ordinary["heat_transfer_coefficient"]
        lookup = cKDTree(np.column_stack((surf["x"], surf["y"])))
        bottom, top = (lookup.query(points[sides[key]])[1] for key in ("bottom", "top"))
        suction, pressure = (bottom, top) if surf["Pressure"][bottom].mean() < surf["Pressure"][top].mean() else (top, bottom)
        flux = surf["Heat_Flux"][np.concatenate((pressure[::-1], suction[1:]))]
        check.need(np.array_equal(np.abs(flux) / (413.3 - 301.15), profile["y"]), "Wall chart disagrees with native heat reader")
        profiles[str(update)] = (profile["x"], flux.tolist())
    return profiles


def evaluate(packet, arm, native_root=None):
    check.need(packet["control"] == CONTROL and arm in ARM_NAMES, "Wrong heat control or arm")
    check.need(packet["units"] == {"signed_arc_mm": "mm", "signed_heat_flux_W_m2": "W/m2"}, "Wrong wall-flux units")
    updates = packet["updates"]
    check.need(len(updates) == 5 and all(type(u) is int and u > 0 for u in updates)
               and updates == list(range(updates[0], updates[0] + 5)), "Expected five consecutive native updates")
    records = []
    for name in LEVEL_NAMES:
        level = packet["levels"][name]
        branch = level["arms"][arm]
        fluxes = branch["signed_heat_flux_W_m2"]
        check.need(set(fluxes) == {str(u) for u in updates}, "Missing or extra native update")
        if native_root is not None:
            measured = native_profiles(native_root, level, name, arm, updates)
            check.need(all(measured[str(u)] == (level["signed_arc_mm"], fluxes[str(u)]) for u in updates),
                       "Portable wall extract differs from original surface")
        means = [check.mean({"x": level["signed_arc_mm"], "y": np.abs(fluxes[str(u)]) / (413.3 - 301.15)})
                 for u in updates]
        check.need(type(level["cells"]) is int and np.isfinite(level["factor"]), "Invalid grid size or factor")
        records.append({"label": name, "factor": level["factor"], "dim": 2, "cells": level["cells"],
                        "value": float(np.mean(means))})
    check.need(all(row["value"] > 0 and row["cells"] > 0 and row["factor"] > 0 for row in records)
               and all(a["cells"] < b["cells"] and a["factor"] > b["factor"] for a, b in zip(records, records[1:])),
               "Incomplete or non-refining heat ladder")
    # Only the spatial component is tested here. Each value is one five-update mean on a 2-D grid.
    result = study(records, expected=3, tolerance=MEAN_HEAT_GCI_LIMIT, formal_order=2,
                   mesh_spread_limit=NONMONOTONE_SPREAD_LIMIT)
    original = study(records, expected=3, tolerance=ORIGINAL_GCI_LIMIT, formal_order=2,
                     mesh_spread_limit=NONMONOTONE_SPREAD_LIMIT)
    check.need(result["gci"] is not None and np.isfinite(result["gci"]), "Missing mesh uncertainty")
    return {"control": CONTROL, "arm": arm, "updates": updates, "mesh_cells": result["cells"],
            "mean_heat_W_m2_K": result["values"], "convergence": result["convergence"],
            "observed_order": result["order"], "relative_gci": result["gci"], "relative_limit": MEAN_HEAT_GCI_LIMIT,
            "mesh_check_passed": result["resolved"], "prior_5_percent_mesh_check_passed": original["resolved"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=ARM_NAMES, default="guarded")
    parser.add_argument("--native-root", type=Path, help="OpenCAD archive root for verification against original surfaces")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--sha256", default=FIXTURE_SHA256, help="independently recorded fixture digest")
    args = parser.parse_args(argv)
    try:
        raw = args.fixture.read_bytes()
        check.need(hashlib.sha256(raw).hexdigest() == args.sha256, "Unexpected window fixture SHA-256")
        result = evaluate(json.loads(gzip.decompress(raw)), args.arm, args.native_root)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result["mesh_check_passed"] else 1
    except (OSError, ArithmeticError, ValueError, EOFError, KeyError, IndexError, TypeError) as error:
        print(json.dumps({"control": CONTROL, "error": str(error)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
