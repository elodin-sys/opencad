"""A manufactured two-ring tip, full exported zone, and independent quality checks."""

import json
from collections import Counter
from itertools import chain
from unittest.mock import patch

import numpy as np
import pytest
from opengrid._tip_su2 import read as _zone
from opengrid.tip_refinement import _CORNERS, _FACES, _jacobian_bound

from opengrid import HexMesh, refine_tip_mesh, tip_refinement


def make_row(tmp_path, *, width=0.6, flank_height=5.0, protected=False):
    """Create a two-slice blade, one clearance layer, and an untouched second zone."""
    n2, strip_width, rings = 6, 3, 3
    slices = 3
    outside = np.array(
        [
            [-width, flank_height],
            [0.0, 0.0],
            [width, flank_height],
            [-width * 1.25, flank_height - 0.5],
            [0.0, -1.0],
            [width * 1.25, flank_height - 0.5],
        ]
    )
    inside = np.array(
        [[sign * width, (flank_height + j if sign else j)] for j in range(1, rings + 1) for sign in (-1, 0, 1)]
    )
    coords = np.vstack(
        [np.c_[outside, np.full(n2, j)] for j in range(slices)]
        + [np.c_[inside, np.full(len(inside), j)] for j in (1, 2)]
    )
    outline = [(0, 1, 4, 3), (1, 2, 5, 4)]
    cap = [(0, 6, 7, 1), (1, 7, 8, 2), (6, 9, 10, 7), (7, 10, 11, 8), (9, 12, 13, 10), (10, 13, 14, 11)]
    local = np.vstack((outside, inside))

    def orient(f):
        v = local[np.array(f)]
        area = v[:, 0] @ np.roll(v[:, 1], -1) - v[:, 1] @ np.roll(v[:, 0], -1)
        return np.array(f if area > 0 else f[::-1])

    def layer(q, j):
        return np.where(q < n2, j * n2 + q, slices * n2 + (j - 1) * len(inside) + q - n2)

    cells = []
    for j in (0, 1):
        for q in outline if j == 0 else list(chain(outline, cap)):
            q = orient(q)
            cells.append(np.r_[layer(q, j), layer(q, j + 1)])
    cells = np.array(cells)
    counts = Counter(tuple(sorted(f)) for f in cells[:, _FACES].reshape(-1, 4))
    markers = {"blade": [], "hub_leak" if protected else "hub": [], "shroud": [], "far": []}
    for face in cells[:, _FACES].reshape(-1, 4):
        if counts[tuple(sorted(face))] != 1:
            continue
        z = coords[face, 2]
        if np.all(z == 2):
            marker = "shroud"
        elif np.all(z == 0):
            marker = "hub_leak" if protected else "hub"
        elif np.all(z == 1) or set(face % 6) <= {0, 1, 2}:
            marker = "blade"
        else:
            # The lateral cuts of the manufactured passage and cap stay fixed.
            marker = "far"
        markers[marker].append(face)
    m = {
        "counts": {"points": len(coords), "cells": len(cells)},
        "stack": {
            "spans": 2,
            "cells_per_layer": 2,
            "gap": {
                "end": "tip",
                "layers": 1,
                "near_edge": {"apex": {"site": {"inner": {"k": 1, "l": 0}}}},
                "footprint": {
                    "local_nodes": len(inside),
                    "wall_nodes": strip_width,
                    "inner_layers": rings,
                    "quads": len(cap),
                },
            },
        },
    }
    path = tmp_path / "row.su2"
    manifest = tmp_path / "row.json"
    manifest.write_text(json.dumps(m))
    with path.open("w") as f:
        f.write(f"NZONE= 2\nIZONE= 1\nNDIME= 3\nNELEM= {len(cells)}\n")
        for i, c in enumerate(cells):
            print(12, *c, i, file=f)
        print("NPOIN=", len(coords), file=f)
        for i, c in enumerate(coords):
            print(*c, i, file=f)
        print("NMARK=", len(markers), file=f)
        for tag, faces in markers.items():
            print("MARKER_TAG=", tag, file=f)
            print("MARKER_ELEMS=", len(faces), file=f)
            for face in faces:
                print(9, *face, file=f)
        f.write("IZONE= 2\nNDIME= 3\nNELEM= 0\nNPOIN= 0\nNMARK= 0\n")
    return path, manifest


def test_healthy_or_unsupported_keeps_source(tmp_path):
    p, m = make_row(tmp_path, width=5)
    out = tmp_path / "candidate.su2"
    with patch.object(tip_refinement, "_build", wraps=tip_refinement._build) as build:
        result = refine_tip_mesh(p, m, out)
        assert build.call_count == 1
    assert result.split_fraction is None
    assert not result.changed and result.path == p and "165 degrees" in result.reason
    assert not out.exists()
    data = json.loads(m.read_text())
    data["stack"]["gap"]["footprint"]["inner_layers"] = 1
    m.write_text(json.dumps(data))
    with patch.object(tip_refinement, "_build", wraps=tip_refinement._build) as build:
        assert "two inward rings" in refine_tip_mesh(p, m, out).reason
        assert build.call_count == 1
    assert not out.exists()


def test_validity_checks(tmp_path):
    p, m = make_row(tmp_path)
    with pytest.raises(FileExistsError):
        refine_tip_mesh(p, m, p)
    for value in (0, 0.5, float("nan")):
        with pytest.raises(ValueError, match="split_fraction"):
            refine_tip_mesh(p, m, tmp_path / "out", split_fraction=value)
    data = json.loads(m.read_text())
    data["counts"]["points"] += 1
    m.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="counts differ"):
        refine_tip_mesh(p, m, tmp_path / "out")


def test_no_gap_checks_selected_zone_and_counts(tmp_path):
    mesh, manifest = make_row(tmp_path)
    output = tmp_path / "out.su2"
    data = json.loads(manifest.read_text())
    data["stack"]["gap"] = None
    manifest.write_text(json.dumps(data))

    result = refine_tip_mesh(mesh, manifest, output, zone=1)
    assert not result.changed and result.path == mesh
    assert result.reason == "row has no open tip gap"
    with pytest.raises(ValueError, match="counts differ"):
        refine_tip_mesh(mesh, manifest, output, zone=2)
    with pytest.raises(ValueError, match="zone is out of range"):
        refine_tip_mesh(mesh, manifest, output, zone=3)
    assert not output.exists()


def test_jacobian_certificate():
    points = np.array(_CORNERS, dtype=float)
    assert 0.99 < _jacobian_bound(points[None]) <= 1
    points[6] = points[0]
    assert _jacobian_bound(points[None]) <= 0


def test_conforming_output(tmp_path):
    p, m = make_row(tmp_path)
    out = tmp_path / "candidate.su2"
    result = refine_tip_mesh(p, m, out)
    assert result.changed, result
    assert result.split_fraction == 1 / 8
    assert all(a < b for a, b in zip(result.refined_angles_deg, result.original_angles_deg))
    assert result.minimum_jacobian_bound > 0
    with p.open("rb") as source, out.open("rb") as dest:
        x, _c, marker, *_ = _zone(source, 1)
        y, d, changed, *_ = _zone(dest, 1)
        assert source.read() == dest.read()
    np.testing.assert_array_equal(x, y[: len(x)])
    faces = Counter(tuple(sorted(f)) for f in d[:, _FACES].reshape(-1, 4))
    expected = {tuple(sorted(f)) for rows in changed.values() for f in rows}
    assert {f for f, n in faces.items() if n == 1} == expected
    assert set(faces.values()) == {1, 2}
    np.testing.assert_array_equal(marker["far"], changed["far"])
    kinds = {
        name: json.dumps({"type": "wall" if name in {"blade", "hub", "shroud"} else "patch"})
        for name in changed
    }
    audited = HexMesh(
        np.ascontiguousarray(y),
        np.ascontiguousarray(d),
        [
            (name, kinds[name], np.ascontiguousarray(rows[:, ::-1]))
            for name, rows in changed.items()
        ],
    )
    quality = json.loads(audited.quality_json())
    assert quality["profile"] == "su2"
    assert quality["verdict"] in ("PASS", "PASS_WITH_NOTES")
    assert all(gate["passed"] for gate in quality["hard_gates"])
    assert quality["hexahedra"]["cells"] == len(d)
    assert quality["hexahedra"]["nonpositive_volume"] == 0
    assert quality["hexahedra"]["nonpositive_jacobian"] == 0
    assert quality["hexahedra"]["su2_distorted"] == 0


def test_protected_boundary(tmp_path):
    p, m = make_row(tmp_path, protected=True)
    out = tmp_path / "candidate.su2"
    with patch.object(tip_refinement, "_build", wraps=tip_refinement._build) as build:
        result = refine_tip_mesh(p, m, out)
        assert build.call_count == 1
    assert not result.changed and "protected boundary" in result.reason and not out.exists()


def test_automatic_shorter_split_matches_explicit_mesh(tmp_path):
    mesh, manifest = make_row(tmp_path, flank_height=10)
    refused = tmp_path / "eighth.su2"
    first = refine_tip_mesh(mesh, manifest, refused, split_fraction=1 / 8)
    assert not first.changed and first.path == mesh and first.split_fraction is None
    assert "floor" in first.reason and not refused.exists()

    explicit = refine_tip_mesh(mesh, manifest, tmp_path / "sixteenth.su2", split_fraction=1 / 16)
    assert explicit.changed and explicit.split_fraction == 1 / 16
    for args, name in (({}, "default.su2"), ({"split_fraction": None}, "none.su2")):
        with patch.object(tip_refinement, "_build", wraps=tip_refinement._build) as build:
            result = refine_tip_mesh(mesh, manifest, tmp_path / name, **args)
        assert [a.args[-1] for a in build.call_args_list] == [1 / 8, 1 / 16]
        assert result.changed and result.split_fraction == 1 / 16
        assert result.path.read_bytes() == explicit.path.read_bytes()


def test_both_geometric_splits_refused(tmp_path):
    mesh, manifest = make_row(tmp_path, flank_height=20)
    out = tmp_path / "refused.su2"
    with patch.object(tip_refinement, "_build", wraps=tip_refinement._build) as build:
        result = refine_tip_mesh(mesh, manifest, out)
    assert [a.args[-1] for a in build.call_args_list] == [1 / 8, 1 / 16]
    assert not result.changed and result.path == mesh and result.split_fraction is None
    assert "floor" in result.reason and not out.exists()
