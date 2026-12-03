import json
from itertools import product

import numpy as np
import pytest

from opencad.io import sha256_file
from opencad.sim import su2
from opencad.sim.su2_carry_cells import CORNERS, CellRequest, CellTransfer, interior_weights
from opencad.sim.su2_carry_walls import rotation

ORIGIN = np.array([0.23, -0.31, 0.07])
TURN = rotation([0, 0, 1], np.pi / 2)
DECK = "MARKER_PERIODIC= (a,b,.23,-.31,.07,0,0,90,0,0,0)"
FIELDS = [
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


def write_level(level, points, cells, faces):
    level.mkdir()
    rows = ["NDIME= 3", f"NELEM= {len(cells)}"]
    rows += [" ".join(map(str, [12, *cell, i])) for i, cell in enumerate(cells)]
    rows += [f"NPOIN= {len(points)}"]
    rows += [" ".join([*(format(x, ".17e") for x in v), str(i)]) for i, v in enumerate(points)]
    patches = {"a": [faces[0]], "b": [faces[1]], "shell": faces[2:]}
    rows += [f"NMARK= {len(patches)}"]
    for name, boundary in patches.items():
        rows += [f"MARKER_TAG= {name}", f"MARKER_ELEMS= {len(boundary)}"]
        rows += [" ".join(map(str, [9, *face])) for face in boundary]
    (level / "mesh.su2").write_text("\n".join(rows) + "\n")
    np.save(level / "points.npy", points)
    (level / "markers.json").write_text(json.dumps({name: np.unique(f).tolist() for name, f in patches.items()}))


def fixture(tmp_path, *, duplicate=False):
    source, target = tmp_path / "old", tmp_path / "new"
    grid = {v: i for i, v in enumerate(product(range(2), range(3), range(2)))}
    corners = []
    for r, angle, z in grid:
        t = angle * np.pi / 4
        corners.append(ORIGIN + [(1 + 0.8 * r) * np.cos(t), (1 + 0.8 * r) * np.sin(t), 0.1 + 0.9 * z])
    corners = np.array(corners)
    source_cells = [[grid[tuple(v + [0, angle, 0])] for v in CORNERS] for angle in (0, 1)]
    faces = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    periodic = [[source_cells[half][j] for j in faces[face]] for half, face in [(0, 2), (1, 4)]]
    shell = [[cell[j] for j in faces[face]] for cell in source_cells for face in (0, 1, 3, 5)]
    write_level(source, corners, source_cells * (2 if duplicate else 1), periodic + shell)
    local = np.array([0.46, 0.30, 0.43])
    inside = np.where(CORNERS, local, 1 - local).prod(axis=1) @ corners[source_cells[0]]
    # A separate valid 2×2×2 box around each selected interior location, plus a native boundary selection.
    centers = [
        inside,
        (inside - ORIGIN) @ TURN.T + ORIGIN,
        corners[grid[0, 1, 0]],
        ORIGIN + [3.0, 2.0, 3.0],
        corners[0] + [0.52, 0.53, 0.62],
    ]
    target_points, target_cells, target_faces = [], [], []
    for center in centers:
        grid = {v: len(target_points) + i for i, v in enumerate(product(range(3), repeat=3))}
        target_points.extend(center + (np.asarray(v) - 1) * 0.001 for v in grid)
        for v in product(range(2), repeat=3):
            nodes = [grid[tuple(v + c)] for c in CORNERS]
            target_cells.append(nodes)
            for face in faces:
                side = np.asarray(v) + CORNERS[face]
                if np.any(np.all(side == 0, axis=0) | np.all(side == 2, axis=0)):
                    target_faces.append([nodes[j] for j in face])
    points = np.array(target_points)
    # Mark two genuine quarter-turn image faces on the target boxes.
    first = target_faces[0]
    mapped = (points[first] - ORIGIN) @ TURN.T + ORIGIN
    mate = next(
        face
        for face in target_faces[1:]
        if np.max(np.min(np.linalg.norm(mapped[:, None] - points[face][None, :], axis=2), axis=1)) < 1e-12
    )
    write_level(target, points, target_cells, [first, mate, *(f for f in target_faces if f not in (first, mate))])
    rho = 1.4 + (corners - ORIGIN) @ np.array([0.26, -0.45, 0.34])
    data = np.column_stack(
        [
            corners,
            rho,
            np.tile([2.0, 5.0, 1.0], (len(corners), 1)),
            2.0e5 + rho,
            rho * 1e-5,
            np.tile([4.0, -2.0, 3.0], (len(corners), 1)),
        ]
    )
    restart = source / "restart.dat"
    su2.write_restart(restart, FIELDS, data)
    payload = {
        "version": 1,
        "source_mesh_sha256": sha256_file(source / "mesh.su2"),
        "target_mesh_sha256": sha256_file(target / "mesh.su2"),
        "target_ids": [13 + 27 * i for i in range(4)] + [0],
    }
    registration = tmp_path / "request.json"
    registration.write_text(json.dumps(payload))
    transfer = CellTransfer(CellRequest.read(registration), source, target, DECK, DECK)
    return transfer, restart, points


def invoke(tmp_path, src, xy, transfer=None):
    path = tmp_path / ("candidate.dat" if transfer else "ordinary.dat")
    result = su2.carry_solution(
        src, xy, path, blade_count=4, axis=np.array([0, 0, 1.0]), origin=ORIGIN, cell_transfer=transfer
    )
    return result, su2.read_restart(path)[1]


def test_sparse_native_cell_mixed_normal_return(tmp_path):
    feature, src, points = fixture(tmp_path)
    _, ordinary = invoke(tmp_path, src, points)
    rec, actual = invoke(tmp_path, src, points, feature)
    check = rec["cell_points"]
    assert (
        check["applied"] == 2
        and check["unrequested"] == len(points) - 5
        and check["registration"] == feature.request.key()
    )
    assert {k: v["status"] for k, v in check["rows"].items()} == {
        "0": "target boundary",
        "13": "interpolated",
        "40": "interpolated",
        "67": "uncertified or boundary",
        "94": "outside source volume",
    }
    assert check["rows"]["13"]["image"] == 0 and check["rows"]["40"]["image"] == 1
    assert np.array_equal(np.delete(actual, [13, 40], axis=0), np.delete(ordinary, [13, 40], axis=0))
    assert np.array_equal(actual[:, :3], points)
    rho = 1.4 + (points[13] - ORIGIN) @ [0.26, -0.45, 0.34]
    assert actual[13, 3] == pytest.approx(rho, abs=1e-14) and actual[40, 3] == pytest.approx(rho, abs=1e-14)
    assert abs(ordinary[13, 3] - rho) > 1e-4
    np.testing.assert_allclose(actual[40, 4:7], [-5.0, 2.0, 1.0], atol=2e-14)
    np.testing.assert_allclose(actual[40, 9:12], [2.0, 4.0, 3.0], atol=2e-14)
    source_rows = su2.read_restart(src)[1]
    identity = np.flatnonzero(np.all(source_rows[:, :3] == points[67], axis=1))
    assert (
        len(identity) == 1 and max(abs(actual[67] - source_rows[identity[0]])) < 1e-8
    )  # legacy source vertex, floor included
    ids = list(feature.request.target_ids)
    _, sparse = invoke(tmp_path, src, points[ids], feature)
    assert np.array_equal(sparse, actual[ids])


def test_overlapping_unknown_and_unbound_geometry(tmp_path):
    feature, src, points = fixture(tmp_path, duplicate=True)
    _, ordinary = invoke(tmp_path, src, points)
    rec, actual = invoke(tmp_path, src, points, feature)
    assert rec["cell_points"]["rows"]["13"]["status"] == "overlapping source cells" and np.array_equal(actual, ordinary)
    feature.target_config = DECK.replace("90", "-90")
    rec, actual = invoke(tmp_path, src, points, feature)
    assert {v["status"] for v in rec["cell_points"]["rows"].values()} == {
        "unverified periodic frame"
    } and np.array_equal(actual, ordinary)
    feature.target_config = DECK.replace("a,b", "missing,b")
    rec, actual = invoke(tmp_path, src, points, feature)
    assert rec["cell_points"]["rows"]["13"]["status"] == "unverified periodic frame"
    feature.target_config = DECK
    names, changed = su2.read_restart(src)
    changed[[0, 1]] = changed[[1, 0]]
    bad_restart = tmp_path / "wrong-order.dat"
    su2.write_restart(bad_restart, names, changed)
    with pytest.raises(ValueError, match="source restart and native vertex order"):
        invoke(tmp_path, bad_restart, points, feature)
    with pytest.raises(ValueError, match="target coordinates"):
        invoke(tmp_path, src, points[::-1], feature)
    mesh = feature.source_level / "mesh.su2"
    lines = mesh.read_text().splitlines()
    lines[2] = "10 0 1 2 3 0"
    mesh.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="digest mismatch"):
        invoke(tmp_path, src, points, feature)
    feature.request = CellRequest(sha256_file(mesh), feature.request.target_mesh_sha256, feature.request.target_ids)
    rec, actual = invoke(tmp_path, src, points, feature)
    assert rec["cell_points"]["rows"]["13"]["status"] == "unsupported native volume mesh" and np.array_equal(
        actual, ordinary
    )
    coords = feature.source_level / "points.npy"
    pts = np.load(coords)
    pts[0, 0] += 1.0e-14
    np.save(coords, pts)
    with pytest.raises(ValueError, match="mesh and point sidecar"):
        invoke(tmp_path, src, points, feature)
    coords.unlink()
    rec, actual = invoke(tmp_path, src, points, feature)
    assert rec["cell_points"]["rows"]["13"]["status"] == "missing native mesh metadata" and np.array_equal(
        actual, ordinary
    )


def test_registration_and_strict_owner(tmp_path):
    feature, _, _ = fixture(tmp_path)
    path = tmp_path / "request.json"
    original = json.loads(path.read_text())
    for ids in ([], [False], [2, 2], [1.0], list(range(33))):
        path.write_text(json.dumps(dict(original, target_ids=ids)))
        with pytest.raises(ValueError, match="distinct native"):
            CellRequest.read(path)
    path.write_text(json.dumps(dict(original, target_ids=original["target_ids"][::-1])))
    assert CellRequest.read(path).key() == feature.request.key()
    path.write_text(json.dumps(dict(original, target_ids=[1])))
    assert CellRequest.read(path).key() != feature.request.key()
    cube = CORNERS.astype(float)
    assert interior_weights(cube, np.array([0.5, 0.5, 0.5]), 1e-12) is not None
    assert interior_weights(cube, np.array([1e-14, 0.5, 0.5]), 1e-12) is None
    assert interior_weights(-cube, np.array([-0.5, -0.5, -0.5]), 1e-12) is None
