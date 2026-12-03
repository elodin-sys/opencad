"""Sparse, mesh-bound interpolation for strictly shared interior points of a rotor restart."""

import hashlib
import json
import re
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, islice
from pathlib import Path

import numpy as np

from opencad.io import load_json, sha256_file
from opencad.sim.su2_carry_walls import configured, native_layout, require

# SU2/VTK HEXAHEDRON native vertex order
CORNERS = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)])
TRIANGLES = np.array(list(combinations(range(8), 3)))


@dataclass(frozen=True)
class CellRequest:
    source_mesh_sha256: str
    target_mesh_sha256: str
    target_ids: tuple[int, ...]

    @classmethod
    def read(cls, path):
        data = load_json(path)
        require(
            isinstance(data, dict)
            and set(data) == {"version", "source_mesh_sha256", "target_mesh_sha256", "target_ids"}
            and type(data["version"]) is int
            and data["version"] == 1,
            "invalid carry_cell_points registration",
        )
        require(isinstance(data["target_ids"], list), "carry_cell_points needs a list of native target vertex IDs")
        return cls(data["source_mesh_sha256"], data["target_mesh_sha256"], tuple(data["target_ids"]))

    def __post_init__(self):
        ids = self.target_ids
        require(
            isinstance(ids, tuple)
            and 1 <= len(ids) <= 32
            and all(type(i) is int and i >= 0 for i in ids)
            and len(set(ids)) == len(ids),
            "carry_cell_points needs 1 to 32 distinct native target vertex IDs",
        )
        hashes = (self.source_mesh_sha256, self.target_mesh_sha256)
        require(
            all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes), "invalid native mesh SHA-256"
        )
        object.__setattr__(self, "target_ids", tuple(sorted(ids)))

    def key(self):
        payload = ["strict-native-hex-v1", self.source_mesh_sha256, self.target_mesh_sha256, self.target_ids]
        return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def shape(u):
    basis = np.where(CORNERS, u, 1 - u)
    derivatives = (2 * CORNERS - 1) * basis[:, [1, 2, 0]] * basis[:, [2, 0, 1]]
    return basis.prod(axis=1), derivatives


def separation(corners, point, margin):
    """Any plane with all corners strictly on the far side excludes the entire trilinear image."""
    relative = corners - point
    a, b, c = relative[TRIANGLES].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    distance = normals @ relative.T
    guard = np.abs(normals).sum(axis=1) * margin
    return np.any(distance.min(axis=1) > guard) or np.any(distance.max(axis=1) < -guard)


def interior_weights(corners, point, margin):
    """Prove existence and uniqueness with a globally contractive preconditioned inverse on the unit cube."""
    # Use local coordinates to keep the ordinary interpolation accurate near a small cell far from the origin.
    c, delta = corners - corners[0], point - corners[0]
    u = np.full(3, 0.5)
    try:
        for _ in range(12):
            weights, grad = shape(u)
            step = np.linalg.solve(c.T @ grad, delta - weights @ c)
            u += step
            if not np.isfinite(u).all() or np.max(np.abs(u)) > 4:
                return None
            if np.max(np.abs(step)) < 2e-13:
                break
        else:
            return None
        if np.any(u <= 0) or np.any(u >= 1):
            return None
        inverse = np.linalg.inv(c.T @ shape(u)[1])
    except np.linalg.LinAlgError:
        return None

    # Exact rational arithmetic checks the proposed double-precision inverse. Each Jacobian column is bilinear,
    # so the infinity norm of I-AJ is bounded by its largest value at the eight corners (convexity).
    rational = np.vectorize(lambda v: Fraction(float(v)), otypes=[object])
    exact = rational(corners)
    local = exact - exact[0]
    A = rational(inverse)
    if np.dot(A[0], np.cross(A[1], A[2])) <= 0:
        return None
    contraction = max(abs(np.eye(3, dtype=int) - A @ local.T @ shape(v)[1]).sum(axis=1).max() for v in CORNERS)
    if contraction >= 1:
        return None
    root = rational(u)
    residual = shape(root)[0] @ local - (rational(point) - exact[0])
    numerical_error = max(abs(A @ residual)) / (1 - contraction)
    if numerical_error > Fraction(1, 10**12):
        return None
    bound = max(abs(A @ residual) + Fraction(float(margin)) * abs(A).sum(axis=1))
    if bound >= (1 - contraction) * min(min(root), min(1 - root)):
        return None
    # The strict ball around u maps into itself and is interior. A has positive determinant and AJ stays
    # in the nonsingular unit neighborhood of I throughout the cell, so J has positive determinant everywhere.
    return shape(u)[0]


def frame(deck, markers, origin, turns):
    lines = [line.split("%", 1)[0].partition("=") for line in deck.splitlines()]
    cards = [value for key, _, value in lines if key.strip() == "MARKER_PERIODIC"]
    if len(cards) != 1:
        return False
    entries = [s.strip() for s in cards[0].strip().strip("()").split(",")]
    if len(entries) != 11 or entries[0] == entries[1] or not set(entries[:2]) <= markers.keys():
        return False
    try:
        values = np.array(entries[2:], float)
    except ValueError:
        return False
    return (
        np.array_equal(values[:3], origin)
        and np.all(values[6:] == 0)
        and np.allclose(configured(values[3:6]), turns[2], rtol=0, atol=16 * np.finfo(float).eps)
        and np.allclose(configured(-values[3:6]), turns[1], rtol=0, atol=16 * np.finfo(float).eps)
    )


def candidates(path, points, queries, margin):
    """Scan native all-hex connectivity once; retain only cells whose coordinate bounds meet a selected point."""
    found = {key: [] for key in queries}
    with path.open("rb") as stream:
        if stream.readline().strip() != b"NDIME= 3":
            return None
        label, _, count = stream.readline().partition(b"=")
        if label != b"NELEM" or int(count) < 1:
            return None
        for start in range(0, int(count), 8192):
            size = min(8192, int(count) - start)
            try:
                raw = np.loadtxt(islice(stream, size), dtype=np.int64, ndmin=2)
            except ValueError:
                return None  # mixed/unsupported element layouts cannot certify exclusion
            if raw.shape != (size, 10) or np.any(raw[:, 0] != 12):
                return None
            ids = raw[:, 1:9]
            require(
                np.array_equal(raw[:, -1], np.arange(start, start + size))
                and ids.min() >= 0
                and ids.max() < len(points),
                "invalid native source cell or vertex IDs",
            )
            corners = points[ids]
            lo, hi = corners.min(axis=1) - margin, corners.max(axis=1) + margin
            for key, point in queries.items():
                hits = np.flatnonzero(np.all((lo <= point) & (point <= hi), axis=1))
                found[key].extend((start + int(i), ids[i].copy()) for i in hits)
    return found


@dataclass
class CellTransfer:
    request: CellRequest
    source_level: Path
    target_level: Path
    source_config: str
    target_config: str

    def apply(self, names, source, target, carried, images, turns, origin):
        req = self.request
        require(len(target) >= len(req.target_ids), "target does not include all registered points")
        receipt = {
            "registration": req.key(),
            "requested_source_mesh_sha256": req.source_mesh_sha256,
            "requested_target_mesh_sha256": req.target_mesh_sha256,
            "verified_meshes": False,
            "applied": 0,
            "unrequested": len(target) - len(req.target_ids),
            "rows": {},
        }
        rows = receipt["rows"]

        def fallback(reason):
            rows.update({str(i): {"status": reason} for i in req.target_ids if str(i) not in rows})
            return receipt

        if not all(
            (p / file).is_file()
            for p in (self.source_level, self.target_level)
            for file in ("mesh.su2", "points.npy", "markers.json")
        ):
            return fallback("missing native mesh metadata")
        for level, digest in ((self.source_level, req.source_mesh_sha256), (self.target_level, req.target_mesh_sha256)):
            require(sha256_file(level / "mesh.su2") == digest, "carry_cell_points native mesh digest mismatch")
        receipt["verified_meshes"] = True
        source_markers = load_json(self.source_level / "markers.json")
        target_markers = load_json(self.target_level / "markers.json")
        require(
            isinstance(source_markers, dict) and isinstance(target_markers, dict), "invalid native marker inventories"
        )
        if not frame(self.source_config, source_markers, origin, turns) or not frame(
            self.target_config, target_markers, origin, turns
        ):
            return fallback("unverified periodic frame")
        sx = native_layout(self.source_level, source_markers, coordinate_tolerance=0)
        tx = native_layout(self.target_level, target_markers, coordinate_tolerance=0)
        xyz = [names.index(a) for a in "xyz"]
        require(
            len(set(names)) == len(names) and np.array_equal(source[:, xyz], sx),
            "source restart and native vertex order differ",
        )
        ids = list(req.target_ids)
        require(ids[-1] < len(tx), "registered target ID absent from native mesh")
        if np.array_equal(target, tx):
            output = dict(zip(ids, ids))
        else:  # File-only callers can request exactly the registered coordinates in sorted native ID order.
            require(np.array_equal(target, tx[ids]), "target coordinates differ from the native vertex order")
            output = dict(zip(ids, range(len(ids))))
        boundary = {i for members in target_markers.values() for i in ids if i in members}
        for i in boundary:
            rows[str(i)] = {"status": "target boundary"}
        # A signed axis rotation uses exactly the same matrices as the ordinary vector transfer.
        queries = {
            (i, t): (tx[i] - origin) @ turn + origin for i in ids if i not in boundary for t, turn in enumerate(turns)
        }
        if not queries:
            return receipt
        scale = max(1.0, float(np.max(np.abs(sx))), float(np.max(np.abs(origin))), float(np.max(np.abs(target))))
        margin = 256 * np.finfo(float).eps * scale
        nearby = candidates(self.source_level / "mesh.su2", sx, queries, margin)
        if nearby is None:
            return fallback("unsupported native volume mesh")
        for i in ids:
            if i in boundary:
                continue
            owners, uncertain = [], False
            for t in range(len(turns)):
                point = queries[i, t]
                for cell, vertices in nearby[i, t]:
                    c = sx[vertices]
                    if separation(c, point, margin):
                        continue
                    weights = interior_weights(c, point, margin)
                    if weights is None:
                        uncertain = True
                    else:
                        owners.append((cell, vertices, weights, t))
            if len(owners) != 1 or uncertain:
                reason = "outside source volume"
                if uncertain:
                    reason = "uncertified or boundary"
                if len(owners) > 1:
                    reason = "overlapping source cells"
                rows[str(i)] = {"status": reason}
                continue
            cell, vertices, weights, t = owners[0]
            state = weights @ images[t][vertices]
            require(np.isfinite(state).all(), "nonfinite contained-cell restart state")
            carried[output[i]] = state
            rows[str(i)] = {
                "status": "interpolated",
                "cell": cell,
                "image": (0, -1, 1)[t],
                "vertices": vertices.tolist(),
                "weights": weights.tolist(),
            }
            receipt["applied"] += 1
        return receipt
