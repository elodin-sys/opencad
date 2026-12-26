"""settings.stress_at: surface reads the peak von Mises where it is, on the surface; settings.surface_mesh refines one named boundary.

axjet-v3: the largest integration point lay 0.04 to 0.2 mm under the surface. The turbine wheel's root read 524 MPa of the 557 it carries, 544 allowed."""

import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.sim import calculix

E, NU, RHO = 200e9, 0.3, 7800.0
needs_ccx = pytest.mark.skipif(not calculix.available(), reason="ccx not installed")


def _values(**kv):
    return {k.replace("__", "."): SimpleNamespace(value=v, unit=u) for k, (v, u) in kv.items()}


def _inputs(body):
    return {f"{body}.{k}": SimpleNamespace(value=v, unit=u) for k, v, u in (("density", RHO, "kg/m3"), ("youngsModulus", E, "Pa"), ("poissonRatio", NU, "1"))}


def _geometry(tmp_path, shape, body, pick, roles):
    """Export a shape and label its faces: pick maps a label to a test on the face table's row."""
    from build123d import export_step

    from opencad.assembly.domains import face_table
    from opencad.geomcheck.brep import read_step

    step = tmp_path / f"{body}.step"
    export_step(shape, str(step))
    table = face_table(read_step(step))
    rows = [{"label": lab, "id": r["id"], "centroid": r["centroid"], "area": r["area"]} for lab, test in pick.items() for r in table if test(r)]
    assert {r["label"] for r in rows} == set(pick)

    def work_dir(name):
        (tmp_path / "sim" / name).mkdir(parents=True, exist_ok=True)
        return tmp_path / "sim" / name

    return SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": rows}, work_dir=work_dir, previous_dir=lambda name: tmp_path / "sim.prev" / name,
                           contract=SimpleNamespace(boundaries=[SimpleNamespace(name=n, role=r, body=body) for n, r in roles.items()]))


def _spun_ring(tmp_path, monkeypatch, sectors):
    """Ring a = 10, b = 20, 3 mm thick on a bore free to grow: bore hoop stress (3+v)/4 rho w^2 (b^2 + (1-v)/(3+v) a^2) (Timoshenko and
    Goodier, section 32). Thinner than 2 mm, the adapter would hold every bore node along the axis and add a stress of its own."""
    from build123d import Cylinder

    rpm = 30000.0
    joint = SimpleNamespace(name="spin", rotates=True, drive=SimpleNamespace(speed=rpm, case_value=None))
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (joint, np.zeros(3), np.array([0.0, 0.0, 1.0])))
    geom = _geometry(tmp_path, Cylinder(20, 3) - Cylinder(10, 3), "disc", {"bore": lambda r: r["type"] == "cylinder" and abs(r["radius"] - 10) < 1e-6}, {"bore": "fixed"})
    obs = [SimpleNamespace(id=q, quantity=q, unit="MPa", case=None, location=None) for q in ("max_von_mises", "max_von_mises_away_from_clamp")]

    def sim(**settings):
        return SimpleNamespace(id="ring", physics="structural_static", bodies=["disc"], cases=[], inputs=_inputs("disc"), levels=lambda: [SimpleNamespace(factor=1.0)],
                               settings={"mesh_size_mm": 0.9, "fixed_frame": "cylindrical", "fixed_dofs": [2, 3], **({"cyclic_sectors": sectors} if sectors else {}), **settings})

    a, b, w2 = 10e-3, 20e-3, (rpm * 2 * math.pi / 60) ** 2
    return geom, obs, sim, (3 + NU) / 4 * RHO * w2 * (b * b + (1 - NU) / (3 + NU) * a * a) * 1e-6


@needs_ccx
@pytest.mark.parametrize("sectors", [0, 8])
def test_the_surface_reading_finds_the_bore_stress_of_a_spun_ring_without_a_new_solve(tmp_path, monkeypatch, sectors):
    geom, obs, sim, exact = _spun_ring(tmp_path, monkeypatch, sectors)
    default = calculix.structural_static(sim(), obs, geom, {})
    assert default["status"] == "ok", default
    inside = default["observables"]["max_von_mises"]["value"]
    assert "surface_peak" not in default["runs"][0]["stress"] and any("at integration points" in n for n in default["assumptions"])
    stored = tmp_path / "sim" / "ring" / "level-1" / "result.json"
    before = json.loads(stored.read_text())

    # the setting is not in the deck: the finished level is read again, not meshed or solved again
    solid_deck, run_ccx = calculix._solid_deck, calculix.run_ccx
    monkeypatch.setattr(calculix, "_solid_deck", lambda *a: pytest.fail("a finished level was meshed again"))
    monkeypatch.setattr(calculix, "run_ccx", lambda *a, **k: pytest.fail("a finished level was solved again"))
    r = calculix.structural_static(sim(stress_at="surface"), obs, geom, {})
    assert r["status"] == "ok" and r["runs"][0]["reused"], r
    surface = r["observables"]["max_von_mises"]["value"]
    assert surface == pytest.approx(exact, rel=0.005)
    assert inside < 0.995 * exact  # what the default reading misses here
    assert r["observables"]["max_von_mises_away_from_clamp"]["value"] == surface  # a bore free to grow is no clamp
    assert any("at the surface" in n for n in r["assumptions"]) and not any("at integration points" in n for n in r["assumptions"])

    peak = r["runs"][0]["solves"][0]["stress"]["surface_peak"]
    assert peak["integration_point_von_mises_Pa"] * 1e-6 == pytest.approx(inside, rel=1e-9)
    assert peak["radius_mm"] == pytest.approx(10.0, abs=1e-6) and np.hypot(*peak["position_mm"][:2]) == pytest.approx(10.0, abs=1e-6)
    assert 0.02 < peak["reading_depth_mm"] < 0.3

    # the stored values stay the default reading, so either setting adopts the same file
    after = json.loads(stored.read_text())
    assert after["hash"] == before["hash"] and after["values"] == before["values"]
    assert "surface_peak" in after["run"]["solves"][0]["stress"]
    (stored.parent / "job.dat").unlink()  # the peaks are on record now
    assert calculix.structural_static(sim(stress_at="surface"), obs, geom, {})["observables"]["max_von_mises"]["value"] == surface
    assert calculix.structural_static(sim(), obs, geom, {})["observables"]["max_von_mises"]["value"] == inside

    # neither on record nor on disk: the level is solved again
    stored.write_text(json.dumps(before))
    solved = []
    monkeypatch.setattr(calculix, "_solid_deck", solid_deck)
    monkeypatch.setattr(calculix, "run_ccx", lambda work, deck, **k: solved.append(work.name) or run_ccx(work, deck, **k))
    again = calculix.structural_static(sim(stress_at="surface"), obs, geom, {})
    assert solved == ["level-1"] and not again["runs"][0].get("reused")
    assert again["observables"]["max_von_mises"]["value"] == pytest.approx(exact, rel=0.005)
    assert json.loads(stored.read_text())["values"]["max_von_mises"] == pytest.approx(inside, rel=0.02)


@needs_ccx
def test_a_bar_in_bending_reads_its_outer_fibre_and_leaves_out_the_clamp(tmp_path, monkeypatch):
    """Cantilever 60 x 6 x 4 mm under an even pressure p on its top: outer fibre stress 3 p (L - x)^2 / h^2 at x. The clamp is a stress
    raiser of its own; the nodes of every element that touches it are left out."""
    from build123d import Align, Box

    length, h, p = 60.0, 6.0, 1e5
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (None, None, None))
    geom = _geometry(tmp_path, Box(length, 4, h, align=(Align.MIN, Align.CENTER, Align.CENTER)), "beam",
                     {"root": lambda r: r["type"] == "plane" and abs(r["centroid"][0]) < 1e-6, "top": lambda r: r["type"] == "plane" and abs(r["centroid"][2] - h / 2) < 1e-6},
                     {"root": "fixed", "top": "load"})
    obs = [SimpleNamespace(id=q, quantity=q, unit="Pa", case=None, location=None) for q in ("max_von_mises", "max_von_mises_away_from_clamp")]
    sim = SimpleNamespace(id="beam", physics="structural_static", bodies=["beam"], cases=[], inputs={**_inputs("beam"), **_values(pressure__top=(p, "Pa"))},
                          settings={"mesh_size_mm": 2.0, "stress_at": "surface"}, levels=lambda: [SimpleNamespace(factor=1.0)])
    r = calculix.structural_static(sim, obs, geom, {})
    assert r["status"] == "ok", r
    peaks = r["runs"][0]["solves"][0]["stress"]
    away = peaks["surface_peak_away_from_clamp"]
    x, _, z = away["position_mm"]
    assert abs(z) == pytest.approx(h / 2, abs=1e-6)
    assert away["von_mises_Pa"] == pytest.approx(3 * p * (length - x) ** 2 / h**2, rel=0.03)
    assert away["von_mises_Pa"] > peaks["peak_away_from_clamp"]["von_mises_Pa"]
    assert peaks["surface_peak"]["position_mm"][0] < x  # the root's own peak, kept apart
    assert r["observables"]["max_von_mises_away_from_clamp"]["value"] == away["von_mises_Pa"] < r["observables"]["max_von_mises"]["value"]

    deck = calculix.read_deck(tmp_path / "sim" / "beam" / "level-1" / "job.inp")
    touching = np.isin(deck["elements"], deck["fixed"]).any(axis=1)
    assert len(deck["fixed"]) and away["node"] not in set(deck["ids"][np.unique(deck["elements"][touching])])

    # a load on a boundary that is not there is refused, not left out
    sim.inputs = {**_inputs("beam"), **_values(pressure__side=(p, "Pa"))}
    with pytest.raises(ValueError, match="pressure.side has no matched element faces"):
        calculix.structural_static(sim, obs, geom, {})


@pytest.mark.parametrize("where", ["nodes", "Surface", "", 1, None])
def test_an_unknown_reading_is_refused(monkeypatch, where):
    monkeypatch.setattr(calculix, "available", lambda: True)
    sim = SimpleNamespace(id="x", physics="structural_static", bodies=["b"], cases=[], inputs={}, settings={"stress_at": where}, levels=lambda: [SimpleNamespace(factor=1.0)])
    r = calculix.run(sim, [], SimpleNamespace(), {})
    assert r["status"] == "failed" and "stress_at must be one of integration_points, surface" in r["error"]


def _write(work, nodes_mm, el, stress, cyclic=None):
    """A deck and .dat as the adapter and ccx write them; stress(points in mm) -> six components."""
    work.mkdir(parents=True, exist_ok=True)
    kind = "C3D10" if el.shape[1] == 10 else "C3D4"
    lines = ["*HEADING", "test", "*NODE, NSET=NALL"] + [f"{i + 1},{x:.9e},{y:.9e},{z:.9e}" for i, (x, y, z) in enumerate(nodes_mm * 1e-3)]
    lines += [f"*ELEMENT, TYPE={kind}, ELSET=EB"] + [f"{k + 1}," + ",".join(str(n + 1) for n in row) for k, row in enumerate(el)]
    lines += ["*NSET, NSET=NFIXED", "1"]
    if cyclic:
        lines += [f"*CYCLIC SYMMETRY MODEL, N={cyclic}, NGRAPH=1, TIE=CYC", "0.,0.,0.,0.,0.,1."]
    (work / "job.inp").write_text("\n".join([*lines, "*STEP", "*END STEP"]) + "\n")
    rows = [f"{k + 1:10d}{q + 1:4d} " + " ".join(f"{v:.9E}" for v in s) for k, points in enumerate(stress) for q, s in enumerate(points)]
    (work / "job.dat").write_text("\n displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n         1 0. 0. 0.\n"
                                  "\n stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EB and time  0.1000000E+01\n\n" + "\n".join(rows) + "\n")


def _tets(points, order=2):
    """Delaunay tets of a point cloud, straight tet10 in CalculiX order (or tet4)."""
    from scipy.spatial import Delaunay

    from opencad.sim.mesh import TET10_EDGES

    el = Delaunay(points).simplices
    p = points[el]
    vol = np.linalg.det(np.stack([p[:, 1] - p[:, 0], p[:, 2] - p[:, 0], p[:, 3] - p[:, 0]], axis=1))
    el = el[np.abs(vol) > 1e-9]
    if order == 1:
        return points, el
    nodes, mids = list(points), {}
    out = np.zeros((len(el), 10), int)
    out[:, :4] = el
    for k, row in enumerate(el):
        for a, b, m in TET10_EDGES:
            key = tuple(sorted((int(row[a]), int(row[b]))))
            if key not in mids:
                mids[key] = len(nodes)
                nodes.append((points[key[0]] + points[key[1]]) / 2)
            out[k, m] = mids[key]
    return np.array(nodes), out


def test_a_linear_stress_field_comes_out_exact_at_the_nodes(tmp_path):
    rng = np.random.default_rng(1)
    corners = np.array([[x, y, z] for x in (0.0, 4) for y in (0.0, 3) for z in (0.0, 2)])
    nodes, el = _tets(np.vstack([corners, rng.uniform([0.5, 0.5, 0.5], [3.5, 2.5, 1.5], (20, 3))]))
    a, b = rng.uniform(-1e8, 1e8, 6), rng.uniform(-1e8, 1e8, (3, 6))
    lam = calculix._point_weights(4)
    _write(tmp_path, nodes, el, a + np.einsum("qk,mkc->mqc", lam, nodes[el[:, :4]]) @ b)
    deck = calculix.read_deck(tmp_path / "job.inp")
    rows, s = calculix.node_stress(deck, calculix.stress_table(tmp_path / "job.dat", deck["elem_ids"], 4))
    assert sorted(rows) == list(range(28))  # the corner nodes; a mid-edge node cannot exceed them
    assert np.allclose(s, a + nodes[rows] @ b, rtol=0, atol=1e2)
    peak = calculix.surface_peaks(tmp_path, True, None, None)
    assert peak["surface_peak"]["von_mises_Pa"] == pytest.approx(max(calculix.von_mises(q) for q in a + nodes[:28] @ b), rel=1e-6)
    assert 0 < peak["surface_peak"]["reading_depth_mm"] < 2 and "radius_mm" not in peak["surface_peak"]

    # one integration point per element: constant stress, averaged at the nodes
    nodes, el = _tets(corners, order=1)
    _write(tmp_path / "linear", nodes, el, np.arange(len(el))[:, None, None] * 1e6 * np.ones(6))
    deck = calculix.read_deck(tmp_path / "linear" / "job.inp")
    rows, s = calculix.node_stress(deck, calculix.stress_table(tmp_path / "linear" / "job.dat", deck["elem_ids"], 1))
    for n, v in zip(rows, s):
        assert v[0] == pytest.approx(1e6 * np.flatnonzero((el == n).any(axis=1)).mean())


def test_a_node_on_a_cyclic_cut_is_averaged_over_both_sectors(tmp_path):
    """A quarter ring of tets with an arbitrary stress per element, against the whole ring put together from four turned copies."""
    from opencad.sim.sector import rotation

    ring = np.array([[r * math.cos(t), r * math.sin(t), z] for t in np.radians([0, 30, 60, 90]) for r in (5.0, 8.0) for z in (0.0, 2.0)])
    nodes, el = _tets(ring, order=1)
    inner = np.hypot(*nodes[el].mean(axis=1)[:, :2].T) > 4.7  # Delaunay fills the hollow of the ring too
    el = el[inner]
    s = np.random.default_rng(2).uniform(-1e8, 1e8, (len(el), 1, 6))
    _write(tmp_path, nodes, el, s, cyclic=4)
    deck = calculix.read_deck(tmp_path / "job.inp")
    rows, got = calculix.node_stress(deck, s)

    full, pick = [[0, 3, 4], [3, 1, 5], [4, 5, 2]], ([0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2])
    total, count = np.zeros((len(nodes), 3, 3)), np.zeros(len(nodes))
    for k in range(4):
        r = rotation(np.zeros(3), np.array([0, 0, 1.0]), k * math.pi / 2)[:3, :3]
        for e, row in enumerate(el):
            for p in nodes[row] @ r.T:
                hit = np.linalg.norm(nodes - p, axis=1) < 1e-6
                total[hit] += r @ s[e, 0][full] @ r.T
                count[hit] += 1
    want = (total / count[:, None, None])[:, pick[0], pick[1]]
    assert np.allclose(got, want[rows], rtol=0, atol=1.0)
    free = calculix._free_faces(deck)
    on_cut = np.isclose(nodes[free][..., 1], 0).all(axis=1) | np.isclose(nodes[free][..., 0], 0).all(axis=1)
    assert len(free) and not on_cut.any()  # a cut face is no surface: the depth is not measured to it


def test_a_dat_that_does_not_match_its_deck_is_refused(tmp_path):
    corners = np.array([[x, y, z] for x in (0.0, 1) for y in (0.0, 1) for z in (0.0, 1)])
    nodes, el = _tets(corners, order=1)
    _write(tmp_path, nodes, el, np.ones((len(el), 1, 6)))
    text = (tmp_path / "job.dat").read_text().rstrip("\n").splitlines()
    (tmp_path / "job.dat").write_text("\n".join(text[:-1]) + "\n")
    with pytest.raises(RuntimeError, match="does not hold a stress for every element"):
        calculix.surface_peaks(tmp_path, True, None, None)


@needs_ccx
def test_thermal_static_reads_the_surface_too(tmp_path, monkeypatch):
    """A bar 20 x 2 x 2 mm between two walls, 100 K warmer: E alpha dT along its middle (Poisson's ratio 0); the peak is at its held ends."""
    from build123d import Align, Box

    monkeypatch.setattr(calculix, "_spin", lambda g, b: (None, None, None))
    ends = {"cold": lambda r: r["type"] == "plane" and abs(r["centroid"][0]) < 1e-6, "hot": lambda r: r["type"] == "plane" and abs(r["centroid"][0] - 20) < 1e-6}
    geom = _geometry(tmp_path, Box(20, 2, 2, align=(Align.MIN, Align.CENTER, Align.CENTER)), "bar", ends, {"cold": "fixed", "hot": "fixed"})
    inputs = _inputs("bar") | _values(bar__conductivity=(10.0, "W/mK"), bar__thermalExpansion=(12e-6, "1/K"), bar__referenceTemperature=(300.0, "K"),
                                      temperature__cold=(400.0, "K"), temperature__hot=(400.0, "K"))
    inputs["bar.poissonRatio"].value = 0.0
    obs = [SimpleNamespace(id="s", quantity="max_von_mises", unit="Pa", case=None, body="bar", location=None)]
    out = {}
    for where in ("integration_points", "surface"):
        sim = SimpleNamespace(id=where, physics="structural_static", bodies=["bar"], cases=[], inputs=inputs, levels=lambda: [SimpleNamespace(factor=1.0)],
                              settings={"thermal_static": True, "mesh_size_mm": 1.0, "stress_at": where})
        r = calculix.structural_static(sim, obs, geom, {})
        assert r["status"] == "ok", r
        work = tmp_path / "sim" / where / "level-1" / "static"
        inside = max(calculix.von_mises(s) for block in calculix.parse_stresses(work / "job.dat").values() for s in block.values())
        out[where] = r["observables"]["s"]["value"], inside, r["runs"][0].get("stress"), any("at the surface" in n for n in r["assumptions"])
    value, inside, record, noted = out["integration_points"]
    assert value == pytest.approx(inside, rel=1e-9) and record is None and not noted
    value, inside, record, noted = out["surface"]
    assert record["integration_point_von_mises_Pa"] == pytest.approx(inside, rel=1e-9) and noted
    assert value == record["surface_peak"]["von_mises_Pa"] > inside and record["surface_peak"]["reading_depth_mm"] > 0
    deck = calculix.read_deck(work / "job.inp")
    rows, s = calculix.node_stress(deck, calculix.stress_table(work / "job.dat", deck["elem_ids"], 4))
    middle = np.abs(deck["nodes"][rows, 0] - 10) < 3
    assert np.allclose(s[middle, 0], -E * 12e-6 * 100, rtol=1e-3) and np.allclose(s[middle, 1:], 0, atol=1e-3 * E * 12e-6 * 100)


@pytest.mark.parametrize("sectors", [0, 6])
def test_surface_mesh_refines_one_named_boundary_with_the_ladder(tmp_path, monkeypatch, sectors):
    from build123d import Cylinder

    joint = SimpleNamespace(name="spin", rotates=True, drive=None)
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (joint, np.zeros(3), np.array([0.0, 0.0, 1.0])))
    geom = _geometry(tmp_path, Cylinder(20, 6) - Cylinder(8, 6), "disc", {"bore": lambda r: r["type"] == "cylinder" and abs(r["radius"] - 8) < 1e-6,
                                                                          "rim": lambda r: r["type"] == "cylinder" and abs(r["radius"] - 20) < 1e-6}, {"bore": "fixed", "rim": "other"})

    def edges(size, **settings):
        sim = SimpleNamespace(id="m", physics="structural_static", inputs=_inputs("disc"), settings={"mesh_size_mm": 2.0, **({"cyclic_sectors": sectors} if sectors else {}), **settings})
        mesh, *_ = calculix._solid_deck(sim, geom, "disc", size, tmp_path / f"deck-{size}-{len(settings)}")
        p = mesh.nodes[np.isin(mesh.ids, mesh.elements["disc"][:, :4])]
        tets = mesh.coords(mesh.elements["disc"][:, :4])
        side = np.linalg.norm(tets[:, [0, 0, 0, 1, 1, 2]] - tets[:, [1, 2, 3, 2, 3, 3]], axis=2)
        r = np.hypot(tets[..., 0], tets[..., 1])
        found = []
        for radius in (20.0, 8.0):
            on = (np.abs(r - radius) < 1e-6)[:, [0, 0, 0, 1, 1, 2]] & (np.abs(r - radius) < 1e-6)[:, [1, 2, 3, 2, 3, 3]]
            found.append(float(np.median(side[on])))
        return len(p), *found

    n0, rim0, bore0 = edges(2.0)
    n1, rim1, bore1 = edges(2.0, surface_mesh={"rim": {"size_mm": 0.5}})
    n2, rim2, _ = edges(1.4, surface_mesh={"rim": {"size_mm": 0.5}})
    assert rim1 == pytest.approx(0.5, rel=0.25) and rim2 == pytest.approx(0.35, rel=0.25)  # the ladder refines it like the rest
    assert rim0 > 1.3 and bore1 == pytest.approx(bore0, rel=0.35) and n2 > n1 > 2 * n0
    for bad, message in (({"hub": {"size_mm": 0.5}}, "names hub"), ({"rim": {"size_mm": 0}}, "positive element size"), ({"rim": 0.5}, "takes size_mm"), ({"rim": {"size": 0.5}}, "takes size_mm")):
        with pytest.raises(ValueError, match=message):
            edges(2.0, surface_mesh=bad)


def test_the_schema_takes_both_settings():
    from opencad.schemas import Simulation

    s = Simulation.model_validate({"id": "s", "solver": "calculix", "physics": "structural_static", "settings": {"stress_at": "surface", "surface_mesh": {"hub": {"size_mm": 0.3}}}})
    assert s.settings == {"stress_at": "surface", "surface_mesh": {"hub": {"size_mm": 0.3}}}
