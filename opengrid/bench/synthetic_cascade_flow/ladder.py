"""Summarize three accepted synthetic cascade returns with the ordinary 2-D grid index."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from opencad.sim import gci, ratio
from euler import require
from laminar import read as read_laminar
from stations import read


def load(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_files(directory, files):
    for name, expected in files.items():
        if digest(directory / name) != expected:
            raise ValueError(f"changed initial file: {directory / name}")


def summarize(levels, common):
    if [s["factor"] for s in levels] != [1., 1.25, 1.5625]:
        raise ValueError("need the three original distinct refinement factors in order")
    ratios = [ratio(a, b)[0] for a, b in zip(levels, levels[1:])]
    return {"levels": levels, "input_identity": common, "effective_linear_ratios": ratios,
            "gci": {k: gci([s[k] for s in levels], ratios) for k in ("turning_deg", "loss_coefficient")}}


def compare(paths):
    levels = []
    common = None
    for path in paths:
        staged, returned, measured = [load(path / file) for file in ("inputs.json", "returned.run.json", "stations.json")]
        if measured != read(path):
            raise ValueError(f"stored stations disagree with the native fields: {path}")
        if returned["exit_status"] != 0 or returned["timed_out"] or not measured["preflight_passed"]:
            raise ValueError(f"native preflight incomplete: {path}")
        check_files(path / "case", staged["inputs"])
        fixed = {k: staged[k] for k in ("input_sha256", "template_sha256", "extension_sha256")}
        fixed["image_digest"] = returned["image_digest"]
        fixed["decks"] = {k: v for k, v in staged["inputs"].items() if not k.startswith("constant/polyMesh/")}
        if common is not None and common != fixed:
            raise ValueError("solver, wheel, physics or mesh authorities differ")
        common = fixed
        levels.append({"factor": staged["factor"], "cells": staged["cells"], "dim": 2,
                       "iterations": measured["iterations"], "native_wall_s": returned["wall_s"],
                       **{k: measured[k] for k in ("turning_deg", "loss_coefficient", "mass_imbalance")}})
    return summarize(levels, common)


def su2_level(path):
    staged = load(path / "inputs.json")
    bench = Path(__file__).resolve().parent
    fixture = bench.parents[1] / "cases/synthetic-cascade"
    su2 = path / "su2"
    files = staged["inputs"]
    mesh_members = {"constant/polyMesh/" + name for name in ("points", "faces", "owner", "neighbour", "boundary", "cellZones")}
    case_members = {"0/U", "0/p", "constant/transportProperties", "constant/turbulenceProperties",
                    "system/controlDict", "system/fvSchemes", "system/fvSolution"}
    require(set(files) == mesh_members | case_members, f"Incomplete OpenFOAM staging manifest: {path}")
    native = staged["su2_laminar_inputs"]
    require(set(native) == {"mesh.su2", "run.cfg", "writer.cfg"}, f"Incomplete SU2 staging manifest: {path}")
    check_files(path / "case", files)
    check_files(su2, native)
    check_files(path, {"spec.json": staged["spec_sha256"]})
    check_files(fixture, {"camber-case.json": staged["input_sha256"], "mesh-spec.json": staged["template_sha256"]})
    spec = load(path / "spec.json")
    require(spec.pop("refinement_factor") == staged["factor"], f"Inconsistent factor: {path}")
    require(staged["mesh_quality"] in {"PASS", "PASS_WITH_NOTES"} and
            all(re.fullmatch(r"[a-f0-9]{64}", staged[k]) for k in ("extension_sha256", "mesh")),
            f"Invalid mesh or wheel identity: {path}")
    with (su2 / "mesh.su2").open() as mesh:
        header = [mesh.readline().split(), mesh.readline().split()]
    cells = staged["cells"]
    require(header == [["NDIME=", "2"], ["NELEM=", str(cells)]] and cells > 0,
            f"SU2 mesh dimension or cell count disagrees with staging: {path}")
    periodic, = (line for line in (su2 / "writer.cfg").read_text().splitlines() if line.startswith("MARKER_PERIODIC="))
    require((su2 / "run.cfg").read_text() == (bench / "laminar.cfg.in").read_text() + periodic + "\n",
            f"SU2 deck differs from the staged laminar recipe: {path}")

    dry, solved = (load(su2 / f"{role}.json") for role in ("dry", "solve"))
    for receipt, role, command in ((dry, "dry", "SU2_CFD -d run.cfg"), (solved, "solve", "SU2_CFD run.cfg")):
        require(receipt["code"] == 0 and math.isfinite(receipt["seconds"]) and receipt["seconds"] > 0
                and receipt["command"].endswith(" " + command) and Path(receipt["log"]).name == f"{role}.log",
                f"Incomplete native {role}: {path}")
    identity = {k: solved[k] for k in ("runtime", "image", "digest")}
    require(identity == {k: dry[k] for k in identity} and re.fullmatch(r"[a-f0-9]{64}", identity["digest"]),
            f"Native dry/solve images differ or have no image digest: {path}")
    log = (su2 / "solve.log").read_text()
    require("Exit Success (SU2_CFD)" in (su2 / "dry.log").read_text() and
            f"{cells} volume elements." in (line.strip() for line in log.splitlines()),
            f"Dry check failed or solver used a different grid: {path}")
    measured = read_laminar(su2)
    require(measured["passed"], f"Native laminar endpoint or final 50-update mass window failed: {path}")
    screen = re.findall(r"^\|\s*(\d+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|", log, re.M)
    require(screen and int(screen[-1][0]) + 1 == measured["rows"] and
            all(abs(float(printed) - measured["last_rms"][field]) <= 5.1e-7
                for printed, field in zip(screen[-1][1:], ("rms[P]", "rms[U]", "rms[V]"))),
            f"Native terminal update or printed residuals disagree with history: {path}")
    common = {**{k: staged[k] for k in ("input_sha256", "template_sha256", "extension_sha256")},
              "solver": identity, "spec_without_factor": spec, "su2_deck_sha256": native["run.cfg"],
              "writer_cfg_sha256": native["writer.cfg"], "case_decks": {k: files[k] for k in sorted(case_members)}}
    level = {"factor": staged["factor"], "cells": cells, "dim": 2,
             "mesh_sha256": staged["mesh"], "su2_mesh_sha256": native["mesh.su2"],
             "iterations": measured["rows"], "native_wall_s": solved["seconds"],
             "mass_imbalance": abs(measured["signed_mass_imbalance_fraction"]),
             **{k: measured[k] for k in ("turning_deg", "loss_coefficient", "signed_mass_imbalance_fraction",
                                         "consecutive_rows_in_band", "last_rms")}}
    return level, common


def compare_su2(paths):
    levels, common = [], None
    for path in paths:
        level, identity = su2_level(path)
        require(common is None or identity == common, "Laminar levels differ in wheel, solver, physics or mesh specification")
        common = identity
        levels.append(level)
    require(all(b["cells"] > a["cells"] for a, b in zip(levels, levels[1:])) and
            all(len({s[k] for s in levels}) == 3 for k in ("mesh_sha256", "su2_mesh_sha256")),
            "Need three distinct, increasingly refined laminar meshes")
    return summarize(levels, common)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("levels", nargs=3, type=Path)
    parser.add_argument("--su2-laminar", action="store_true", help="Read the matched SU2 returns from ordinary case.py stage roots.")
    args = parser.parse_args()
    compare_levels = compare_su2 if args.su2_laminar else compare
    print(json.dumps(compare_levels(args.levels), indent=2, allow_nan=False))
