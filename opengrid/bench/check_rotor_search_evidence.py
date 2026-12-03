"""Check the retained station operands for named pressures after a short rotor search."""
import argparse
import hashlib
import json
from importlib.util import find_spec
import math
from pathlib import Path
import tarfile

import numpy as np

from opencad.sim import su2


class TrialSurface:
    """Read the native surface in the tar directly through the station reader's text interface."""

    def __init__(self, archive, expected_hash):
        self.archive = archive
        self.expected_hash = expected_hash

    def read_text(self):
        with self.archive.extractfile("surface_flow.dat") as stream:
            data = stream.read()
        if hashlib.sha256(data).hexdigest() != self.expected_hash:
            raise ValueError("The native trial surface changed")
        return data.decode()


def stations(archive, row, spec, support):
    packet = archive / Path(row["path"]).name
    with tarfile.open(packet, "r:") as bundle:
        manifest = json.load(bundle.extractfile("manifest.json"))
        surface, faces = su2.read_tecplot_surface(TrialSurface(bundle, manifest["hashes"]["surface_flow.dat"]))
    support_file = archive / ("stations-" + support["sha256"] + ".npz")
    planes = {}
    with np.load(support_file, allow_pickle=False) as coords:
        for name in ("inlet", "outlet"):
            xyz = coords[name + "_xyz"]
            idx = su2._marker_points(xyz, np.arange(len(xyz)), surface, 3)
            if len(idx) != len(xyz) or len(set(idx)) != len(idx):
                raise ValueError("Incomplete " + name + " station")
            plane = su2.plane_averages(surface, faces, idx, spec["gas"], np.array(spec["axis"]), 3,
                                       origin=np.array(spec["origin_m"]))
            planes[name] = {key: float(plane[key]) for key in ("p0", "t0", "mass_flow")}
    if any(not math.isfinite(value) for plane in planes.values() for value in plane.values()):
        raise ValueError("Nonfinite native station")
    if any(p[key] <= 0 for p in planes.values() for key in ("p0", "t0")):
        raise ValueError("Nonpositive total pressure or temperature")
    return {"step": row["step"], "pressure_pa": row["pressure_pa"], "packet_sha256": row["sha256"],
            "surface_sha256": manifest["hashes"]["surface_flow.dat"], "history_sha256": manifest["hashes"]["history.csv"],
            "mesh_sha256": spec["mesh_sha256"], "binary_sha256": manifest["inputs"]["binary"]["sha256"],
            "stations": planes, "pressure_ratio": planes["outlet"]["p0"] / planes["inlet"]["p0"],
            "annulus_inlet_kg_s": spec["blade_count"] * planes["inlet"]["mass_flow"]}


def check(case_dir, archive, pressures):
    def doc(name):
        path = case_dir / name
        return json.loads(path.read_bytes()) if path.is_file() else {}
    if not pressures or any(not math.isfinite(p) or p <= 0 for p in pressures):
        raise ValueError("Supply positive, finite outlet pressures in pascals")
    if find_spec("opencad.sim.su2_trials") is None:
        return {"complete": False, "capture_status": "unsupported_checkout",
                "error": "This OpenCAD installation does not contain the pressure-search trial recorder."}
    from opencad.sim import su2_trials

    started = doc("started.json")
    spec = started.get("search_evidence")
    source = doc("done.json")
    if not spec or source.get("trial_occurrence") != spec.get("occurrence"):
        source = doc("search.json")
    if spec and (started.get("hash") != spec.get("key") or spec.get("case") != case_dir.name):
        raise ValueError("The search request belongs to another case")
    # Both arguments point to the ordinary archived destination. A missing packet cannot be moved or replaced.
    report = su2_trials.inspect_return(archive, archive, spec, source, cached=True)
    trials, gaps = [], []
    for pressure in pressures:
        match = [r for r in report["records"] if format(r["pressure_pa"], ".9g") == format(pressure, ".9g")]
        retained = [r for r in match if r["status"] == "recorded" and "sha256" in report.get("station_support", {})]
        if not retained or report.get("station_support", {}).get("status") == "unavailable":
            gaps.append({"pressure_pa": pressure, "records": match,
                         "reason": "Missing verified trial surface and station support at this pressure"})
            continue
        for row in retained:
            trials.append(stations(archive, row, spec, report["station_support"]))
    return {"complete": not gaps, "capture_status": report["status"], "records": trials, "missing": gaps,
            "retained_bytes": report.get("bytes", 0)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path, help="Completed operating-case directory containing started.json and search.json")
    parser.add_argument("--archive", type=Path, required=True, help="The study's search-evidence directory")
    parser.add_argument("--pressure-pa", type=float, action="append", required=True, help="Expected pressure, repeatable")
    args = parser.parse_args()
    try:
        result = check(args.case_dir, args.archive, args.pressure_pa)
    except (OSError, ValueError, TypeError, KeyError, EOFError, tarfile.TarError) as exc:
        result = {"complete": False, "error": str(exc)}
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["complete"] else 2)
