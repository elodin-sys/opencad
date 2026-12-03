"""Opt-in, geometry-qualified subdivision of a swept SU2 blade-tip row.

The original node numbers and untouched cells are preserved. The returned path is
the input for a healthy or unsupported footprint. A refined mesh is a fresh mesh:
volume-field transfer from the original requires a separate conservative mapper.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import numpy as np

from . import _tip_su2


@dataclass(frozen=True, slots=True)
class TipRefinement:
    path: Path
    changed: bool
    reason: str
    original_angles_deg: tuple = ()
    refined_angles_deg: tuple = ()
    added_points: int = 0
    added_cells: int = 0
    minimum_jacobian_bound: float | None = None
    split_fraction: float | None = None


class _Unsupported(Exception):
    """The mesh does not satisfy the assumptions of this refinement."""

    def __init__(self, reason, angles=()):
        super().__init__(reason)
        self.angles = angles


class _SplitQuality(_Unsupported):
    """A different ray fraction can change this geometric result."""


def _require(condition, reason, error=_Unsupported):
    if not condition:
        raise error(reason)


def _key(face):
    return tuple(sorted(map(int, face)))


def _cycle(face):
    face = tuple(map(int, face))
    i = face.index(min(face))
    return face[i:] + face[:i]


# Four original faces and their seven-cell partition in a two-ring logical chart.
# 0..2 are outline nodes, 3..5 and 6..8 are the corresponding inward layers.
_PARENTS = ((0, 3, 4, 1), (1, 4, 5, 2), (3, 6, 7, 4), (4, 7, 8, 5))
_CHILDREN = ((3, 11, 9, 0), (4, 10, 1, 9), (5, 2, 10, 12), (6, 7, 11, 3), (7, 4, 9, 11), (7, 12, 10, 4), (8, 5, 12, 7))
_FACES = np.array(((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)))
_CORNERS = np.array(((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)))


def _exterior(cells):
    faces = {}
    paired = set()
    for face in cells[:, _FACES].reshape(-1, 4):
        key = _key(face)
        _require(key not in paired, "more than two cells share a face")
        if key in faces:
            _require(_cycle(face[::-1]) == _cycle(faces.pop(key)), "interior winding mismatch")
            paired.add(key)
        else:
            faces[key] = face
    return faces


def _jacobian_bound(x):
    """Bound the trilinear hex determinant on the entire unit cube.

    The determinant is triquadratic. Its Bernstein coefficients bound it over
    the cube. A nonpositive lower bound refuses the candidate conservatively.
    """
    h = x - x[:, :1]
    samples = np.empty((len(x), 3, 3, 3))
    transform = [[1.0, 0.0, 0.0], [-0.5, 2.0, -0.5], [0.0, 0.0, 1.0]]
    axes = []
    for pairs in (((0, 1), (3, 2), (4, 5), (7, 6)), ((0, 3), (1, 2), (4, 7), (5, 6)), ((0, 4), (1, 5), (2, 6), (3, 7))):
        axes.append(np.max([np.linalg.norm(h[:, b] - h[:, a], axis=1) for a, b in pairs], axis=0))
    for i, j, k in product(range(3), repeat=3):
        u = np.array([i, j, k]) * 0.5
        basis = np.where(_CORNERS, u, 1 - u)
        derivatives = []
        for axis in range(3):
            weights = (2 * _CORNERS[:, axis] - 1) * np.delete(basis, axis, axis=1).prod(axis=1)
            derivatives.append(np.einsum("v,nvd->nd", weights, h))
        a, b, c = derivatives
        samples[:, i, j, k] = np.einsum("nd,nd->n", a, np.cross(b, c))
    coefficients = np.einsum("ia,jb,kc,nabc->nijk", transform, transform, transform, samples)
    error = 3072 * np.finfo(float).eps * np.prod(axes, axis=0)
    return float(np.min(coefficients.min(axis=(1, 2, 3)) - error))


def _angles(quads, xyz, sites):
    result = []
    for site in sites:
        angles = []
        for face in quads[np.any(quads == site, axis=1)]:
            i = list(face).index(site)
            a, b = xyz[face[(i + 1) % 4]] - xyz[site], xyz[face[i - 1]] - xyz[site]
            angles.append(math.degrees(math.atan2(np.linalg.norm(np.cross(a, b)), np.dot(a, b))))
        _require(angles, "inward site has no incident cap faces")
        result.append(max(angles))
    return tuple(result)


def _face_quality(quads, xyz, normal, error=_Unsupported):
    vectors = np.roll(xyz[quads], -1, axis=1) - xyz[quads]
    preceding = np.roll(vectors, 1, axis=1)
    lengths = np.linalg.norm(vectors, axis=2)
    _require(np.all(lengths > 0), "zero-length cap edge", error)
    scaled = (np.cross(preceding, vectors) @ normal) / (lengths * np.roll(lengths, 1, axis=1))
    return float(scaled.min()), lengths.min(axis=1)


def _passage_fan(passage, nose, left, right, fraction, new_point):
    touched = np.flatnonzero(np.any(passage == nose, axis=1))
    oriented = []
    owners = defaultdict(list)
    for i in touched:
        q = passage[i]
        a, b, d, c = map(int, np.roll(q, -list(q).index(nose)))
        oriented.append((a, b, d, c))
        owners[b].append(i)
        owners[c].append(i)
    _require(
        {v for v, rows in owners.items() if len(rows) == 1} == {left, right}
        and all(len(rows) <= 2 for rows in owners.values()),
        "passage fan has no single open rim",
    )
    seen, pending = set(), [owners[left][0]]
    while pending:
        i = pending.pop()
        if i not in seen:
            seen.add(i)
            q = passage[i]
            j = list(q).index(nose)
            pending.extend(owners[q[j - 1]] + owners[q[(j + 1) % 4]])
    _require(len(seen) == len(touched), "passage fan is disconnected")
    f = fraction
    ribs = {v: new_point((nose, v), (1 - f, f)) for v in sorted(owners)}
    children = []
    for a, b, d, c in oriented:
        center = new_point((a, b, d, c), ((1 - f) ** 2, f * (1 - f), f * f, f * (1 - f)))
        children.extend(((a, ribs[b], center, ribs[c]), (ribs[b], b, d, center), (center, d, c, ribs[c])))
    return touched, np.asarray(children), ribs


def _build(points, cells, manifest, fraction):
    stack = manifest["stack"]
    gap = stack.get("gap")
    _require(gap and gap["end"] == "tip", "row has no open tip gap")
    fp = gap["footprint"]
    inner = ((gap.get("near_edge") or {}).get("apex") or {}).get("site", {}).get("inner")
    _require(
        inner and inner["l"] == 0 and fp["inner_layers"] >= 2,
        "footprint has no registered apex followed by two inward rings",
    )
    s, layers, nq, nc = stack["spans"], gap["layers"], stack["cells_per_layer"], fp["quads"]
    nfp, width, k = fp["local_nodes"], fp["wall_nodes"], inner["k"]
    _require(
        s >= 2
        and layers >= 1
        and nq > 0
        and nc > 0
        and width >= 3
        and 0 <= k < width
        and len(cells) == (s - 1) * nq + layers * (nq + nc),
        "row counts differ from native stacked layout",
    )
    n2 = int(cells[0, 4] - cells[0, 0])
    base = (s + layers) * n2
    _require(n2 > 0 and len(points) == base + (layers + 1) * nfp, "row point layout differs from the manifest")
    passage = cells[:nq, :4]
    start = s * nq
    lower = cells[start : start + nc, :4]
    cap = np.where(lower < base, lower - (s - 1) * n2, n2 + lower - base)
    _require(cap.min() >= 0 and cap.max() < n2 + nfp, "invalid footprint node numbering")
    indices = [(k + d) % width for d in (-1, 0, 1)]
    ring1 = np.array(indices) + n2
    ring2 = ring1 + width
    first = []
    for adjacent in (ring1[0], ring1[2]):
        hits = np.flatnonzero(
            np.any(cap == ring1[1], axis=1) & np.any(cap == adjacent, axis=1) & ((cap < n2).sum(axis=1) == 2)
        )
        _require(len(hits) == 1, "cap apex is outside a regular two-ring strip")
        first.append({int(v) for v in cap[hits[0]] if v < n2})
    _require(len(first[0] & first[1]) == 1, "cap outline has no unique shared vertex")
    (nose,) = first[0] & first[1]
    (left,) = first[0] - {nose}
    (right,) = first[1] - {nose}
    vertices = [left, nose, right, *ring1, *ring2]
    target = np.array(vertices)[np.array(_PARENTS)]
    lookup = {_key(face): i for i, face in enumerate(cap)}
    _require(all(_key(q) in lookup for q in target), "four adjoining cap parents are unavailable")
    parents = np.array([lookup[_key(q)] for q in target])
    reverse = _cycle(target[0]) != _cycle(cap[parents[0]])
    if reverse:
        target = target[:, ::-1]
    _require(all(_cycle(a) == _cycle(b) for a, b in zip(target, cap[parents])), "cap strip winding differs")

    def physical(local, level):
        return np.where(local < n2, level * n2 + local, base + (level - s + 1) * nfp + local - n2)

    tip = s - 1
    # Work in a compact logical section; the first n2 labels belong to the passage.
    coords = np.vstack((points[tip * n2 : (tip + 1) * n2], points[base : base + nfp]))
    sites = [ring1[1], ring2[1]]
    before = _angles(cap, coords, sites)
    if min(before) < 165.0:
        raise _Unsupported("both inward corners must reach 165 degrees", before)
    extra_base = n2 + nfp
    stencils = []

    def new_point(ids, weights):
        stencils.append((np.array(ids), np.array(weights)))
        return extra_base + len(stencils) - 1

    fan_parents, fan, ribs = _passage_fan(passage, nose, left, right, fraction, new_point)
    exterior_count = len(stencils)
    vertices.extend([ribs[left], ribs[right]])
    for neighbour in (ring1[0], ring1[2]):
        vertices.append(new_point((ring1[1], neighbour), (1 - fraction, fraction)))
    cap_children = np.array(vertices)[np.array(_CHILDREN)]
    if reverse:
        cap_children = cap_children[:, ::-1]
    # Keep external labels dense, and share inserted edge vertices between all owners.
    original_count = len(points)
    extra_start = original_count + (s + layers) * exterior_count

    def lift(q, level):
        ext = q - extra_base
        return np.where(
            q < extra_base,
            physical(q, level),
            np.where(
                ext < exterior_count,
                original_count + level * exterior_count + ext,
                extra_start + (level - tip) * 2 + ext - exterior_count,
            ),
        )

    added = np.empty(((s + layers) * exterior_count + (layers + 1) * 2, 3))
    ancestry = {}
    for level in range(s + layers):
        for index, (ids, weights) in enumerate(stencils):
            if index >= exterior_count and level < tip:
                continue
            child = int(lift(np.array(extra_base + index), level))
            sources = physical(ids, level)
            added[child - original_count] = weights @ points[sources]
            ancestry[child] = tuple(map(int, sources))
    _require(len(ancestry) == len(added), "inconsistent inserted point numbering")
    coords = np.vstack((coords, [weights @ coords[ids] for ids, weights in stencils]))
    after = _angles(np.vstack((np.delete(cap, parents, axis=0), cap_children)), coords, sites)
    _require(all(a < b for a, b in zip(after, before)), "partition does not open both inward corners", _SplitQuality)
    xyz = coords[target]
    reference = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 3] - xyz[:, 0]).sum(axis=0)
    _require(np.linalg.norm(reference) > 0, "indeterminate blade-tip surface normal")
    reference /= np.linalg.norm(reference)
    q0, edges0 = _face_quality(target, coords, reference)
    _require(q0 > 0, "original cap has a nonpositive corner")
    q1, edges1 = _face_quality(cap_children, coords, reference, _SplitQuality)
    _require(
        q1 >= min(0.1, q0) - 1e-12 and min(edges1) >= 0.25 * max(edges0),
        "partition violates the original cap's corner or quarter-edge floor",
        _SplitQuality,
    )
    old, new, removed = [], [], []
    for level in range(s + layers - 1):
        active = level >= tip
        origin = level * nq + max(0, level - tip) * nc
        idx = origin + fan_parents
        old_q, new_q = passage[fan_parents], fan
        if active:
            idx = np.r_[idx, origin + nq + parents]
            old_q, new_q = np.vstack((old_q, target)), np.vstack((new_q, cap_children))
        src = np.c_[lift(old_q, level), lift(old_q, level + 1)]
        # Cap parents may start on another corner. The VTK winding and corresponding
        # top corner must agree at every physical plane.
        real = cells[idx]
        rotated = np.zeros(len(idx), dtype=bool)
        for offset in range(4):
            rotated |= (np.roll(src[:, :4], offset, axis=1) == real[:, :4]).all(axis=1) & (
                np.roll(src[:, 4:], offset, axis=1) == real[:, 4:]
            ).all(axis=1)
        _require(rotated.all(), "actual cell connectivity differs from stacked footprint")
        old.extend(real)
        new.extend(np.c_[lift(new_q, level), lift(new_q, level + 1)])
        removed.extend(idx)
    old, new = np.asarray(old), np.asarray(new)
    used, inv = np.unique(new, return_inverse=True)
    local_xyz = np.empty((len(used), 3))
    orig = used < original_count
    local_xyz[orig], local_xyz[~orig] = points[used[orig]], added[used[~orig] - original_count]
    bound = _jacobian_bound(local_xyz[inv.reshape(new.shape)])
    _require(
        bound > 0 and np.isfinite(bound),
        "positive volume throughout every changed cell could not be certified",
        _SplitQuality,
    )
    groups = [(lift(target, j), lift(cap_children, j)) for j in (tip, s + layers - 1)]
    return before, after, added, np.array(removed), old, new, ancestry, groups, bound


def _boundary_replacements(markers, old, new, ancestry, groups):
    previous, current = _exterior(old), _exterior(new)
    touched = {key for key in previous if key not in current}
    born = {key for key in current if key not in previous}
    for key in previous.keys() & current.keys():
        _require(_cycle(previous[key]) == _cycle(current[key]), "unmodified patch cut changed winding")
    patches = {}
    for name, rows in markers.items():
        if not touched:
            break
        # Only faces with at least one known old vertex could be in the changed boundary.
        nodes = np.fromiter({v for k in touched for v in k}, dtype=np.int64)
        for i in np.flatnonzero(np.isin(rows[:, 0], nodes)):
            key = _key(rows[i])
            if key in touched:
                _require(key not in patches, "boundary face has multiple markers")
                _require(
                    name.startswith(("blade", "hub", "shroud")) and "leak" not in name,
                    "subdivision would change a protected boundary",
                )
                patches[key] = (name, i)
    _require(touched == patches.keys(), "subdivision would change an interior cut")
    out = defaultdict(lambda: (set(), []))
    assigned = set()

    def attach(source, child):
        name, idx = patches[source]
        saved = markers[name][idx]
        rev = _cycle(saved) != _cycle(previous[source])
        _require(not rev or _cycle(saved[::-1]) == _cycle(previous[source]), "marker winding is incompatible")
        out[name][1].append(current[child][::-1] if rev else current[child])
        assigned.add(child)

    for parents, children in groups:
        old_keys = [_key(q) for q in parents]
        new_keys = [_key(q) for q in children]
        _require(
            all(k in patches for k in old_keys) and all(k in born for k in new_keys),
            "tip or casing has no complete physical patch",
        )
        _require(len({patches[k][0] for k in old_keys}) == 1, "tip partition would cross marker types")
        orientations = {_cycle(markers[patches[k][0]][patches[k][1]]) == _cycle(previous[k]) for k in old_keys}
        _require(len(orientations) == 1, "original cap marker has inconsistent winding")
        for k in new_keys:
            attach(old_keys[0], k)
    by_node = defaultdict(set)
    for key, (name, i) in patches.items():
        out[name][0].add(i)
        for v in key:
            by_node[v].add(key)
    for child in sorted(born - assigned):
        roots = {v for node in child for v in ancestry.get(node, (node,))}
        parents = set.intersection(*(by_node[v] for v in roots))
        _require(len(parents) == 1, "could not attribute a child face to one native marker")
        attach(parents.pop(), child)
    return out


def refine_tip_mesh(mesh_path, row_manifest, output_path, *, zone=1, split_fraction=None):
    """Return a TipRefinement for an OpenGrid SU2 mesh and its exported row manifest.

    `zone` is one-based. For a qualifying open-tip row the function creates a
    fresh output file. For an inapplicable footprint or a refused quality check,
    the returned path points to the untouched input and the reason describes why.
    Invalid SU2 input, invalid options and an existing destination raise errors.
    An omitted or None `split_fraction` tries 1/8 first, then 1/16 only if
    the candidate geometry fails. An explicit fraction gets one attempt.
    """
    source = Path(mesh_path)
    dest = Path(output_path)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    if split_fraction is not None and (not 0 < split_fraction < 0.5 or not np.isfinite(split_fraction)):
        raise ValueError("split_fraction must be finite and strictly between zero and one half")
    if not isinstance(zone, int) or isinstance(zone, bool) or zone < 1:
        raise ValueError("zone must be a positive integer")
    with Path(row_manifest).open() as stream:
        manifest = json.load(stream)
    with source.open("rb") as stream:
        has_gap = bool(manifest["stack"].get("gap"))
        mesh = _tip_su2.read(stream, zone, counts=manifest["counts"], geometry=has_gap)
        if not has_gap:
            return TipRefinement(source, False, "row has no open tip gap")
        points, cells, markers, ce, pe, sections = mesh
        if not np.isfinite(points).all():
            raise ValueError("invalid native point coordinates")
        if any(len(a) and (a.min() < 0 or a.max() >= len(points)) for a in markers.values()):
            raise ValueError("invalid native marker connectivity")
        if len(points) == 0 or len(cells) == 0 or cells.min() < 0 or cells.max() >= len(points):
            raise ValueError("invalid native volume connectivity")
        fractions = (1 / 8, 1 / 16) if split_fraction is None else (split_fraction,)
        try:
            for fraction in fractions:
                try:
                    plan = _build(points, cells, manifest, fraction)
                    break
                except _SplitQuality:
                    if fraction == fractions[-1]:
                        raise
            before, after, added, removed, old, new, ancestry, groups, bound = plan
            edits = _boundary_replacements(markers, old, new, ancestry, groups)
        except _Unsupported as exc:
            return TipRefinement(source, False, str(exc), exc.angles)
        _tip_su2.write(stream, dest, ce, pe, sections, len(cells), len(points), markers, removed, new, added, edits)
    return TipRefinement(
        dest,
        True,
        "subdivided two inward cap rings and the adjoining passage fan",
        before,
        after,
        len(added),
        len(new) - len(removed),
        bound,
        split_fraction=fraction,
    )
