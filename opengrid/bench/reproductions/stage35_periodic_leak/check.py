"""Replay the Stage 35 periodic hub-wall control on the two supplied native one-update returns."""

import argparse
import csv
import hashlib
import json
import math
import re
import struct
from itertools import islice
from pathlib import Path

import numpy as np

FIELDS = (
    "x",
    "y",
    "z",
    "Density",
    "Momentum_x",
    "Momentum_y",
    "Momentum_z",
    "Energy",
    "Turb_Kin_Energy",
    "Omega",
    "Grid_Velocity_x",
    "Grid_Velocity_y",
    "Grid_Velocity_z",
)
MESHES = {
    "old": "b645120e8be18c899e34880c10786ca7685bbd1fbecdffc4bf84e39f604907b8",
    "new": "7cb5201e2fcb1991d44a2e0223020fab317024453dd00ed3467503c85cc77cee",
}
PROFILES = {
    "old": "1f78007df057ba118b6d9ecc690b05387ceba3eae3b07aafe1c39ceb57497860",
    "new": "3ac64055f79e892ba52af4ece5a361de3da4ef5aca0c76dc80a7b8c4ddadd49a",
}
MASTER = {
    "old": "a5a3cbe24acd0cafa0b0acf2a0c14472b28e67e085f97f4d8817f41969d63cf0",
    "new": "077128c926ba124eb9b858f71c71917f599b2486444c05ae362eb2d3ee967ddc",
}
ORIGINAL_RECEIPT = "d59dfaf0c414552b849e86cf3eedaa7633b1372d1261ae2d5f01c0ff993311ea"
ORIGINAL_TERMINAL = "22298853bbe3865c70b4f09b71b85ea63a069debcab4e431a8e31fa98bd65777"
LEVEL = "d1577cd6c8486cac9363ff2f3ba598a63c5978ca9a3cd14516285246ebdc6d60"
REGISTERED_RELEASE = "3df805f396ae0c7a61c09e11ff84405af38cee5ff686228f1b30a9d4681b2404"
ROW = "cf57b2aba5c9b2d51713a92a5b8a9592fcb3bc6f87f615976885c233d6c7a850"
ELF = "0639d7f99ee01a37c2706564ef4cd062e9fa1337e68203bdd0eb7cd54ce57db6"
MOVED = (2440, 2441, 2552, 2551)
TARGET = 0.0505
WALL_TOL = 1e-8
GEOMETRY_TOL = 1e-12
POINTS = 2541800


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def checked(path, pin):
    require(re.fullmatch(r"[0-9a-f]{64}", pin or ""), "Missing SHA-256 for " + str(path))
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == pin, "SHA-256 mismatch for " + str(path))
    return path


def rotor_mesh(path):
    """Read zone one in native point order and retain the original, oriented patch faces."""
    points, patches = None, {}
    with path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"IZONE=") and int(line.split(b"=")[1]) > 1:
                break
            if line.startswith(b"NELEM="):
                for _ in islice(stream, int(line.split(b"=")[1])):
                    pass
            elif line.startswith(b"NPOIN="):
                n = int(line.split(b"=")[1])
                require(n == POINTS, "Unexpected rotor point count")
                points = np.empty((n, 3))
                for first in range(0, n, 32768):
                    last = min(first + 32768, n)
                    chunk = np.loadtxt(islice(stream, last - first), ndmin=2)
                    require(
                        chunk.shape == (last - first, 4) and np.array_equal(chunk[:, 3], np.arange(first, last)),
                        "Invalid native mesh point IDs",
                    )
                    points[first:last] = chunk[:, :3]
            elif line.startswith(b"MARKER_TAG="):
                tag = line.split(b"=")[1].strip().decode()
                require(tag not in patches, "Duplicate native marker")
                count = int(next(stream).split(b"=")[1])
                data = np.loadtxt(islice(stream, count), dtype=np.int64, ndmin=2)
                require(data.shape == (count, 5) and np.all(data[:, 0] == 9), "Expected native quadrilateral markers")
                require(min(data[:, 1:].ravel()) >= 0 and max(data[:, 1:].ravel()) < POINTS, "Unknown native vertex")
                patches[tag] = data[:, 1:]
    require(points is not None and np.isfinite(points).all(), "Missing native mesh coordinates")
    return points, patches


def field(path, points):
    with path.open("rb") as stream:
        header = stream.read(20)
        require(len(header) == 20, "Truncated native field header")
        magic, nv, n, _, _ = struct.unpack("<5i", header)
        require((magic, nv, n) == (535532, len(FIELDS), len(points)), "Wrong native rotor mesh, field or count")
        labels = tuple(stream.read(33).split(b"\0")[0].decode("ascii") for _ in range(nv))
        require(
            labels == FIELDS and path.stat().st_size == stream.tell() + 8 * nv * n,
            "Wrong or truncated native rotor records",
        )
        rows = np.memmap(path, "<f8", mode="r", offset=stream.tell(), shape=(n, nv))
    for first in range(0, len(rows), 32768):
        block = rows[first : first + 32768]
        require(
            np.array_equal(block[:, :3], points[first : first + len(block)])
            and np.isfinite(block).all()
            and np.all(block[:, 3] > 0),
            "Native coordinates, density or field health changed",
        )
    return rows


def rotation(angle):
    s, c = math.sin(angle), math.cos(angle)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def seam(points, patches):
    hub = set(np.unique(np.vstack([patches[k] for k in ("hub1", "hub_static1", "hub_leak1")])))
    left, right = [
        np.array(sorted(hub & set(np.unique(patches[name]))), dtype=int) for name in ("periodic1_1", "periodic2_1")
    ]
    require(len(left) == len(right) == 109 and not set(left) & set(right), "Incomplete independent rotor hub seam")
    turn = rotation(math.radians(10.0))
    xyz = points[left] @ turn.T
    distances = np.linalg.norm(xyz[:, None] - points[right][None], axis=2)
    matched = distances <= GEOMETRY_TOL
    require(np.all(matched.sum(0) == 1) and np.all(matched.sum(1) == 1), "Physical seam images missing or ambiguous")
    return left, right[np.argmax(matched, axis=1)], turn


def oriented_faces(patch):
    """Cyclic lists may start at another corner but must retain native winding."""
    rows = []
    for face in patch:
        i = int(np.argmin(face))
        rows.append(tuple(map(int, np.roll(face, -i))))
    require(len(set(rows)) == len(rows), "Duplicate native quadrilateral")
    return set(rows)


def verify_move(old, new):
    require(set(old) == set(new), "Native marker roster changed")
    for name in old:
        a, b = oriented_faces(old[name]), oriented_faces(new[name])
        removed, added = a - b, b - a
        want_removed = {MOVED} if name == "hub_leak1" else set()
        want_added = {MOVED} if name == "hub_static1" else set()
        require(
            removed == want_removed and added == want_added, "Incorrect actual face assignment or winding on " + name
        )


def assess_wall(points, patches, rows, role):
    l, r, turn = seam(points, patches)
    ids = np.stack([l, r], axis=1)
    stationary = np.isin(ids, patches["hub_static1"])
    leaking = np.isin(ids, patches["hub_leak1"])
    moving = np.isin(ids, patches["hub1"])
    q = rows[ids]
    velocity = q[:, :, 4:7] / q[:, :, 3, None]
    grid = q[:, :, 10:13]
    prescribed = np.cross([0, 0, 1792.70796], points[ids])
    prescribed[stationary] = 0.0
    grid_error = np.linalg.norm(grid - prescribed, axis=2)
    residual = np.linalg.norm(velocity[:, 0] @ turn.T - velocity[:, 1], axis=1)
    speed = np.linalg.norm(velocity, axis=2)
    pairs = ["/".join(map(str, a)) for a in ids]
    wanted = [pairs.index(k) for k in ("2331/2441", "2442/2552")]
    facts = {}
    for i in wanted:
        facts[pairs[i]] = {
            "stationary": stationary[i].tolist(),
            "leak": leaking[i].tolist(),
            "grid_m_s": grid[i].tolist(),
            "velocity_m_s": velocity[i].tolist(),
            "speed_m_s": speed[i].tolist(),
            "rotated_error_m_s": float(residual[i]),
        }
    mismatches = [
        p for p, s, m, i in zip(pairs, stationary, moving, leaking) if s[0] != s[1] or m[0] != m[1] or i[0] != i[1]
    ]
    unhealthy = [p for p, flags, v in zip(pairs, stationary, speed) if all(flags) and max(v) > WALL_TOL]
    first, second = wanted
    healthy_second = bool(stationary[second].all() and max(speed[second]) <= WALL_TOL)
    if role == "old":
        ok = (
            mismatches == ["2331/2441", "2442/2552"]
            and stationary[first].tolist() == [True, False]
            and leaking[first].all()
            and leaking[second].tolist() == [False, True]
            and speed[first, 0] > 1.0
        )
    else:
        ok = (
            not mismatches
            and stationary[first].all()
            and leaking[first].all()
            and not leaking[second].any()
            and max(speed[first]) <= WALL_TOL
        )
    return {
        "pairs": len(l),
        "known_pairs": facts,
        "physical_mismatches": mismatches,
        "stationary_violations": unhealthy,
        "maximum_grid_error_m_s": float(grid_error.max()),
        "maximum_rotated_error_m_s": float(residual.max()),
        "primary_pass": bool(ok and healthy_second and grid_error.max() <= WALL_TOL and residual.max() <= WALL_TOL),
    }


def rates(points, patches, rows, profile):
    faces = patches["hub_leak1"]
    ids = np.unique(faces)
    with profile.open() as f:
        header = [next(f).strip() for _ in range(4)]
        require(
            header == ["NMARK= 1", "MARKER_TAG= hub_leak1", f"NROW= {len(ids)}", "NCOL= 10"], "Incorrect profile header"
        )
        p = np.loadtxt(f, ndmin=2)
    require(
        p.shape == (len(ids), 10) and np.isfinite(p).all() and np.max(abs(p[:, :3] - points[ids])) < GEOMETRY_TOL,
        "Hub profile rows do not match true native faces",
    )
    xyz = points[faces]
    mid = (xyz + np.roll(xyz, -1, axis=1)) * 0.5
    center = xyz.mean(1)[:, None]
    dual = (np.cross(mid - xyz, center - xyz) + np.cross(center - xyz, np.roll(mid, 1, axis=1) - xyz)) * 0.5
    radial = xyz.mean(1)
    radial[:, 2] = 0
    orientation = np.sign((dual.sum(1) * radial).sum(1))
    require((orientation != 0).all(), "Hub face has singular orientation")
    dual *= orientation[:, None, None]
    prescribed = p[:, 3, None] * p[:, 4, None] * p[:, 5:8] / np.linalg.norm(p[:, 5:8], axis=1)[:, None]
    nodal = rows[ids, 4:7]
    local = np.searchsorted(ids, faces)

    def integrate(flux):
        return 36 * math.fsum((dual * flux[local]).sum(axis=(1, 2)).tolist())

    expected, returned = integrate(prescribed), integrate(nodal)
    require(abs(expected - TARGET) <= 1e-11, "Prepared native input misses the design flow")
    return {
        "requested_kg_s": TARGET,
        "prescribed_kg_s": expected,
        "returned_nodal_advective_kg_s": returned,
        "returned_minus_requested_kg_s": returned - TARGET,
        "physical_faces": len(faces),
        "injecting_nodes": int((p[:, 4] > 0).sum()),
    }


def issue_record(directory, role, receipt):
    require(receipt["role"] == role, "Swapped Stage 35 roles")
    if role == "old":
        require(
            receipt["release"] == REGISTERED_RELEASE
            and receipt["registration"] == ROW
            and receipt["outputs"]["restart_0.dat"] == ORIGINAL_TERMINAL,
            "Wrong original public return",
        )
    entry = json.loads(checked(directory / "entry.json", receipt["entry"]).read_bytes())
    exit_record = json.loads(checked(directory / "exit.json", receipt["exit"]).read_bytes())
    guest = json.loads(checked(directory / "guest.json", receipt["guest"]).read_bytes())
    argv = entry["argv"]
    require(
        entry["role"] == role
        and entry["registration"] == receipt["registration"]
        and entry["release"] == receipt["release"]
        and exit_record["entry_sha"] == receipt["entry"]
        and exit_record["returncode"] == 0
        and exit_record["stop"] is None,
        "Missing, wrong-role or unsuccessful native update",
    )
    require(
        guest["elf_sha256"] == ELF
        and guest["ret"] == 0
        and guest["fault"] is None
        and guest["all_eight_active"]
        and set(guest["ranks"]) == set(map(str, range(8)))
        and len({r["pid"] for r in guest["ranks"].values()}) == 8
        and all(r["ticks"] > r["first_ticks"] for r in guest["ranks"].values())
        and argv[argv.index("--cpus") + 1] == "8"
        and argv[-1] == ELF,
        "Wrong native solver or rank witness",
    )
    mounts = {}
    for i, flag in enumerate(argv[:-1]):
        if flag == "-v":
            parts = argv[i + 1].rsplit(":", 2)
            if len(parts) == 3 and parts[2] == "ro":
                require(parts[1] not in mounts, "Duplicate read-only input mount")
                mounts[parts[1]] = Path(parts[0])
    required = {
        "mesh.su2": "/probe/mesh.su2",
        "run.cfg": "/probe/case/run.cfg",
        "initial_0.dat": "/probe/case/initial_0.dat",
        "initial_1.dat": "/probe/case/initial_1.dat",
        "zone_1_warm.cfg": "/probe/case/zone_1_warm.cfg",
        "zone_2_warm.cfg": "/probe/case/zone_2_warm.cfg",
        "inlet_leak.dat": "/probe/case/inlet_leak.dat",
    }
    require(
        all(mounts.get(dest, Path()).name == filename for filename, dest in required.items()),
        "Missing actual mature native input mount",
    )
    require(
        mounts.get("/probe/case/inlet_leak_0.dat") == mounts["/probe/case/inlet_leak.dat"]
        and mounts["/probe/case/run.cfg"].parent.name == role
        and mounts["/probe/case/inlet_leak.dat"].parent.name == role
        and (role != "new" or mounts["/probe/mesh.su2"].parent.name == role),
        "Swapped native mesh/profile role",
    )
    with checked(directory / "case/run.csv", receipt["outputs"]["run.csv"]).open() as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        history = list(reader)
    require(
        len(history) == 1
        and all(float(history[0][k]) == 0 for k in ("Time_Iter", "Outer_Iter", "Inner_Iter"))
        and all(math.isfinite(float(s)) for s in history[0].values()),
        "Expected one finite mature native update",
    )
    return checked(directory / "case/restart_0.dat", receipt["outputs"]["restart_0.dat"])


def assess(path, pin):
    pair = json.loads(checked(path, pin).read_bytes())
    base = path.parent
    require(set(pair) == {"initial", "old", "new"}, "Expected incoming field and two distinct native arms")
    initial = checked(base / pair["initial"], LEVEL)
    output, physical = {}, {}
    for role in ("old", "new"):
        item = pair[role]
        require(
            set(item) == {"mesh", "profile", "master", "receipt", "receipt_sha256"},
            "Incomplete native boundary manifest",
        )
        record_path = checked(base / item["receipt"], item["receipt_sha256"])
        if role == "old":
            require(
                item["receipt_sha256"] == ORIGINAL_RECEIPT, "Original public control receipt differs from attempt 65"
            )
        receipt = json.loads(record_path.read_bytes())
        terminal = issue_record(record_path.parent, role, receipt)
        checked(base / item["master"], MASTER[role])
        points, patches = rotor_mesh(checked(base / item["mesh"], MESHES[role]))
        profile = checked(base / item["profile"], PROFILES[role])
        physical[role] = patches
        if role == "new":
            verify_move(physical["old"], physical["new"])
        incoming = field(initial, points)
        returned = field(terminal, points)
        result = assess_wall(points, patches, returned, role)
        result["leak"] = rates(points, patches, returned, profile)
        result["incoming_leak_on_this_mesh"] = rates(points, patches, incoming, profile)[
            "returned_nodal_advective_kg_s"
        ]
        if role == "old":
            result["incoming_original_mesh_wall"] = assess_wall(points, patches, incoming, "old")["known_pairs"]
        result["terminal_sha256"] = receipt["outputs"]["restart_0.dat"]
        result["receipt_sha256"] = item["receipt_sha256"]
        output[role] = result
    require(output["old"]["primary_pass"], "The archived original stationary/open defect was not reproduced")
    new_violations = sorted(set(output["new"]["stationary_violations"]) - set(output["old"]["stationary_violations"]))
    return {
        "assessed": True,
        "passed": output["new"]["primary_pass"] and not new_violations,
        "arms": output,
        "new_stationary_violations": new_violations,
        "pair_sha256": pin,
        "scope": "First native stationary-wall update on the specified mature coarse Stage 35 input.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", required=True, type=Path)
    parser.add_argument("--pair-sha256", required=True)
    args = parser.parse_args()
    try:
        result = assess(args.pair.resolve(), args.pair_sha256)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
        StopIteration,
        UnicodeError,
        struct.error,
        csv.Error,
    ) as exc:
        print(json.dumps({"assessed": False, "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
