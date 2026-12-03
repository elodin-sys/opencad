"""Prepare and read the factor-one synthetic cascade SU2 Euler preflight."""

import argparse
import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path

GAMMA, R, MACH, TOTAL_P, TOTAL_T = 1.4, 287.058, 0.20, 101325.0, 300.0
STATIC_T = TOTAL_T / (1 + (GAMMA - 1) * MACH**2 / 2)
STATIC_P = TOTAL_P * (STATIC_T / TOTAL_T) ** (GAMMA / (GAMMA - 1))
DYNAMIC_P = 0.5 * GAMMA * STATIC_P * MACH**2


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(case, fixture):
    import opengrid

    case.mkdir(parents=True, exist_ok=False)
    source, spec = fixture / "camber-case.json", fixture / "mesh-spec.json"
    mesh = opengrid.mesh_section(source.read_text(), spec.read_text())
    meta = json.loads(mesh.metadata_json())
    require(meta["quality"]["verdict"] in {"PASS", "PASS_WITH_NOTES"}, "OpenGrid rejected this mesh")
    opengrid.write_section_su2(mesh, case / "mesh.su2", case / "writer.cfg")
    tags = [
        v for v in (case / "writer.cfg").read_text().splitlines() if v.startswith(("MARKER_EULER=", "MARKER_PERIODIC="))
    ]
    periodic = next(v for v in tags if v.startswith("MARKER_PERIODIC="))
    names = [v.strip() for v in periodic.split("(", 1)[1].split(")", 1)[0].split(",")]
    require(
        names[:2] == ["periodic1", "periodic2"]
        and all(math.isclose(float(x), y, abs_tol=1e-13) for x, y in zip(names[2:], [0] * 7 + [0.08, 0], strict=True))
        and len(tags) == 2
        and "blade" in next(v for v in tags if v.startswith("MARKER_EULER=")),
        "Writer did not supply the expected slip marker and real translation",
    )
    cfg = f"""SOLVER= EULER
MATH_PROBLEM= DIRECT
RESTART_SOL= NO
MESH_FILENAME= mesh.su2
MESH_FORMAT= SU2
FLUID_MODEL= STANDARD_AIR
GAMMA_VALUE= {GAMMA}
GAS_CONSTANT= {R}
REF_DIMENSIONALIZATION= DIMENSIONAL
FREESTREAM_OPTION= TEMPERATURE_FS
INIT_OPTION= TD_CONDITIONS
MACH_NUMBER= {MACH}
AOA= 0
FREESTREAM_PRESSURE= {STATIC_P:.15g}
FREESTREAM_TEMPERATURE= {STATIC_T:.15g}
INLET_TYPE= TOTAL_CONDITIONS
MARKER_INLET= ( inlet, {TOTAL_T}, {TOTAL_P}, 1, 0, 0 )
MARKER_OUTLET= ( outlet, {STATIC_P:.15g} )
MARKER_ANALYZE= ( inlet, outlet )
MARKER_ANALYZE_AVERAGE= MASSFLUX
MARKER_PLOTTING= ( blade )
MARKER_MONITORING= ( blade )
NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES
CONV_NUM_METHOD_FLOW= JST
JST_SENSOR_COEFF= ( 0.5, 0.02 )
TIME_DISCRE_FLOW= EULER_IMPLICIT
CFL_NUMBER= 5
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.5, 1.05, 2.0, 100.0, 0.1, 0 )
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ILU_FILL_IN= 0
LINEAR_SOLVER_ERROR= 0.01
LINEAR_SOLVER_ITER= 30
MGLEVEL= 0
ITER= 4000
CONV_FIELD= RMS_DENSITY
CONV_RESIDUAL_MINVAL= -7
CONV_STARTITER= 10
SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, AVG_CFL, SURFACE_MASSFLOW )
SCREEN_WRT_FREQ_INNER= 100
HISTORY_OUTPUT= ( ITER, RMS_RES, FLOW_COEFF, FLOW_COEFF_SURF )
HISTORY_WRT_FREQ_INNER= 1
CONV_FILENAME= history
OUTPUT_FILES= ( RESTART_ASCII )
VOLUME_OUTPUT= ( COORDINATES, SOLUTION )
OUTPUT_WRT_FREQ= 1000
RESTART_FILENAME= restart_flow.dat
"""
    (case / "run.cfg").write_text(cfg + "\n".join(tags) + "\n")
    return {
        "cells": mesh.cell_count,
        "quality": meta["quality"]["verdict"],
        "semantic_mesh_sha256": mesh.semantic_sha256,
        "extension": sha(Path(opengrid._opengrid.__file__)),
        "fixture": sha(source),
        "spec": sha(spec),
        "mesh": sha(case / "mesh.su2"),
        "config": sha(case / "run.cfg"),
        "markers": tags,
    }


def mesh_stations(mesh):
    lines = iter(mesh.read_text().splitlines())
    require(next(lines).strip() == "NDIME= 2", "Expected 2D native SU2 mesh")

    def count(row):
        return int(row.split("=")[1].split()[0])

    for _ in range(count(next(lines))):
        next(lines)
    xy = {}
    for _ in range(count(next(lines))):
        x, y, i = next(lines).split()
        xy[int(i)] = float(x), float(y)
    stations = {}
    for _ in range(count(next(lines))):
        name = next(lines).split("=")[1].strip()
        edges = [next(lines).split() for _ in range(count(next(lines)))]
        if name not in {"inlet", "outlet"}:
            continue
        x_station, sign = (-0.105, -1) if name == "inlet" else (0.205, 1)
        weights = defaultdict(float)
        for kind, a, b in edges:
            require(kind == "3", "Expected line segment")
            a, b = int(a), int(b)
            require(all(abs(xy[i][0] - x_station) < 1e-12 for i in (a, b)), "Station off registered plane")
            half = sign * abs(xy[a][1] - xy[b][1]) / 2
            weights[a] += half
            weights[b] += half
        require(abs(sum(weights.values()) - sign * 0.08) < 1e-12, "Incomplete pitch coverage")
        stations[name] = dict(weights)
    require(set(stations) == {"inlet", "outlet"}, "Station markers missing")
    return xy, stations


def primitive(rho, mx, my, energy):
    require(math.isfinite(rho) and rho > 0, "Invalid native density")
    u, v = mx / rho, my / rho
    p = (GAMMA - 1) * (energy - 0.5 * rho * (u * u + v * v))
    require(rho > 0 and p > 0 and all(map(math.isfinite, (rho, u, v, p))), "Invalid native conserved state")
    mach2 = rho * (u * u + v * v) / (GAMMA * p)
    return rho, u, v, p * (1 + 0.5 * (GAMMA - 1) * mach2) ** (GAMMA / (GAMMA - 1))


def station(samples):
    terms = [(area * rho * u, u, v, p0) for area, (rho, u, v, p0) in samples]
    flux = math.fsum(t[0] for t in terms)
    require(flux != 0, "No net station flux")
    u, v, p0 = [math.fsum(t[0] * t[i] for t in terms) / flux for i in (1, 2, 3)]
    return {
        "mass_kg_s_per_m": flux,
        "u_m_s": u,
        "v_m_s": v,
        "angle_deg": math.degrees(math.atan2(v, u)),
        "total_pressure_Pa": p0,
        "reverse_points": sum(t[0] * flux < 0 for t in terms),
    }


def difference(a, b):
    return {
        "turning_deg": b["angle_deg"] - a["angle_deg"],
        "loss_coefficient": (a["total_pressure_Pa"] - b["total_pressure_Pa"]) / DYNAMIC_P,
    }


def controls():
    rho, u, v, p = 1.2, 61.0, 9.0, 100000.0
    state = primitive(rho, rho * u, rho * v, p / (GAMMA - 1) + 0.5 * rho * (u * u + v * v))
    a, b = [station([(sign * 0.02, state), (sign * 0.06, state)]) for sign in (-1, 1)]
    require(
        a["mass_kg_s_per_m"] < 0 < b["mass_kg_s_per_m"]
        and abs(a["angle_deg"] - math.degrees(math.atan2(v, u))) < 1e-12
        and max(map(abs, difference(a, b).values())) < 1e-12,
        "Uniform oblique control failed",
    )
    reverse = station([(1.0, (1.0, 2.0, 1.0, 101000.0)), (1.0, (1.0, -1.0, 4.0, 100000.0))])
    require(
        reverse["reverse_points"] == 1 and reverse["v_m_s"] == -2.0 and reverse["total_pressure_Pa"] == 102000.0,
        "Signed backflow control failed",
    )
    return {"uniform_oblique": True, "signed_backflow": True, "reference_q_Pa": DYNAMIC_P}


def records(path):
    with path.open(newline="") as stream:
        table = csv.reader(stream, skipinitialspace=True)
        names = [s.strip().strip('"') for s in next(table)]
        for row in table:
            if row:
                yield dict(zip(names, map(float, row), strict=True))


def measure(case):
    xy, stations = mesh_stations(case / "mesh.su2")
    selected = set(stations["inlet"]) | set(stations["outlet"])
    saved = {}
    rows = 0
    for row in records(case / "restart_flow.csv"):
        point = int(row["PointID"])
        require(
            point == rows and math.dist(xy[point], (row["x"], row["y"])) < 1e-10,
            "Restart ordering or coordinates disagree with mesh",
        )
        value = primitive(row["Density"], row["Momentum_x"], row["Momentum_y"], row["Energy"])
        if point in selected:
            saved[point] = value
        rows += 1
    require(rows == len(xy), "Incomplete native volume restart")
    history = list(records(case / "history.csv"))
    last = history[-1]
    result = {}
    for name, weights in stations.items():
        s = station([(area, saved[point]) for point, area in weights.items()])
        native = last[f"Avg_Massflow({name})"]
        s["native_inward_kg_s_per_m"] = native
        s["native_total_pressure_Pa"] = last[f"Avg_TotalPress({name})"]
        s["native_mass_relative_error"] = abs(native + s["mass_kg_s_per_m"]) / abs(native)
        s["pitch_m"] = abs(sum(weights.values()))
        result[name] = s
    inlet, outlet = result["inlet"], result["outlet"]
    flux_in, flux_out = (s["mass_kg_s_per_m"] for s in (inlet, outlet))
    require(flux_in < 0 < flux_out, "Wrong native station direction")
    imbalance = abs(flux_in + flux_out) / abs(flux_in)
    log = (case / "solve.log").read_text()
    require("Exit Success (SU2_CFD)" in log, "Incomplete native run; history and restart may cover different updates")
    match = re.search(r"Matched (\d+) points with a max distance of: ([.0-9eE+-]+)\.", log)
    require(match and int(match[1]) > 0 and float(match[2]) < 1e-12, "Missing native periodic map")
    converged = "All convergence criteria satisfied" in log
    passed = (
        converged
        and last["rms[Rho]"] <= -7
        and imbalance <= 0.002
        and all(s["native_mass_relative_error"] <= 1e-5 for s in result.values())
    )
    return dict(
        stations=result,
        **difference(inlet, outlet),
        volume_points=rows,
        native_iterations=len(history),
        reference_dynamic_pressure_Pa=DYNAMIC_P,
        nominal_isentropic_Mach=MACH,
        native_converged=converged,
        native_periodic_nodes=int(match[1]),
        native_max_periodic_mismatch_m=float(match[2]),
        first_rms_density=history[0]["rms[Rho]"],
        best_rms_density=min(row["rms[Rho]"] for row in history),
        native_loss_range_last_250=[
            fn((row["Avg_TotalPress(inlet)"] - row["Avg_TotalPress(outlet)"]) / DYNAMIC_P for row in history[-250:])
            for fn in (min, max)
        ],
        last_rms_density=last["rms[Rho]"],
        relative_mass_imbalance=imbalance,
        preflight_passed=passed,
        grid_convergence_assessed=False,
        source_sha256={
            n: sha(case / n) for n in ("mesh.su2", "run.cfg", "restart_flow.csv", "history.csv", "dry.log", "solve.log")
        },
    )


def run(case):
    from opencad.sim import runtime

    case = case.resolve()
    image = "opencad/su2:8.5.0"
    accepted_digest = "9de8dcae94d05e70aa3046fd43d9fedccb763b86bda699a2a36746f182b5d826"
    require(runtime.digest(image, "container") == accepted_digest, "Local SU2 image differs")
    require(
        not any((case / n).exists() for n in ("dry.log", "solve.log", "history.csv", "restart_flow.csv")),
        "Use a fresh prepared case and retain the earlier native outputs",
    )
    env = {
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMPI_ALLOW_RUN_AS_ROOT": "1",
        "OMPI_ALLOW_RUN_AS_ROOT_CONFIRM": "1",
        "OMPI_MCA_osc": "pt2pt",
        "OMPI_MCA_btl_vader_single_copy_mechanism": "none",
    }
    reports = {}
    for role, args, seconds in (("dry", ["SU2_CFD", "-d", "run.cfg"], 18), ("solve", ["SU2_CFD", "run.cfg"], 180)):
        result = runtime.run(
            image,
            ["timeout", "-k", "4", str(seconds), *args],
            mounts={case: "/case"},
            workdir="/case",
            cpus=1,
            memory="2G",
            env=env,
            timeout=seconds + 15,
            rt="container",
            log=case / f"{role}.log",
        )
        (case / f"{role}.json").write_text(json.dumps(result, indent=2) + "\n")
        require(result["code"] == 0, f"SU2 {role} exited with {result['code']}; see {role}.log")
        reports[role] = result
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action", required=True)
    prep = cmd.add_parser("stage")
    prep.add_argument("case", type=Path)
    prep.add_argument("fixture", type=Path)
    cmd.add_parser("controls")
    launch = cmd.add_parser("run")
    launch.add_argument("case", type=Path)
    read = cmd.add_parser("read")
    read.add_argument("case", type=Path)
    args = parser.parse_args()
    if args.action == "stage":
        report = stage(args.case, args.fixture)
    elif args.action == "run":
        report = run(args.case)
    elif args.action == "read":
        report = measure(args.case)
    else:
        report = controls()
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
