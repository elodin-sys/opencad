"""Rebuild the short MUR235 trajectory extract from registered native files, without a solver."""

import csv

import numpy as np
from scipy.spatial import cKDTree

from ls89_mean_heat import check, history, trajectory, window


def native_health(run, geom):
    points, sides, _ = geom
    wall = np.unique(np.concatenate(list(sides.values())))
    names, vol = check.su2.read_restart(run / "restart.dat")
    check.need(names == ["x", "y", "Density", "Momentum_x", "Momentum_y", "Energy", "Turb_Kin_Energy", "Omega"]
               and np.array_equal(vol[:, :2], points) and np.isfinite(vol).all(), "Wrong terminal SST volume")
    rho = vol[:, 2]
    velocity2 = np.sum(np.square(vol[:, 3:5] / rho[:, None]), axis=1)
    # The registered field-health operator includes turbulent kinetic energy in conserved energy.
    temp = (0.4 / 287.058) * (vol[:, 5] / rho - velocity2 / 2 - vol[:, 6])
    with (run / "history.csv").open(newline="") as f:
        records = csv.reader(f, skipinitialspace=True)
        columns = [c.strip() for c in next(records)]
        rows = np.asarray(list(records), dtype=float)
    check.need(len(set(columns)) == len(columns) == 43 and rows.shape == (50, 43)
               and np.isfinite(rows).all() and history.history_end(run / "history.csv", 50) == 49,
               "Incomplete native trajectory history")
    inlet, outlet = (rows[:, columns.index(k)] for k in ("MassFlowIn_1", "MassFlowOut_1"))
    return {"points": len(vol), "min_density": float(rho.min()), "min_temperature_K": float(temp.min()),
            "max_temperature_K": float(temp.max()), "min_k": float(vol[:, 6].min()), "min_omega": float(vol[:, 7].min()),
            "wall_max_speed_m_s": float(np.sqrt(velocity2[wall].max())),
            "min_station_mass_kg_s": float(min(inlet.min(), outlet.min())),
            "max_mass_fraction": float(np.max(abs(outlet - inlet) / abs(inlet)))}


def role(root, extension, reg, prior, grid, arm, level, geom):
    mode = "on" if arm == "guarded" else "off"
    name = grid + "-" + mode
    home = extension / "runs" / name
    run = home / "run"
    previous = level["arms"][arm]
    old_home = root / previous["directory"]
    old = check.read(check.checked(old_home / "return.json", previous["return_sha256"]))
    old_issue = check.read(check.checked(old_home / "issue.json", old["issue"]))
    check.need(prior["prior"][name] == {"issue": old["issue"], "return": previous["return_sha256"]},
               "Wrong historical role")
    verified = check.read(home / "verified.json")
    rec = check.read(check.checked(home / "return.json", verified["return"]))
    issue = check.read(check.checked(home / "issue.json", rec["issue"]))
    check.need(rec["status"] == 0 and (issue["role"], issue["grid"], issue["mode"], issue["count"], issue["updates"])
               == (name, grid, mode, 50, 50) and issue["registration"] == trajectory.REGISTRATION
               and issue["parent_issue"] == old["issue"] and issue["elf"] == reg["elf"]
               and issue["parent_elf"] == reg["old_elf"] == old_issue["elf"], "Wrong execution or lineage")
    for key, path in (("deck", run / "run.cfg"), ("mesh", home / "mesh.su2"), ("seed", run / "initial.dat"),
                      ("faces", run / "radial.pairs"), ("rank_script", run / "rank.py")):
        check.checked(path, issue[key])
    check.need(issue["mesh"] == level["mesh_sha256"] and issue["seed"] == level["seed_sha256"]
               and issue["faces"] == old_issue["faces"], "Wrong mesh, field or guarded face set")
    for f, digest in rec["files"].items():
        check.need("/" not in f, "Invalid returned filename")
        check.checked(run / f, digest)
    req = {"run.cfg", "rank.json", "native.log", "contact.tsv", "restart.dat", "history.csv", "surface_flow.dat"}
    req.update(f"surface_flow_{u - 1:06d}.dat" for u in range(2, 51))
    check.need(req <= set(rec["files"]) and rec["files"]["surface_flow.dat"] == rec["files"]["surface_flow_000049.dat"],
               "Missing or inconsistent native outputs")
    rank = check.read(run / "rank.json")
    check.need(rank["rank"] == 0 and rank["ranks"] == 1 and len(rank["bound_cpus"]) == 1
               and rank["sha"] == reg["elf"] and "Exit Success (SU2_CFD)" in (run / "native.log").read_text(),
               "Unverified solver or rank")
    old_cfg = check.physical(check.checked(old_home / "run/run.cfg", old_issue["deck"]).read_text())
    new_cfg = check.physical((run / "run.cfg").read_text())
    old_cfg["ITER"], old_cfg["OUTPUT_WRT_FREQ"] = "50", "( 50, 1 )"
    check.need(old_cfg == new_cfg and old_issue["command"].count("CONTACT_MODE=" + mode) == 1
               and issue["command"].count("CONTACT_MODE=" + mode) == 1, "Changed physical or numerical settings")
    for f in ("contact.tsv", "history.csv"):
        old_bytes = check.checked(old_home / "run" / f, old["files"][f]).read_bytes()
        check.need((run / f).read_bytes().startswith(old_bytes), "Native 25-update prefix differs")
    check.need(all(rec["files"][s] == old["files"][s] for s in
                   (f"surface_flow_{u - 1:06d}.dat" for u in range(2, 26))), "Historical numbered surface differs")
    health = native_health(run, geom)
    check.need(all(np.isclose(verified["health"][k], health[k], atol=1e-12, rtol=1e-14) for k in
                   ("max_mass_fraction", "min_density", "min_temperature_K", "min_k", "min_omega")),
               "Health scan differs from issued run")
    out, wall, pressure = observed(run, geom, name, rec, verified["return"], health)
    return out, wall, pressure


def terminal_pressure(path, geom, wall):
    points, sides, _ = geom
    surf, edges = check.su2.read_tecplot_surface(path)
    check.returned_wall(points, sides, surf, edges)
    lookup = cKDTree(np.stack((surf["x"], surf["y"]), axis=1))
    return surf["Pressure"][lookup.query(points[wall])[1]]


def observed(run, geom, role_name, rec, return_sha, health):
    means = [history.one_snapshot(run / f"surface_flow_{u - 1:06d}.dat", geom) for u in trajectory.UPDATES]
    _, sides, _ = geom
    wall = np.unique(np.concatenate(list(sides.values())))
    wall_pressure = terminal_pressure(run / "surface_flow.dat", geom, wall)
    out = {"role": role_name, "return_sha256": return_sha, "issue_sha256": rec["issue"],
           "history_sha256": rec["files"]["history.csv"], "restart_sha256": rec["files"]["restart.dat"],
           "mean_heat_W_m2_K": means, "health": health, "native_seconds": rec["wall_s"]}
    return out, wall, wall_pressure


def extract(root):
    root = root.resolve()
    old = trajectory.historical()
    through = root / old["study_directory"] / "through-fifty"
    extension = through / "issued-extension"
    reg = check.read(check.checked(extension / "registration.json", trajectory.REGISTRATION))
    prior = check.read(check.checked(through / "registration.json", reg["previous_registration"]))
    check.checked(extension / "method.json", reg["method"])
    check.checked(extension / "owner.py", reg["runner"])
    check.checked(through / "observation-ceiling/verified.json", reg["fixture_preflight"])
    levels = {}
    for grid in window.LEVEL_NAMES:
        level = old["levels"][grid]
        chart = root / level["chart_directory"]
        check.checked(chart / "mesh.su2", level["mesh_sha256"])
        geom = history.geometry(chart)
        arms, pressure = {}, {}
        for arm in window.ARM_NAMES:
            arms[arm], wall, pressure[arm] = role(root, extension, reg, prior, grid, arm, level, geom)
        delta = pressure["guarded"] - pressure["stock"]
        idx = int(np.argmax(abs(delta)))
        levels[grid] = {"factor": level["factor"], "cells": level["cells"], "arms": arms,
                        "terminal_blade_pressure": {"vertices": len(wall), "max_absolute_change_Pa": float(abs(delta[idx])),
                                                    "signed_change_at_max_Pa": float(delta[idx]), "global_vertex": int(wall[idx])}}
    return {"control": trajectory.CONTROL, "registration_sha256": trajectory.REGISTRATION, "unit": check.UNIT,
            "elf_sha256": reg["elf"], "previous_elf_sha256": reg["old_elf"], "updates": list(trajectory.UPDATES),
            "levels": levels}
