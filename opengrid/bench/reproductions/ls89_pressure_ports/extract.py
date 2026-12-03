"""Extract the original MUR43 observer inputs without carrying the experimental pressure readings."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from historical_sources import REPRO, ROOT, verified

STUDY = REPRO / "ls89/pressure-force/passage/half-span"
NATIVE = ROOT / "results/_spikes/su2-dev"
INPUTS_SHA = "4db28daff95d8c78122694fa46594c6b7c0d819abd38f97bcdc2ea5fd1766dfc"
SHEET_SHA = "6e53764c030d59ad50c12ad7c48f983d9a72a6bba52d8687c3da6423eaed78e7"
REFERENCE = {
    "mesh.json": "d5adf6c0ee4038c39e43aa28b5603f2ac95980feb219c8633fd1fb7cfe16b58b",
    "blade_rows.json": "4f03af20c8cc85ba26817d5b2ee16aae0377cb8cab35e9f34ab6c2fc188e0224",
    "points.npy": "78631af4b314f060091b22b9c2922c617665912e8a008ed52d2d329a805da7e3",
    "mesh.su2": "0a416e1f21ce74ecbc351f2e0ea0b6207420d2b5ab159c5d5e07de78c8a8b65f",
}


def extract():
    roster = json.loads(verified(STUDY / "inputs.json", INPUTS_SHA).read_bytes())
    sheet = verified(REPRO / "ls89/public-repeat/mur43/pressureDistribution.dat", SHEET_SHA)
    taps = np.loadtxt(io.BytesIO(sheet.read_bytes()), skiprows=2, usecols=(0, 1, 2))
    if taps.shape != (28, 3) or not np.array_equal(taps[0], taps[-1]):
        raise ValueError("Unexpected instrument sheet")
    ports = taps[:-1].copy()
    trailing = int(np.argmax(ports[:, 2]))
    ports[trailing + 1:, 2] *= -1
    ref_dir = NATIVE / "ls89-micro/sst50-MUR43-1/level-1"
    paths = {k: verified(ref_dir / k, sha) for k, sha in REFERENCE.items()}
    meta = json.loads(paths["mesh.json"].read_bytes())
    rows = json.loads(paths["blade_rows.json"].read_bytes())
    xyz = np.load(paths["points.npy"], allow_pickle=False) * 1000
    sides = {k: xyz[v, :2].tolist() for k, v in rows.items()}
    arms = {}
    charts = {}
    for arm, files in roster.items():
        base = NATIVE / "ls89-3d" / arm
        for name, sha in files.items():
            verified(base / name, sha)
        raw = json.loads((base / "micro3d.json").read_bytes())
        mesh = json.loads((base / "level-1/mesh.json").read_bytes())
        done = json.loads((base / "level-1/MUR43/done.json").read_bytes())
        if raw["case"] != "MUR43" or raw["name"] != arm or raw["cells"] != mesh["cells"] or done["code"] != 0:
            raise ValueError("Archive arm identity mismatch")
        key = mesh["key"]
        if key in charts and charts[key] != raw["series"]["x"]:
            raise ValueError("Different wall knots on the same planar mesh")
        charts[key] = raw["series"]["x"]
        arms[arm] = {"mesh_key": key, "cells": mesh["cells"], "layers": raw["layers"],
                     "wall_mach": raw["series"]["y"], "archive_sha256": files}
    return {"case": "MUR43", "registration": "fae659b404cef09ea6d672540d80ebae1bf3d3bb41c5db38edef47259d436c17",
            "inputs_sha256": INPUTS_SHA, "instrument_sheet_sha256": SHEET_SHA, "ports_xy_s_mm": ports.tolist(),
            "trailing_port": trailing, "pitch_mm": meta["pitch_mm"], "signed_arc_mm": charts,
            "nominal_geometry": {"mesh_key": meta["key"], "source_sha256": REFERENCE, "sides_xy_mm": sides},
            "arms": arms}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New .json.gz file")
    args = parser.parse_args()
    payload = json.dumps(extract(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    with args.out.open("xb") as f:
        f.write(gzip.compress(payload, mtime=0))
    print(hashlib.sha256(payload).hexdigest())
