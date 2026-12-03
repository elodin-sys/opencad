"""The physical side coordinates of a cascade come from the common cut that placed its nodes."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

import opengrid


@pytest.mark.parametrize("name", ["case.json", "qualification-case.json", "camber-case.json"])
def test_native_wall_arclength_survives_refinement(name):
    source = Path(__file__).resolve().parents[1] / "cases/synthetic-cascade" / name
    sample = json.loads(opengrid.sample_synthetic_cascade(source.read_text(), 257))["sample"]
    loop = np.array([[point["x"], point["y"]] for point in sample["section_points_m"]])
    if np.allclose(loop[-1], loop[0], rtol=0, atol=1e-14):
        loop = loop[:-1]
    area = np.sum(loop[:, 0] * np.roll(loop[:, 1], -1) - loop[:, 1] * np.roll(loop[:, 0], -1))
    lower_direction = 1 if area > 0 else -1
    tips = []
    for level in (1.4, 1.0):
        mesh = opengrid.mesh_cascade(
            loop * 1000,
            "mm",
            -105,
            205,
            80,
            (0.003137, 1.568, 1.18, 0.0784, 3.137),
            level,
            name=name,
            sources=[(name, hashlib.sha256(source.read_bytes()).hexdigest(), "analytic section")],
            plane=([0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]),
            authority="manufactured control",
            extractor="public analytic sample",
        )
        assert mesh.quality["verdict"] == "PASS"
        assert json.loads(mesh.landmarks_json())["canonical_side_points"] == [513, 513]
        arc = mesh.blade_distance_m
        for side, step in (("top", lower_direction), ("bottom", -lower_direction)):
            wall = mesh.points[mesh.blade_rows[side]]
            # Reconstruct this smooth-interior fixture's published 513-point canonical polyline.
            a, b = [int(np.argmin(np.linalg.norm(loop - point, axis=1))) for point in wall[[0, -1]]]
            np.testing.assert_allclose(loop[[a, b]], wall[[0, -1]], rtol=0, atol=3e-15)
            path = np.arange((step * (b - a)) % len(loop) + 1)
            cut = loop[(a + path * step) % len(loop)]
            raw = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(cut, axis=0), axis=1))]
            targets = 0.5 * (1 - np.cos(np.linspace(0, np.pi, 513))) * raw[-1]
            canonical = np.column_stack([np.interp(targets, raw, coord) for coord in cut.T])
            along = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(canonical, axis=0), axis=1))]
            distance = np.asarray(arc[side])
            assert distance[0] == 0 and np.all(np.diff(distance) > 0)
            assert abs(distance[-1] - along[-1]) < 3e-13
            expected = np.column_stack([np.interp(distance, along, coord) for coord in canonical.T])
            np.testing.assert_allclose(wall, expected, rtol=0, atol=3e-13)
        tips.append([arc["top"][-1], arc["bottom"][-1]])
    assert tips[0] == tips[1]
