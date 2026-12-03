"""Compare heat at each position on the LS-89 MUR235 blade across three passage meshes."""
import argparse
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import matched_spacing, spatial

FIXTURE = Path(__file__).with_name("fixed-passage-142.json.gz")
FIXTURE_SHA = "38eb99fbd83a3cd249ff337e106acbdbd1515cbc04a0592fb09d3c4eb381f84d"
ROLES = ("coarse", "middle", "fine")
LEVELS = ("0.64", "0.512", "0.4096")


def fixtures():
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError("Different LS-89 coarse heat profile")
    return json.loads(gzip.decompress(raw)), matched_spacing.load()


def local_result(geometry, profiles, cells):
    curves = {}
    for i, role in enumerate(ROLES):
        x = np.asarray(geometry[role]["arc_mm"], dtype=float)
        h = np.asarray(profiles[role], dtype=float)
        if (x.ndim != 1 or len(x) < 3 or h.shape != x.shape or not np.isfinite(x).all()
                or not np.isfinite(h).all() or (h < 0).any() or (np.diff(x) <= 0).any()):
            raise ValueError(f"Invalid native blade profile on the {role} grid")
        if not np.array_equal(x[[0, -1]], np.asarray(geometry["fine"]["arc_mm"])[[0, -1]]):
            raise ValueError(f"Incomplete common blade arc on the {role} grid")
        curves[LEVELS[i]] = dict(cells=cells[i], canonical=x, htc=h)
    return spatial.assess_chart(curves, LEVELS, "canonical")["full"]


def native_profile(path, geometry):
    from opencad.sim import su2

    match = re.fullmatch(r"surface_flow_([0-9]{6,})\.dat(?:\.gz)?", path.name)
    if not match:
        raise ValueError("Use the original numbered SU2 surface to identify the update")
    if hashlib.sha256((path.parent / "run.cfg").read_bytes()).hexdigest() != geometry["run.cfg"]:
        raise ValueError("Applied deck differs from the enrolled MUR235 experiment")
    with (path.parent / "input" / "mesh.su2").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != geometry["input/mesh.su2"]:
            raise ValueError("Passage mesh differs from the enrolled grid")
    raw = matched_spacing.decoded(path)
    fields, edges = su2.read_tecplot_surface(SimpleNamespace(read_text=raw.decode))
    xy = np.column_stack((fields["x"], fields["y"]))
    key = hashlib.sha256(xy.astype("<f8").tobytes() + edges.astype("<i8").tobytes()).hexdigest()
    if key != geometry["surface_geometry_sha256"]:
        raise ValueError("Blade coordinates or connectivity differ from the enrolled grid")
    step = int(match[1])
    histories = [p for name in ("history.csv", "history.csv.gz") if (p := path.parent / name).is_file()]
    if len(histories) != 1:
        raise ValueError("Need one native history beside the surface")
    columns = matched_spacing.read_columns(matched_spacing.decoded(histories[0]), step + 1)
    if [columns[k][step] for k in ("Time_Iter", "Outer_Iter", "Inner_Iter")] != [0, 0, step]:
        raise ValueError("History row has a different native iteration")
    flux = fields["Heat_Flux"][geometry["chart_rows"]]
    # SU2 sums signed flux using the dual face lengths and prints seven significant digits.
    weights = np.asarray(geometry["dual_length_m"])
    rounding = 0.5 * 10.0 ** (np.floor(np.log10(np.maximum(np.abs(flux[:-1]), 1e-300))) - 6)
    discrepancy = abs(np.dot(flux[:-1], weights) - columns["HF"][step])
    if not np.isfinite(discrepancy) or discrepancy > np.dot(weights, rounding) + 0.001:
        raise ValueError("Numbered blade surface disagrees with the signed heat in its history row")
    # The enrolled deck uses 413.3 K inlet total temperature and a 301.15 K wall.
    return step + 1, np.abs(flux) / (413.3 - 301.15), hashlib.sha256(raw).hexdigest()


def replay(surfaces=None):
    coarse, pair = fixtures()
    geometry = {**pair["geometry"], "coarse": coarse["geometry"]}
    profiles, hashes = {}, {}
    if surfaces is None:
        update = coarse["update"]
        profiles["coarse"], hashes["coarse"] = coarse["htc_W_m2K"], coarse["surface_sha256"]
        for role in matched_spacing.ROLES:
            p = pair["roles"][role]["profiles"][str(update)]
            profiles[role], hashes[role] = p["htc_W_m2K"], p["surface_sha256"]
    else:
        updates = set()
        for role, path in zip(ROLES, surfaces, strict=True):
            u, profiles[role], hashes[role] = native_profile(path, geometry[role])
            updates.add(u)
        if len(updates) != 1:
            raise ValueError("Different native updates on the three passage meshes")
        update = updates.pop()
    return {
        "case": "LS-89 public MUR235, fixed 0.4096 mm blade spacing and 0.8192 micrometre first layer",
        "update": update,
        "surface_sha256": hashes,
        "cells": dict(zip(ROLES, coarse["cells"], strict=True)),
        "heat": local_result(geometry, profiles, coarse["cells"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surfaces", nargs=3, type=Path, metavar=("COARSE", "MIDDLE", "FINE"),
                        help="numbered native surfaces from the same update with their original run.cfg files")
    parser.add_argument("--quantity", choices=("profile", "mean"), default="profile",
                        help="choose which measured quantity determines the exit status")
    args = parser.parse_args()
    try:
        result = replay(args.surfaces)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (KeyError, OSError, ValueError, IndexError) as exc:
        parser.error(str(exc))
    field = "resolved" if args.quantity == "profile" else "mean_numerically_resolved"
    return 0 if result["heat"][field] else 1


if __name__ == "__main__":
    sys.exit(main())
