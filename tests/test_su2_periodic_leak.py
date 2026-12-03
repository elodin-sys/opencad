"""The hub-leak patch must have the same physical boundary condition across the pitch."""
import numpy as np
import pytest

from opencad.sim import su2
from opencad.sim.su2_leak_faces import keep_paired_faces, periodic_hub_face_pairs


def annular_strip(skew):
    layers, azimuths = 19, 9
    pitch = np.deg2rad(10)
    points = []
    for i in range(layers):
        for j in range(azimuths):
            t = j / (azimuths - 1)
            z = (i + skew * np.sin(2 * np.pi * t)) * 0.001
            points.append([0.1 * np.cos(t * pitch), 0.1 * np.sin(t * pitch), z])
    quads = np.array([[n, n + 1, n + 1 + azimuths, n + azimuths]
                      for i in range(layers - 1) for j in range(azimuths - 1)
                      for n in [i * azimuths + j]])
    a = np.arange(layers) * azimuths
    b = a + azimuths - 1
    images = dict(zip(a, b)) | dict(zip(b, a))
    def side(ids):
        exterior = ids + layers * azimuths
        return np.column_stack([ids[:-1], ids[1:], exterior[1:], exterior[:-1]])
    split = 14 * (azimuths - 1)
    return np.array(points), quads[:split], quads[split:], images, side(a), side(b)


def classes(band, rest, images):
    leak = set(band.ravel())
    wall = set(rest.ravel())
    return [(a,b) for a,b in images.items() if a < b and ((a in leak, a in wall) != (b in leak, b in wall))]


@pytest.mark.parametrize("skew", [0., 0.39])
def test_periodic_inlet_controls_native_faces_and_retains_nominal_area(skew):
    points, still, moving, images, first, second = annular_strip(skew)
    args = (points, still, moving, np.empty(0, dtype=int), 9.9, 0.75, 38., images)
    old, rest, original = su2.periodic_strip(*args)
    band, wall, data = su2.periodic_strip(*args, cyclic_faces=(first, second))
    assert bool(classes(old, rest, images)) == bool(skew)
    assert not classes(band, wall, images)
    flipped, _, _ = su2.periodic_strip(*args, cyclic_faces=(second, first))
    np.testing.assert_array_equal(flipped, band)
    if not skew:
        np.testing.assert_array_equal(band, old)
        np.testing.assert_array_equal(data["fraction"], original["fraction"])
    pts = points[band]
    face_area = np.linalg.norm(np.cross(pts[:, 2] - pts[:, 0], pts[:, 3] - pts[:, 1]), axis=1) / 2
    fractions = np.zeros(len(points))
    fractions[data["nodes"]] = data["fraction"]
    assert 1e6 * np.sum(face_area * fractions[band].mean(axis=1)) == pytest.approx(38., rel=1e-13)
    assert len(band) + len(wall) == len(still)


def test_invalid_seam_faces_refuse_and_connected_face_constraints_propagate():
    _, still, _, images, first, second = annular_strip(0.)
    with pytest.raises(ValueError, match="two stationary"):
        periodic_hub_face_pairs(np.vstack([still, still[0]]), images, first, second)
    with pytest.raises(ValueError, match="unpaired"):
        periodic_hub_face_pairs(still[1:], images, first, second)
    eligibility = np.array([True, False, True])
    keep_paired_faces(eligibility, np.array([[0,1], [2,0]]))
    assert not eligibility.any()

def test_closed_rotating_faces_take_part_in_periodic_pairing():
    points, still, moving, images, first, second = annular_strip(0.)
    args = (np.empty(0, dtype=int), 9.9, 0.75, 38., images)
    original, _, original_data = su2.periodic_strip(points, still, moving, *args, cyclic_faces=(first, second))
    # Far downstream of the inlet, an asymmetric hub split puts a seam face in
    # the other wall group. Its counterpart must stay closed to the inlet.
    remaining, rotating = still[:-1], np.vstack((moving, still[-1:]))
    band, _, data = su2.periodic_strip(points, remaining, rotating, *args, cyclic_faces=(first, second))
    np.testing.assert_array_equal(band, original)
    np.testing.assert_array_equal(data["fraction"], original_data["fraction"])
