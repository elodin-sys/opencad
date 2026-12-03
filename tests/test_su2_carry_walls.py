"""Manufactured regressions for the constrained portion of the rotor carry."""

import numpy as np
import pytest

from opencad.sim.su2_carry_walls import Boundaries, from_level, protect


def test_wall_velocity_and_verified_sa_preserve_volume_and_wall_internal_energy():
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde", "Passive"]
    # Four source vertices mark the skin. Nearby interior data has a distinct velocity.
    pts = np.array(
        [[0.25, y, z] for y in [-0.001, 0.001] for z in [-0.001, 0.001]] + [[0.25, -0.02, 0.0], [0.25, 0.02, 0.0]]
    )
    target = pts.copy()
    target[:4, 0] += 0.0001
    ids = {"skin": [0, 1, 2, 3], "left": [4], "right": [5], "inlet": [2, 3]}
    omega = np.array([0.0, 0.0, 1500.0])
    walls = Boundaries(ids, ids, {"skin"}, set(), ("left", "right"), omega)
    source = np.zeros((6, len(names)))
    source[:, :3] = pts
    source[:, 3] = 1.2
    source[:, 4:7] = 1.2 * np.cross(omega, pts)
    source[:, 7] = 2e5
    source[:, 9] = 3.0
    base = source.copy()
    base[:, :3] = target
    base[:, 4:7] = 0.0
    base[:, 7] = 3.8e5
    base[:, 8:10] = [2e-5, 15.0]
    result = base.copy()
    receipt = protect(
        names, source, target, result, walls, origin=np.zeros(3), axis=np.array([0.0, 0.0, 1.0]), blade_count=36
    )
    assert receipt["protected"] == receipt["skipped"] == 2
    np.testing.assert_allclose(result[:2, 4:7], 1.2 * np.cross(omega, target[:2]), rtol=1e-13, atol=1e-12)
    assert np.array_equal(result[2:], base[2:]) and np.array_equal(result[:, 9], base[:, 9])
    assert np.all(result[:2, 8] == 0) and np.all(result[2:, 8] == base[2:, 8])
    energy = result[:2, 7] - 0.5 * np.square(result[:2, 4:7]).sum(axis=1) / result[:2, 3]
    np.testing.assert_allclose(energy, base[:2, 7], atol=1e-9, rtol=0)
    walls.donor_coordinates = pts[::-1]
    staged = base.copy()
    with pytest.raises(ValueError, match="vertex order"):
        protect(
            names, source, target, staged, walls, origin=np.zeros(3), axis=np.array([0.0, 0.0, 1.0]), blade_count=36
        )
    assert np.array_equal(staged, base)


def test_old_level_without_marker_or_geometry_witness_retains_default_carry(tmp_path):
    assert (
        from_level(
            tmp_path / "old" / "case" / "restart.dat",
            tmp_path / "new",
            "",
            origin=np.zeros(3),
            axis=[0, 0, 1],
            blade_count=36,
        )[0]
        is None
    )


def test_native_geometry_detects_edited_target_labels_and_node_order(tmp_path):
    from opencad.sim.su2_carry_walls import native_layout

    points = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [1.0, 1.0, 1.0],
            [0.0, 1.0, 1.0],
        ]
    )
    text = "NDIME= 3\nNELEM= 1\n12 0 1 2 3 4 5 6 7 0\nNPOIN= 8\n"
    text += "".join(f"{x} {y} {z} {i}\n" for i, (x, y, z) in enumerate(points))
    text += "NMARK= 1\nMARKER_TAG= skin\nMARKER_ELEMS= 1\n9 0 1 2 3\n"
    (tmp_path / "mesh.su2").write_text(text)
    np.save(tmp_path / "points.npy", points)
    markers = {"skin": [0, 1, 2, 3]}
    assert np.array_equal(native_layout(tmp_path, markers), points)
    with pytest.raises(ValueError, match="marker IDs"):
        native_layout(tmp_path, {"skin": [4, 5, 6, 7]})
    np.save(tmp_path / "points.npy", points[::-1])
    with pytest.raises(ValueError, match="vertex IDs"):
        native_layout(tmp_path, markers)
    np.save(tmp_path / "points.npy", points)
    (tmp_path / "mesh.su2").write_text(text.split("MARKER_ELEMS", 1)[0])
    with pytest.raises(ValueError, match="truncated native mesh after MARKER_TAG skin"):
        native_layout(tmp_path, markers)


def test_stationary_giles_corner_uses_verified_zero_data_and_preserves_the_open_face():
    names = [
        "x",
        "y",
        "z",
        "Density",
        "Momentum_x",
        "Momentum_y",
        "Momentum_z",
        "Energy",
        "Nu_Tilde",
        "Grid_Velocity_x",
        "Grid_Velocity_y",
        "Grid_Velocity_z",
    ]
    pts = np.array([[0.2, 0.0, 0.0], [0.2, 0.0, 0.001], [0.2, 0.001, 0.0], [0.21, 0.0, 0.0], [0.21, 0.01, 0.0]])
    ids = {"casing": [0, 1], "inlet": [0, 2], "left": [3], "right": [4]}
    b = Boundaries(
        ids,
        ids,
        {"casing"},
        {"casing"},
        ("left", "right"),
        np.array([0.0, 0.0, 100.0]),
        weak=frozenset({"inlet"}),
        zero_heat=frozenset({"casing"}),
    )
    source = np.zeros((5, 12))
    source[:, :3] = pts
    source[:, 3] = 1.25
    source[:, 7] = 2e5
    base = source.copy()
    base[:, 4:7] = [25.0, 10.0, 5.0]
    base[:, 8:] = 4e-5
    out = base.copy()
    r = protect(names, source, pts, out, b, origin=np.zeros(3), axis=np.array([0.0, 0.0, 1.0]), blade_count=36)
    assert r["protected"] == 2 and r["skipped"] == 0
    assert np.all(out[0, [4, 5, 6, 8, 9, 10, 11]] == 0) and np.array_equal(out[2:], base[2:])
    assert out[0, 7] == pytest.approx(base[0, 7] - 0.5 * np.sum(base[0, 4:7] ** 2) / base[0, 3])
    source[0, 8] = 2e-5
    unresolved = base.copy()
    r = protect(names, source, pts, unresolved, b, origin=np.zeros(3), axis=np.array([0.0, 0.0, 1.0]), blade_count=36)
    assert r["skipped"] == 1 and np.array_equal(unresolved[0], base[0])
