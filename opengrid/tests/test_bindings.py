from pathlib import Path

import numpy as np

import opengrid as og


FIXTURES = Path(__file__).parent / "fixtures"


def test_numpy_input_is_borrowed_without_a_copy() -> None:
    values = np.linspace(0.0, 1.0, 128, dtype=np.float64)
    assert og.array_address(values) == values.ctypes.data


def test_poly_mesh_binding_inventory() -> None:
    mesh = og.read_poly_mesh(FIXTURES / "order-097/constant/polyMesh")
    assert mesh.points == 129_066
    assert mesh.faces == 364_664
    assert mesh.internal_faces == 342_664
    assert mesh.cells == 117_888
    assert (
        mesh.poly_mesh_sha256
        == "cc6f2538d741c0870c133fb00af8e372c7e8b6be44459a686c87e3153410f86f"
    )
