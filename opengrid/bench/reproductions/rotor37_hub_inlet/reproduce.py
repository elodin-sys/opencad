"""Check Rotor 37's prescribed hub inflow directly on the two public SU2 inlet markers."""

import argparse
import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUNDLE_SHA256 = "1c6009b9336bbee474cbafda6585163b862816d2fe9cf457f893dafa7e4b2d25"
GRID_SIZES = {"coarse": (219, 137), "middle": (304, 203)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_bundle(path):
    data = path.read_bytes()
    require(digest(data) == BUNDLE_SHA256, "public fixture SHA-256 mismatch")
    bundle = json.loads(gzip.decompress(data))
    require(bundle["schema"] == 1 and set(bundle["grids"]) == set(GRID_SIZES), "unexpected public fixture")
    require(bundle["blades"] == 36 and bundle["expected_annulus_kg_s"] == 0.0505, "wrong rotor or target")
    require(bundle["absolute_allowed_roundoff_kg_s"] == 1e-11, "unexpected roundoff allowance")
    require(
        digest((path.parent / "su2-profile.patch").read_bytes()) == bundle["source"]["candidate_patch_sha256"],
        "reference patch mismatch",
    )
    return bundle


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def recompute_normals(grid):
    xyz = grid["coordinates_m"]
    require(len(grid["inward_dual_areas_m2"]) == len(xyz), "incomplete signed dual-area vectors")
    result = [[0.0, 0.0, 0.0] for _ in xyz]
    for face in grid["hub_quads_local"]:
        require(
            len(face) == len(set(face)) == 4 and all(0 <= i < len(xyz) for i in face), "invalid marker quadrilateral"
        )
        v = [xyz[i] for i in face]
        center = tuple(sum(p[k] for p in v) / 4 for k in range(3))
        corners = []
        for i, p in enumerate(v):
            next_half = tuple(x / 2 for x in sub(v[(i + 1) % 4], p))
            prior_half = tuple(x / 2 for x in sub(v[(i - 1) % 4], p))
            to_center = sub(center, p)
            corners.append(
                tuple((x + y) / 2 for x, y in zip(cross(next_half, to_center), cross(to_center, prior_half)))
            )
        radial = sum(a[0] * center[0] + a[1] * center[1] for a in corners)
        require(radial != 0, "degenerate hub projection")
        sign = math.copysign(1, radial)
        for i, a in zip(face, corners):
            for k in range(3):
                result[i][k] += sign * a[k]
    require(
        all(math.dist(a, b) < 1e-17 for a, b in zip(result, grid["inward_dual_areas_m2"])),
        "saved inward vectors disagree with actual quadrilaterals",
    )
    return result


def profile_nodes(data, grid):
    lines = data.decode("ascii").splitlines()
    n = len(grid["global_node_ids"])
    require(
        lines[:4] == ["NMARK= 1", "MARKER_TAG= hub_leak", f"NROW= {n}", "NCOL= 9"] and len(lines) == n + 4,
        "wrong marker, node count, or field count",
    )
    require(len(set(grid["global_node_ids"])) == len(grid["coordinates_m"]) == n, "ambiguous mesh vertex")
    by_xyz = {}
    for i, point in enumerate(grid["coordinates_m"]):
        key = tuple(float(f"{v:.12e}") for v in point)
        require(key not in by_xyz, "overlapping rounded mesh coordinates")
        by_xyz[key] = i
    nodes = [None] * n
    for line in lines[4:]:
        row = tuple(float(v) for v in line.split())
        require(len(row) == 9 and all(math.isfinite(v) for v in row), "invalid nodal profile field")
        key = tuple(float(f"{v:.12e}") for v in row[:3])
        require(key in by_xyz, "profile node absent from the public marker")
        i = by_xyz[key]
        require(
            nodes[i] is None and math.dist(grid["coordinates_m"][i], row[:3]) < 1e-11,
            "duplicate or unmatched profile node",
        )
        require(
            row[3] == 1.02 and row[4] >= 0 and abs(dot(row[5:8], row[5:8]) - 1) < 1e-10,
            "invalid public density, speed or direction",
        )
        nodes[i] = row
    require(all(row is not None for row in nodes), "missing hub node")
    return nodes


def evaluate(grid, data):
    normals = recompute_normals(grid)
    actual = profile_nodes(data, grid)
    original = profile_nodes(grid["published"]["original"]["profile"].encode("ascii"), grid)
    flux = []
    for ref, row, normal in zip(original, actual, normals):
        require((ref[4] == 0) == (row[4] == 0) and ref[8] == row[8], "injection mask or SA variable changed")
        radius = math.hypot(*row[:2])
        azimuth = (-row[1] / radius, row[0] / radius, 0)
        tangential_change = dot(azimuth, tuple(row[4] * v - ref[4] * u for v, u in zip(row[5:8], ref[5:8])))
        require(
            abs(tangential_change) < 1e-8 and abs(row[4] * row[7] - ref[4] * ref[7]) < 1e-8,
            "disk swirl or axial injection changed",
        )
        flux.append(row[3] * row[4] * dot(row[5:8], normal))
    return 36 * math.fsum(flux)


def run(bundle, selected, overrides):
    grids = {}
    target = bundle["expected_annulus_kg_s"]
    limit = bundle["absolute_allowed_roundoff_kg_s"]
    for name, grid in bundle["grids"].items():
        require(
            (len(grid["global_node_ids"]), len(grid["hub_quads_local"])) == GRID_SIZES[name],
            "wrong public grid footprint",
        )
        for fixture in grid["published"].values():
            require(digest(fixture["profile"].encode("ascii")) == fixture["sha256"], "reference profile hash mismatch")
        supplied = overrides.get(name)
        data = supplied.read_bytes() if supplied else grid["published"][selected]["profile"].encode("ascii")
        measured = evaluate(grid, data)
        error = measured - target
        grids[name] = {
            "verdict": "PASS" if abs(error) <= limit else "FAIL",
            "mass_flow_kg_s": measured,
            "signed_error_kg_s": error,
            "global_nodes": GRID_SIZES[name][0],
            "faces": GRID_SIZES[name][1],
            "profile_sha256": digest(data),
            "mesh_sha256": grid["mesh_sha256"],
        }
    return {
        "scope": "emitted public hub boundary input",
        "verdict": "PASS" if all(g["verdict"] == "PASS" for g in grids.values()) else "FAIL",
        "profile": selected,
        "target_kg_s": target,
        "roundoff_kg_s": limit,
        "grids": grids,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("original", "corrected"), required=True)
    for name in GRID_SIZES:
        parser.add_argument("--" + name, type=Path, help=f"substitute a newly emitted {name} inlet_leak.dat")
    args = parser.parse_args(argv)
    try:
        result = run(
            read_bundle(HERE / "profiles.json.gz"), args.profile, {name: getattr(args, name) for name in GRID_SIZES}
        )
    except (OSError, KeyError, ValueError, TypeError, IndexError) as exc:
        print(json.dumps({"verdict": "INVALID", "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
