"""WS2: an OpenGrid blade-row machine turning about any axis. machine_axis keeps +z through the origin exactly; any other
axis is read in OpenGrid's frame (Placement, CanonicalGeometry), meshed there and placed back (place_mesh) before anything
checks the mesh. The rotated twin moves BabyJet (local evidence; skipped without it) onto +y through (-400, 0, 1515) mm."""

import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from opencad.paths import REPO_ROOT
from opencad.sim import openfoam, su2

TWIN_R = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])  # +z -> +y, +y -> -z
TWIN_T = np.array([-400.0, 0.0, 1515.0])


def axis_of(o, ax):
    sim = NS(id="sim", settings={})
    geom = NS(joint_of=lambda body: NS(name="spin"), joint_axis=lambda name: (np.asarray(o, float), np.asarray(ax, float)))
    return openfoam.machine_axis(sim, geom, "rotor")


def test_machine_axis_snaps_z_and_puts_any_other_origin_where_p_dot_axis_is_zero():
    for o, ax in (((0, 0, 0), (0, 0, 1)), ((1e-10, 0, 37.0), (0, 0, 2.0)), ((0, 0, 0), (1e-13, 0, 1))):
        o_, ax_ = axis_of(o, ax)
        assert o_.tolist() == [0.0, 0.0, 0.0] and ax_.tolist() == [0.0, 0.0, 1.0]
        assert openfoam.machine_placement((o_, ax_)) is None
    o_, ax_ = axis_of((-400.0, -363.5, 1515.0), (0.0, 2.0, 0.0))
    assert o_.tolist() == [-400.0, 0.0, 1515.0] and ax_.tolist() == [0.0, 1.0, 0.0]
    p = openfoam.machine_placement((o_, ax_))
    assert p.rotation.tolist() == [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]]  # e1 x, as opengrid.intake._frame
    q = np.array([[-400.0, -470.0, 1515.0 + 124.0], [-150.0, -150.0, 1515.0]])
    assert p.canonical(q).tolist() == [[0.0, -124.0, -470.0], [250.0, 0.0, -150.0]]  # z is p . axis
    assert np.array_equal(p.assembly(p.canonical(q)), q)


def general():
    ax = np.array([1.0, 2.0, 2.0]) / 3.0
    return openfoam.Placement(np.array([12.5, -40.0, 7.0]) - (np.array([12.5, -40.0, 7.0]) @ ax) * ax, ax)


def test_a_general_placement_is_rigid_and_matches_intake_frame():
    from opengrid.intake import _frame

    p = general()
    assert np.abs(p.rotation @ p.rotation.T - np.eye(3)).max() < 1e-15 and np.linalg.det(p.rotation) == pytest.approx(1.0)
    ax = p.rotation[2]
    u = np.cross(ax, [0.0, 0.0, 1.0])
    u /= np.linalg.norm(u)
    frame = _frame({"origin": p.origin, "axis": ax, "u": u, "v": np.cross(ax, u)})
    assert np.abs(np.array([frame["e1"], frame["e2"], frame["axis"]]) - p.rotation).max() < 1e-15
    rng = np.random.default_rng(1)
    pts = rng.normal(size=(50, 3)) * 100
    assert np.abs(p.assembly(p.canonical(pts)) - pts).max() < 1e-12
    assert np.abs(p.canonical(pts)[:, 2] - pts @ ax).max() < 1e-12  # the axial coordinate is p . axis


BOUNDARY = """FoamFile
{{
    version 2.0;
    format ascii;
    arch "LSB;label=32;scalar=64";
    class polyBoundaryMesh;
    location "constant/polyMesh";
    object boundary;
}}

2
(
    periodic1
    {{
        type cyclic;
        neighbourPatch periodic2;
        transform rotational;
        rotationAxis (0.00000000000000000e0 0.00000000000000000e0 1.00000000000000000e0);
        rotationCentre (0.00000000000000000e0 0.00000000000000000e0 0.00000000000000000e0);
        matchTolerance 9.99999999999999955e-7;
        nFaces {n};
        startFace 0;
    }}
    periodic2
    {{
        type cyclic;
        neighbourPatch periodic1;
        transform rotational;
        rotationAxis (0.00000000000000000e0 0.00000000000000000e0 1.00000000000000000e0);
        rotationCentre (0.00000000000000000e0 0.00000000000000000e0 0.00000000000000000e0);
        matchTolerance 9.99999999999999955e-7;
        nFaces {n};
        startFace {n};
    }}
)
"""


def read_points(path):
    text = path.read_bytes()
    body = text.split(b"\n(\n", 1)[1].rsplit(b")\n", 1)[0]
    return np.fromstring(body.translate(None, b"()"), sep=" ").reshape(-1, 3)


def vector(text, key, patch):
    block = text.split(f"    {patch}\n", 1)[1]
    return np.array([float(x) for x in block.split(f"{key} (", 1)[1].split(")", 1)[0].split()])


def test_place_mesh_keeps_a_rotational_cyclic_pair_matched_under_a_general_rotation(tmp_path):
    """Points of a pair turned 40 deg about +z (metres), placed by a general (non-permutation) rotation: each image is the
    placed partner turned about the placed rotationAxis / rotationCentre, well inside OpenFOAM's matchTolerance 1e-6 of the
    face size."""
    rng = np.random.default_rng(7)
    n = 200
    side = np.column_stack([rng.uniform(0.12, 0.25, n), np.zeros(n), rng.uniform(-0.47, -0.15, n)])
    angle = 2 * math.pi / 9
    turn = np.array([[math.cos(angle), -math.sin(angle), 0.0], [math.sin(angle), math.cos(angle), 0.0], [0.0, 0.0, 1.0]])
    points = np.vstack([side, side @ turn.T])
    poly = tmp_path / "constant" / "polyMesh"
    poly.mkdir(parents=True)
    header = 'FoamFile\n{\n    version 2.0;\n    format ascii;\n    arch "LSB;label=32;scalar=64";\n    class vectorField;\n'
    (poly / "points").write_bytes(header.encode() + b'    location "constant/polyMesh";\n    object points;\n}\n\n'
                                  + f"{len(points)}\n(\n".encode() + openfoam._foam_vectors(points) + b")\n")
    (poly / "boundary").write_text(BOUNDARY.format(n=n))
    faces = b"faces unchanged"
    (poly / "faces").write_bytes(faces)
    p = general()
    assert np.array_equal(read_points(poly / "points"), points)  # %.17e round-trips
    record = openfoam.place_mesh(poly, p, chunk=37)
    assert record == p.record() and (poly / "faces").read_bytes() == faces
    placed = read_points(poly / "points")
    assert np.abs(placed - p.assembly(points, openfoam.MM)).max() < 1e-15
    text = (poly / "boundary").read_text()
    assert "matchTolerance 9.99999999999999955e-7;" in text and text.count("rotationAxis") == 2
    axis, centre = vector(text, "rotationAxis", "periodic1"), vector(text, "rotationCentre", "periodic2")
    assert np.abs(axis - p.rotation[2]).max() < 1e-15 and np.abs(centre - p.origin * openfoam.MM).max() < 1e-15
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    about = np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * k @ k
    images = (placed[:n] - centre) @ about.T + centre
    assert np.abs(images - placed[n:]).max() < 1e-6 * 1e-3  # 1e-6 of a 1 mm face, with orders of magnitude to spare


class Moved:
    """A geometry moved rigidly by TWIN_R, TWIN_T (mm), its joint axes with it: under a location, or with `copy` as a
    transformed copy of every surface (rounding-level different geometry, so BRepMesh triangulates it differently)."""

    def __init__(self, geom, copy=False):
        self.geom, self._shapes, self.copy = geom, {}, copy

    def __getattr__(self, name):
        return getattr(self.geom, name)

    def shape(self, body):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Trsf

        if body not in self._shapes:
            t = gp_Trsf()
            t.SetValues(*TWIN_R[0], TWIN_T[0], *TWIN_R[1], TWIN_T[1], *TWIN_R[2], TWIN_T[2])
            self._shapes[body] = BRepBuilderAPI_Transform(self.geom.shape(body), t, self.copy).Shape()
        return self._shapes[body]

    def joint_axis(self, joint):
        o, a = self.geom.joint_axis(joint)
        return TWIN_R @ np.asarray(o, float) + TWIN_T, TWIN_R @ np.asarray(a, float)


def babyjet(case="babyjet", sim_id="annulus-sst"):
    pytest.importorskip("OCP")
    from opencad.assembly import AsmCtx
    from opencad.assembly.simulate import Geometry

    if not (REPO_ROOT / "results" / "build123d" / case / "export" / "bodies").is_dir():
        pytest.skip(f"no placed bodies of {case} (local evidence)")
    geom = Geometry(AsmCtx.load(case, backend="build123d"))
    return geom, next(s for s in geom.contract.simulations if s.id == sim_id)


def bare(spec):
    return json.dumps({k: v for k, v in spec.items() if k not in ("provenance", "semantic_sha256")}, sort_keys=True)


@pytest.mark.parametrize("case, sim_id", [("babyjet", "annulus-sst"), ("babyjet-t1", "annulus-mrf")])
def test_rotated_twin_has_the_original_canonical_rows_and_key(case, sim_id, monkeypatch):
    geom, sim = babyjet(case, sim_id)
    rotor = sim.settings.get("rotor") or "rotor"
    twin = Moved(geom)
    axis = openfoam.machine_axis(sim, twin, rotor)
    assert axis[0].tolist() == TWIN_T.tolist() and axis[1].tolist() == [0.0, 1.0, 0.0]
    placement = openfoam.machine_placement(axis)
    assert np.array_equal(placement.rotation @ TWIN_R, np.eye(3))  # the canonical frame is the original's, exactly
    a, b = openfoam.machine_rows(sim, geom, rotor), openfoam.machine_rows(sim, twin, rotor)
    for x, y in zip(a, b, strict=True):
        assert bare(x["spec"]) == bare(y["spec"]), x["id"]
        assert {k: v for k, v in x.items() if k not in ("spec", "intake_record_sha256")} == \
            {k: v for k, v in y.items() if k not in ("spec", "intake_record_sha256")}
        if x["template"] == "geometry":  # the intake record's extraction holds the placement it read through
            assert x["intake_record_sha256"] != y["intake_record_sha256"]
        else:
            assert "Read in OpenGrid's frame" in y["spec"]["provenance"]["authority"]
            assert "Read in OpenGrid's frame" not in x["spec"]["provenance"]["authority"]
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "0.1.0", "sha256": "1" * 64})
    spec, moved = openfoam.machine_spec(sim, geom, a, 1.0), openfoam.machine_spec(sim, twin, b, 1.0)
    key = openfoam.opengrid_key(spec, a)
    assert key == openfoam.opengrid_key(spec, a, None) == openfoam.opengrid_key(moved, b)  # geometry alike, sources apart
    assert openfoam.opengrid_key(moved, b, placement) != key  # the placed mesh is not the original's



def section_points(spec):
    return [np.array([[p["x"], p["y"], p["z"]] for p in s["points_m"]]) for s in spec["blade"]["sections"]]


def test_brep_section_cuts_make_a_copy_transformed_twin_s_rotor_row_the_original_s(monkeypatch):
    """K6: a transformed copy of BabyJet-T1 (copy=True) triangulates differently at rounding level. The default tessellation
    cuts then move the sealed rotor sections by tens of micrometres at the leading edge (the intake's LE vertex moves with
    the tessellation); settings.section_cuts: brep cuts the B-rep, and the twin's sealed sections match within 1 um."""
    geom, sim = babyjet("babyjet-t1", "annulus-mrf")
    rotor = sim.settings.get("rotor") or "rotor"
    body = "turbine_rotor"
    stations = [float(z) for z in sim.settings["stations_mm"]]
    k = openfoam._row_names(sim.settings["blade_rows"]).index(body)
    hub, shroud = openfoam._polyline(sim, "hub_mm"), openfoam._polyline(sim, "shroud_mm")
    import opengrid.intake

    records, intake = [], opengrid.intake.row_spec_from_geometry

    def kept(*args, **kwargs):
        out = intake(*args, **kwargs)
        records.append(out.record)
        return out

    monkeypatch.setattr(opengrid.intake, "row_spec_from_geometry", kept)
    twin = Moved(geom, copy=True)
    read = openfoam.CanonicalGeometry(twin, openfoam.machine_placement(openfoam.machine_axis(sim, twin, rotor)))

    def row(g, settings):
        s = NS(**{**vars(sim), "settings": {**sim.settings, **settings}})
        return openfoam.geometry_row(s, g, body, (stations[k], stations[k + 1]), hub, shroud, True)[0]

    def worst(a, b):
        return max(float(np.abs(p - q).max()) for p, q in zip(section_points(a), section_points(b), strict=True))

    assert worst(row(geom, {}), row(read, {})) > 5e-6  # the default cuts: well above 5 um
    a, b = row(geom, {"section_cuts": "brep"}), row(read, {"section_cuts": "brep"})
    assert worst(a, b) < 1e-6
    assert "section_cuts" not in records[0]["extraction"]  # the default records nothing new
    assert records[2]["extraction"]["section_cuts"] == "brep"
    assert records[2]["extraction"]["section_spacing_mm"] == pytest.approx(10 * records[2]["extraction"]["deflection_mm"])


BJ_HUB = [-60.0, 20.0, 25.0, 20.0, 35.0, 22.0, 60.0, 22.0, 80.0, 18.0, 120.0, 18.0]


def test_probes_outside_the_annulus_about_the_rotated_axis():
    sim = NS(id="sim", settings={"hub_mm": BJ_HUB, "shroud_mm": [-60.0, 53.0, 120.0, 53.0]})
    inside, beyond = [52.0, 0.0, -30.0], [0.0, 54.0, 100.0]
    assert openfoam.outside_annulus(sim, [inside, beyond]) == [beyond]
    moved = [(TWIN_R @ np.array(p) + TWIN_T).tolist() for p in (inside, beyond)]
    axis = (TWIN_T, np.array([0.0, 1.0, 0.0]))
    assert openfoam.outside_annulus(sim, moved, axis) == [[round(v, 6) for v in moved[1]]]
    assert len(openfoam.outside_annulus(sim, moved)) == 2  # read about +z they are nowhere near the annulus


def test_a_placed_machine_mesh_is_moved_before_it_is_hashed_or_committed(tmp_path, monkeypatch):
    """The OpenGrid record still holds the canonical files it wrote; the provenance and every check downstream see the
    placed mesh; the identity placement writes exactly today's case."""
    from test_sim_openfoam_opengrid import HUB_PTS, SHROUD_PTS, fake_opengrid, rows, simulation

    canonical = np.array([[0.02, 0.0, -0.06], [0.0, 0.05, 0.03], [-0.021, -0.001, 0.08]])

    def with_points(monkeypatch):
        calls = fake_opengrid(monkeypatch)
        import sys

        mesh_machine = sys.modules["opengrid"].mesh_machine

        def meshed(text, base, output, factor=None):
            record = json.loads(mesh_machine(text, base, output, factor))
            poly = Path(output) / "constant" / "polyMesh"
            body = b"FoamFile { object points; }\n\n3\n(\n" + openfoam._foam_vectors(canonical) + b")\n"
            (poly / "points").write_bytes(body)
            record["writes"]["files"]["points"] = hashlib.sha256(body).hexdigest()
            return json.dumps(record)

        monkeypatch.setattr(sys.modules["opengrid"], "mesh_machine", meshed)
        return calls

    spec = openfoam.machine_spec(simulation(), NS(contract=NS(name="jet")), rows(), 1.0)
    with_points(monkeypatch)
    plain = openfoam.write_opengrid_mesh(tmp_path / "a", spec, rows(), "k" * 64)
    assert "placement" not in plain and np.array_equal(read_points(tmp_path / "a/constant/polyMesh/points"), canonical)
    p = openfoam.machine_placement((TWIN_T, np.array([0.0, 1.0, 0.0])))
    with_points(monkeypatch)
    record = openfoam.write_opengrid_mesh(tmp_path / "b", spec, rows(), "k" * 64, p)
    assert record["placement"] == p.record() and openfoam.mesh_ready(tmp_path / "b", "k" * 64)
    placed = read_points(tmp_path / "b/constant/polyMesh/points")
    assert np.abs(placed - (canonical @ TWIN_R.T @ TWIN_R @ p.rotation + TWIN_T * 1e-3)).max() < 1e-12
    assert np.abs(placed - (canonical @ TWIN_R.T + TWIN_T * 1e-3)).max() < 1e-12  # T^-1 of the canonical mesh: the twin's
    provenance = json.loads((tmp_path / "b/provenance.json").read_text())
    for path in (tmp_path / "b/constant/polyMesh").iterdir():
        assert provenance["files"][f"constant/polyMesh/{path.name}"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert json.loads((tmp_path / "b/machine.json").read_text())["placement"] == p.record()
    layout = openfoam.opengrid_layout(tmp_path / "b", rows(), record, HUB_PTS, SHROUD_PTS, (p.origin, p.rotation[2]))
    _, plane_in, plane_out, _ = layout["row_bands"][0]
    assert plane_in == pytest.approx([-0.4, -0.0595, 1.515]) and plane_out == pytest.approx([-0.4, 0.0295, 1.515])
