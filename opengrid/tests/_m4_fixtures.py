"""Analytic hexahedral fixtures for the exporter and checkMesh-row tests, built in test code.

Every block is a structured (i, j, k) lattice whose index directions are
right-handed in space, so each VTK hexahedron has positive volume unless a
fixture deliberately breaks it.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from opengrid import _opengrid as og


TAU = 2.0 * math.pi
Z_AXIS = {"x": 0.0, "y": 0.0, "z": 1.0}
ORIGIN = {"x": 0.0, "y": 0.0, "z": 0.0}


def vector(values) -> dict[str, float]:
    return {"x": float(values[0]), "y": float(values[1]), "z": float(values[2])}


@dataclass
class Block:
    """A structured lattice: points, VTK hexahedra and its six sides' quads."""

    points: np.ndarray
    cells: np.ndarray
    sides: dict[str, np.ndarray]


def block(coordinates: np.ndarray, wrap_j: bool = False) -> Block:
    """`coordinates` has shape (ni+1, nj+1 | nj, nk+1, 3); `wrap_j` closes j."""
    ni1, nj1, nk1, _ = coordinates.shape
    ni, nk = ni1 - 1, nk1 - 1
    nj = nj1 if wrap_j else nj1 - 1
    index = np.arange(ni1 * nj1 * nk1).reshape(ni1, nj1, nk1)

    def at(i, j, k):
        return index[i, j % nj1, k]

    cells = np.array(
        [
            [
                at(i, j, k),
                at(i + 1, j, k),
                at(i + 1, j + 1, k),
                at(i, j + 1, k),
                at(i, j, k + 1),
                at(i + 1, j, k + 1),
                at(i + 1, j + 1, k + 1),
                at(i, j + 1, k + 1),
            ]
            for i in range(ni)
            for j in range(nj)
            for k in range(nk)
        ],
        dtype=np.int64,
    )
    sides = {
        "imin": [[at(0, j, k), at(0, j + 1, k), at(0, j + 1, k + 1), at(0, j, k + 1)] for j in range(nj) for k in range(nk)],
        "imax": [[at(ni, j, k), at(ni, j, k + 1), at(ni, j + 1, k + 1), at(ni, j + 1, k)] for j in range(nj) for k in range(nk)],
        "kmin": [[at(i, j, 0), at(i + 1, j, 0), at(i + 1, j + 1, 0), at(i, j + 1, 0)] for i in range(ni) for j in range(nj)],
        "kmax": [[at(i, j, nk), at(i, j + 1, nk), at(i + 1, j + 1, nk), at(i + 1, j, nk)] for i in range(ni) for j in range(nj)],
    }
    if not wrap_j:
        sides["jmin"] = [[at(i, 0, k), at(i, 0, k + 1), at(i + 1, 0, k + 1), at(i + 1, 0, k)] for i in range(ni) for k in range(nk)]
        sides["jmax"] = [[at(i, nj, k), at(i + 1, nj, k), at(i + 1, nj, k + 1), at(i, nj, k + 1)] for i in range(ni) for k in range(nk)]
    return Block(
        points=coordinates.reshape(-1, 3).astype(np.float64),
        cells=cells,
        sides={name: np.asarray(faces, dtype=np.int64).reshape(-1, 4) for name, faces in sides.items()},
    )


def annulus_coordinates(radii, sweep, length, cells, wrap=False) -> np.ndarray:
    ni, nj, nk = cells
    radius = np.linspace(radii[0], radii[1], ni + 1)
    angle = sweep * np.arange(nj if wrap else nj + 1) / nj
    z = np.linspace(0.0, length, nk + 1)
    r, t, zz = np.meshgrid(radius, angle, z, indexing="ij")
    return np.stack([r * np.cos(t), r * np.sin(t), zz], axis=-1)


def rotation(angle: float) -> dict:
    return {"kind": "rotational", "axis": Z_AXIS, "centre_m": ORIGIN, "angle_rad": angle}


def cyclic(neighbour: str, transform: dict, tolerance: float = 1e-9) -> str:
    return json.dumps(
        {"type": "cyclic", "neighbour": neighbour, "transform": transform, "match_tolerance": tolerance}
    )


def plain(kind: str) -> str:
    return json.dumps({"type": kind})


@dataclass
class Fixture:
    """A hexahedral mesh and how its SU2 dry run treats each marker."""

    name: str
    mesh: og.HexMesh
    euler_walls: list[str] = field(default_factory=list)
    far_field: list[str] = field(default_factory=list)
    expect_ok: bool = True
    note: str = ""

    def write(self, root: Path) -> Path:
        self.mesh.write_openfoam(root / "constant/polyMesh")
        self.mesh.write_su2(root / "mesh.su2", root / "config.cfg", self.euler_walls, self.far_field)
        self.mesh.write_cgns(root / "mesh.cgns")
        return root


def sector_parts(cells=(4, 8, 10), sweep=TAU / 36, radii=(0.2, 0.25), length=0.05, coordinates=None):
    """The brief's annular sector as arrays: rotational cyclic sides,
    hub/shroud walls and inlet/outlet patches."""
    coordinates = annulus_coordinates(radii, sweep, length, cells) if coordinates is None else coordinates
    lattice = block(coordinates)
    patches = [
        ("inlet", plain("patch"), lattice.sides["kmin"]),
        ("outlet", plain("patch"), lattice.sides["kmax"]),
        ("hub", plain("wall"), lattice.sides["imin"]),
        ("shroud", plain("wall"), lattice.sides["imax"]),
        ("periodic1", cyclic("periodic2", rotation(sweep)), lattice.sides["jmin"]),
        ("periodic2", cyclic("periodic1", rotation(-sweep)), lattice.sides["jmax"]),
    ]
    return lattice.points, lattice.cells, patches


def sector_mesh(**options) -> og.HexMesh:
    """The sector with a `rotor` cell zone."""
    points, cells, patches = sector_parts(**options)
    return og.HexMesh(points, cells, patches, cell_zones={"rotor": list(range(len(cells)))})


def sector(name="annular-sector", **options) -> Fixture:
    return Fixture(name, sector_mesh(**options), ["hub", "shroud"], ["inlet", "outlet"])


def annulus_region(radii, angular, side, wall, wall_side):
    lattice = block(annulus_coordinates(radii, TAU, 0.05, (2, angular, 5), wrap=True), wrap_j=True)
    interface_side = "imax" if wall_side == "imin" else "imin"
    patches = [
        (f"inlet_{side}", plain("patch"), lattice.sides["kmin"]),
        (f"outlet_{side}", plain("patch"), lattice.sides["kmax"]),
        (wall, plain("wall"), lattice.sides[wall_side]),
        (f"interface_{side}", plain("patch"), lattice.sides[interface_side]),
    ]
    return lattice, patches


def annulus_regions():
    """The two regions as standalone zones (SU2 multizone)."""
    return [
        annulus_region((0.2, 0.225), 36, "inner", "hub", "imin"),
        annulus_region((0.225, 0.25), 40, "outer", "shroud", "imax"),
    ]


def annulus_zone_meshes() -> list[og.HexMesh]:
    return [og.HexMesh(lattice.points, lattice.cells, patches) for lattice, patches in annulus_regions()]


def two_region_annulus() -> og.HexMesh:
    """Both regions in one polyMesh; the disconnected cylindrical interface
    (36 against 40 angular cells) is a `cyclicAMI noOrdering` pair, the inner
    side also a face zone."""
    (inner, inner_patches), (outer, outer_patches) = annulus_regions()
    offset = len(inner.points)
    patches = []
    for name, kind, faces in inner_patches + [(n, k, f + offset) for n, k, f in outer_patches]:
        if name == "interface_inner":
            kind = json.dumps({"type": "cyclic_ami", "neighbour": "interface_outer"})
        elif name == "interface_outer":
            kind = json.dumps({"type": "cyclic_ami", "neighbour": "interface_inner"})
        patches.append((name, kind, faces))
    return og.HexMesh(
        np.vstack([inner.points, outer.points]),
        np.vstack([inner.cells, outer.cells + offset]),
        patches,
        cell_zones={
            "inner": list(range(len(inner.cells))),
            "outer": list(range(len(inner.cells), len(inner.cells) + len(outer.cells))),
        },
        face_zones={"interface": inner_patches[3][2]},
    )


def box_coordinates(cells, size=(0.1, 0.04, 0.02), z_spacing=None) -> np.ndarray:
    ni, nj, nk = cells
    x = np.linspace(0.0, size[0], ni + 1)
    y = np.linspace(0.0, size[1], nj + 1)
    z = np.linspace(0.0, size[2], nk + 1) if z_spacing is None else np.asarray(z_spacing, dtype=np.float64)
    xx, yy, zz = np.meshgrid(x, y, z, indexing="ij")
    return np.stack([xx, yy, zz], axis=-1)


def box(name, coordinates, cells=None, note="", expect_ok=True, swap_cells=(), sides="wall") -> Fixture:
    """A channel: x inlet/outlet, translational cyclic pair across y, `sides`
    patches at z (`wall`, or `empty` for a one-cell-thick 2-D slab).
    `swap_cells` mirrors those cells' vertex order (inside out)."""
    lattice = block(coordinates)
    hexes = lattice.cells.copy() if cells is None else cells
    for cell in swap_cells:
        hexes[cell] = hexes[cell][[4, 5, 6, 7, 0, 1, 2, 3]]
    pitch = float(coordinates[0, -1, 0, 1] - coordinates[0, 0, 0, 1])
    shift = {"kind": "translational", "separation_m": vector((0.0, pitch, 0.0))}
    back = {"kind": "translational", "separation_m": vector((0.0, -pitch, 0.0))}
    patches = [
        ("inlet", plain("patch"), lattice.sides["imin"]),
        ("outlet", plain("patch"), lattice.sides["imax"]),
        ("bottom", plain(sides), lattice.sides["kmin"]),
        ("top", plain(sides), lattice.sides["kmax"]),
        ("periodic1", cyclic("periodic2", shift), lattice.sides["jmin"]),
        ("periodic2", cyclic("periodic1", back), lattice.sides["jmax"]),
    ]
    mesh = og.HexMesh(lattice.points.reshape(-1, 3), hexes, patches)
    walls = ["bottom", "top"] if sides == "wall" else []
    return Fixture(name, mesh, walls, ["inlet", "outlet"], expect_ok, note)


def interior_shift(coordinates, mask, displacement) -> np.ndarray:
    moved = coordinates.copy()
    moved[mask] += displacement
    return moved


def verdict_fixtures() -> list[Fixture]:
    """PolyMesh fixtures for the checkMesh/OpenGrid agreement table: clean
    meshes, meshes with target notes only, and deliberate failures of every
    check `checkMesh -allGeometry` counts, each new one beside a
    near-threshold pass."""
    fixtures = [
        sector("sector-3x4x5", cells=(3, 4, 5)),
        sector("sector-4x8x10", cells=(4, 8, 10)),
        sector("sector-6x12x16", cells=(6, 12, 16)),
        sector("sector-30deg", cells=(4, 12, 8), sweep=TAU / 12),
        sector("sector-thin-hub-layer", coordinates=_graded_sector()),
        box("box-uniform", box_coordinates((8, 6, 4))),
        box("box-graded-z", box_coordinates((8, 6, 6), z_spacing=0.02 * (np.geomspace(1.0, 8.0, 7) - 1.0) / 7.0)),
        box("box-random-5pct", _jittered_box(0.05, seed=1), note="interior nodes jittered by 5 % of a cell"),
        box("box-sheared-nonortho", _sheared_box(3.6), note="sheared columns; non-orthogonality above 70 degrees, a reported metric"),
        box("box-skew-note", _sheared_box(2.6), note="skewness between the target and the threshold"),
        box("box-determinant-note", _thin_layer_box(15.0), note="interior pancake cells, determinant between 0.001 and 0.01"),
        box("box-weight-note", _graded_layer_box(6.0), note="neighbour volume ratio 6, weight between the threshold and the target"),
        box("fail-skewed-face-set", _sheared_box(5.4), expect_ok=False, note="sheared columns; skewness above 4"),
        box("fail-low-determinant", _thin_layer_box(60.0), expect_ok=False, note="interior pancake cells of aspect ratio 60"),
        box("fail-low-weight", _graded_layer_box(30.0), expect_ok=False, note="neighbour volume ratio 30; interpolation weight below 0.05"),
        box("fail-inverted-cell", box_coordinates((6, 5, 4)), expect_ok=False, swap_cells=(49,), note="one interior cell with its vertex order mirrored (inside out)"),
        box("fail-inverted-boundary-cell", box_coordinates((6, 5, 4)), expect_ok=False, swap_cells=(8,), note="one cell on the inlet and the bottom wall mirrored"),
        box("fail-folded-cell", _folded_box(), expect_ok=False, note="one node pushed through the opposite face of its cell"),
        box("fail-random-45pct", _jittered_box(0.45, seed=7), expect_ok=False, note="interior nodes jittered by 45 % of a cell"),
        _crushed_sector_fixture(),
        box("pass-near-folded-cell", _folded_box(0.9), note="one node pushed 0.9 cells, short of the opposite face"),
        box("fail-inverted-pyramid", _lowered_cell_box(1.3), expect_ok=False, note="top face of one interior cell moved 1.3 cells down: inside out, still closed"),
        box("pass-near-inverted-pyramid", _lowered_cell_box(0.8), note="top face of one interior cell moved 0.8 cells down"),
        box("fail-face-tets-warped", _saddled_box(0.0085), expect_ok=False, note="an interior node plane saddled ±8.5 mm in 15 mm cells: no fan is positive towards both cell centres"),
        box("pass-near-face-tets-warped", _saddled_box(0.0065), note="the node plane saddled ±6.5 mm: warped faces reported, tets positive"),
        box("note-warped-faces", _saddled_box(0.003), note="the node plane saddled ±3 mm: flatness 0.64, reported only"),
        box("pass-near-warped-faces", _saddled_box(0.0018), note="the node plane saddled ±1.8 mm: flatness 0.81"),
        box("fail-cyclic-face-tets", _saddled_cyclic_box(0.0085), expect_ok=False, note="both cyclic planes saddled ±8.5 mm in 15 mm cells"),
        box("pass-near-cyclic-face-tets", _saddled_cyclic_box(0.0065), note="both cyclic planes saddled ±6.5 mm"),
        box("fail-concave-cell", _dart_box(0.7), expect_ok=False, note="one node column moved 0.7 of the cell diagonal into its neighbour: reflex corners of 38°, not folded"),
        box("fail-concave-cell-slight", _dart_box(0.55), expect_ok=False, note="the column moved 0.55 of the diagonal: corners turn back by less than 10°"),
        box("pass-near-concave-cell", _dart_box(0.45), note="the column moved 0.45 of the diagonal: convex"),
        box("fail-2d-concave-cell", _dart_box(0.7, (8, 6, 1), (0.1, 0.04, 0.002)), expect_ok=False, sides="empty", note="2-D slab: one node moved 0.7 of the diagonal"),
        box("pass-2d-near-concave-cell", _dart_box(0.45, (8, 6, 1), (0.1, 0.04, 0.002)), sides="empty", note="2-D slab: the node moved 0.45 of the diagonal"),
        box("fail-low-volume-ratio", _graded_layer_box(150.0), expect_ok=False, note="a layer 150 times thinner than the one above"),
        box("near-volume-ratio", _graded_layer_box(95.0), expect_ok=False, note="a layer 95 times thinner: volume ratio 0.0105 passes, determinant and weight fail"),
        box("fail-cyclic-volume-ratio", _cyclic_graded_box(), expect_ok=False, note="first and last y layers 1:200 across the cyclic pair"),
        _swapped_node_sector(),
        _jittered_sector(0.45, seed=34),
    ]
    return fixtures


def _graded_sector() -> np.ndarray:
    coordinates = annulus_coordinates((0.2, 0.25), TAU / 36, 0.05, (6, 8, 10))
    radius = 0.2 + 0.05 * (np.geomspace(1.0, 6.0, 7) - 1.0) / 5.0
    angle = np.arctan2(coordinates[..., 1], coordinates[..., 0])
    coordinates[..., 0] = radius[:, None, None] * np.cos(angle)
    coordinates[..., 1] = radius[:, None, None] * np.sin(angle)
    return coordinates


def _jittered_box(amplitude: float, seed: int) -> np.ndarray:
    coordinates = box_coordinates((8, 6, 4))
    spacing = np.array([0.1 / 8, 0.04 / 6, 0.02 / 4])
    rng = np.random.default_rng(seed)
    interior = np.zeros(coordinates.shape[:3], dtype=bool)
    interior[1:-1, 1:-1, 1:-1] = True
    noise = rng.uniform(-amplitude, amplitude, size=coordinates.shape) * spacing
    coordinates[interior] += noise[interior]
    return coordinates


def _sheared_box(shear: float) -> np.ndarray:
    """Every node on the plane x = x_4 moves up by `shear` cell heights in z
    (walls move with it), so the two neighbouring columns of cells are
    parallelograms and their shared faces sit off the cell-centre line."""
    cells = (8, 4, 6)
    coordinates = box_coordinates(cells, size=(0.08, 0.04, 0.06))
    height = 0.06 / 6
    coordinates[4, :, :, 2] += shear * height
    return coordinates


def _thin_layer_box(aspect: float) -> np.ndarray:
    """One interior z layer `aspect` times thinner than its in-plane size."""
    spacing = 0.01
    layers = [0.0, spacing, 2 * spacing, 2 * spacing + spacing / aspect]
    layers += [layers[-1] + spacing, layers[-1] + 2 * spacing]
    return box_coordinates((8, 6, 5), size=(0.08, 0.06, 0.0), z_spacing=layers)


def _graded_layer_box(ratio: float) -> np.ndarray:
    """A z layer `ratio` times thinner than the layer above it."""
    thin = 0.01 / ratio
    layers = [0.0, 0.01, 0.01 + thin, 0.02 + thin, 0.03 + thin]
    return box_coordinates((6, 6, 4), size=(0.06, 0.06, 0.0), z_spacing=layers)


def _folded_box(push: float = 1.6) -> np.ndarray:
    coordinates = box_coordinates((6, 5, 4))
    spacing = 0.02 / 4
    coordinates[3, 2, 2, 2] += push * spacing
    return coordinates


def _lowered_cell_box(depth: float) -> np.ndarray:
    """The top face of interior cell (2, 2, 1) moved `depth` cell heights down."""
    coordinates = box_coordinates((6, 5, 4))
    coordinates[2:4, 2:4, 2, 2] -= depth * 0.02 / 4
    return coordinates


def _saddled_box(lift: float) -> np.ndarray:
    """Node plane k = 2 of 5 mm square, 15 mm tall cells lifted ±`lift`
    alternately, so every face in it is a saddle."""
    coordinates = box_coordinates((6, 6, 4), size=(0.03, 0.03, 0.06))
    coordinates[:, :, 2, 2] += lift * (-1.0) ** np.add.outer(np.arange(7), np.arange(7))
    return coordinates


def _saddled_cyclic_box(lift: float) -> np.ndarray:
    """Both cyclic planes (y = 0 and the pitch) of cells 15 mm across the pair
    saddled alike by ±`lift`."""
    coordinates = box_coordinates((6, 4, 6), size=(0.03, 0.06, 0.03))
    pattern = lift * (-1.0) ** np.add.outer(np.arange(7), np.arange(7))
    coordinates[:, 0, :, 1] += pattern
    coordinates[:, -1, :, 1] += pattern
    return coordinates


def _dart_box(fraction: float, cells=(8, 6, 4), size=(0.1, 0.04, 0.02)) -> np.ndarray:
    """Node column (4, 3) moved `fraction` of the cell diagonal into cell
    (3, 3): past one half, that cell's cross-section has a reflex corner."""
    coordinates = box_coordinates(cells, size=size)
    coordinates[4, 3, :, 0] -= fraction * size[0] / cells[0]
    coordinates[4, 3, :, 1] += fraction * size[1] / cells[1]
    return coordinates


def _cyclic_graded_box() -> np.ndarray:
    """y layers from 50 µm to 10 mm, so the cyclic pair joins cells 1:200."""
    coordinates = box_coordinates((8, 6, 4))
    coordinates[..., 1] = np.array([0.0, 0.00005, 0.002, 0.006, 0.012, 0.02, 0.03])[None, :, None]
    return coordinates


def _swapped_node_sector() -> Fixture:
    """The sector with two neighbouring interior nodes swapped (radial 2 and 3
    at angle 4, axial 5): the cells beside them turn inside out and the faces
    between them self-intersect, with triangle normals that cancel."""
    coordinates = annulus_coordinates((0.2, 0.25), TAU / 36, 0.05, (4, 8, 10))
    coordinates[[2, 3], 4, 5] = coordinates[[3, 2], 4, 5]
    fixture = sector("fail-swapped-nodes", coordinates=coordinates)
    fixture.expect_ok = False
    fixture.note = "two interior nodes swapped: self-intersecting faces, non-orthogonality errors"
    return fixture


def _jittered_sector(amplitude: float, seed: int) -> Fixture:
    """The sector's interior nodes jittered by up to `amplitude` of a radial
    cell (radially and tangentially) and of an axial cell."""
    coordinates = annulus_coordinates((0.2, 0.25), TAU / 36, 0.05, (4, 8, 10))
    rng = np.random.default_rng(seed)
    interior = (slice(1, -1), slice(1, -1), slice(1, -1))
    noise = rng.uniform(-1.0, 1.0, coordinates[interior].shape) * amplitude
    coordinates[interior] += noise * np.array([0.0125, 0.0125, 0.005])
    fixture = sector(f"fail-jittered-sector-{round(100 * amplitude)}pct", coordinates=coordinates)
    fixture.expect_ok = False
    fixture.note = f"sector interior nodes jittered by {round(100 * amplitude)} % of a cell, across the cyclic pair"
    return fixture


def _crushed_sector_fixture() -> Fixture:
    """A sector whose middle radial node line is pushed almost onto the next
    one, giving cells far thinner than their angular and axial size."""
    coordinates = annulus_coordinates((0.2, 0.25), TAU / 36, 0.05, (4, 8, 10))
    radius = np.hypot(coordinates[..., 0], coordinates[..., 1])
    angle = np.arctan2(coordinates[..., 1], coordinates[..., 0])
    radius[2] = radius[3] - 0.0125 / 200.0
    coordinates[..., 0] = radius * np.cos(angle)
    coordinates[..., 1] = radius * np.sin(angle)
    fixture = sector("fail-sector-crushed-layer", coordinates=coordinates)
    fixture.expect_ok = False
    fixture.note = "one radial layer 200 times thinner than its neighbours"
    return fixture
