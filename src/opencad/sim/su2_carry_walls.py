"""Preserve eligible wall velocities during a cross-grid rotor restart transfer."""

import math
from collections import deque
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from opencad.io import load_json


@dataclass
class Boundaries:
    source: dict
    target: dict
    walls: set
    stationary: set
    periodic: tuple
    omega: np.ndarray
    motion_origin: tuple | None = None
    periodic_turn_degrees: tuple | None = None
    donor_coordinates: np.ndarray | None = None
    target_coordinates: np.ndarray | None = None
    weak: frozenset = frozenset()
    zero_heat: frozenset = frozenset()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def signatures(markers, labels, walls, count):
    # Exact membership preserves inlet/wall junctions, stationary/rotating
    # junctions, and the individual periodic boundary IDs on each face.
    require(set(markers) == set(labels) and len(labels) <= 63, "unmatched marker schemas")
    bit = np.zeros(count, dtype=np.int64)
    wall_bits = 0
    for i, label in enumerate(labels):
        ids = np.asarray(markers[label])
        require(
            ids.ndim == 1
            and np.issubdtype(ids.dtype, np.integer)
            and len(ids)
            and ids.min() >= 0
            and ids.max() < count
            and len(np.unique(ids)) == len(ids),
            "bad or duplicate marker IDs: " + label,
        )
        bit[ids] |= 1 << i
        if label in walls:
            wall_bits |= 1 << i
    return {int(k): np.flatnonzero(bit == k) for k in np.unique(bit[(bit & wall_bits) != 0])}


def rotation(axis, angle):
    x, y, z = axis
    skew = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + math.sin(angle) * skew + (1 - math.cos(angle)) * (skew @ skew)


def protect(names, source, target, ordinary, boundary, *, origin, axis, blade_count):
    """Change only target wall rows in ordinary, retaining measured source wall data.
    Missing context leaves the legacy interpolant intact. A supplied incompatible
    mesh/marker/physics description is rejected before any row is changed.
    """
    if boundary is None:
        return {"scope": "legacy", "protected": 0}
    labels = sorted(boundary.source)
    walls = set(boundary.walls)
    stationary = set(boundary.stationary)
    seams = set(boundary.periodic)
    require(
        walls
        and walls <= set(labels)
        and stationary <= walls
        and len(boundary.periodic) == 2
        and len(seams) == 2
        and seams <= set(labels)
        and not walls & seams,
        "invalid boundary roles",
    )
    require(
        len(names) == len(set(names))
        and len(ordinary) == len(target)
        and np.isfinite(origin).all()
        and np.isfinite(axis).all()
        and np.linalg.norm(axis) > 0
        and blade_count >= 2,
        "invalid transfer input",
    )
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    omega = np.asarray(boundary.omega, dtype=float)
    require(
        omega.shape == (3,)
        and np.isfinite(omega).all()
        and np.linalg.norm(np.cross(omega, axis)) <= 2e-8 * max(1.0, np.linalg.norm(omega)),
        "rotation and periodic axis disagree",
    )
    if boundary.motion_origin is not None:
        require(frame_matches(boundary, origin, axis, blade_count), "wall deck transform differs from the carry frame")
    if boundary.target_coordinates is not None:
        require(np.array_equal(boundary.target_coordinates, target), "wrong target global vertex order")
    index = {name: i for i, name in enumerate(names)}
    xyz = [index[k] for k in "xyz"]
    if boundary.donor_coordinates is not None:
        coords = boundary.donor_coordinates
        require(
            coords.shape == (len(source), 3) and np.allclose(source[:, xyz], coords, rtol=0.0, atol=1e-12),
            "donor restart and wall marker global vertex order differ",
        )
    density, energy = index["Density"], index["Energy"]
    momentum = [index["Momentum_" + k] for k in "xyz"]
    grid = [index["Grid_Velocity_" + k] for k in "xyz"] if all("Grid_Velocity_" + k in index for k in "xyz") else None
    sa = index.get("Nu_Tilde")
    src = signatures(boundary.source, labels, walls, len(source))
    dest = signatures(boundary.target, labels, walls, len(target))
    require(set(dest) <= set(src), "target wall signature missing from donor")
    seam_bits = sum(1 << labels.index(label) for label in seams)
    require(
        not any(key & seam_bits == seam_bits for key in set(dest) | set(src)), "vertex appears on both periodic faces"
    )
    require(np.isfinite(source[:, density]).all() and np.min(source[:, density]) > 0, "bad donor density")
    receipt = {"scope": "verified no-slip velocity and smooth-wall SA only", "protected": 0, "skipped": 0, "groups": []}
    turns = [rotation(axis, ang) for ang in (0.0, -2 * math.pi / blade_count, 2 * math.pi / blade_count)]
    for key, ids in dest.items():
        patch = {label for i, label in enumerate(labels) if key & (1 << i)}
        group = {"markers": sorted(patch), "source_nodes": len(src[key]), "target_nodes": len(ids)}
        receipt["groups"].append(group)
        if patch - walls - seams:
            # Supported SU2 8.5 stationary wall constraints take precedence over
            # specific weak Giles/profiled-inlet conditions. Certify their actual
            # source values and periodic partners before changing a shared vertex.
            result = stationary_junction(
                boundary,
                patch,
                labels,
                key,
                src,
                dest,
                source,
                target,
                ordinary,
                xyz,
                momentum,
                grid,
                density,
                energy,
                sa,
            )
            if result is None:
                group["action"] = "unchanged mixed wall/open boundary"
                receipt["skipped"] += len(ids)
            else:
                group["action"] = result
                receipt["protected"] += len(ids)
            continue
        rotations = turns[:1] if seams & patch else turns
        moving = not stationary & patch and np.any(omega)
        src_rows = source[src[key]]
        sp = src_rows[:, xyz]
        # Transport only velocity relative to local prescribed motion. Inertial
        # velocity, including any measured donor residual, is a vector.
        prescribed = np.cross(omega, sp - origin) if moving else np.zeros_like(sp)
        residuals = src_rows[:, momentum] / src_rows[:, density, None] - prescribed
        grid_residuals = src_rows[:, grid] - prescribed if grid is not None else None
        pool = np.vstack([(sp - origin) @ rot.T + origin for rot in rotations])
        vec = np.vstack([residuals @ rot.T for rot in rotations])
        coordinates = target[ids]
        count = min(4, len(pool))
        dist, j = cKDTree(pool).query(coordinates, k=list(range(1, count + 1)))
        w = 1.0 / np.maximum(dist, 1e-12) ** 2
        w /= w.sum(axis=1, keepdims=True)
        nominal = np.cross(omega, coordinates - origin) if moving else np.zeros_like(coordinates)
        velocity = nominal + np.einsum("ij,ijk->ik", w, vec[j])
        # Preserve the existing density and every target's internal energy.
        # Wall pressure, temperature and unknown scalars cannot be certified
        # by marker membership on a two-sided blade and stay at the baseline.
        rho = ordinary[ids, density]
        require(np.all(rho > 0), "invalid previously carried density")
        before = ordinary[np.ix_(ids, momentum)] / rho[:, None]
        ordinary[ids, energy] += 0.5 * rho * np.sum((velocity - before) * (velocity + before), axis=1)
        ordinary[np.ix_(ids, momentum)] = rho[:, None] * velocity
        if grid is not None:
            grid_pool = np.vstack([grid_residuals @ rot.T for rot in rotations])
            ordinary[np.ix_(ids, grid)] = nominal + np.einsum("ij,ijk->ik", w, grid_pool[j])
        zero_sa = sa is not None and np.all(src_rows[:, sa] == 0.0)
        if zero_sa:
            ordinary[ids, sa] = 0.0
        group.update(
            action="protected constrained wall state",
            k=count,
            rotating_reference=bool(moving),
            images=len(rotations),
            nearest_max_m=float(dist[:, 0].max()),
            zero_smooth_wall_SA=bool(zero_sa),
        )
        if sa is not None and not zero_sa:
            group["SA_note"] = "nonzero donor datum; ordinary scalar retained"
        receipt["protected"] += len(ids)
    return receipt


def boundary_context(source_markers, target_markers, source_cfg, target_cfg):
    """Resolve compatible wall roles from ordinary input decks, independent of marker names.
    Old archives can lack the optional metadata. The caller retains the normal carry then.
    """
    if any(x is None for x in (source_markers, target_markers, source_cfg, target_cfg)):
        return None

    def options(deck):
        cfg = dict(
            tuple(s.strip() for s in line.split("=", 1))
            for line in deck.splitlines()
            if "=" in line and not line.lstrip().startswith("%")
        )

        def opts(key):
            value = cfg.get(key, "").strip().removeprefix("(").removesuffix(")")
            return [token.strip() for token in value.split(",") if token.strip()]

        if any(
            cfg.get(k) != v
            for k, v in {
                "SOLVER": "RANS",
                "MATH_PROBLEM": "DIRECT",
                "GRID_MOVEMENT": "ROTATING_FRAME",
                "KIND_TURB_MODEL": "SA",
                "REF_DIMENSIONALIZATION": "DIMENSIONAL",
                "FLUID_MODEL": "IDEAL_GAS",
            }.items()
        ):
            return None
        if (
            cfg.get("MULTIZONE_MESH", "NO") != "NO"
            or "MARKER_ISOTHERMAL" in cfg
            or any(
                k in cfg
                for k in (
                    "MARKER_WALL_FUNCTIONS",
                    "WALL_ROUGHNESS",
                    "MARKER_ROUGHNESS",
                    "KIND_TRANS_MODEL",
                    "CONFIG_LIST",
                    "MARKER_ZONE_INTERFACE",
                    "MARKER_MIXINGPLANE_INTERFACE",
                    "MARKER_FLUID_INTERFACE",
                )
            )
        ):
            return None
        aliases = opts("MARKER_HEATFLUX")
        p = opts("MARKER_PERIODIC")
        require(len(aliases) > 0 and len(aliases) % 2 == 0 and len(p) == 11, "unsupported wall or periodic card")
        heat = tuple(sorted((str(k), float(v)) for k, v in zip(aliases[::2], aliases[1::2])))
        still = frozenset(opts("MARKER_SHROUD"))
        origin = tuple(float(i) for i in cfg["MOTION_ORIGIN"].split())
        omega = tuple(float(i) for i in cfg["ROTATION_RATE"].split())
        weak = {}
        giles = opts("MARKER_GILES")
        inlets = opts("MARKER_INLET")
        if len(giles) % 9 or len(inlets) % 6:
            return None
        for i in range(0, len(giles), 9):
            if giles[i + 1] in ("TOTAL_CONDITIONS_PT", "STATIC_PRESSURE_1D"):
                weak[giles[i]] = giles[i + 1]
        if (
            cfg.get("INLET_TYPE") == "MASS_FLOW"
            and cfg.get("SPECIFIED_INLET_PROFILE") == "YES"
            and cfg.get("INLET_FILENAME")
        ):
            for tag in inlets[::6]:
                require(tag not in weak, "ambiguous inlet role")
                weak[tag] = "PROFILED_MASS_FLOW"
        return heat, still, tuple(p[:2]), omega, origin, tuple(float(v) for v in p[2:]), weak

    src = options(source_cfg)
    tgt = options(target_cfg)
    if src is None or tgt is None:
        return None
    require(src == tgt, "source and target wall or frame conditions differ")
    heat, still, seams, omega, origin, transform, weak = tgt
    require(
        np.shape(origin) == (3,)
        and np.shape(omega) == (3,)
        and np.isfinite(omega).all()
        and np.isfinite(origin).all()
        and np.allclose(origin, transform[:3], atol=1e-12, rtol=0.0)
        and np.all(np.asarray(transform[6:]) == 0.0),
        "unsupported periodic transform",
    )
    return Boundaries(
        source_markers,
        target_markers,
        {k for k, _ in heat},
        still,
        seams,
        np.array(omega),
        origin,
        transform[3:6],
        weak=frozenset(weak),
        zero_heat=frozenset(k for k, v in heat if v == 0.0),
    )


def configured(angles):
    rx, ry, rz = (rotation(e, a) for e, a in zip(np.eye(3), np.radians(angles)))
    return rz @ ry @ rx


def stationary_junction(
    b, names, labels, key, src, dest, source, target, carried, xyz, momentum, grid, density, energy, sa
):
    """Apply a proven stationary corner. Leave unverified shared points untouched."""
    seams = set(b.periodic)
    fixed = set(b.stationary) & set(b.zero_heat)
    if (
        len(names & fixed) != 1
        or len(names & b.weak) != 1
        or names - fixed - b.weak - seams
        or grid is None
        or sa is None
    ):
        return None
    cols = momentum + [sa] + grid

    def zero(group):
        return np.all(source[np.ix_(src[group], cols)] == 0.0)

    if not zero(key):
        return None
    if names & seams:
        without = key & ~sum(1 << labels.index(tag) for tag in seams)
        first, second = [without | (1 << labels.index(tag)) for tag in b.periodic]
        if not all(k in src and k in dest and zero(k) for k in (first, second)):
            return None
        o = np.asarray(b.motion_origin)
        angles = np.asarray(b.periodic_turn_degrees)
        for array, groups in ((source[:, xyz], src), (target, dest)):
            lo = array[groups[first]]
            hi = array[groups[second]]
            if len(lo) != len(hi):
                return None
            for ends, mates, rot in ((lo, hi, configured(angles)), (hi, lo, configured(-angles))):
                d, j = cKDTree(mates).query((ends - o) @ rot.T + o, k=[1, 2])
                if d[:, 0].max() > 1e-8 or d[:, 1].min() <= 1e-8 or len(np.unique(j[:, 0])) != len(ends):
                    return None
    ids = dest[key]
    rows = carried[ids]
    require(np.isfinite(rows).all() and np.all(rows[:, density] > 0.0), "invalid boundary restart state")
    carried[ids, energy] = rows[:, energy] - 0.5 * np.sum(rows[:, momentum] ** 2, axis=1) / rows[:, density]
    carried[np.ix_(ids, cols)] = 0.0
    return "stationary smooth-wall constraints"


def frame_matches(boundaries, origin, axis, blade_count):
    """SU2 applies X then Y then Z Euler angles. The reverse marker negates each angle."""
    axis = np.asarray(axis, dtype=float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or np.linalg.norm(axis) == 0 or blade_count < 2:
        return False
    angles = np.asarray(boundaries.periodic_turn_degrees)
    expected = rotation(axis / np.linalg.norm(axis), 2 * math.pi / blade_count)
    return (
        np.allclose(boundaries.motion_origin, origin, atol=1e-12, rtol=2e-8)
        and np.allclose(configured(angles), expected, atol=1e-10, rtol=0.0)
        and np.allclose(configured(-angles), expected.T, atol=1e-10, rtol=0.0)
    )


def native_layout(level, markers, *, coordinate_tolerance=1e-12):
    """Bind the two derived sidecars to global IDs and boundary faces in the SU2 mesh."""
    points = np.load(level / "points.npy", mmap_mode="r")
    require(points.ndim == 2 and points.shape[1] == 3, "invalid rotor coordinate array")
    seen = set()
    has_points = False
    with (level / "mesh.su2").open("rb") as stream:
        require(stream.readline().strip() == b"NDIME= 3", "expected a single three-dimensional rotor mesh")
        for line in stream:
            name, _, value = line.partition(b"=")
            if name == b"NELEM":
                deque(islice(stream, int(value)), maxlen=0)
            elif name == b"NPOIN":
                require(not has_points and int(value) == len(points), "different native point count")
                has_points = True
                for start in range(0, len(points), 32768):
                    count = min(32768, len(points) - start)
                    rows = np.loadtxt(islice(stream, count), ndmin=2)
                    require(
                        rows.shape == (count, 4)
                        and np.array_equal(rows[:, 3], np.arange(start, start + count))
                        and np.allclose(rows[:, :3], points[start : start + count], rtol=0.0, atol=coordinate_tolerance),
                        "mesh and point sidecar vertex IDs disagree",
                    )
            elif name == b"MARKER_TAG":
                tag = value.strip().decode()
                header = next(stream, None)
                require(header is not None, f"truncated native mesh after MARKER_TAG {tag}")
                key, _, count = header.partition(b"=")
                require(key == b"MARKER_ELEMS" and tag in markers and tag not in seen, "unexpected native marker")
                rows = np.loadtxt(islice(stream, int(count)), dtype=np.int64, ndmin=2)
                native_ids = np.unique(rows[:, 1:])
                require(
                    rows.shape == (int(count), 5)
                    and np.all(rows[:, 0] == 9)
                    and np.array_equal(native_ids, np.sort(markers[tag])),
                    "mesh and sidecar marker IDs disagree",
                )
                seen.add(tag)
    require(has_points and seen == set(markers), "incomplete native rotor geometry")
    return points


def from_level(
    restart: Path, target_level: Path, target_config: str, *, origin, axis, blade_count
) -> tuple[Boundaries | None, str | None]:
    source_level = restart.parent.parent
    source_deck = restart.parent / "warm.cfg"
    if not source_deck.is_file() or any(
        not (level / name).is_file()
        for level in (source_level, target_level)
        for name in ("markers.json", "points.npy", "mesh.su2")
    ):
        return None, "missing native mesh, markers, coordinates or source deck"
    source_markers = load_json(source_level / "markers.json")
    target_markers = load_json(target_level / "markers.json")
    boundaries = boundary_context(source_markers, target_markers, source_deck.read_text(), target_config)
    if boundaries is None:
        return None, "unsupported solver or boundary deck"
    if not frame_matches(boundaries, origin, axis, blade_count):
        return None, "SU2 Euler transforms differ from the prescribed passage rotation"
    boundaries.donor_coordinates = native_layout(source_level, source_markers)
    boundaries.target_coordinates = native_layout(target_level, target_markers)
    return boundaries, None
