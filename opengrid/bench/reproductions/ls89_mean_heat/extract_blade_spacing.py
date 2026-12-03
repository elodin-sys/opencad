"""Rebuild the portable MUR235 U101 profiles from the original public archive."""

import argparse
import gzip
import hashlib
import itertools
import json
import runpy
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

CASES = {"m": "mur235-middle-tangential-warm-133", "f": "mur235-fine-tangential-warm-135"}
METHOD = "2d40bb01fdc696277ddf03e84415630f31486dda4136bf71bb9b125398ea174b"


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def extract(archive):
    method = archive / "mur235-blade-spacing-profiler-137/method.json"
    assert sha(method) == METHOD
    for name, pin in load(method)["input_sha256"].items():
        assert sha(archive / name) == pin
    roles = {}
    for group, name in CASES.items():
        source = archive / name
        reader = runpy.run_path(str(source / "seed.py"))
        provenance = load(source / "comparison.json")["source_sha256"]
        donor = load(source / "seed.json")["source_restart_sha256"]
        for role in ("nominal", "changed"):
            folder = (
                source / f"{group}-tangential-101"
                if role == "changed"
                else archive / f"mur235-fixed-passage-warm-101/{group}-ordinary-101"
            )
            files = ("issue.json", "return.json", "history.csv", "surface_flow.dat", "run.cfg", "guest.json")
            for filename in files:
                path = folder / filename
                assert sha(path) == provenance[str(path.relative_to(archive))]
            issue, ret, guest = [load(folder / f) for f in ("issue.json", "return.json", "guest.json")]
            assert issue["exit"] == guest["returncode"] == 0 and ret["steps"] == 101 and ret["ranks"] == 15
            assert ((issue["initial_sha256"] == donor) == (role == "nominal")) and ret["passed"]
            surface = folder / "surface_flow_000100.dat"
            assert sha(surface) == ret["profiles"]["101"]["sha256"] == sha(folder / "surface_flow.dat")
            grid, metadata, _ = reader["grid"](role)
            assert metadata["mesh_sha256"] == issue["mesh_sha256"]
            fields, _, faces = reader["s0"]["ind"].surface(surface)
            tree = cKDTree(np.column_stack((fields["x"], fields["y"])))
            mesh_edges = {tuple(sorted(pair)) for pair in faces}
            sides = {}
            for side in ("bottom", "top"):
                rec = metadata["sides"][side]
                dist, ids = tree.query(grid["xy"][rec["ids"]])
                assert max(dist) < 1e-7 and len(set(ids)) == len(ids)
                assert all(tuple(sorted((i, j))) in mesh_edges for i, j in itertools.pairwise(ids))
                arcs = 1000 * np.asarray(rec["arc_m"])
                sides[side] = (arcs, abs(fields["Heat_Flux"][ids]) / (413.3 - 301.15), ids)
            pos, hpos, jpos = sides["bottom"]
            neg, hneg, jneg = sides["top"]
            assert pos[0] == neg[0] == 0 and jpos[0] == jneg[0] and jpos[-1] == jneg[-1]
            assert set(jpos) & set(jneg) == {jpos[0], jpos[-1]}
            fine_spacing = (group == "f") == (role == "nominal")
            key = group + ("_finer" if fine_spacing else "_coarser")
            roles[key] = {
                "arc_mm": np.r_[-neg[:0:-1], pos].tolist(),
                "htc_W_m2K": np.r_[hneg[:0:-1], hpos].tolist(),
                "native_surface": str(surface.relative_to(archive)),
                "surface_sha256": sha(surface),
                "return_sha256": sha(folder / "return.json"),
                "mesh_sha256": issue["mesh_sha256"],
                "elf_sha256": issue["elf_sha256"],
                "deck_sha256": issue["deck_sha256"],
                "donor_sha256": donor,
                "initial_sha256": issue["initial_sha256"],
                "history_sha256": ret["history_sha256"],
                "signed_heat_W_m": ret["profiles"]["101"]["heat_W_m"],
                "native_s": ret["native_s"],
                "host_s": ret["host_s"],
            }
    four = load(archive / CASES["f"] / "four-cells.json")["updates"]["101"]
    strip = load(archive / "mur235-tangential-crossover-suction-strip-20261201.json")["updates"]["101"]
    return {
        "method_sha256": METHOD,
        "updates": 101,
        "ranks": 15,
        "wall_delta_K": 413.3 - 301.15,
        "roles": roles,
        "original_probes": {k: four[k]["cells"] for k in ("suction_15", "pressure_minus21_55", "heat_W_m")},
        "original_strip_abs_gaps": strip["strip_mean_abs_gap_W_m2_K"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path, help="Canonical public failure-reproductions-20261129/ls89 directory")
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    data = (json.dumps(extract(args.archive.resolve()), separators=(",", ":"), allow_nan=False) + "\n").encode()
    if args.destination.exists():
        if gzip.decompress(args.destination.read_bytes()) != data:
            raise ValueError("Existing fixture differs from the archive extraction")
    else:
        args.destination.write_bytes(gzip.compress(data, mtime=0))
    print(f"{len(data)} uncompressed bytes, SHA-256 {hashlib.sha256(data).hexdigest()}")
