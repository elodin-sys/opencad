"""Replay the public LS-89 solver stability window and measure the separate terminal pressure load."""
import csv
import gzip
import hashlib
import io
import json
import math
import re
import struct
import zipfile
from pathlib import Path

import numpy as np
from operating_response import surface_fields

BUNDLE = Path(__file__).with_name("startup-windows.zip")
BUNDLE_SHA = "8334dbf986c6f773d16d93640ede878229982e37ecca5bd1d57919db1f1a7934"
LIMITS = {"run.cfg": 8192, "guest.json": 1 << 20, "history.csv": 5 << 20, "native.log": 2 << 20,
          "surface_flow.dat": 1 << 20, "restart.dat": 6 << 20}
REQUIRED = {"run.cfg", "guest.json", "history.csv", "native.log"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def limited(path, limit, pin):
    require(path.stat().st_size <= limit, f"Oversized {path.name}")
    raw = path.read_bytes()
    require(digest(raw) == pin, f"SHA-256 mismatch for {path.name}")
    if path.suffix == ".gz":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as source:
            raw = source.read(limit + 1)
        require(len(raw) <= limit, f"Oversized decompressed {path.name}")
    return raw


def candidate_files(index, pin, window):
    """Issuer-pinned native outputs; compressed paths hash the bytes stored on disk."""
    packet = json.loads(limited(index, 16384, pin))
    require((packet["case"], packet["condition"], packet["updates"]) == ("ls-89", "MUR43", window),
            "Different case, operating condition or requested window")
    require(re.fullmatch("[0-9a-f]{64}", packet["solver_sha256"]), "Missing issued ELF identity")
    files = packet["files"]
    require(REQUIRED <= files.keys() <= LIMITS.keys(), "Missing or unexpected native files")
    result = {}
    for name, record in files.items():
        path = (index.parent / record["path"]).resolve()
        require(path.is_relative_to(index.parent.resolve()), "Return path leaves the issued directory")
        result[name] = limited(path, LIMITS[name], record["sha256"])
    return result, packet["solver_sha256"]


def observed_history(raw, columns, target):
    reader = csv.reader(io.StringIO(raw.decode()), skipinitialspace=True)
    require([x.strip() for x in next(reader, [])] == columns, "Different native history columns or order")
    rows = 0
    invalid = None
    zeros = {"In": 0, "Out": 0}
    terminal = {}
    for index, line in enumerate(reader):
        require(index < target and len(line) == len(columns), "Overlong or incomplete native row")
        row = dict(zip(columns, map(float, line), strict=True))
        require(row["Inner_Iter"] == index and row["Time_Iter"] == row["Outer_Iter"] == 0,
                "Missing, repeated or wrong-phase native row")
        rows += 1
        if not all(map(math.isfinite, row.values())):
            invalid = invalid or f"Nonfinite native field at row {index}"
            continue
        for side in zeros:
            p, rho, total, static = (row[f"{v}{side}_1"] for v in ("Pressure", "Density", "TotTemperature", "Temperature"))
            zeros[side] += int(static == 0)
            if min(p, rho, total) <= 0 or static < 0:
                invalid = invalid or f"Nonpositive physical station state at row {index}"
                continue
            derived = p / (rho * 287.058)
            if not math.isfinite(derived):
                invalid = invalid or f"Invalid ideal-gas temperature at row {index}"
                continue
            terminal[side] = {"static_pressure_Pa": p, "density_kg_m3": rho, "mass_flow_kg_s_m": row[f"MassFlow{side}_1"],
                              "native_total_temperature_K": total, "native_static_temperature_K": static or None,
                              "derived_static_temperature_K": derived}
    return {"rows": rows, "last_index": rows - 1 if rows else None, "channels": len(columns), "physical_error": invalid,
            "unavailable_static_temperature_rows": zeros, "last_finite_station_values": terminal}


def clocks_and_ranks(g, count):
    wall = g["native_wall_s"]
    require(math.isfinite(wall) and wall > 0, "Invalid native wall clock")
    prev_rows, prev_s = -1, -1
    for rows, elapsed in g["elapsed_by_history_row"]:
        require(isinstance(rows, int) and prev_rows < rows <= count and math.isfinite(elapsed)
                and 0 <= elapsed <= wall and elapsed > prev_s, "Inconsistent observed history clock")
        prev_rows, prev_s = rows, elapsed
    require(prev_rows > 0, "No independently timed native rows")
    ranks = {str(i) for i in range(15)}
    observed = g["advancing_after_first_history"]
    require(set(observed) == ranks and len(set(observed.values())) == 15 and
            all(g["affinity"].get(rank) == [cpu] and g["tick_deltas"].get(rank, 0) > 0 for rank, cpu in observed.items())
            and g["distinct_all_ranks_cpu_samples_during_history"] > 0, "Missing 15 advancing, separately bound ranks")
    return {"native_wall_s": wall, "last_observed_row_count": prev_rows, "last_observed_at_s": prev_s, "advancing_ranks": 15}


def volume(raw):
    require(len(raw) >= 20, "Truncated restart header")
    magic, n, points, _, _ = struct.unpack_from("<5i", raw)
    require((magic, n, points) == (535532, 8, 82782) and len(raw) == 20 + 33*n + 8*n*points, "Wrong restart size or mesh")
    names = [raw[20+33*i:20+33*(i+1)].split(b"\0")[0].decode() for i in range(n)]
    require(names == ["x", "y", "Density", "Momentum_x", "Momentum_y", "Energy", "Turb_Kin_Energy", "Omega"],
            "Different gas or turbulence fields")
    values = np.frombuffer(raw, dtype="<f8", offset=20+33*n).reshape(points, n)
    rho, mx, my, energy, k, omega = values[:, 2:].T
    require(np.isfinite(values).all() and (rho > 0).all() and (k > 0).all() and (omega > 0).all(), "Invalid terminal state")
    pressure = 0.4 * (energy - (mx*mx + my*my)/(2*rho) - rho*k)
    temperature = pressure / (rho*287.058)
    require(np.isfinite(temperature).all() and (temperature > 0).all() and np.isfinite(pressure).all(), "Invalid gas temperature")
    return {"source": "native restart", "points": points, "pressure_Pa": [float(pressure.min()), float(pressure.max())],
            "temperature_K": [float(temperature.min()), float(temperature.max())], "sha256": digest(raw)}


def evaluate(ref, window, files, solver, pressure_load):
    original = ref["windows"][str(window)]
    g = json.loads(files["guest.json"])
    require(digest(files["run.cfg"]) == original["raw"]["run.cfg"], "Different original cold operating deck or iteration cap")
    require(g["mesh_sha256"] == ref["mesh_sha256"] and g["elf_sha256"] == solver and
            g["command"] == ["mpirun", "-np", "15", "SU2_CFD", "run.cfg"], "Wrong mesh, ELF or MPI command")
    log = files["native.log"].decode()
    require("No restart solution" in log, "Native cold start not observed")
    h = observed_history(files["history.csv"], ref["history_columns"], window)
    timing = clocks_and_ranks(g, h["rows"])
    failure = h["physical_error"]
    if g["returncode"] or g["timed_out"] or g.get("guard") or "NaN detected" in log or "Exit Success (SU2_CFD)" not in log:
        failure = failure or g.get("guard") or "Native execution did not complete cleanly"
    if h["rows"] != window:
        failure = failure or "Target failure window was not fully observed"
    load = {"status": "unavailable"}
    if not failure:
        screen = re.findall(r"^\|\s*(\d+)\s*\|\s*[-+.\deE]+\|\s*[-+.\deE]+\|", log, re.M)
        require(screen and int(screen[-1]) == window - 1, "Native log does not corroborate the terminal history row")
        require(timing["last_observed_row_count"] == window, "Timing coverage ends before the terminal update")
        key, by_xy = surface_fields(files["surface_flow.dat"].decode(), validate_flow=True)
        require(key == ref["surface_topology_sha256"], "Changed surface coordinates or connectivity on the factor-0.5 mesh")
        ports = []
        for port in ref["ports"]:
            a, b = (by_xy[tuple(x)] for x in port["edge_m"])
            ports.append({"xy_mm": port["xy_mm"], "pressure_status": "available",
                          "static_pressure_pa": a + port["fraction"] * (b-a)})
        load = pressure_load(ports)
    return {"case": "ls-89", "condition": "MUR43", "requested_updates": window, "native_exit": g["returncode"],
            "row_window": "failed" if failure else "passed", "reason": failure, "history": h, "time": timing,
            "pressure_load": load, "official_score_assessed": False, "solver_sha256": solver, "mesh_sha256": g["mesh_sha256"],
            "native_stop_at_iteration_cap": "before convergence" in log and "Maximum number of iterations reached" in log}


def replay(window, index, pin, pressure_load, require_load=False):
    with zipfile.ZipFile(io.BytesIO(limited(BUNDLE, (1 << 20) - 1, BUNDLE_SHA))) as z:
        ref = json.loads(z.read("reference.json"))
        for legacy in ref["legacy"]:
            raw = z.read(legacy["member"])
            indices = re.findall(rb"^\|\s*(\d+)\s*\|\s*[-+.\deE]+\|\s*[-+.\deE]+\|", raw, re.M)
            require(digest(raw) == legacy["sha256"] and legacy["native_error"].encode() in raw and
                    [int(i) for i in indices] == list(range(0, legacy["last_printed_native_index"] + 1, 50)),
                    "Changed historical native failure")
        original = ref["windows"][str(window)]
        if index:
            files, solver = candidate_files(index, pin, window)
        else:
            files = {k: z.read(f"{window}/{k}") for k in original["raw"]}
            require(all(digest(v) == original["raw"][k] for k, v in files.items()), "Changed original native evidence")
            solver = ref["canonical_solver_sha256"]
    out = evaluate(ref, window, files, solver, pressure_load)
    if "restart.dat" in files:
        out["terminal_volume"] = volume(files["restart.dat"])
    elif not index:
        out["terminal_volume"] = {"source": "previously verified full-volume scan", "points": 82782,
                                  "sha256": original["native_volume_sha256"], "temperature_K": original["temperature_K"],
                                  "pressure_Pa": original["pressure_Pa"]}
    else:
        out["terminal_volume"] = {"source": "unavailable"}
    out.update(source="candidate" if index else "archived native return", source_sha256=pin or original["receipt_sha256"],
               legacy_failures=ref["legacy"], last_reduced_CFL_history=ref["last_legacy_history"],
               nominal_064_force_N_m=ref["nominal_factor_064_force_N_m"])
    code = int(out["row_window"] == "failed")
    if require_load and not code:
        code = int(out["pressure_load"]["status"] != "passed")
    return out, code
