"""Build the refined, analytically cylindrical development annulus, or its historical straight-chord control."""
import argparse
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

from opencad.sim import openfoam_sliding as sliding, runtime

# Use the existing two-volume synthetic fixture. This entry takes no input geometry.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import test_sim_openfoam_sliding as fixture

CENTRE = np.array([0.01, 0.02])
RADII = (0.01, 0.03)
SECTORS = 16
IMAGE_DIGEST = "1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50"


def write_points(path, xyz):
    with path.open("w") as f:
        f.write("FoamFile { version 2.0; format ascii; class vectorField; object points; }\n")
        f.write(f"{len(xyz)}\n(\n")
        np.savetxt(f, xyz, fmt="(%.17g %.17g %.17g)")
        f.write(")\n")


def circular_rims(mesh):
    points = mesh.points.copy()
    wall = np.concatenate([mesh.point_ids(mesh.patch_faces(name)) for name in ("rotorWall", "statorWall")])
    xy = points[wall, :2] - CENTRE
    radii = np.linalg.norm(xy, axis=1)
    inner, outer = RADII
    target = np.where(radii < (inner + outer) / 2, inner, outer)
    pitch = 2 * np.pi / SECTORS
    phase = np.arctan2(xy[:, 1], xy[:, 0]) % pitch
    original_chords = target * np.cos(pitch / 2) / np.cos(phase - pitch / 2)
    if len(wall) != 4608 or len(np.unique(wall)) != len(wall) or not np.allclose(radii, original_chords, rtol=0, atol=1e-12):
        raise ValueError("Expected the straight chord subdivisions of the 16-sector annulus fixture")
    points[wall, :2] = CENTRE + xy * (target / radii)[:, None]
    return points


def native(case, command, log):
    if runtime.digest(sliding.IMAGE) != IMAGE_DIGEST:
        raise ValueError("Expected the local OpenFOAM 2412 fixture image")
    script = "source " + sliding.BASHRC + "\nset -e\ncd /case\n" + command
    r = runtime.run(sliding.IMAGE, ["bash", "-c", script], mounts={case: "/case"}, workdir="/case",
                    timeout=30, cpus=1, memory="1G", log=log)
    if r["code"]:
        raise RuntimeError(f"OpenFOAM exited {r['code']}. See {log}")
    return r


def check_mesh(case, log):
    run = native(case, "checkMesh -constant -allGeometry -allTopology -noFunctionObjects", log)
    text = log.read_text()
    if "Mesh OK." not in text or "Failed " in text:
        raise ValueError(f"Native mesh check failed. See {log}")
    rows = re.findall(r"AMI: Patch (source|target) sum\(weights\) min:(\S+) max:(\S+)", text)
    if [r[0] for r in rows] != ["source", "target"]:
        raise ValueError("Expected one native source and one target weight report")
    weights = {side: [float(lo), float(hi)] for side, lo, hi in rows}
    low, high = sliding.AMI_WEIGHT_BOUNDS
    return {"weights": weights, "coverage_pass": all(low <= lo <= hi <= high for lo, hi in weights.values()),
            "seconds": run["seconds"]}


def build(out, chordal=False, check_angle=None):
    if out.exists():
        raise FileExistsError(f"Select a fresh fixture directory. {out} already exists")
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out, prefix="preparing-") as tmp:
        stage = Path(tmp)
        sim, geom, condition, seed = fixture.setup.__wrapped__(stage / "context")
        work = stage / "case"
        sliding.write_case(work, sim, geom, condition, seed)
        native(work, "for level in 1 2 3; do refineMesh -overwrite -noFunctionObjects; done\n"
                     "renumberMesh -overwrite -noFunctionObjects", out / "refinement.log")
        pm = work / "constant/polyMesh"
        mesh = sliding.Mesh.read(pm)
        if sliding.mesh_cells(mesh) != 16384 or len(mesh.points) != 20736:
            raise ValueError("Unexpected refined test topology")
        if not chordal:
            write_points(pm / "points", circular_rims(mesh))
        aligned = check_mesh(work, out / "checkMesh.log")
        dest = out / "polyMesh"
        dest.mkdir()
        for name in sliding.MESH_FILES:
            shutil.copyfile(pm / name, dest / name)
        measured = sliding.Mesh.read(dest)
        extents = []
        for marker in ("amiR", "amiS"):
            ids = mesh.point_ids(mesh.patch_faces(marker))
            r = np.linalg.norm(measured.points[ids, :2] - CENTRE, axis=1)
            extents.append([float(r.min()), float(r.max())])
        fixture.machine_record(out / "machine.json", radial_extents_m=extents,
                               radial_extent_difference_m=(np.array(extents[0])-extents[1]).tolist(),
                               weight_sum_range=list(aligned["weights"].values()))
        result = {"rims": "chordal" if chordal else "circular", "aligned": aligned}
        if check_angle is not None:
            rotation, _ = sliding.resolve_rotation(sim, geom)
            points = sliding.rotate_points(measured.points, rotation, math.radians(check_angle),
                                           measured.moving_points("rotorCells"))
            write_points(pm / "points", points)
            result.update(angle_deg=check_angle, rotated=check_mesh(work, out / "checkMesh.angle.log"))
        (out / "geometry.json").write_text(json.dumps(result, indent=2) + "\n")
    return dest


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--chordal", action="store_true", help="Keep the original straight-sided subdivisions")
    p.add_argument("--check-angle", type=float, metavar="DEGREES",
                   help="Also measure native coverage after rotating only the rotor. The exported mesh stays aligned.")
    args = p.parse_args()
    output = args.output.resolve()
    print(build(output, args.chordal, args.check_angle))
    if args.check_angle is not None:
        measured = json.loads((output / "geometry.json").read_text())
        if not measured["rotated"]["coverage_pass"]:
            print(f"AMI coverage outside {sliding.AMI_WEIGHT_BOUNDS} at {args.check_angle} degrees.", file=sys.stderr)
            raise SystemExit(1)
