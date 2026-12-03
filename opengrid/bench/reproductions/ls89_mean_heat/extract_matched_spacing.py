"""Capture the maintained paired profile and monitor fixture from the original public native returns."""

import argparse
import gzip
import hashlib
import json
import runpy
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import matched_spacing as matched


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture(study):
    pins = {
        "read.py": "b7fce639aaa54cfc8d94e02367e725b18136794d86bc339f360795845fddf15b",
        "method.json": "ee88029a7bf197eb37e4bc2474a67947fa3fcee43d7ebe04d75d68c13cd4e7aa",
        "comparison.json": "0046045e29f477d75b78ed660e3aced68d713b51bba07d55b7cb389363451794",
        "window-readback.json": "4035b02cfe4e2d180b1d10589628f0187447022a7f5ed99e5301dab196f45a42",
    }
    for name, pin in pins.items():
        matched.require(digest(study / name) == pin, "Different source " + name)
    source = runpy.run_path(str(study / "read.py"))
    original = json.loads((study / "comparison.json").read_bytes())
    windows = json.loads((study / "window-readback.json").read_bytes())
    method = json.loads((study / "method.json").read_bytes())
    packet = {"source": pins, "elf_sha256": method["elf_sha256"], "geometry": {}, "roles": {}}
    dirs = {"middle": source["M"], "fine": study / "native-4501"}
    for role, folder in dirs.items():
        hist = folder / "history.csv.gz"
        assert digest(hist) == windows["source"]["native_gzip_history_sha256"][role]
        decoded = matched.decoded(hist)
        native = {k: digest(folder / k) for k in ("input/mesh.su2", "input/initial.dat", "run.cfg")}
        record = {
            "source": {
                **native,
                "guest.json": digest(folder / "guest.json"),
                "history_sha256": hashlib.sha256(decoded).hexdigest(),
            },
            "columns": matched.read_columns(decoded),
            "profiles": {},
        }
        arc, ids, xy, edges, mesh_sha = source["chart"](role)
        assert mesh_sha == native["input/mesh.su2"]
        # Use physical mesh coordinates for SU2's vector-area weighting. The Tecplot
        # coordinates round to seven digits and are used only to authenticate node order.
        spec = study.parent / (
            "mur235-middle-tangential-warm-133" if role == "middle" else "mur235-fine-tangential-warm-135"
        )
        grid, meta, _ = runpy.run_path(str(spec / "seed.py"))["grid"]("changed" if role == "middle" else "nominal")
        neg = meta["sides"]["top"]["ids"]
        pos = meta["sides"]["bottom"]["ids"]
        nodes = np.r_[neg[:0:-1], pos]
        coords = grid["xy"][nodes]
        assert ids[0] == ids[-1] and np.allclose(xy[ids], coords, rtol=0, atol=6e-8)
        seg = np.diff(coords, axis=0)
        area = 0.5 * np.linalg.norm(seg + np.roll(seg, 1, axis=0), axis=1)
        packet["geometry"][role] = {
            **native,
            "arc_mm": arc.tolist(),
            "chart_rows": ids.tolist(),
            "dual_length_m": area.tolist(),
            "surface_geometry_sha256": hashlib.sha256(
                xy.astype("<f8").tobytes() + edges.astype("<i8").tobytes()
            ).hexdigest(),
        }
        packet["roles"][role] = record
    for u in matched.UPDATES:
        pair = source["pair"](u, study / ("native-101" if u == 101 else "native-4501"))
        for role in matched.ROLES:
            r = pair[role]
            baseline = original["pairs"][str(u)][role]
            for k in ("update", "raw_surface_sha256", "arc_mm", "htc_W_m2K", "wall_heat_W_m"):
                assert r[k] == baseline[k]
            packet["roles"][role]["profiles"][str(u)] = {
                "update": u,
                "surface_sha256": r["raw_surface_sha256"],
                "arc_mm": r["arc_mm"],
                "htc_W_m2K": r["htc_W_m2K"],
            }
    outcome = matched.replay(packet["roles"], list(matched.UPDATES), geometry=packet["geometry"])
    assert outcome["joint_engineering_intervals_inclusive"] == windows["joint_engineering_update_intervals_inclusive"]
    for u, obs in outcome["updates"].items():
        assert abs(obs["within_5pct_mm"] - original["pairs"][u]["difference"]["within_5pct_of_fine_length_mm"]) < 1e-9
    return gzip.compress(json.dumps(packet, separators=(",", ":"), sort_keys=True, allow_nan=False).encode(), mtime=0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("study", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    with args.out.open("xb") as f:
        f.write(capture(args.study.resolve()))
