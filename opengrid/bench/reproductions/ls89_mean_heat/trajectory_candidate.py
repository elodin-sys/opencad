"""Measure a separately issued three-grid LS-89 repair against the retained #106 stock."""

import re
from pathlib import Path

import numpy as np

from ls89_mean_heat import check, history, trajectory, trajectory_native, window

SCHEMA = "opencad.ls89-mean-heat-through-fifty-candidate/1"
# A new binary may implement the repair. Deck changes here are numerical controls.
NUMERICAL = {
    "NUM_METHOD_GRAD", "CFL_NUMBER", "CFL_ADAPT", "CFL_ADAPT_PARAM", "CFL_REDUCTION_TURB",
    "LINEAR_SOLVER", "LINEAR_SOLVER_PREC", "LINEAR_SOLVER_ERROR", "LINEAR_SOLVER_ITER",
    "CONV_NUM_METHOD_FLOW", "CONV_NUM_METHOD_TURB", "MUSCL_FLOW", "MUSCL_TURB",
    "SLOPE_LIMITER_FLOW", "VENKAT_LIMITER_COEFF", "LIMITER_ITER", "ENTROPY_FIX_COEFF",
    "TIME_DISCRE_FLOW", "TIME_DISCRE_TURB",
}


def numerical_changes(stock, candidate):
    changed = {k for k in stock.keys() | candidate.keys() if stock.get(k) != candidate.get(k)}
    check.need(changed <= NUMERICAL and changed <= candidate.keys(), "Changed physical, output or unknown deck setting")
    return {k: candidate[k] for k in sorted(changed)}


def comparable_command(command, mode):
    items = command.copy()
    check.need(items.count("-v") == 2 and items.count("--name") == items.count("-np") == 1
               and items[items.index("-np"):] == ["-np", "1", "python3", "rank.py"]
               and items.count("CONTACT_MODE=" + mode) == 1, "Wrong local execution or mode")
    items[items.index("--name") + 1] = "<container>"
    for flag in [i + 1 for i, value in enumerate(items) if value == "-v"]:
        _, separator, target = items[flag].partition(":")
        check.need(separator and target in ("/case", "/opt/su2/bin/SU2_CFD:ro"), "Wrong native mount target")
        items[flag] = "<source>:" + target
    items[items.index("CONTACT_MODE=" + mode)] = "CONTACT_MODE=<arm>"
    return items


def one_role(root, entry, grid, issued, archive, original, reference, registered, solver):
    geom = history.geometry(archive)
    check.checked(archive / "mesh.su2", original["mesh_sha256"])
    stock = reference["arms"]["stock"]
    stock_home = issued / "runs" / (grid + "-off")
    base = check.read(check.checked(stock_home / "return.json", stock["return_sha256"]))
    baseline = check.read(check.checked(stock_home / "issue.json", stock["issue_sha256"]))
    check.need(base["issue"] == stock["issue_sha256"] and base["status"] == 0, "Wrong stock return")
    base_config = check.physical(check.checked(stock_home / "run/run.cfg", baseline["deck"]).read_text())
    directory = Path(entry["directory"])
    check.need(not directory.is_absolute() and ".." not in directory.parts, "Expected native directory relative to root")
    home = root / directory
    run = home / "run"
    rec = check.read(check.checked(home / "return.json", entry["return_sha256"]))
    issue = check.read(check.checked(home / "issue.json", entry["issue_sha256"]))
    if "reuse_106" in entry:
        reuse = entry["reuse_106"]
        check.need(reuse in reference["arms"], "Unknown original arm")
        original_role = reference["arms"][reuse]
        check.need(entry["issue_sha256"] == original_role["issue_sha256"]
                   and entry["return_sha256"] == original_role["return_sha256"], "Reused role differs from original")
        role_registration = trajectory.REGISTRATION
    else:
        role_registration = registered
    mode = issue["mode"]
    role = grid + "-" + mode
    check.need(mode in ("on", "off", "candidate") and issue["grid"] == grid and issue["role"] == role
               and issue["registration"] == role_registration and issue["elf"] == solver
               and issue["updates"] == issue["count"] == 50 and rec["issue"] == entry["issue_sha256"]
               and rec["status"] == 0, "Wrong candidate role, length, solver or registration")
    check.need(issue["mesh"] == original["mesh_sha256"] and issue["seed"] == original["seed_sha256"],
               "Candidate needs the same original grid and starting field")
    check.checked(home / "mesh.su2", issue["mesh"])
    check.checked(run / "initial.dat", issue["seed"])
    config = check.physical(check.checked(run / "run.cfg", issue["deck"]).read_text())
    numerical = numerical_changes(base_config, config)
    check.need(comparable_command(issue["command"], mode) == comparable_command(baseline["command"], "off")
               and issue["rank_script"] == baseline["rank_script"], "Wrong execution or rank recorder")
    check.checked(run / "rank.py", issue["rank_script"])
    # Roster selection is part of a repair. Authenticate it separately from the unchanged physical mesh.
    check.need(issue["faces"] == entry["numerical_roster_sha256"], "Issued numerical face roster differs from selection")
    roster = np.loadtxt(check.checked(run / "radial.pairs", issue["faces"]), dtype=int, ndmin=2)
    check.need(roster.shape[1] == 2 and len(roster) > 0 and np.all((roster >= 0) & (roster < len(geom[0])))
               and np.all(roster[:, 0] != roster[:, 1]) and len(np.unique(np.sort(roster, axis=1), axis=0)) == len(roster),
               "Invalid numerical face roster")
    files = rec["files"]
    req = {"run.cfg", "native.log", "history.csv", "rank.json", "surface_flow.dat", "restart.dat"}
    req.update(f"surface_flow_{u-1:06d}.dat" for u in range(2, 51))
    check.need(req <= files.keys() and files["run.cfg"] == issue["deck"]
               and files["surface_flow.dat"] == files["surface_flow_000049.dat"], "Incomplete native candidate")
    for filename in req:
        check.checked(run / filename, files[filename])
    rank = check.read(run / "rank.json")
    check.need(rank["sha"] == solver and rank["ranks"] == 1 and rank["rank"] == 0 and len(rank["bound_cpus"]) == 1
               and type(rank["bound_cpus"][0]) is int and rank["bound_cpus"][0] >= 0
               and "Exit Success (SU2_CFD)" in (run / "native.log").read_text(), "Missing native execution witness")
    health = trajectory_native.native_health(run, geom)
    candidate, wall, pressure = trajectory_native.observed(run, geom, role, rec, entry["return_sha256"], health)
    stock_surface = check.checked(stock_home / "run/surface_flow.dat", base["files"]["surface_flow.dat"])
    stock_pressure = trajectory_native.terminal_pressure(stock_surface, geom, wall)
    delta = pressure - stock_pressure
    j = int(np.argmax(abs(delta)))
    return {"branch": candidate, "numerical_roster_sha256": issue["faces"], "terminal_blade_pressure": {"vertices": len(wall), "global_vertex": int(wall[j]),
            "max_absolute_change_Pa": float(abs(delta[j])), "signed_change_at_max_Pa": float(delta[j])}}, numerical, mode


def measure(path, pin, root, historical_packet):
    manifest = check.read(check.checked(path, pin))
    check.need(manifest["schema"] == SCHEMA and set(manifest["roles"]) == set(window.LEVEL_NAMES)
               and re.fullmatch("[0-9a-f]{64}", manifest["registration_sha256"])
               and re.fullmatch("[0-9a-f]{64}", manifest["elf_sha256"]), "Incomplete candidate manifest")
    old = trajectory.historical()
    issued = root / old["study_directory"] / "through-fifty/issued-extension"
    rows, edits, modes = {}, [], []
    for grid in window.LEVEL_NAMES:
        geom = old["levels"][grid]
        rows[grid], edit, mode = one_role(root, manifest["roles"][grid], grid, issued, root / geom["chart_directory"],
                                          geom, historical_packet["levels"][grid], manifest["registration_sha256"],
                                          manifest["elf_sha256"])
        edits.append(edit)
        modes.append(mode)
    check.need(edits[0] == edits[1] == edits[2] and len(set(modes)) == 1, "Candidate repair differs between levels")
    sources = {"manifest_sha256": pin, "registration_sha256": manifest["registration_sha256"],
               "elf_sha256": manifest["elf_sha256"], "numerical_deck_changes": edits[0],
               "mode": modes[0], "native_roles": {g: {**manifest["roles"][g],
                   "numerical_roster_sha256": rows[g]["numerical_roster_sha256"],
                   "terminal_restart_sha256": rows[g]["branch"]["restart_sha256"]} for g in window.LEVEL_NAMES}}
    return rows, sources
