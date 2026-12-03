"""Manufactured native thermal returns exercise the caller path without an archive or solver."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from opencad.sim import study, su2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import itertools

from ls89_mean_heat import check

DECK = """
SOLVER=RANS
REF_DIMENSIONALIZATION=DIMENSIONAL
FLUID_MODEL=IDEAL_GAS
GAS_CONSTANT=287.058
GAMMA_VALUE=1.4
FREESTREAM_TURBULENCEINTENSITY=0.06
FREESTREAM_TURB2LAMVISCRATIO=10
FREESTREAM_PRESSURE=104900
FREESTREAM_TEMPERATURE=413.3
MARKER_GILES=(inlet,TOTAL_CONDITIONS_PT,182800,413.3,1,0,0,1,0,outlet,STATIC_PRESSURE_1D,104900,0,0,0,0,1,0)
MARKER_ISOTHERMAL=(blade,301.15)
MARKER_PERIODIC=(periodic1,periodic2,0,0,0,0,0,0,0,.0575,0)
KIND_TURB_MODEL=SST
"""


def save(p, obj):
    p.write_text(json.dumps(obj))


def file_record(p):
    data = p.read_bytes()
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def fixture(root, means=(600.0, 600.0, 600.0)):
    meshes, runs, rows, profiles = [], [], [], {}
    for step, (label, value) in enumerate(zip(check.LEVELS, means, strict=True), 1):
        b = root / "sim/cascadeRans" / ("level-" + label)
        c = b / "MUR235"
        c.mkdir(parents=True)
        corners = np.array([[0, 0], [0.001, -0.001], [0.002, 0], [0.001, 0.001], [0, 0]])
        points = np.vstack(
            [np.linspace(a, z, step, endpoint=False) for a, z in itertools.pairwise(corners)] + [np.array([[0.001, 0]])]
        )
        edge_count = 4 * step
        edges = np.array([(i, (i + 1) % edge_count) for i in range(edge_count)])
        node_table = [f"{x!r} {y!r} {i}" for i, (x, y) in enumerate(points.tolist())]
        (b / "mesh.su2").write_text(
            "\n".join(
                [
                    "NDIME= 2",
                    f"NELEM= {edge_count}",
                    *(f"5 {i} {j} {edge_count} {k}" for k, (i, j) in enumerate(edges)),
                    f"NPOIN= {len(points)}",
                    *node_table,
                    "NMARK= 1",
                    "MARKER_TAG= blade",
                    f"MARKER_ELEMS= {edge_count}",
                    *(f"3 {i} {j}" for i, j in edges),
                ]
            )
            + "\n"
        )
        np.save(b / "points.npy", points)
        labels = {"bottom": list(range(2 * step + 1)), "top": [0] + list(range(edge_count - 1, 2 * step - 1, -1))}
        save(b / "blade_rows.json", labels)
        counts = {"cells": edge_count, "points": len(points), "wall_nodes": edge_count}
        meta = {
            "pitch_mm": 57.5,
            "passage": "cascade",
            "cells": edge_count,
            "counts": counts,
            "blade_rows": labels,
            "mesh_semantic_sha256": str(step) * 64,
            "manifest_semantic_sha256": "d" * 64,
        }
        save(b / "mesh.json", meta)
        save(
            b / "manifest.json",
            {
                "subject": "section",
                "profile": "su2",
                "case_semantic_sha256": check.SECTION,
                "inputs": [{"role": "case", "semantic_sha256": check.SECTION}],
                "semantic_sha256": "d" * 64,
                "mesh_semantic_sha256": str(step) * 64,
                "counts": {"cells": edge_count},
                "spec": {"refinement_factor": 1 / float(label)},
            },
        )
        save(
            b / "provenance.json",
            {
                "manifest_semantic_sha256": "d" * 64,
                "files": {name: file_record(b / name)["sha256"] for name in ("manifest.json", "mesh.su2")},
            },
        )
        (c / "run.cfg").write_text(DECK)
        for n, v in [
            ("started.json", {"hash": "e" * 64}),
            ("done.json", {"code": 0}),
            ("result.json", {"hash": "e" * 64, "code": 0, "iterations": 10, "converged": False}),
        ]:
            save(c / n, v)
        flux = value * (413.3 - 301.15)
        (c / "surface_flow.dat").write_text(
            "\n".join(
                [
                    'TITLE = "Synthetic thermal surface"',
                    'VARIABLES = "x","y","Pressure","Heat_Flux"',
                    f"ZONE NODES= {edge_count}, ELEMENTS= {edge_count}, DATAPACKING=POINT, ZONETYPE=FELINESEG",
                    *(f"{x!r} {y!r} 100000 {flux!r}" for x, y in points[:-1].tolist()),
                    *(f"{i + 1} {j + 1}" for i, j in edges),
                ]
            )
            + "\n"
        )
        surface, _ = su2.read_tecplot_surface(c / "surface_flow.dat")
        profile = su2.blade_series(
            surface, meta, points, {k: np.array(v) for k, v in labels.items()}, 182800, 413.3, 301.15, {"gamma": 1.4}
        )["heat_transfer_coefficient"]
        profiles[label] = profile
        means_patch = check.mean(profile)
        rows.append(
            {
                "label": label,
                "cells": edge_count,
                "dim": 2,
                "factor": float(label),
                "regions": {},
                "value": means_patch,
                "last": means_patch,
                "u_iteration": 0.0,
                "drift": None,
            }
        )
        meshes.append({"label": label, "built": True, "factor": float(label), "cells": edge_count})
        runs.append(
            {
                "label": label,
                "cells": edge_count,
                "level": float(label),
                "code": 0,
                "case": "MUR235",
                "converged": False,
                "iterations": 10,
                "mesh": {"counts": counts, "passage": "cascade"},
                "digest": "image",
                "conditions": {"inlet_total_pressure_pa": 182800, "inlet_total_temperature_k": 413.3},
                "result_hashes": {
                    n: file_record(c / n)["sha256"] for n in ("done.json", "result.json", "surface_flow.dat")
                },
            }
        )
    numerical = study(rows, expected=3, tolerance=0.05, formal_order=2)
    obj = copy.deepcopy(numerical)
    obj.update(
        case="MUR235",
        unit=check.UNIT,
        status="ok",
        series_levels=profiles,
        series=profiles["0.64"],
        value=rows[-1]["value"],
    )
    obj["levels"] = obj.pop("values")
    summary = dict(obj, simulation="cascadeRans", quantity="heat_transfer_coefficient", requirement=None)
    saved = {
        "observables": {check.OBS: summary},
        "simulations": {
            "cascadeRans": {
                "meshes": meshes,
                "runs": runs,
                "solver": {"name": "su2", "digest": "image"},
                "observables": {check.OBS: obj},
                "refinement": {"tolerance": 0.05, "observables": {check.OBS: numerical}},
            }
        },
    }
    save(root / "simulate.json", saved)
    manifest = root / "test-manifest.json"
    files = {p.relative_to(root).as_posix(): file_record(p) for p in root.rglob("*") if p.is_file()}
    save(manifest, {"case": "ls-89", "files": files})
    return manifest


def evaluate(root, manifest):
    return check.evaluate(root, manifest, file_record(manifest)["sha256"])


def test_healthy_and_unresolved_native_files(tmp_path):
    for name, means in [("healthy", (600.0, 600.0, 600.0)), ("unresolved", (800.0, 700.0, 640.0))]:
        base = tmp_path / name
        result = evaluate(base, fixture(base, means))
        assert result["passed"] is (name == "healthy")
        np.testing.assert_allclose(result["study"]["values"], means)


@pytest.mark.parametrize(
    "alteration,reason",
    [
        ("unit", "observable"),
        ("wall-temperature", "isothermal blade"),
        ("summary", "reported gci"),
        ("claim", "resolution claim"),
        ("surface-summary", "Saved heat profile"),
        ("swapped-count", "refinement metadata"),
        ("raw-edit", "Different bytes"),
        ("missing-flux", "Missing or invalid native heat"),
        ("broken-face", "omits a native blade edge"),
        ("wrong-section", "Different native mesh"),
        ("different-return", "Different ordinary native return"),
        ("no-file", "No such file"),
    ],
)
def test_refuses_broken_return(tmp_path, alteration, reason):
    m = fixture(tmp_path)
    archive = json.loads(m.read_bytes())
    sim = tmp_path / "simulate.json"
    q = json.loads(sim.read_bytes())
    s = q["simulations"]["cascadeRans"]
    summaries = (q["observables"][check.OBS], s["observables"][check.OBS])
    base = tmp_path / "sim/cascadeRans/level-1"
    if alteration == "unit":
        summaries[0]["unit"] = summaries[1]["unit"] = "W/m2"
    elif alteration == "summary":
        summaries[0]["gci"] = summaries[1]["gci"] = 0.001
    elif alteration == "claim":
        summaries[0]["resolved"] = summaries[1]["resolved"] = False
    elif alteration == "surface-summary":
        for v in summaries:
            v["series_levels"]["1"]["y"][0] += 3.0
    elif alteration == "swapped-count":
        s["meshes"][0]["cells"] += 1
    elif alteration == "different-return":
        s["runs"][0]["result_hashes"]["done.json"] = "a" * 64
    elif alteration == "no-file":
        (base / "points.npy").unlink()
    else:
        filename = {
            "wrong-section": "manifest.json",
            "wall-temperature": "MUR235/run.cfg",
            "raw-edit": "MUR235/surface_flow.dat",
            "missing-flux": "MUR235/surface_flow.dat",
            "broken-face": "MUR235/surface_flow.dat",
        }[alteration]
        f = base / filename
        t = f.read_text()
        if alteration == "wall-temperature":
            t = t.replace("301.15", "310")
        elif alteration == "missing-flux":
            t = t.replace("Heat_Flux", "Other")
        elif alteration == "broken-face":
            t = t.replace("\n4 1\n", "\n3 1\n")
        elif alteration == "wrong-section":
            t = t.replace(check.SECTION, "a" * 64)
        else:
            t += "\n"
        f.write_text(t)
        if alteration != "raw-edit":
            archive["files"][f.relative_to(tmp_path).as_posix()] = file_record(f)
            if filename.endswith("surface_flow.dat"):
                s["runs"][0]["result_hashes"]["surface_flow.dat"] = file_record(f)["sha256"]
    save(sim, q)
    archive["files"]["simulate.json"] = file_record(sim)
    save(m, archive)
    with pytest.raises((ValueError, FileNotFoundError), match=reason):
        evaluate(tmp_path, m)


def test_arc_length_weighting():
    assert check.mean({"x": [-3.0, 0.0, 1.0], "y": [1.0, 1.0, 9.0]}) == 2.0


def test_failed_local_qualification_preserves_a_healthy_whole_wall_mean(tmp_path):
    manifest = fixture(tmp_path)
    path = tmp_path / "simulate.json"
    simulation = json.loads(path.read_bytes())
    group = simulation["simulations"]["cascadeRans"]
    for record in (
        simulation["observables"][check.OBS],
        group["observables"][check.OBS],
        group["refinement"]["observables"][check.OBS],
    ):
        record["resolved"] = False
        record["series_discretisation"] = {"status": "unresolved", "unresolved_stations": 1}
        record["unresolved_because"] = ["curve spatial tolerance missed at 1 of 19 stations"]
    save(path, simulation)
    index = json.loads(manifest.read_bytes())
    index["files"]["simulate.json"] = file_record(path)
    save(manifest, index)
    assert evaluate(tmp_path, manifest)["passed"]
