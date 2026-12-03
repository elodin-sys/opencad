"""Replay whole-wall MUR235 mesh uncertainty from a caller's completed ordinary SU2 return."""

import argparse
import hashlib
import itertools
import json
import math
import re
from pathlib import Path

import numpy as np

from opencad.sim import study, su2

LEVELS = ("1", "0.8", "0.64")
OBS = "heatTransferMUR235"
SECTION = "3d99de33b5e6ce69df7daaa90b3b48754729c3e7b50784beb85e2eb88e6865a7"
UNIT = "W/m2/K"
TOLERANCE = 0.05


def need(test, message):
    if not test:
        raise ValueError(message)


def checked(path, pin):
    need(isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin), f"Invalid digest for {path.name}")
    with path.open("rb") as stream:
        need(hashlib.file_digest(stream, "sha256").hexdigest() == pin, f"Different bytes at {path}")
    return path


def read(path):
    return json.loads(path.read_bytes())


def physical(config):
    settings = {}
    for line in config.splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        if sep:
            key = key.strip()
            need(key not in settings, f"Duplicate deck setting {key}")
            settings[key] = value.strip()
    need(
        settings["SOLVER"] == "RANS"
        and settings["REF_DIMENSIONALIZATION"] == "DIMENSIONAL"
        and settings.get("SYSTEM_MEASUREMENTS", "SI") == "SI"
        and settings["FLUID_MODEL"] == "IDEAL_GAS",
        "Different dimensional cascade flow or unit system",
    )
    scalar = {
        "GAS_CONSTANT": 287.058,
        "GAMMA_VALUE": 1.4,
        "FREESTREAM_TURBULENCEINTENSITY": 0.06,
        "FREESTREAM_TURB2LAMVISCRATIO": 10.0,
        "FREESTREAM_PRESSURE": 104900.0,
        "FREESTREAM_TEMPERATURE": 413.3,
    }
    need(all(float(settings[k]) == v for k, v in scalar.items()), "Different MUR235 fluid or freestream")

    def group(key):
        return [v.strip() for v in settings[key].strip(" ()").split(",")]

    giles = group("MARKER_GILES")
    need(
        len(giles) == 18
        and giles[:2] == ["inlet", "TOTAL_CONDITIONS_PT"]
        and giles[9:11] == ["outlet", "STATIC_PRESSURE_1D"]
        and list(map(float, giles[2:9])) == [182800, 413.3, 1, 0, 0, 1, 0]
        and list(map(float, giles[11:])) == [104900, 0, 0, 0, 0, 1, 0],
        "Different MUR235 inlet/outlet condition",
    )
    wall = group("MARKER_ISOTHERMAL")
    periodic = group("MARKER_PERIODIC")
    need(len(wall) == 2 and wall[0] == "blade" and float(wall[1]) == 301.15, "Different isothermal blade")
    need(
        periodic[:2] == ["periodic1", "periodic2"]
        and list(map(float, periodic[2:])) == [0, 0, 0, 0, 0, 0, 0, 0.0575, 0],
        "Different passage periodicity",
    )
    return settings


def mesh_wall(path, points, rows):
    lines = path.read_text().splitlines()

    def header(key):
        hits = [i for i, line in enumerate(lines) if line.startswith(key + "=")]
        need(len(hits) == 1, "Invalid native " + key)
        i = hits[0]
        return i, int(lines[i].split("=", 1)[1])

    need(header("NDIME")[1] == 2, "MUR235 requires a two-dimensional section")
    ei, cells = header("NELEM")
    pi, nn = header("NPOIN")
    need(
        cells > 0 and pi == ei + 1 + cells and points.shape == (nn, 2), "Different cell/point count or mesh dimensions"
    )
    coords = np.loadtxt(lines[pi + 1 : pi + 1 + nn])
    need(
        coords.shape == (nn, 3)
        and np.array_equal(coords[:, 2], np.arange(nn))
        and np.array_equal(coords[:, :2], points),
        "Native mesh and point table differ",
    )
    wall = [
        i for i, line in enumerate(lines) if line.startswith("MARKER_TAG=") and line.split("=")[1].strip() == "blade"
    ]
    need(len(wall) == 1, "Missing or duplicate native blade")
    i = wall[0] + 1
    need(lines[i].startswith("MARKER_ELEMS="), "Missing native blade edge count")
    count = int(lines[i].split("=")[1])
    faces = np.loadtxt(lines[i + 1 : i + 1 + count], dtype=int, ndmin=2)
    need(faces.shape == (count, 3) and np.all(faces[:, 0] == 3), "Incomplete blade-line connectivity")
    need(set(rows) == {"bottom", "top"}, "Incomplete blade sides")
    ordered = [rows[k] for k in ("bottom", "top")]
    need(
        all(
            v.ndim == 1 and v.dtype.kind in "ui" and len(np.unique(v)) == len(v) >= 2 and v.min() >= 0 and v.max() < nn
            for v in ordered
        ),
        "Invalid blade IDs",
    )
    a, b = ordered
    need(a[0] == b[0] and a[-1] == b[-1] and len(set(a) & set(b)) == 2, "Sides do not span the full closed blade")
    actual = {tuple(sorted(r)) for r in faces[:, 1:]}
    expected = {tuple(sorted(pair)) for side in ordered for pair in itertools.pairwise(side)}
    need(
        len(actual) == len(expected) == count and actual == expected,
        "Selected sides do not cover every native blade edge",
    )
    return cells


def returned_wall(points, rows, surface, elements):
    from scipy.spatial import cKDTree

    coordinates = np.column_stack([surface["x"], surface["y"]])
    wall = np.unique(np.concatenate(list(rows.values())))
    distances, nearest = cKDTree(coordinates).query(points[wall], k=2)
    tolerance = np.maximum(5e-7, 2e-6 * np.linalg.norm(points[wall], axis=1))
    need(
        (distances[:, 0] <= tolerance).all()
        and (distances[:, 1] > distances[:, 0]).all()
        and len(np.unique(nearest[:, 0])) == len(wall),
        "Ambiguous or incomplete native surface-wall correspondence",
    )
    targets = dict(zip(wall, nearest[:, 0], strict=True))
    pairs = {tuple(sorted((targets[i], targets[j]))) for side in rows.values() for i, j in itertools.pairwise(side)}
    need(
        elements.ndim == 2 and elements.shape[1] == 2 and elements.min() >= 0 and elements.max() < len(coordinates),
        "Invalid native surface line indices",
    )
    need(pairs <= {tuple(sorted(edge)) for edge in elements}, "Returned surface omits a native blade edge")


def mean(profile):
    x, y = (np.asarray(profile[k], dtype=float) for k in ("x", "y"))
    need(
        x.ndim == y.ndim == 1
        and len(x) == len(y) >= 3
        and np.isfinite(x).all()
        and np.isfinite(y).all()
        and (np.diff(x) > 0).all()
        and x[0] < 0 < x[-1]
        and np.any(x == 0)
        and (y >= 0).all(),
        "Invalid two-sided arc-length or heat profile",
    )
    return float(np.trapezoid(y, x) / (x[-1] - x[0]))


def summary_check(measured, summary, refinement):
    def same(a, b):
        if a is None or b is None:
            return a is b
        x, y = np.asarray(a), np.asarray(b)
        return x.shape == y.shape and np.allclose(x, y, rtol=2e-10, atol=1e-10, equal_nan=False)

    for obj, values_key in ((summary, "levels"), (refinement, "values")):
        need(
            obj["mesh_levels"] == list(LEVELS) and obj["cells"] == measured["cells"], "Different reported mesh metadata"
        )
        for k in ("gci", "u_discretisation", "u_numerical", "order", "fs", "u_iteration", "u_iterations", "last"):
            need(same(obj[k], measured[k]), f"Native whole-wall study differs from reported {k}")
        need(same(obj[values_key], measured["values"]), "Native profiles differ from reported whole-wall means")
        need(
            obj["convergence"] == measured["convergence"] and obj["drift"] == measured["drift"],
            "Different reported convergence",
        )
        # A newer complete-series study may fail its separate pointwise test after its mean passes.
        if not measured["resolved"] or "series_discretisation" not in refinement:
            need(obj["resolved"] is measured["resolved"], "False whole-wall resolution claim")
    need(
        same(summary["value"], measured["values"][-1])
        and same(refinement["ratios"], measured["ratios"])
        and refinement["steps"] == measured["steps"],
        "Different finest result or global refinement ratio",
    )


def evaluate(directory, manifest, pin):
    archive = read(checked(manifest, pin))
    need(archive["case"] == "ls-89", "Different simulation case")

    def bound(name):
        record = archive["files"][name]
        p = checked(directory / name, record["sha256"])
        need(record["bytes"] == p.stat().st_size, "Wrong sealed size for " + name)
        return p

    output = read(bound("simulate.json"))
    summary = output["observables"][OBS]
    sim = output["simulations"]["cascadeRans"]
    nested = sim["observables"][OBS]
    need(
        {k: v for k, v in summary.items() if k not in ("simulation", "requirement", "quantity")} == nested
        and summary["case"] == "MUR235"
        and summary["unit"] == UNIT
        and summary["quantity"] == "heat_transfer_coefficient"
        and summary["simulation"] == "cascadeRans"
        and summary["status"] == "ok"
        and sim["solver"]["name"] == "su2",
        "Different observable, solver, unit or case",
    )
    refinement = sim["refinement"]
    need(
        refinement["tolerance"] == TOLERANCE
        and set(summary["series_levels"]) == set(LEVELS)
        and [m["label"] for m in sim["meshes"]] == list(LEVELS),
        "Different refinement ladder or tolerance",
    )
    runs = [r for r in sim["runs"] if r["case"] == "MUR235"]
    need([r["label"] for r in runs] == list(LEVELS), "Incomplete native MUR235 returns")
    records, receipts = [], []
    first_closure = None
    for label, issued, run in zip(LEVELS, sim["meshes"], runs, strict=True):
        base = f"sim/cascadeRans/level-{label}/"

        def file(name, prefix=base):
            return bound(prefix + name)

        meta, mg, prov = (read(file(n)) for n in ("mesh.json", "manifest.json", "provenance.json"))
        rows = {k: np.asarray(v) for k, v in read(file("blade_rows.json")).items()}
        points = np.load(file("points.npy"), allow_pickle=False)
        cells = mesh_wall(file("mesh.su2"), points, rows)
        need(
            meta["passage"] == "cascade"
            and meta["pitch_mm"] == 57.5
            and meta["blade_rows"] == {k: v.tolist() for k, v in rows.items()}
            and mg["case_semantic_sha256"] == SECTION
            and mg["subject"] == "section"
            and mg["profile"] == "su2"
            and meta["mesh_semantic_sha256"] == mg["mesh_semantic_sha256"]
            and prov["manifest_semantic_sha256"] == meta["manifest_semantic_sha256"] == mg["semantic_sha256"]
            and prov["files"]["manifest.json"] == archive["files"][base + "manifest.json"]["sha256"]
            and prov["files"]["mesh.su2"] == archive["files"][base + "mesh.su2"]["sha256"],
            "Different native mesh or public section",
        )
        need(
            [v["semantic_sha256"] for v in mg["inputs"] if v["role"] == "case"] == [SECTION]
            and meta.get("case_semantic_sha256", SECTION) == SECTION
            and run["mesh"]["counts"] == meta["counts"]
            and run["mesh"]["passage"] == "cascade"
            and run["conditions"]["inlet_total_pressure_pa"] == 182800
            and run["conditions"]["inlet_total_temperature_k"] == 413.3
            and run["digest"] == sim["solver"]["digest"],
            "Different issued section, operating state, solver or cell roster",
        )
        prefix = base + "MUR235/"
        for name in ("done.json", "result.json", "surface_flow.dat"):
            need(
                run["result_hashes"][name] == archive["files"][prefix + name]["sha256"],
                "Different ordinary native return: " + name,
            )
        need(
            issued["built"] is True
            and issued["factor"] == float(label) == run["level"]
            and math.isclose(mg["spec"]["refinement_factor"] * float(label), 1)
            and cells == meta["cells"] == mg["counts"]["cells"] == issued["cells"] == run["cells"],
            "Mismatched refinement metadata",
        )
        if meta.get("blade_coordinate") is not None:
            file("markers.json")
            su2._check_blade_checkpoint(meta, directory / base, prov["files"]["mesh.su2"])
        cfg = physical(file("MUR235/run.cfg").read_text())
        closure = tuple(
            (k, cfg.get(k))
            for k in (
                "KIND_TURB_MODEL",
                "KIND_TRANS_MODEL",
                "VISCOSITY_MODEL",
                "MU_REF",
                "MU_T_REF",
                "SUTHERLAND_CONSTANT",
                "CONDUCTIVITY_MODEL",
                "PRANDTL_LAM",
                "PRANDTL_TURB",
            )
        )
        first_closure = first_closure or closure
        need(closure == first_closure, "Gas transport or turbulence closure changes between meshes")
        started, done, result = (read(file("MUR235/" + n)) for n in ("started.json", "done.json", "result.json"))
        need(
            run["code"] == done["code"] == result["code"] == 0
            and re.fullmatch(r"[0-9a-f]{64}", started["hash"])
            and started["hash"] == result["hash"]
            and run["iterations"] == result["iterations"] > 0
            and run["converged"] is result["converged"],
            "Unmatched or incomplete native thermal return",
        )
        surface, elements = su2.read_tecplot_surface(file("MUR235/surface_flow.dat"))
        need(
            all(k in surface and np.isfinite(surface[k]).all() for k in ("x", "y", "Pressure", "Heat_Flux"))
            and (surface["Pressure"] > 0).all(),
            "Missing or invalid native heat flux, pressure or coordinates",
        )
        returned_wall(points, rows, surface, elements)
        profile = su2.blade_series(surface, meta, points, rows, 182800.0, 413.3, 301.15, {"gamma": 1.4})[
            "heat_transfer_coefficient"
        ]
        saved = summary["series_levels"][label]
        need(
            all(profile[k] == saved[k] for k in ("x", "y")),
            "Saved heat profile differs from native surface and physical coordinates",
        )
        value = mean(profile)
        records.append(
            {
                "label": label,
                "factor": float(label),
                "dim": 2,
                "regions": {},
                "cells": cells,
                "value": value,
                "last": value,
                "u_iteration": 0.0,
                "drift": None,
                "samples": 1,
            }
        )
        receipts.append(
            {
                "level": label,
                "cells": cells,
                "stations": len(profile["x"]),
                "mean_W_m2_K": value,
                "arc_interval_mm": [profile["x"][0], profile["x"][-1]],
                "iterations": result["iterations"],
                "native_converged_flag": result["converged"],
                "surface_sha256": archive["files"][base + "MUR235/surface_flow.dat"]["sha256"],
            }
        )
    need(
        all(a["cells"] < b["cells"] for a, b in itertools.pairwise(records))
        and summary["series"] == summary["series_levels"][LEVELS[-1]],
        "Unrefined mesh or different finest stored curve",
    )
    measured = study(records, expected=3, tolerance=TOLERANCE, formal_order=2)
    summary_check(measured, summary, refinement["observables"][OBS])
    return {
        "passed": measured["resolved"],
        "quantity": OBS,
        "unit": UNIT,
        "levels": receipts,
        "relative_tolerance": TOLERANCE,
        "study": measured,
        "scope": "Numerical mesh convergence of the length-weighted whole-wall mean only.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    a = parser.parse_args()
    try:
        result = evaluate(a.directory, a.manifest, a.manifest_sha256)
        print(json.dumps(result, indent=2, allow_nan=False))
        code = 0 if result["passed"] else 1
    except (ValueError, KeyError, IndexError, TypeError, OSError, ArithmeticError, AssertionError) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        code = 2
    raise SystemExit(code)
