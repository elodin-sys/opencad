"""The exporters through the Python bindings: generic writers, byte-identical
repeats, CGNS read back through h5py and meshio, SU2 files and writer
telemetry. Native solver acceptance is in `test_oracle.py`."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import h5py
import meshio
import numpy as np
import opengrid
import pytest
from opengrid import _opengrid as og

import _m4_fixtures as fx


ROOT = Path(__file__).resolve().parents[1]
CASE = json.loads((ROOT / "cases/synthetic-cascade/case.json").read_text())
SPEC = json.loads((ROOT / "cases/synthetic-cascade/mesh-spec.json").read_text())


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _data(group) -> np.ndarray:
    return group[" data"][()]


def _text(group) -> str:
    return bytes(_data(group).astype(np.uint8)).decode("ascii")


def _cycle(face) -> tuple[int, ...]:
    face = [int(value) for value in face]
    start = face.index(min(face))
    return tuple(face[start:] + face[:start])


def test_hex_writers_round_trip_repeat_byte_identically_and_record_bytes(tmp_path: Path) -> None:
    for name, mesh in [("sector", fx.sector_mesh()), ("annulus", fx.two_region_annulus())]:
        trees = []
        for run in ("a", "b"):
            root = tmp_path / name / run
            foam = json.loads(mesh.write_openfoam(root / "constant/polyMesh"))
            cgns = json.loads(mesh.write_cgns(root / "mesh.cgns"))
            if name == "sector":
                su2 = json.loads(mesh.write_su2(root / "mesh.su2", root / "config.cfg", ["hub", "shroud"], ["inlet", "outlet"]))
                assert su2["write"]["format"] == "su2-ascii-8.5"
            info = og.read_poly_mesh(root / "constant/polyMesh")
            assert info.cells == mesh.cell_count
            assert info.semantic_sha256 == mesh.semantic_sha256
            for record, stage in [(foam, "write_openfoam"), (cgns, "write_cgns")]:
                [timed] = record["perf"]["stages"]
                assert timed["name"] == stage
                assert timed["work"]["bytes"] == record["write"]["bytes"] > 0
                assert timed["rates"]["mb_per_s"] > 0.0
                assert record["write"]["length_unit"] == "m"
            trees.append(_hashes(root))
        assert trees[0] == trees[1]
        assert ("constant/polyMesh/faceZones" in trees[0]) == (name == "annulus")


def test_cgns_hexahedra_read_back_through_h5py_with_identical_connectivity(tmp_path: Path) -> None:
    points, cells, patches = fx.sector_parts()
    mesh = fx.sector_mesh()
    path = tmp_path / "mesh.cgns"
    mesh.write_cgns(path)
    oriented = mesh.boundary_faces()
    with h5py.File(path, "r") as file:
        assert file.attrs["label"] == b"Root Node of HDF5 File"
        assert bytes(file[" format"][()].astype(np.uint8)) == b"IEEE_LITTLE_32"
        assert _data(file["CGNSLibraryVersion"]).tolist() == pytest.approx([4.2])
        assert _data(file["Base"]).tolist() == [3, 3]
        zone = file["Base/Zone1"]
        assert zone.attrs["label"] == b"Zone_t"
        assert _data(zone)[:, 0].tolist() == [len(points), len(cells), 0]
        assert _text(zone["ZoneType"]) == "Unstructured"
        coordinates = np.column_stack(
            [_data(zone[f"GridCoordinates/Coordinate{axis}"]) for axis in "XYZ"]
        )
        np.testing.assert_array_equal(coordinates, points)
        assert _data(zone["GridElements"]).tolist() == [17, 0]
        np.testing.assert_array_equal(
            _data(zone["GridElements/ElementConnectivity"]).reshape(-1, 8) - 1, cells
        )
        first = len(cells) + 1
        for name, _, faces in patches:
            section = zone[name]
            assert _data(section).tolist() == [7, 0]
            start, end = _data(section["ElementRange"]).tolist()
            assert (start, end) == (first, first + len(faces) - 1)
            quads = _data(section["ElementConnectivity"]).reshape(-1, 4) - 1
            assert [tuple(row) for row in quads] == [tuple(row) for row in oriented[name]]
            assert {tuple(sorted(row)) for row in quads} == {tuple(sorted(row)) for row in faces}
            bc = zone["ZoneBC"][name]
            assert bc.attrs["label"] == b"BC_t"
            assert _text(bc["GridLocation"]) == "FaceCenter"
            assert _data(bc["PointList"])[:, 0].tolist() == list(range(start, end + 1))
            first = end + 1
        assert {_text(zone["ZoneBC"][name]) for name in ("hub", "shroud")} == {"BCWall"}
        assert _text(zone["ZoneBC/periodic1"]) == "UserDefined"
    # meshio 5.3.5's CGNS reader handles 4-node cells only.
    with pytest.raises(meshio.ReadError, match="Can only read tetrahedra"):
        meshio.cgns.read(path)


def test_cgns_ami_annulus_keeps_both_lattices(tmp_path: Path) -> None:
    mesh = fx.two_region_annulus()
    path = tmp_path / "annulus.cgns"
    mesh.write_cgns(path)
    with h5py.File(path, "r") as file:
        zone = file["Base/Zone1"]
        assert _data(zone)[:2, 0].tolist() == [mesh.point_count, mesh.cell_count]
        inner = _data(zone["interface_inner/ElementConnectivity"]).reshape(-1, 4)
        outer = _data(zone["interface_outer/ElementConnectivity"]).reshape(-1, 4)
        assert (len(inner), len(outer)) == (36 * 5, 40 * 5)
        assert not set(inner.ravel()) & set(outer.ravel())


def test_cgns_section_quads_and_structured_blocks_read_back(tmp_path: Path) -> None:
    section_mesh = opengrid.mesh_section(json.dumps(CASE), json.dumps(SPEC))
    section = json.loads(section_mesh.to_json())["mesh"]
    record = json.loads(
        og.write_section_cgns(section_mesh, tmp_path / "mesh.cgns", tmp_path / "mesh-blocks.cgns")
    )
    assert set(record["write"]["files"]) == {"mesh.cgns", "mesh-blocks.cgns"}
    planar = np.column_stack([section_mesh.points, np.zeros(section_mesh.point_count)])
    with h5py.File(tmp_path / "mesh.cgns", "r") as file:
        assert _data(file["Base"]).tolist() == [2, 3]
        zone = file["Base/Zone1"]
        coordinates = np.column_stack(
            [_data(zone[f"GridCoordinates/Coordinate{axis}"]) for axis in "XYZ"]
        )
        np.testing.assert_array_equal(coordinates, planar)
        np.testing.assert_array_equal(
            _data(zone["GridElements/ElementConnectivity"]).reshape(-1, 4) - 1,
            section_mesh.connectivity,
        )
        for name, edges in section["boundaries"].items():
            bars = _data(zone[f"{name}/ElementConnectivity"]).reshape(-1, 2) - 1
            assert [list(edge) for edge in bars] == edges
            assert _text(zone[f"ZoneBC/{name}/GridLocation"]) == "EdgeCenter"
    read = meshio.read(tmp_path / "mesh.cgns")
    np.testing.assert_array_equal(read.points, planar)
    # meshio names every 4-node CGNS block "tetra"; the connectivity is the quads'.
    assert read.cells[0].type == "tetra"
    np.testing.assert_array_equal(read.cells[0].data, section_mesh.connectivity)

    with h5py.File(tmp_path / "mesh-blocks.cgns", "r") as file:
        blocks = {block["name"]: block for block in section["blocks"]}
        assert {key for key in file["Blocks"] if not key.startswith(" ")} == set(blocks)
        points = np.asarray(section["points"])
        interfaces = 0
        for name, block in blocks.items():
            zone = file["Blocks"][name]
            ni, nj = block["ni"], block["nj"]
            assert _data(zone).tolist() == [[ni, nj], [ni - 1, nj - 1], [0, 0]]
            assert _text(zone["ZoneType"]) == "Structured"
            labels = np.asarray(block["point_labels"]).reshape(ni, nj).T
            np.testing.assert_array_equal(_data(zone["GridCoordinates/CoordinateX"]), points[labels, 0])
            np.testing.assert_array_equal(_data(zone["GridCoordinates/CoordinateY"]), points[labels, 1])
            for link in zone.get("ZoneGridConnectivity", {}).values():
                interfaces += 1
                assert link.attrs["label"] == b"GridConnectivity1to1_t"
                donor = _text(link)
                mine = _data(link["PointRange"]) - 1
                theirs = _data(link["PointRangeDonor"]) - 1
                donor_labels = np.asarray(blocks[donor]["point_labels"]).reshape(
                    blocks[donor]["ni"], blocks[donor]["nj"]
                )
                own_labels = np.asarray(block["point_labels"]).reshape(ni, nj)
                for corner in range(2):
                    assert own_labels[tuple(mine[corner])] == donor_labels[tuple(theirs[corner])]
                assert sorted(abs(value) for value in _data(link["Transform"])) == [1, 2]
        assert interfaces > 0


def test_su2_writers_cover_hexahedra_rotational_periodicity_and_multizone(tmp_path: Path) -> None:
    points, cells, patches = fx.sector_parts()
    mesh = fx.sector_mesh()
    mesh.write_su2(tmp_path / "mesh.su2", tmp_path / "config.cfg", ["hub", "shroud"], ["inlet", "outlet"])
    text = (tmp_path / "mesh.su2").read_text().splitlines()
    assert text[0] == "NDIME= 3"
    assert text[1] == f"NELEM= {len(cells)}"
    first = [int(value) for value in text[2].split()]
    assert first[0] == 12 and first[1:9] == cells[0].tolist() and first[9] == 0
    assert text[2 + len(cells)] == f"NPOIN= {len(points)}"
    x, y, z, label = text[3 + len(cells)].split()
    assert [float(x), float(y), float(z)] == points[0].tolist() and label == "0"
    assert f"NMARK= {len(patches)}" in text
    config = (tmp_path / "config.cfg").read_text()
    assert (
        "MARKER_PERIODIC= ( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, "
        "1.00000000000000000e1, 0.0, 0.0, 0.0 )"
    ) in config
    assert "ITER= 0\n" in config

    zones = fx.annulus_zone_meshes()
    record = json.loads(
        og.write_su2_zones(
            zones,
            tmp_path / "zones/mesh.su2",
            tmp_path / "zones/config.cfg",
            ["hub", "shroud"],
            ["inlet_inner", "outlet_inner", "inlet_outer", "outlet_outer"],
            [("interface_inner", "interface_outer")],
        )
    )
    assert set(record["write"]["files"]) == {"mesh.su2", "config.cfg", "zone_1.cfg", "zone_2.cfg"}
    multizone = (tmp_path / "zones/mesh.su2").read_text().splitlines()
    assert multizone[:3] == ["NZONE= 2", "IZONE= 1", "NDIME= 3"]
    assert "IZONE= 2" in multizone
    master = (tmp_path / "zones/config.cfg").read_text()
    assert master.startswith("MULTIZONE= YES\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n")
    assert "MARKER_ZONE_INTERFACE= ( interface_inner, interface_outer )" in master


def test_hex_mesh_rejects_unpaired_and_unclaimed_faces() -> None:
    points, cells, patches = fx.sector_parts(cells=(2, 2, 2))
    with pytest.raises(ValueError, match="on no patch"):
        og.HexMesh(points, cells, patches[:1] + patches[2:])
    broken = list(patches)
    broken[4] = (broken[4][0], fx.cyclic("periodic2", fx.rotation(0.3)), broken[4][2])
    with pytest.raises(ValueError, match="not the inverse"):
        og.HexMesh(points, cells, broken)
