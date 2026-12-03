"""Row intake: a sealed ``BladeRowSpec`` from opencad's extracted row geometry.

``opencad.sim.su2.rotor_geometry`` returns, for one blade row, its frame (``origin``, ``axis`` and
the angle reference ``u``, ``v``), the flow path's sampled hub and casing r(z), the rotating hub's
z ranges, the tip clearance or hub gap, the blade count and 26 blade sections at stream-surface
fractions, each a closed (z, r, θ) polyline cut from the tessellated reference blade
(``ARCHITECTURE.md`` §7.1). :func:`row_spec_from_geometry` turns that output into a sealed spec
the stacked-row mesher reads, with no case constants:

1. **Frame.** The spec is stored in the canonical frame the mesher requires (axis +z through the
   origin; radial reference x, as ``Axis::frame`` picks it), which is the assembly frame whenever
   the extraction's axis is +z through the origin. θ is converted exactly:
   θ = θ_opencad + atan2(u·e₂, u·e₁). :meth:`RowIntake.to_assembly` maps mesh points back.
2. **Chart.** Each cut is projected radially onto its own stream surface and mapped to that
   surface's conformal plane (s = r_ref m′, t = r_ref θ), the plane the mesher meshes it in.
3. **Cleaning.** Vertices within :data:`COINCIDENT_DEFLECTIONS` of the deflection are merged, and
   a vertex that turns back by more than :data:`ARTIFACT_TURN_DEG` within half the deflection of
   its neighbours' chord is a tessellation spike (the cut crossing slivers at a sharp edge) and is
   removed; a real corner moves by at most its short arm.
4. **Edges.** D43's ``planar-loop-edges/1`` (the Rust rule, through ``planar_loop_landmarks``):
   round, sharp or blunt LE and TE. A blunt TE whose closure is under half the deflection is below
   the cut's resolution and is closed at its midpoint.
5. **Regularization** (:data:`FOLD_RULE`, D36 on cut polylines). On each side, from the LE to the
   TE, a vertex is a defect where the side folds back along the LE→TE chord by more than half the
   deflection, or where its tangent (the secant over half the window) turns more than D36's 2°
   from the ±0.25 %-chord secant, measured on the side simplified at half the deflection, where the
   whole secant fits and outside a round edge's window (a round TE's cap past the side's chordwise
   maximum is the edge rule's). Each run of defects is bridged by a C1 graph over the chord, a base
   curve plus D36's least-squares envelope through the window's vertices: a cubic Hermite between
   two strand points, also to the TE with the strand's own TE tangent when the last half window is
   clean; where the side passes the TE station, D36's convex cut-back with the TE tangent 2d − m;
   otherwise the same parabola with the fit faded over its last 5 %. Window ends widen until the
   bridge's secant is within D36's 10° of the strand, and the bridged side is re-tested for up to
   :data:`BRIDGE_ROUNDS` rounds. Each side records the largest distance of a cut vertex from it.
6. **Canonical form.** Each side is simplified at half the deflection (Douglas–Peucker), resampled
   at 513 cosine-clustered points by arclength and mapped back onto its stream surface; the section
   runs TE → side A (lower θ) → LE → side B → TE.
7. **Spans.** The cuts are stored at v = (η − η₀)/(η_n − η₀), so no geometry is synthesized; the
   mesher's extended evaluation reaches the root and tip surfaces, refused beyond
   :data:`SPAN_EXTRAPOLATION_LIMIT`.

Validation names its reason (:class:`RowIntakeError`) before sealing: the frame, the flow path
(a hub below the casing), monotone fractions, cuts closed and on their stream surfaces, edges,
regularization, simple canonical sections, end extrapolation and the clearance against the end
cuts. :class:`RowIntake` carries the spec, an authority and provenance record (sealed by its own
SHA-256, holding the spec's) and the row's positions for ``mesh_row``.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ._opengrid import planar_loop_case, planar_loop_landmarks
from .cad import (
    D36_TE_FADE,
    MM_TO_M,
    REPO_ROOT,
    SECTION_REENTRANT_WINDOW_CHORD,
    SIDE_BRIDGE_ANGLE_DEG,
    SIDE_KINK_ANGLE_DEG,
    STANDARD_SECTION_POINTS,
    _clearance,
    _meridional_curve,
    _raw_spec,
    _seal_with_telemetry,
    _section_from_points,
    _self_intersections,
)

INTAKE_VERSION = "opengrid-row-intake-1"
AUTHORITY_KIND = "opencad-extracted-row/1"
EDGE_RULE = "planar-loop-edges/1"
FOLD_RULE = "polyline-folds/1"
RECORD_SCHEMA = "opengrid-row-intake-record/1"
FIXTURE_SCHEMA = "opencad-rotor-geometry/1"
SPAN_EXTRAPOLATION_LIMIT = 0.045
"""The stacked-row mesher's Newton range beyond [0, 1] (``NEWTON_SPAN_RANGE``)."""
FIDELITY_SCREEN_MM = 0.1
FIDELITY_SCREEN_CHORDS = 1.0e-3
"""QT-6's fidelity screen min(0.1 mm, 0.1 % chord) (ARCHITECTURE.md §5.3), the bound on each cut vertex's
radial projection onto its stream surface."""
BRIDGE_ROUNDS = 4
COINCIDENT_DEFLECTIONS = 0.01
"""Cut vertices closer than this many deflections are one vertex (cleaning, step 3)."""
ARTIFACT_TURN_DEG = 90.0
"""A vertex turning back by more than this within half the deflection of its neighbours' chord is
a tessellation spike (cleaning, step 3)."""
ORTHONORMAL_TOLERANCE = 1.0e-9


class RowIntakeError(ValueError):
    """A refused intake: ``reason`` names the failed check, the message its measured cause."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason


@dataclass(frozen=True)
class RowIntake:
    """A sealed row spec built from extracted geometry, its record and the row's positions."""

    spec: dict[str, Any]
    record: dict[str, Any]

    @property
    def spec_json(self) -> str:
        """The spec as ``mesh_row`` and ``predict_row`` read it."""
        return json.dumps(self.spec, sort_keys=True, separators=(",", ":"))

    @property
    def semantic_sha256(self) -> str:
        return str(self.spec["semantic_sha256"])

    @property
    def hub_rotating_m(self) -> list[tuple[float, float]]:
        """The rotating hub's axial ranges in the spec's frame (``mesh_row(hub_rotating=…)``)."""
        return [(float(a), float(b)) for a, b in self.record["positions"]["hub_rotating_m"]]

    @property
    def hub_leak_m(self) -> tuple[float, float] | None:
        """The hub-leak strip ``(z_end, gap)`` in metres (``mesh_row(hub_leak=…)``), if any."""
        leak = self.record["positions"]["hub_leak_m"]
        return None if leak is None else (float(leak[0]), float(leak[1]))

    def to_assembly(self, points_m: np.ndarray) -> np.ndarray:
        """Points in the spec's frame (metres) in the extraction's assembly frame (metres)."""
        frame = self.record["frame"]
        points = np.asarray(points_m, dtype=float)
        basis = np.column_stack([frame["e1"], frame["e2"], frame["axis"]])
        return points @ basis.T + np.asarray(frame["origin_mm"]) * MM_TO_M


# --------------------------------------------------------------------------------- input


def _vector(value: Any, name: str) -> np.ndarray:
    vector = np.asarray(value, dtype=float).reshape(-1)
    if vector.shape != (3,) or not np.all(np.isfinite(vector)):
        raise RowIntakeError("frame", f"{name} must be three finite numbers, not {value!r}")
    return vector


def _flowpath_arrays(flowpath: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    def get(key: str) -> np.ndarray:
        value = flowpath[key] if isinstance(flowpath, Mapping) else getattr(flowpath, key)
        return np.asarray(value, dtype=float).reshape(-1)

    return get("hub_z"), get("hub_r"), get("case_z"), get("case_r")


def _frame(geometry: Mapping[str, Any]) -> dict[str, Any]:
    """The extraction frame checked, and the canonical frame (e₁, e₂, axis) with θ's offset."""
    origin = _vector(geometry["origin"], "origin")
    axis = _vector(geometry["axis"], "axis")
    u = _vector(geometry["u"], "u")
    v = _vector(geometry["v"], "v")
    for name, vector in (("axis", axis), ("u", u), ("v", v)):
        if abs(float(np.linalg.norm(vector)) - 1.0) > ORTHONORMAL_TOLERANCE:
            raise RowIntakeError("frame", f"{name} must be a unit vector, |{name}| = {np.linalg.norm(vector):.12g}")
    products = {"u·v": float(u @ v), "u·axis": float(u @ axis), "v·axis": float(v @ axis)}
    worst = max(products, key=lambda key: abs(products[key]))
    if abs(products[worst]) > ORTHONORMAL_TOLERANCE:
        raise RowIntakeError("frame", f"(u, v, axis) must be orthonormal, {worst} = {products[worst]:.3e}")
    if float(np.cross(axis, u) @ v) < 0.0:
        raise RowIntakeError("frame", "(u, v, axis) must be right-handed (angles run from u towards v)")
    reference = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = reference - axis * float(reference @ axis)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(axis, e1)
    offset = math.atan2(float(u @ e2), float(u @ e1))
    assembly = bool(np.all(origin == 0.0) and np.all(axis == np.array([0.0, 0.0, 1.0])))
    return {"origin_mm": origin.tolist(), "axis": axis.tolist(), "u": u.tolist(), "v": v.tolist(),
            "e1": e1.tolist(), "e2": e2.tolist(), "theta_offset_rad": offset,
            "spec_frame_is_assembly_frame": assembly}


class _StreamSurface:
    """r(z) = root + η (tip − root), linear on the breakpoints and constant beyond them, with its
    conformal coordinate m′ = ∫ ds / r exact on each piece (the mesher's ``StreamSurface``)."""

    def __init__(self, z: np.ndarray, root: np.ndarray, tip: np.ndarray, eta: float) -> None:
        self.z = z
        self.r = root + eta * (tip - root)
        dz = np.diff(z)
        slope = np.diff(self.r) / dz
        length = np.sqrt(1.0 + slope * slope)
        x = slope * dz / self.r[:-1]
        self.slope, self.length = slope, length
        self.m = np.concatenate([[0.0], np.cumsum(length * dz / self.r[:-1] * _ln1p_over(x))])

    def r_of_z(self, z: np.ndarray) -> np.ndarray:
        return np.interp(z, self.z, self.r)

    def m_of_z(self, z: np.ndarray) -> np.ndarray:
        z = np.asarray(z, dtype=float)
        k = np.clip(np.searchsorted(self.z, z, side="right") - 1, 0, len(self.z) - 2)
        dz = z - self.z[k]
        inside = self.m[k] + self.length[k] * dz / self.r[k] * _ln1p_over(self.slope[k] * dz / self.r[k])
        below = self.m[0] - (self.z[0] - z) / self.r[0]
        above = self.m[-1] + (z - self.z[-1]) / self.r[-1]
        return np.where(z < self.z[0], below, np.where(z > self.z[-1], above, inside))

    def z_of_m(self, m: np.ndarray) -> np.ndarray:
        m = np.asarray(m, dtype=float)
        k = np.clip(np.searchsorted(self.m, m, side="right") - 1, 0, len(self.z) - 2)
        dm = m - self.m[k]
        y = self.slope[k] * dm / self.length[k]
        inside = self.z[k] + self.r[k] * dm / self.length[k] * _expm1_over(y)
        below = self.z[0] - (self.m[0] - m) * self.r[0]
        above = self.z[-1] + (m - self.m[-1]) * self.r[-1]
        return np.where(m < self.m[0], below, np.where(m > self.m[-1], above, inside))


def _ln1p_over(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    small = np.abs(x) < 1e-9
    safe = np.where(small, 1.0, x)
    return np.where(small, 1.0 - 0.5 * x, np.log1p(safe) / safe)


def _expm1_over(y: np.ndarray) -> np.ndarray:
    y = np.asarray(y, dtype=float)
    small = np.abs(y) < 1e-9
    safe = np.where(small, 1.0, y)
    return np.where(small, 1.0 + 0.5 * y, np.expm1(safe) / safe)


# ------------------------------------------------------------------------ polyline geometry


def _turning_deg(points: np.ndarray) -> np.ndarray:
    incoming = points - np.roll(points, 1, axis=0)
    outgoing = np.roll(points, -1, axis=0) - points
    cross = incoming[:, 0] * outgoing[:, 1] - incoming[:, 1] * outgoing[:, 0]
    return np.degrees(np.arctan2(cross, np.einsum("ij,ij->i", incoming, outgoing)))


def _segment_distance(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    t = np.clip(np.einsum("ij,ij->i", points - a, ab) / np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-300), 0.0, 1.0)
    return np.linalg.norm(points - (a + t[:, None] * ab), axis=1)


def _polyline_distance(points: np.ndarray, polyline: np.ndarray) -> np.ndarray:
    """Distance of each point to an open polyline."""
    a, b = polyline[:-1], polyline[1:]
    ab = b - a
    length2 = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-300)
    out = np.empty(len(points))
    for start in range(0, len(points), 256):
        p = points[start:start + 256]
        ap = p[:, None, :] - a[None, :, :]
        t = np.clip(np.einsum("pij,ij->pi", ap, ab) / length2[None, :], 0.0, 1.0)
        d = ap - t[..., None] * ab[None, :, :]
        out[start:start + 256] = np.sqrt(np.einsum("pij,pij->pi", d, d)).min(axis=1)
    return out


def _simplify(chain: np.ndarray, tolerance: float) -> np.ndarray:
    """Douglas–Peucker on an open chain: the kept vertex indices, every dropped vertex within
    ``tolerance`` of the segment between the kept vertices around it."""
    keep = np.zeros(len(chain), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(chain) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        inner = chain[first + 1:last]
        distance = _segment_distance(inner, np.broadcast_to(chain[first], inner.shape), np.broadcast_to(chain[last], inner.shape))
        worst = int(np.argmax(distance))
        if distance[worst] > tolerance:
            middle = first + 1 + worst
            keep[middle] = True
            stack.extend([(first, middle), (middle, last)])
    return np.flatnonzero(keep)


def _clean(loop: np.ndarray, deflection: float) -> tuple[np.ndarray, dict[str, Any]]:
    """The cut without its tessellation artifacts: vertices within :data:`COINCIDENT_DEFLECTIONS`
    of the deflection of their predecessor are merged into it, and a vertex that turns back by more
    than :data:`ARTIFACT_TURN_DEG` within half the deflection of its neighbours' chord is a spike
    (the cut running into a sliver of the tessellation at a sharp edge and back) and is removed,
    smallest first. A real corner with a near neighbour moves by at most that neighbour's distance."""
    epsilon = COINCIDENT_DEFLECTIONS * deflection
    points = np.asarray(loop, dtype=float)
    merged = spikes = 0
    while len(points) > 8:
        distinct = np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1) > epsilon
        merged += int(len(points) - distinct.sum())
        points = points[distinct]
        turn = np.abs(_turning_deg(points))
        offset = _segment_distance(points, np.roll(points, 1, axis=0), np.roll(points, -1, axis=0))
        candidates = np.flatnonzero((turn > ARTIFACT_TURN_DEG) & (offset < 0.5 * deflection))
        if not len(candidates):
            break
        points = np.delete(points, int(candidates[np.argmin(offset[candidates])]), axis=0)
        spikes += 1
    closed = np.vstack([points, points[:1]])
    return points, {"coincident_merged": merged, "spikes_removed": spikes,
                    "cleaning_deviation_mm": float(_polyline_distance(loop, closed).max())}


def _simplified_side(side: np.ndarray, tolerance: float) -> np.ndarray:
    return side[_simplify(side, tolerance)]


def _arclength(points: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])


def _at(points: np.ndarray, arc: np.ndarray, target: float) -> np.ndarray:
    return np.array([np.interp(target, arc, points[:, axis]) for axis in range(points.shape[1])])


def _resample(points: np.ndarray, count: int) -> np.ndarray:
    """``count`` points cosine-clustered by arclength towards both ends, linear on the polyline."""
    arc = _arclength(points)
    targets = 0.5 * (1.0 - np.cos(np.pi * np.arange(count) / (count - 1))) * arc[-1]
    out = np.column_stack([np.interp(targets, arc, points[:, axis]) for axis in range(points.shape[1])])
    out[0], out[-1] = points[0], points[-1]
    return out


# ------------------------------------------------------------------------------- edges


def _edges(loop: np.ndarray, pitch: float, source: tuple[str, str, str], label: str) -> dict[str, Any]:
    """D43's edge rule on a cleaned chart loop (mm) through the Rust implementation."""
    plane = ([0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0])
    try:
        case = planar_loop_case(np.ascontiguousarray(loop, dtype=float), "mm", float(pitch), name=label,
                                sources=[source], plane=plane,
                                authority=f"{label}: conformal plane of an opencad stream-surface cut",
                                extractor=INTAKE_VERSION, flow=(1.0, 0.0))
        return json.loads(planar_loop_landmarks(case))
    except ValueError as error:
        reason = "section-simple" if "self-intersects" in str(error) or "neighbour" in str(error) else "section-edges"
        raise RowIntakeError(reason, f"{label}: {error}") from error


def _sides(loop: np.ndarray, marks: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """The two sides LE → TE (lower, upper) as D43 walks them (``planar_loop.rs``, ``walk``)."""
    n = len(loop)
    step_lower = 1 if marks["counterclockwise"] else -1
    arc = _arclength(np.vstack([loop, loop[:1]]))
    total = arc[-1]

    def offset(a: int, b: int) -> float:
        return float((arc[b] - arc[a] + 0.5 * total) % total - 0.5 * total)

    leading = marks["leading_edge"]
    if leading["kind"] == "blunt":
        first, second = leading["corners"]
        start, to = (first, second) if offset(first, second) > 0.0 else (second, first)
        half = 0.5 * offset(start, to)
        k, run = start, 0.0
        while True:
            nxt = (k + 1) % n
            length = float(np.linalg.norm(loop[nxt] - loop[k]))
            if run + length >= half:
                break
            run += length
            k = nxt
        t = (half - run) / float(np.linalg.norm(loop[(k + 1) % n] - loop[k]))
        start_point = loop[k] + t * (loop[(k + 1) % n] - loop[k])
        start_vertex, inside = k, t > 0.0
    else:
        start_vertex, inside = int(leading["vertex"]), False
        start_point = loop[start_vertex]
    trailing = marks["trailing_edge"]
    ends = trailing["corners"] if trailing["kind"] == "blunt" else [trailing["vertex"], trailing["vertex"]]

    def walk(step: int, end: int) -> np.ndarray:
        out = [start_point]
        k = (start_vertex + (1 if step > 0 else 0)) % n if inside else (start_vertex + step) % n
        if not inside and start_vertex == end:
            return np.asarray(out)
        while True:
            out.append(loop[k])
            if k == end:
                return np.asarray(out)
            k = (k + step) % n

    return walk(step_lower, int(ends[0])), walk(-step_lower, int(ends[1]))


def _edge_bridge(side: np.ndarray, radius: float, blend: float) -> np.ndarray:
    """Replace one sharp LE by a circular half-edge and a C1 bridge.

    ``side`` runs from the common edge point toward the other edge. The local
    x-axis is its chord. The circular edge preserves the supplied apex and has
    diameter ``2 * radius``; the bridge rejoins the original polyline at
    ``blend`` millimetres downstream.
    """
    edge, tail = side[0], side[-1]
    chord = tail - edge
    chord /= np.linalg.norm(chord)
    normal = np.array([-chord[1], chord[0]])
    local = np.column_stack([(side - edge) @ chord, (side - edge) @ normal])
    sign = 1.0 if float(np.mean(local[1:min(len(local), 8), 1])) >= 0.0 else -1.0
    if not (math.isfinite(radius) and math.isfinite(blend) and radius > 0 and blend > 2.0 * radius):
        raise RowIntakeError("edge-regularization", f"edge radius {radius!r} and blend {blend!r} must satisfy blend > 2 radius")

    after = np.flatnonzero(local[:, 0] >= blend)
    if not len(after):
        raise RowIntakeError("edge-regularization", f"edge blend {blend:.6g} mm exceeds the section")
    hi = int(after[0])
    lo = max(0, hi - 1)
    dx = local[hi, 0] - local[lo, 0]
    fraction = 0.0 if dx == 0 else (blend - local[lo, 0]) / dx
    target = local[lo] + fraction * (local[hi] - local[lo])
    tangent = local[min(hi + 1, len(local) - 1)] - local[max(lo - 1, 0)]
    tangent /= np.linalg.norm(tangent)
    if tangent[0] <= 0:
        raise RowIntakeError("edge-regularization", "the source strand does not advance through the edge blend")

    theta = np.linspace(math.pi, math.pi / 2 if sign > 0 else 3 * math.pi / 2, 17)
    circle = np.column_stack([radius + radius * np.cos(theta), radius * np.sin(theta)])
    start = circle[-1]
    span = target[0] - start[0]
    c1 = start + np.array([span / 3.0, 0.0])
    c2 = target - tangent * (span / 3.0)
    t = np.linspace(0.0, 1.0, 13)[1:]
    bridge = ((1 - t) ** 3)[:, None] * start + (3 * (1 - t) ** 2 * t)[:, None] * c1
    bridge += (3 * (1 - t) * t**2)[:, None] * c2 + (t**3)[:, None] * target
    rebuilt = np.vstack([circle, bridge, local[hi:]])
    rebuilt = edge + np.outer(rebuilt[:, 0], chord) + np.outer(rebuilt[:, 1], normal)
    return rebuilt


def _round_sharp_edges(lower: np.ndarray, upper: np.ndarray, leading_radius: float | None,
                       trailing_radius: float | None, blend: float) -> tuple[np.ndarray, np.ndarray, dict[str, Any] | None]:
    """Declared circular analysis edges, preserving the original LE and TE."""
    if leading_radius is None and trailing_radius is None:
        return lower, upper, None
    original_lower, original_upper = lower.copy(), upper.copy()
    if leading_radius is not None:
        lower = _edge_bridge(lower, leading_radius, blend)
        upper = _edge_bridge(upper, leading_radius, blend)
    if trailing_radius is not None:
        lower_reversed, upper_reversed = lower[::-1], upper[::-1]
        lower = _edge_bridge(lower_reversed, trailing_radius, blend)[::-1]
        upper = _edge_bridge(upper_reversed, trailing_radius, blend)[::-1]
    source = np.vstack([original_lower, original_upper[::-1]])
    changed = np.vstack([lower, upper[::-1]])
    return lower, upper, {
        "leading_radius_mm": leading_radius,
        "trailing_radius_mm": trailing_radius,
        "blend_mm": blend,
        "maximum_deviation_mm": float(_polyline_distance(changed, source).max()),
    }


# ---------------------------------------------------------------------- regularization


def _chord_frame(side: np.ndarray, le: np.ndarray, te: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    chord = (te - le) / np.linalg.norm(te - le)
    normal = np.array([-chord[1], chord[0]])
    rel = side - le
    return rel @ chord, rel @ normal


def _kink_deg(points: np.ndarray, window: float) -> np.ndarray:
    """D36's kink measure on a polyline: the angle at each vertex between its tangent, taken as the
    secant over ±``window``/2 of arclength (symmetric, so a smooth curve's vertices give its
    tangent), and the secant over ±``window``; zero at the ends."""
    arc = _arclength(points)

    def secant(half: float) -> np.ndarray:
        return np.column_stack([np.interp(arc + half, arc, points[:, a]) - np.interp(arc - half, arc, points[:, a])
                                for a in range(2)])

    tangent, chord = secant(0.5 * window), secant(window)
    cosine = np.einsum("ij,ij->i", tangent, chord) / np.maximum(
        np.linalg.norm(tangent, axis=1) * np.linalg.norm(chord, axis=1), 1e-300)
    kink = np.zeros(len(points))
    kink[1:-1] = np.degrees(np.arccos(np.clip(cosine[1:-1], -1.0, 1.0)))
    return kink


def _defects(side: np.ndarray, le: np.ndarray, te: np.ndarray, tolerance: float, window: float,
             kink_windows: tuple[float, float], round_te: bool) -> tuple[np.ndarray, dict[str, Any]]:
    """D36's criterion on a side polyline. A fold: a vertex behind the side's running chordwise
    maximum, or beyond the minimum still to come, by more than ``tolerance``. A kink: a tangent more
    than 2° from the ±0.25 %-chord secant, measured on the side simplified at ``tolerance`` (below
    the cut's resolution the tangent is noise) and mapped back to the vertices between its
    neighbours, where the whole secant fits on the side and outside a round edge's window
    (``kink_windows``, zero for a sharp or blunt edge), where the side turns round the edge. The
    test starts at the side's chordwise minimum; on
    a round TE it stops at the side's chordwise maximum, beyond which the side turns round the edge
    to the edge rule's point."""
    s, _ = _chord_frame(side, le, te)
    arc = _arclength(side)
    total = arc[-1]
    end = int(np.argmax(s)) if round_te else len(s) - 1
    first = int(np.argmin(s[: end + 1]))
    fold = np.zeros(len(s), dtype=bool)
    tail = s[first:end + 1]
    past = np.maximum.accumulate(tail)
    future = np.minimum.accumulate(tail[::-1])[::-1]
    fold[first + 1:end + 1] |= tail[1:] < past[:-1] - tolerance
    fold[first:end] |= tail[:-1] > future[1:] + tolerance
    index = _simplify(side, tolerance)
    kink = _kink_deg(side[index], window)
    position = arc[index]
    le_window, te_window = (max(value, window) for value in kink_windows)
    tested = (position > le_window) & (position < total - te_window) & (index > first) & (index < end)
    kinked = np.zeros(len(s), dtype=bool)
    for j in np.flatnonzero(tested & (kink > SIDE_KINK_ANGLE_DEG)):
        kinked[index[j - 1] + 1:index[j + 1]] = True
    defect = fold | kinked
    defect[: first + 1] = False
    defect[end:] = False
    depth = np.maximum(past - tail, tail - future)
    return defect, {"fold_mm": float(depth.max(initial=0.0)), "kink_max_deg": float(kink[tested].max(initial=0.0))}


def _slope(side: np.ndarray, arc: np.ndarray, index: int, window: float, forward: bool,
           le: np.ndarray, te: np.ndarray) -> float:
    """dn/ds of the strand's secant over ``window`` of arclength beyond (or before) a vertex."""
    other = _at(side, arc, min(arc[-1], arc[index] + window) if forward else max(0.0, arc[index] - window))
    pair = np.vstack([side[index], other]) if forward else np.vstack([other, side[index]])
    s, n = _chord_frame(pair, le, te)
    if s[1] <= s[0]:
        return math.inf
    return float((n[1] - n[0]) / (s[1] - s[0]))


def _bridge_shape(kind: str, u: np.ndarray, n0: float, n1: float, d0: float, d1: float
                  ) -> tuple[np.ndarray, np.ndarray]:
    """A bridge's base curve and least-squares envelope at the window parameter ``u``, from its end
    values and end derivatives ``d = slope × length``: the TE parabola (its end derivative is then
    2(n1 − n0) − d0) with envelope u²(1 − u), or the cubic Hermite with u²(1 − u)²."""
    if kind in ("te", "te-cut-back"):
        return n0 + d0 * u + (n1 - n0 - d0) * u * u, u * u * (1.0 - u)
    h00, h10, h01, h11 = 2 * u**3 - 3 * u**2 + 1, u**3 - 2 * u**2 + u, -2 * u**3 + 3 * u**2, u**3 - u**2
    return h00 * n0 + h10 * d0 + h01 * n1 + h11 * d1, u * u * (1.0 - u) ** 2


def _bridge(side: np.ndarray, defect: np.ndarray, le: np.ndarray, te: np.ndarray, window: float,
            tolerance: float, label: str) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Replace every run of defects by a C1 graph over the chord (module docstring, step 5): a base
    curve plus, as D36 does, an envelope times the least-squares polynomial through the window's
    vertices, so the bridge keeps to the strand and averages through the defect. Between two strand
    points the base is the cubic Hermite of their tangents; so is a window that ends at the TE while
    the last half secant window before it is clean strand, with the strand's own TE tangent (the
    corner keeps its wedge). A TE-ending window whose side passes the TE station by more than
    ``tolerance`` is cut back by the convex parabola alone (D36's TE tangent 2d − m); any other
    TE-ending window takes that parabola plus the fit with its last :data:`D36_TE_FADE` faded out."""
    arc = _arclength(side)
    last = len(side) - 1
    s, n = _chord_frame(side, le, te)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], defect.astype(int), [0]])))
    runs = [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2])]
    limit = math.radians(SIDE_BRIDGE_ANGLE_DEG)

    def widen(a: int, b: int) -> tuple[int, int]:
        """The narrowest window round defects a..b whose bridge secant is within the strand angle."""
        for margin in range(1, 10_000):
            start = int(np.searchsorted(arc, arc[a] - margin * window, side="right") - 1)
            end = last if arc[b] + margin * window >= arc[last] else int(np.searchsorted(arc, arc[b] + margin * window))
            if start < 1:
                raise RowIntakeError("regularization", f"{label}: a bridge window reaches the LE")
            secant = math.atan2(n[end] - n[start], s[end] - s[start]) if s[end] > s[start] else math.pi
            angles = [abs(secant - math.atan(_slope(side, arc, start, window, False, le, te)))]
            if end < last:
                angles.append(abs(secant - math.atan(_slope(side, arc, end, window, True, le, te))))
            if max(angles) <= limit:
                return start, end
        raise RowIntakeError("regularization", f"{label}: no bridge window keeps its secant within the strand angle")

    merged: list[tuple[int, int, int, int]] = []
    for a, b in runs:
        start, end = widen(a, b)
        while merged and start <= merged[-1][1]:
            a = merged.pop()[2]
            start, end = widen(a, b)
        merged.append((start, end, a, b))
    windows = [(start, end) for start, end, _, _ in merged]
    out: list[np.ndarray] = []
    records: list[dict[str, Any]] = []
    previous = 0
    chord = (te - le) / np.linalg.norm(te - le)
    normal = np.array([-chord[1], chord[0]])
    for start, end in windows:
        s0, n0, s1, n1 = s[start], n[start], s[end], n[end]
        length = s1 - s0
        m0 = _slope(side, arc, start, window, False, le, te)
        count = max(16, math.ceil(length / (0.25 * window)))
        x = np.linspace(0.0, 1.0, count + 1)[1:-1]
        inner = np.arange(start + 1, end)
        valid = inner[(s[inner] > s0) & (s[inner] < s1)]
        clean_tail = not defect[arc >= arc[last] - 0.5 * window].any()
        cut_back = end == last and bool(np.any(s[inner] > s1 + tolerance))
        if end == last and (cut_back or not clean_tail):
            kind, m1 = ("te-cut-back" if cut_back else "te"), 2.0 * (n1 - n0) / length - m0
            powers = 0 if cut_back else 2
        else:
            kind = "interior" if end < last else "te-tangent"
            m1 = (_slope(side, arc, end, window, True, le, te) if end < last
                  else _slope(side, arc, last, 0.5 * window, False, le, te))
            powers = 2
        powers = min(powers, len(valid))
        coefficients = np.zeros(0)
        if powers:
            u_valid = (s[valid] - s0) / length
            fade = np.ones(len(valid))
            if kind == "te":
                ramp = np.clip((1.0 - u_valid) / D36_TE_FADE, 0.0, 1.0)
                fade = np.sqrt(ramp * ramp * (3.0 - 2.0 * ramp))
            base, envelope = _bridge_shape(kind, u_valid, n0, n1, m0 * length, m1 * length)
            design = np.column_stack([envelope * u_valid**k for k in range(powers)])
            coefficients = np.linalg.lstsq(design * fade[:, None], (n[valid] - base) * fade, rcond=None)[0]
        base, envelope = _bridge_shape(kind, x, n0, n1, m0 * length, m1 * length)
        curve = base + envelope * sum(c * x**k for k, c in enumerate(coefficients))
        bridge = le + np.outer(s0 + length * x, chord) + np.outer(curve, normal)
        out.extend([side[previous:start + 1], bridge])
        records.append({"kind": kind, "s_mm": [float(s0), float(s1)], "removed": int(end - start - 1),
                        "fitted": len(valid) if powers else 0})
        previous = end
    out.append(side[previous:])
    bridged = np.vstack(out)
    for record, (start, end) in zip(records, windows):
        removed = side[start + 1:end]
        record["deviation_mm"] = float(_polyline_distance(removed, bridged).max()) if len(removed) else 0.0
    return bridged, records


def _regularize(side: np.ndarray, le: np.ndarray, te: np.ndarray, tolerance: float, window: float,
                kink_windows: tuple[float, float], round_te: bool, label: str
                ) -> tuple[np.ndarray, list[dict[str, Any]], dict[str, Any]]:
    """Bridge the side's defects, re-testing the bridged side (a junction where the strand curves
    can kink) for up to :data:`BRIDGE_ROUNDS` rounds; ``deviation_mm`` is the largest distance of a
    vertex of the cut side from the regularized one."""
    defect, measured = _defects(side, le, te, tolerance, window, kink_windows, round_te)
    current, windows = side, []
    for round_index in range(BRIDGE_ROUNDS):
        if not defect.any():
            measured["deviation_mm"] = float(_polyline_distance(side, current).max()) if windows else 0.0
            return current, windows, measured
        current, bridges = _bridge(current, defect, le, te, window, tolerance, label)
        windows.extend({"round": round_index, **bridge} for bridge in bridges)
        defect, after = _defects(current, le, te, tolerance, window, kink_windows, round_te)
    raise RowIntakeError("regularization", f"{label}: the side still folds or kinks after {BRIDGE_ROUNDS} bridge "
                         f"rounds (fold {after['fold_mm']:.4g} mm, kink {after['kink_max_deg']:.3g} deg)")


# ---------------------------------------------------------------------------- the intake


@dataclass
class _Cut:
    k: int
    eta: float
    surface: _StreamSurface
    r_ref: float
    m_ref: float
    theta_c: float
    chart: np.ndarray


def _cut(k: int, eta: float, zrt: np.ndarray, family: tuple[np.ndarray, np.ndarray, np.ndarray],
         deflection: float, label: str) -> tuple[_Cut, float]:
    if zrt.ndim != 2 or zrt.shape[1] != 3 or len(zrt) < 16 or not np.all(np.isfinite(zrt)):
        raise RowIntakeError("section-shape", f"{label}: a cut needs at least 16 finite (z, r, theta) rows, got {zrt.shape}")
    surface = _StreamSurface(*family, eta)
    off_surface = float(np.max(np.abs(zrt[:, 1] - surface.r_of_z(zrt[:, 0]))))
    screen = min(FIDELITY_SCREEN_MM, FIDELITY_SCREEN_CHORDS * float(np.ptp(zrt[:, 0])))
    if off_surface > screen:
        raise RowIntakeError("section-surface", f"{label}: a cut vertex lies {off_surface:.4g} mm off its stream surface "
                             f"(screen {screen:.4g} mm): the cuts do not belong to this flow path and clearance")
    theta_c = float(np.angle(np.mean(np.exp(1j * zrt[:, 2]))))
    theta = theta_c + np.remainder(zrt[:, 2] - theta_c + np.pi, 2.0 * np.pi) - np.pi
    z_mid = 0.5 * (float(zrt[:, 0].min()) + float(zrt[:, 0].max()))
    r_ref = float(surface.r_of_z(np.array([z_mid]))[0])
    m_ref = float(surface.m_of_z(np.array([z_mid]))[0])
    chart = np.column_stack([r_ref * (surface.m_of_z(zrt[:, 0]) - m_ref), r_ref * (theta - theta_c)])
    return _Cut(k, eta, surface, r_ref, m_ref, theta_c, chart), off_surface


def _to_spec_frame(cut: _Cut, chart: np.ndarray, offset: float) -> np.ndarray:
    z = cut.surface.z_of_m(cut.m_ref + chart[:, 0] / cut.r_ref)
    r = cut.surface.r_of_z(z)
    theta = cut.theta_c + chart[:, 1] / cut.r_ref + offset
    return np.column_stack([r * np.cos(theta), r * np.sin(theta), z]) * MM_TO_M


def _sorted_sources(sources: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    unique: dict[str, dict[str, str]] = {}
    for source in sources:
        unique[str(source["path"])] = {"path": str(source["path"]), "sha256": str(source["sha256"]),
                                       "role": str(source["role"])}
    if not unique:
        raise RowIntakeError("provenance", "at least one source (path, sha256, role) is required")
    return [unique[path] for path in sorted(unique)]


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def row_spec_from_geometry(
    geometry: Mapping[str, Any],
    *,
    name: str,
    stations_mm: Sequence[float],
    rotating: bool,
    sources: Sequence[Mapping[str, str]],
    deflection_mm: float,
    extraction: Mapping[str, Any] | None = None,
    hub_leak_mm: Sequence[float] | None = None,
    omega_rad_s: float | None = None,
    section_points: int = STANDARD_SECTION_POINTS,
    edge_regularization: Mapping[str, Any] | None = None,
) -> RowIntake:
    """A sealed ``BladeRowSpec`` and its record from ``rotor_geometry``'s output (module docstring).

    ``geometry`` is the output as returned (its ``flowpath`` an object or mapping with ``hub_z``,
    ``hub_r``, ``case_z``, ``case_r``) or as :func:`read_rotor_geometry` loads it; lengths in mm.
    ``stations_mm`` are the row's inlet and outlet planes along the axis, ``deflection_mm`` the
    tessellation's chordal deflection the cuts were made at, ``sources`` the inputs as
    ``{"path", "sha256", "role"}``, ``extraction`` a description of the call kept in the record,
    ``hub_leak_mm`` the leak strip ``(z_end, gap)`` (``su2.hub_leakage``'s ``z_mm``, ``gap_mm``), and
    ``edge_regularization`` source-backed circular analysis-edge radii by percent span from tip.
    Refusals raise :class:`RowIntakeError`."""
    started = time.perf_counter()
    if not (math.isfinite(deflection_mm) and deflection_mm > 0.0):
        raise RowIntakeError("extraction", f"deflection_mm must be finite and positive, not {deflection_mm!r}")
    if section_points < 9 or section_points % 2 == 0:
        raise RowIntakeError("extraction", "section_points must be an odd integer of at least nine")
    frame = _frame(geometry)
    hub_z, hub_r, case_z, case_r = _flowpath_arrays(geometry["flowpath"])
    for label, z, r in (("hub", hub_z, hub_r), ("casing", case_z, case_r)):
        if len(z) < 2 or len(z) != len(r) or not (np.all(np.isfinite(z)) and np.all(np.isfinite(r))):
            raise RowIntakeError("flowpath", f"the {label} needs at least two finite (z, r) points")
        if np.any(np.diff(z) <= 0.0) or np.any(r <= 0.0):
            raise RowIntakeError("flowpath", f"the {label} must be strictly increasing in z with positive radii")
    tip_gap = float(geometry["clearance"])
    hub_gap = float(geometry.get("hub_clearance", 0.0))
    if not (math.isfinite(tip_gap) and math.isfinite(hub_gap)) or tip_gap < 0.0 or hub_gap < 0.0:
        raise RowIntakeError("clearance", f"the clearances must be finite and nonnegative, not tip {tip_gap!r}, hub {hub_gap!r}")
    if tip_gap > 0.0 and hub_gap > 0.0:
        raise RowIntakeError("clearance", f"the blade clears both the hub ({hub_gap:.6g} mm) and the casing "
                             f"({tip_gap:.6g} mm); a row has one gap")
    z = np.unique(np.concatenate([hub_z, case_z]))
    root = np.interp(z, hub_z, hub_r) + hub_gap
    tip = np.interp(z, case_z, case_r) - tip_gap
    height = tip - root
    if np.any(height <= 0.0):
        worst = int(np.argmin(height))
        raise RowIntakeError("flowpath", f"the hub (plus its gap) is not below the casing (minus its gap) at "
                             f"z = {z[worst]:.6g} mm: blade height {height[worst]:.6g} mm")
    family = (z, root, tip)
    fractions = np.asarray(geometry["fractions"], dtype=float).reshape(-1)
    cuts = list(geometry["sections"])
    if len(fractions) != len(cuts) or len(fractions) < 4:
        raise RowIntakeError("fractions", f"{len(fractions)} fractions for {len(cuts)} sections; at least four of each")
    if not np.all(np.isfinite(fractions)) or np.any(np.diff(fractions) <= 0.0) or fractions[0] < 0.0 or fractions[-1] > 1.0:
        raise RowIntakeError("fractions", f"fractions must increase strictly within [0, 1], got {fractions.tolist()}")
    width = float(fractions[-1] - fractions[0])
    extrapolation = {"root": float(fractions[0] / width), "tip": float((1.0 - fractions[-1]) / width)}
    for end, value in extrapolation.items():
        if value > SPAN_EXTRAPOLATION_LIMIT:
            raise RowIntakeError("end-extrapolation", f"the {end} cut (fraction {fractions[0 if end == 'root' else -1]:.6g}) "
                                 f"leaves {value:.4g} of the stored span to the {end} surface, beyond the mesher's "
                                 f"{SPAN_EXTRAPOLATION_LIMIT} Newton range")
    blade_count = int(geometry["blade_count"])
    if blade_count <= 0:
        raise RowIntakeError("blade-count", f"blade_count must be positive, not {blade_count}")
    stations = [float(value) for value in stations_mm]
    if len(stations) != 2 or not all(math.isfinite(value) for value in stations) or stations[1] <= stations[0]:
        raise RowIntakeError("stations", f"stations_mm must be two increasing finite values, not {stations_mm!r}")
    sorted_sources = _sorted_sources(sources)
    source = (sorted_sources[0]["path"], sorted_sources[0]["sha256"], sorted_sources[0]["role"])
    side_count = (section_points + 1) // 2
    edge_table = None
    if edge_regularization is not None:
        required = {"percent_span_from_tip", "leading_radius_mm", "trailing_radius_mm", "blend_mm"}
        if set(edge_regularization) != required:
            raise RowIntakeError("edge-regularization", f"edge_regularization needs exactly {sorted(required)}")
        percent = np.asarray(edge_regularization["percent_span_from_tip"], dtype=float)
        leading = np.asarray(edge_regularization["leading_radius_mm"], dtype=float)
        trailing = np.asarray(edge_regularization["trailing_radius_mm"], dtype=float)
        blend = float(edge_regularization["blend_mm"])
        if (percent.ndim != 1 or len(percent) < 2 or leading.shape != percent.shape or trailing.shape != percent.shape
                or not np.all(np.isfinite(percent)) or not np.all(np.diff(percent) > 0)
                or percent[0] > 0 or percent[-1] < 100 or np.any(leading < 0) or np.any(trailing < 0)
                or not math.isfinite(blend) or blend <= 0):
            raise RowIntakeError("edge-regularization", "edge radii need finite nonnegative arrays over increasing 0..100 percent span")
        edge_table = percent, leading, trailing, blend
    sections: list[dict[str, Any]] = []
    section_records: list[dict[str, Any]] = []
    for k, (eta, zrt) in enumerate(zip(fractions, cuts)):
        label = f"{name} cut {k} (fraction {eta:.6g})"
        zrt = np.asarray(zrt, dtype=float)
        cut, off_surface = _cut(k, float(eta), zrt, family, deflection_mm, label)
        loop = cut.chart
        segments = np.linalg.norm(np.roll(loop, -1, axis=0) - loop, axis=1)
        if segments[-1] > segments[:-1].max():
            raise RowIntakeError("section-open", f"{label}: the closing segment ({segments[-1]:.4g} mm) is longer than "
                                 f"every other ({segments[:-1].max():.4g} mm): the cut is not a closed loop")
        cleaned, cleaning = _clean(loop, deflection_mm)
        pitch = cut.r_ref * 2.0 * math.pi / blade_count
        marks = _edges(cleaned, pitch, source, label)
        lower, upper = _sides(cleaned, marks)
        closure = float(np.linalg.norm(lower[-1] - upper[-1]))
        closed_te = marks["trailing_edge"]["kind"] != "blunt" or closure < 0.5 * deflection_mm
        if marks["trailing_edge"]["kind"] == "blunt" and closed_te:
            middle = 0.5 * (lower[-1] + upper[-1])
            lower, upper = np.vstack([lower[:-1], middle]), np.vstack([upper[:-1], middle])
        edge_record = None
        trailing_radius = None
        leading_kind, trailing_kind = marks["leading_edge"]["kind"], marks["trailing_edge"]["kind"]
        if edge_table is not None:
            percent, leading, trailing, blend = edge_table
            span_from_tip = 100.0 * (1.0 - float((eta - fractions[0]) / width))
            leading_value = float(np.interp(span_from_tip, percent, leading))
            trailing_value = float(np.interp(span_from_tip, percent, trailing))
            leading_radius = leading_value if leading_kind == "sharp" and leading_value > 0 else None
            trailing_radius = trailing_value if trailing_kind == "sharp" and trailing_value > 0 else None
            # Round the LE before D36. The sharp Stage 35 TE contains a
            # tessellation fishtail; D36 removes it before its circle is fit.
            lower, upper, edge_record = _round_sharp_edges(lower, upper, leading_radius, None, blend)
            if leading_radius is not None:
                leading_kind = "round"
        le_point = lower[0]
        window = SECTION_REENTRANT_WINDOW_CHORD * float(np.ptp(cleaned[:, 0]))
        edge_window = float(marks["window_m"]) / MM_TO_M
        round_te = marks["trailing_edge"]["kind"] == "round"
        kink_windows = (edge_window if leading_kind == "round" else 0.0,
                        edge_window if round_te else 0.0)
        regularized, side_records = [], []
        for side_name, side in (("lower", lower), ("upper", upper)):
            bridged, windows, measured = _regularize(side, le_point, side[-1], 0.5 * deflection_mm, window,
                                                     kink_windows, round_te, f"{label} {side_name} side")
            simplified = _simplified_side(bridged, 0.5 * deflection_mm)
            regularized.append(simplified)
            side_records.append({"side": side_name, "windows": windows, **measured,
                                 "simplification_deviation_mm": float(_polyline_distance(bridged, simplified).max())})
        if trailing_radius is not None:
            regularized[0], regularized[1], trailing_record = _round_sharp_edges(
                regularized[0], regularized[1], None, trailing_radius, blend
            )
            trailing_kind = "round"
            if edge_record is None:
                edge_record = trailing_record
            else:
                edge_record["trailing_radius_mm"] = trailing_radius
                edge_record["maximum_deviation_mm"] = max(
                    edge_record["maximum_deviation_mm"], trailing_record["maximum_deviation_mm"]
                )
        resampled = [_resample(side, side_count) for side in regularized]
        if closed_te:
            resampled[1][-1] = resampled[0][-1]
        resampled[1][0] = resampled[0][0]
        theta_mean = [float(np.mean(side[:, 1])) for side in resampled]
        side_a, side_b = (resampled[0], resampled[1]) if theta_mean[0] <= theta_mean[1] else (resampled[1], resampled[0])
        chart_loop = np.vstack([side_a[::-1], side_b[1:]])
        polygon = chart_loop[:-1] if closed_te else chart_loop
        crossings = _self_intersections(polygon)
        if crossings:
            raise RowIntakeError("section-simple", f"{label}: the canonical section has {crossings} edge contacts")
        points_m = _to_spec_frame(cut, chart_loop, frame["theta_offset_rad"])
        sections.append(_section_from_points(points_m, float((eta - fractions[0]) / width)))
        canonical = chart_loop if closed_te else np.vstack([chart_loop, chart_loop[:1]])
        section_records.append({
            "k": k, "fraction": float(eta), "span_fraction": float((eta - fractions[0]) / width),
            "raw_points": len(zrt), "on_surface_max_mm": off_surface, **cleaning,
            "leading_edge": leading_kind, "trailing_edge": trailing_kind,
            **({"analysis_edge_regularization": edge_record} if edge_record else {}),
            "te_closure_mm": closure if marks["trailing_edge"]["kind"] == "blunt" else 0.0, "te_closed": closed_te,
            "chord_mm": float(marks["chord_m"]) / MM_TO_M, "edge_window_mm": edge_window, "pitch_mm": pitch,
            "sides": side_records,
            "raw_to_section_max_mm": float(_polyline_distance(cut.chart, canonical).max()),
            "section_to_raw_max_mm": float(_polyline_distance(chart_loop, np.vstack([cut.chart, cut.chart[:1]])).max()),
        })
    sections[0]["span_fraction"], sections[-1]["span_fraction"] = 0.0, 1.0
    end_gaps = _end_gaps(sections, family, hub_z, hub_r, case_z, case_r, tip_gap, hub_gap)
    regularized_sections = [r for r in section_records if any(side["windows"] for side in r["sides"])]
    rounded_sections = [r for r in section_records if r.get("analysis_edge_regularization")]
    windows = [{"k": r["k"], "fraction": r["fraction"], "side": side["side"], **window}
               for r in section_records for side in r["sides"] for window in side["windows"]]
    worst = max(({"k": r["k"], "fraction": r["fraction"], "side": side["side"], "deviation_mm": side["deviation_mm"]}
                 for r in section_records for side in r["sides"] if side["windows"]),
                key=lambda w: w["deviation_mm"], default=None)
    clearance = (_clearance("tip", tip_gap * MM_TO_M) if tip_gap > 0.0 else
                 _clearance("hub", hub_gap * MM_TO_M) if hub_gap > 0.0 else _clearance(None))
    authority = _authority_text(frame, fractions, width, extrapolation, section_records, windows, worst,
                                deflection_mm, extraction, section_points)
    raw = _raw_spec(
        name=name, blade_count=blade_count, rotating=bool(rotating), omega_rad_s=omega_rad_s,
        inlet_m=stations[0] * MM_TO_M, outlet_m=stations[1] * MM_TO_M,
        hub=_meridional_curve(list(zip(hub_z, hub_r))), shroud=_meridional_curve(list(zip(case_z, case_r))),
        sections=sections, clearance=clearance, sources=sorted_sources, branch_id="opencad-rotor-geometry",
        authority=authority, input_length_unit="mm", input_scale_to_m=MM_TO_M,
        extraction_wall_s=time.perf_counter() - started,
        representation={"kind": "sampled_cubic_loft", "u_interpolation": "cubic_hermite", "span_interpolation": "cubic_hermite"},
    )
    raw["provenance"]["extractor_version"] = INTAKE_VERSION
    try:
        spec = _seal_with_telemetry(raw)
    except ValueError as error:
        raise RowIntakeError("spec", str(error)) from error
    rotating_ranges = [[float(a) * MM_TO_M, float(b) * MM_TO_M] for a, b in geometry.get("rotating", [])]
    leak = None if hub_leak_mm is None else [float(hub_leak_mm[0]) * MM_TO_M, float(hub_leak_mm[1]) * MM_TO_M]
    record = {
        "schema": RECORD_SCHEMA,
        "authority_kind": AUTHORITY_KIND,
        "intake_version": INTAKE_VERSION,
        "spec": {"name": name, "semantic_sha256": spec["semantic_sha256"]},
        "extraction": {"deflection_mm": float(deflection_mm), **dict(extraction or {})},
        "sources": sorted_sources,
        "frame": frame,
        "flowpath": {"points": [len(hub_z), len(case_z)], "z_mm": [float(z[0]), float(z[-1])],
                     "hub_r_mm": [float(hub_r.min()), float(hub_r.max())],
                     "case_r_mm": [float(case_r.min()), float(case_r.max())],
                     "blade_height_min_mm": float(height.min())},
        "clearance": {"kind": clearance["kind"], "gap_mm": tip_gap if tip_gap > 0.0 else hub_gap},
        "blade_count": blade_count,
        "stations_mm": stations,
        "positions": {"hub_rotating_m": rotating_ranges, "hub_leak_m": leak},
        "spans": {"cut_fractions": fractions.tolist(), "span_fractions": [s["span_fraction"] for s in sections],
                  "map": "v = (fraction - fraction_0) / (fraction_n - fraction_0)",
                  "extrapolation": extrapolation, "limit": SPAN_EXTRAPOLATION_LIMIT},
        "edge_rule": EDGE_RULE,
        "regularization": {
            "rule": FOLD_RULE,
            "criteria": {"fold_tolerance_mm": 0.5 * deflection_mm, "kink_deg": SIDE_KINK_ANGLE_DEG,
                         "secant_window_chords": SECTION_REENTRANT_WINDOW_CHORD,
                         "bridge_angle_deg": SIDE_BRIDGE_ANGLE_DEG,
                         "coincident_tolerance_mm": COINCIDENT_DEFLECTIONS * deflection_mm,
                         "spike_turn_deg": ARTIFACT_TURN_DEG, "spike_tolerance_mm": 0.5 * deflection_mm,
                         "simplification_tolerance_mm": 0.5 * deflection_mm},
            "sections": [r["k"] for r in regularized_sections],
            "windows": windows,
            "max_deviation_mm": None if worst is None else worst["deviation_mm"],
            "analysis_edges": {
                "source": "source-backed circular radius, C1 bridge to the extracted CAD cut",
                "sections": [r["k"] for r in rounded_sections],
                "blend_mm": None if edge_table is None else edge_table[3],
                "maximum_deviation_mm": max(
                    (r["analysis_edge_regularization"]["maximum_deviation_mm"] for r in rounded_sections), default=0.0
                ),
            },
        },
        "validation": {
            "fractions_increasing": True,
            "hub_below_casing_min_height_mm": float(height.min()),
            "on_surface_max_mm": max(r["on_surface_max_mm"] for r in section_records),
            "canonical_sections_simple": True,
            "end_gaps": end_gaps,
        },
        "sections": section_records,
    }
    record["record_sha256"] = _canonical_sha256(record)
    return RowIntake(spec=spec, record=record)


def _end_gaps(sections: Sequence[Mapping[str, Any]], family: tuple[np.ndarray, np.ndarray, np.ndarray],
              hub_z: np.ndarray, hub_r: np.ndarray, case_z: np.ndarray, case_r: np.ndarray,
              tip_gap: float, hub_gap: float) -> dict[str, float]:
    """The end cuts against the declared clearance: the casing at least the tip gap above every
    point of the tip cut, the hub at least the hub gap below every point of the root cut."""
    def cylindrical(section: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
        points = np.array([[p["x"], p["y"], p["z"]] for p in section["points_m"]]) / MM_TO_M
        return points[:, 2], np.hypot(points[:, 0], points[:, 1])

    z_root, r_root = cylindrical(sections[0])
    z_tip, r_tip = cylindrical(sections[-1])
    to_casing = float(np.min(np.interp(z_tip, case_z, case_r) - r_tip))
    to_hub = float(np.min(r_root - np.interp(z_root, hub_z, hub_r)))
    if to_casing < tip_gap - 1e-9 or to_hub < hub_gap - 1e-9:
        raise RowIntakeError("clearance", f"the end cuts cut into the declared clearance: casing {to_casing:.6g} mm "
                             f"above the tip cut (gap {tip_gap:.6g}), hub {to_hub:.6g} mm below the root cut "
                             f"(gap {hub_gap:.6g})")
    return {"tip_cut_to_casing_min_mm": to_casing, "root_cut_to_hub_min_mm": to_hub,
            "tip_gap_mm": tip_gap, "hub_gap_mm": hub_gap}


def _authority_text(frame: Mapping[str, Any], fractions: np.ndarray, width: float,
                    extrapolation: Mapping[str, float], records: Sequence[Mapping[str, Any]],
                    windows: Sequence[Mapping[str, Any]], worst: Mapping[str, Any] | None, deflection: float,
                    extraction: Mapping[str, Any] | None, section_points: int) -> str:
    """The spec's sealed statement of what it is and what was regularized."""
    call = dict(extraction or {})
    blade = call.get("blade_body", "the blade body")
    origin = ", ".join(f"{value:.12g}" for value in frame["origin_mm"])
    axis = ", ".join(f"{value:.12g}" for value in frame["axis"])
    u = ", ".join(f"{value:.12g}" for value in frame["u"])
    edges = sorted({f"{r['leading_edge']}/{r['trailing_edge']}" for r in records})
    rounded = [r for r in records if r.get("analysis_edge_regularization")]
    edge_rounding = (
        f"; {len(rounded)} cuts carry source-backed circular analysis edges, largest deviation "
        f"{max(r['analysis_edge_regularization']['maximum_deviation_mm'] for r in rounded):.4g} mm"
        if rounded else ""
    )
    closed = [r for r in records if r["trailing_edge"] == "blunt" and r["te_closed"]]
    closing = (f"; {len(closed)} blunt TEs with a closure under {0.5 * deflection:g} mm (largest "
               f"{max(r['te_closure_mm'] for r in closed):.4g} mm) closed at its midpoint" if closed else "")
    merged = sum(r["coincident_merged"] for r in records)
    spikes = sum(r["spikes_removed"] for r in records)
    largest_cleaning = max((r["cleaning_deviation_mm"] for r in records), default=0.0)
    largest_simplification = max((side["simplification_deviation_mm"] for r in records for side in r["sides"]),
                                 default=0.0)
    if windows:
        listed = "; ".join(f"cut {w['k']} (fraction {w['fraction']:.6g}) {w['side']} side s {w['s_mm'][0]:.4f}.."
                           f"{w['s_mm'][1]:.4f} mm {w['kind']}, {w['removed']} vertices, deviation {w['deviation_mm']:.4f} mm"
                           for w in windows)
        regularized = (f"{len(windows)} bridges: {listed}; largest {worst['deviation_mm']:.4f} mm at fraction "
                       f"{worst['fraction']:.6g}")
    else:
        regularized = "no cut meets the criterion"
    return (
        f"{AUTHORITY_KIND}: opencad.sim.su2.rotor_geometry of {blade}, {len(fractions)} stream-surface cuts of its "
        f"tessellated reference blade (chordal deflection {deflection:g} mm), frame origin ({origin}) mm, axis "
        f"({axis}), u ({u}); stored in the canonical frame (axis +z through the origin, radial reference x), theta = "
        f"theta_opencad + {frame['theta_offset_rad']:.17g} rad; cut fractions {fractions[0]:.6g}..{fractions[-1]:.6g} "
        f"of the root-to-tip stream family stored at span v = (fraction - {fractions[0]:.6g}) / {width:.17g}, the "
        f"mesher extrapolating {extrapolation['root']:.4g} and {extrapolation['tip']:.4g} to the root and tip; hub and "
        f"shroud the extraction's sampled flow path; edges {EDGE_RULE} in each cut's conformal plane "
        f"({', '.join(edges)}) after merging {merged} vertices within {COINCIDENT_DEFLECTIONS * deflection:g} mm "
        f"and removing {spikes} spikes (turning back over {ARTIFACT_TURN_DEG:g} deg within {0.5 * deflection:g} mm "
        f"of their neighbours' chord; largest move {largest_cleaning:.4g} mm){closing}{edge_rounding}; cuts "
        f"projected radially onto their stream surfaces; regularization {FOLD_RULE} (D36 on cut polylines: fold-back "
        f"along the LE-TE "
        f"chord beyond {0.5 * deflection:g} mm, or outside the edge windows a tangent over {SIDE_KINK_ANGLE_DEG:g} deg "
        f"from the +-{100 * SECTION_REENTRANT_WINDOW_CHORD:g} %-chord secant; C1 graph bridges, TE-ending ones "
        f"convex to the TE corner, secant within {SIDE_BRIDGE_ANGLE_DEG:g} deg of the strand): {regularized}; each "
        f"side then simplified at {0.5 * deflection:g} mm (Douglas-Peucker; largest move "
        f"{largest_simplification:.4g} mm) and resampled at {(section_points + 1) // 2} points cosine-clustered by "
        f"arclength ({section_points} per section)"
    )


# ------------------------------------------------------------------------------ fixtures


def read_rotor_geometry(directory: Path | str) -> dict[str, Any]:
    """A stored ``rotor_geometry`` output (``tests/fixtures/opencad-rows/<row>/``) as the mapping
    :func:`row_spec_from_geometry` reads, with the fixture's call, positions and sources."""
    directory = Path(directory)
    meta = json.loads((directory / "geometry.json").read_text(encoding="utf-8"))
    if meta.get("schema") != FIXTURE_SCHEMA:
        raise RowIntakeError("fixture", f"{directory}: schema {meta.get('schema')!r}, expected {FIXTURE_SCHEMA!r}")
    provenance = json.loads((directory / "provenance.json").read_text(encoding="utf-8"))
    out = meta["output"]
    stacked = np.load(directory / out["sections"]["file"], allow_pickle=False)
    offsets = out["sections"]["offsets"]
    flowpath = out["flowpath"]
    sources = [{"path": body["placed_step"], "sha256": body["placed_sha256"],
                "role": f"placed body {body['body']} read by rotor_geometry"} for body in provenance["inputs"]["bodies"]]
    rel = directory.resolve().relative_to(REPO_ROOT.resolve()).as_posix() if directory.resolve().is_relative_to(REPO_ROOT.resolve()) else str(directory)
    for file, digest in provenance["files"].items():
        sources.append({"path": f"{rel}/{file}", "sha256": digest, "role": "frozen rotor_geometry output"})
    call = meta["call"]
    return {
        "origin": out["origin_mm"], "axis": out["axis"], "u": out["u"], "v": out["v"],
        "flowpath": {"hub_z": flowpath["hub_z_mm"], "hub_r": flowpath["hub_r_mm"],
                     "case_z": flowpath["case_z_mm"], "case_r": flowpath["case_r_mm"]},
        "rotating": out["rotating_mm"], "clearance": out["clearance_mm"], "hub_clearance": out["hub_clearance_mm"],
        "fractions": out["fractions"], "blade_count": out["blade_count"], "theta_ref": out["theta_ref_rad"],
        "sections": [stacked[a:b] for a, b in itertools.pairwise(offsets)],
        "name": meta["row"], "rotates": meta["rotates"], "stations_mm": meta["stations_mm"],
        "hub_leakage": meta["hub_leakage"], "call": call, "sources": sources,
        "deflection_mm": float(call["settings"].get("blade_deflection_mm", call["defaults"]["blade_deflection_mm"])),
        "extraction": {"function": call["function"], "machine": meta["machine"], "simulation": meta["simulation"],
                       "blade_body": meta["blade_body"], "shroud_bodies": meta["shroud_bodies"],
                       "z_range_mm": [call["z_in_mm"], call["z_out_mm"]], "frame_joint": call["frame"]["joint"],
                       "clearance_override_mm": call["clearance_override_mm"],
                       "cavity_bridge_mm": float(call["settings"].get("cavity_bridge_mm", call["defaults"]["cavity_bridge_mm"])),
                       "fixture": rel},
    }


def intake_fixture(directory: Path | str, *, name: str | None = None) -> RowIntake:
    """:func:`row_spec_from_geometry` on a stored fixture, with its stations, leak and sources."""
    geometry = read_rotor_geometry(directory)
    leak = geometry["hub_leakage"]
    return row_spec_from_geometry(
        geometry, name=name or geometry["name"], stations_mm=geometry["stations_mm"], rotating=geometry["rotates"],
        sources=geometry["sources"], deflection_mm=geometry["deflection_mm"], extraction=geometry["extraction"],
        hub_leak_mm=None if leak is None else (leak["z_mm"], leak["gap_mm"]),
    )
