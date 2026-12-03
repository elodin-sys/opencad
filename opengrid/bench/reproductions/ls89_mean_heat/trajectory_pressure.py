"""Pointwise MUR235 blade-pressure changes on all numbered surfaces from updates 2–50."""

import hashlib
import json
from pathlib import Path

import numpy as np

from ls89_mean_heat import check, history, trajectory, wall_pressure, window


UPDATES = range(2, 51)
# Canonical JSON of the independently pinned trajectory-106.json.gz, irrespective of key order.
HISTORICAL_PACKET_SHA256 = "aebf908b159f64c58a513812d0f05653eabcb7066b15054549566ae12b64694c"
FIXTURE = Path(__file__).with_name("trajectory-pressure-106.json")
FIXTURE_SHA256 = "4b88b36916260871398c8b2130403fb772487b8d0d0d8ff407cbda0bfaa928d4"


def check_packet(packet):
    encoded = json.dumps(packet, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    check.need(hashlib.sha256(encoded).hexdigest() == HISTORICAL_PACKET_SHA256,
               "Blade-pressure comparison requires the original matched #106 reference packet")


def historical(packet):
    """Read the pressure summary for precisely the original #106 stock and guarded returns."""
    check_packet(packet)
    result = check.read(check.checked(FIXTURE, FIXTURE_SHA256))
    check.need(result["reference_packet_sha256"] == HISTORICAL_PACKET_SHA256
               and result["limit_fraction"] == wall_pressure.POINTWISE_PRESSURE_LIMIT,
               "Historical pressure reference or policy differs")
    return result


def grid_changes(grid, wall, samples):
    """Reduce each pair before moving on so every sample retains its own stock pressure."""
    worst = None
    exceeds = 0
    for update, (stock, candidate) in zip(UPDATES, samples, strict=True):
        result = wall_pressure.pointwise_pressure_change(wall, stock, candidate)
        node = result["worst_node"]
        index = wall.index(node)
        row = {"grid": grid, "update": update, "node": node, "fraction": result["max_relative_change"],
               "stock_Pa": float(stock[index]), "candidate_Pa": float(candidate[index])}
        if worst is None or row["fraction"] > worst["fraction"]:
            worst = row
        exceeds += result["nodes_exceeding"]
    return {"blade_nodes": len(wall), "paired_node_readings": len(UPDATES) * len(wall),
            "nodes_exceeding": exceeds, "passed": exceeds == 0, "worst": worst, "at_update_50": row}


def surfaces(home, entry, mesh_sha, grid, geom, wall):
    from ls89_mean_heat.trajectory_native import terminal_pressure

    ret = check.read(check.checked(home / "return.json", entry["return_sha256"]))
    issue = check.read(check.checked(home / "issue.json", entry["issue_sha256"]))
    check.need(ret["issue"] == entry["issue_sha256"] and ret["status"] == 0
               and issue["mesh"] == mesh_sha and issue["grid"] == grid and issue["count"] == issue["updates"] == 50,
               "Mismatched native blade-pressure return")
    for update in UPDATES:
        filename = f"surface_flow_{update - 1:06d}.dat"
        path = check.checked(home / "run" / filename, ret["files"][filename])
        yield terminal_pressure(path, geom, wall)


def native(root, packet, candidate_sources=None):
    """Read all paired native files; prospective role identities come from trajectory_candidate.measure."""
    check_packet(packet)
    root = Path(root)
    reference = trajectory.historical()
    issued = root / reference["study_directory"] / "through-fifty/issued-extension/runs"
    if candidate_sources is not None:
        check.need(set(candidate_sources["native_roles"]) == set(window.LEVEL_NAMES),
                   "Incomplete native pressure candidate mesh ladder")
    grids = {}
    for grid in window.LEVEL_NAMES:
        level = reference["levels"][grid]
        chart = root / level["chart_directory"]
        mesh_sha = level["mesh_sha256"]
        check.checked(chart / "mesh.su2", mesh_sha)
        geom = history.geometry(chart)
        wall = np.unique(np.concatenate(list(geom[1].values()))).tolist()
        stock = packet["levels"][grid]["arms"]["stock"]
        if candidate_sources is None:
            candidate = packet["levels"][grid]["arms"]["guarded"]
            home = issued / (grid + "-on")
        else:
            candidate = candidate_sources["native_roles"][grid]
            directory = Path(candidate["directory"])
            check.need(not directory.is_absolute() and ".." not in directory.parts, "Invalid candidate pressure directory")
            home = root / directory
        before = surfaces(issued / (grid + "-off"), stock, mesh_sha, grid, geom, wall)
        after = surfaces(home, candidate, mesh_sha, grid, geom, wall)
        row = grid_changes(grid, wall, zip(before, after, strict=True))
        row.update(mesh_sha256=mesh_sha, stock_return_sha256=stock["return_sha256"],
                   candidate_return_sha256=candidate["return_sha256"])
        grids[grid] = row
    return {"reference_packet_sha256": HISTORICAL_PACKET_SHA256, "first_update": UPDATES.start,
            "last_update": UPDATES[-1], "limit_fraction": wall_pressure.POINTWISE_PRESSURE_LIMIT,
            "grids": grids, "worst": max((r["worst"] for r in grids.values()), key=lambda r: r["fraction"]),
            "paired_node_readings": sum(r["paired_node_readings"] for r in grids.values()),
            "nodes_exceeding": sum(r["nodes_exceeding"] for r in grids.values()),
            "passed": all(r["passed"] for r in grids.values())}
