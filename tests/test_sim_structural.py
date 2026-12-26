"""CalculiX structural_static and modal decks on a 100 x 10 x 10 mm steel cantilever against beam theory: the fixed root face
holds every node of its quadratic tetrahedra."""

import json
import math
import re
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.sim import calculix

E, NU, RHO, L, B = 200e9, 0.3, 7800.0, 0.1, 0.01


@pytest.mark.skipif(not calculix.available(), reason="ccx not installed")
def test_a_fixed_face_holds_its_mid_edge_nodes_and_the_cantilever_matches_beam_theory(tmp_path):
    from build123d import Align, Box, export_step

    step = tmp_path / "beam.step"
    export_step(Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER)), str(step))
    root = {"label": "root", "id": 1, "centroid": [0.0, 0.0, 0.0], "area": 100.0}
    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": [root]},
                           contract=SimpleNamespace(boundaries=[SimpleNamespace(name="root", role="fixed", body="beam")]))
    sim = SimpleNamespace(inputs={f"beam.{k}": SimpleNamespace(value=v) for k, v in (("density", RHO), ("youngsModulus", E), ("poissonRatio", NU))},
                          settings={})
    mesh, deck, fixed, _ = calculix._solid_deck(sim, geom, "beam", 2.5, tmp_path / "beam")
    assert set(fixed) == set(mesh.ids[np.abs(mesh.nodes[:, 0]) < 1e-6])

    w = 44000 * 2 * math.pi / 60
    spin = ["*STEP", "*STATIC", "*DLOAD", f"{calculix._set('beam')},CENTRIF,{w * w:.9e},0,0,0,0,0,1", "*NODE PRINT, NSET=NALL", "U", "*END STEP"]
    assert calculix.run_ccx(tmp_path / "spin", deck + spin)["ok"]
    u = next(iter(calculix.parse_dat(tmp_path / "spin" / "job.dat", "displacements").values()))
    assert max(v[0] for v in u.values()) == pytest.approx(RHO * w * w * L ** 3 / (3 * E), rel=0.01)  # uniform bar spun about its root

    assert calculix.run_ccx(tmp_path / "modes", deck + ["*STEP", "*FREQUENCY", "2", "*END STEP"])["ok"]
    f1 = calculix.parse_frequencies(tmp_path / "modes" / "job.dat")[0]
    assert f1 == pytest.approx(1.875104 ** 2 / (2 * math.pi) * math.sqrt(E * B ** 2 / (12 * RHO * L ** 4)), rel=0.01)  # Euler-Bernoulli


@pytest.mark.skipif(not calculix.available(), reason="ccx not installed")
def test_a_cyclic_sector_matches_the_whole_wheel(tmp_path, monkeypatch):
    """Six radial blades on a disc clamped at its bore, spun about z: one sector with *CYCLIC SYMMETRY MODEL gives the whole wheel's
    largest displacement, tip radial growth and first natural frequency."""
    from build123d import Box, Cylinder, Pos, Rot, export_step

    from opencad.assembly.domains import face_table
    from opencad.geomcheck.brep import read_step

    wheel = Cylinder(20, 4) - Cylinder(5, 4)
    for k in range(6):
        wheel += Rot(0, 0, 60 * k + 30) * Pos(27, 0, 0) * Box(16, 2, 4)
    step = tmp_path / "wheel.step"
    export_step(wheel, str(step))
    bore = next(r for r in face_table(read_step(step)) if r["type"] == "cylinder" and abs(r["radius"] - 5.0) < 1e-6)
    rows = [{"label": "bore", "id": bore["id"], "centroid": bore["centroid"], "area": bore["area"]}]
    joint = SimpleNamespace(name="spin", rotates=True, drive=SimpleNamespace(speed=30000.0, case_value=None))
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (joint, np.zeros(3), np.array([0.0, 0.0, 1.0])))
    def work_dir(name):
        (tmp_path / "sim" / name).mkdir(parents=True, exist_ok=True)
        return tmp_path / "sim" / name

    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": rows}, work_dir=work_dir,
                           previous_dir=lambda name: tmp_path / "sim.prev" / name,
                           contract=SimpleNamespace(boundaries=[SimpleNamespace(name="bore", role="fixed", body="wheel")]))
    inputs = {f"wheel.{k}": SimpleNamespace(value=v) for k, v in (("density", RHO), ("youngsModulus", E), ("poissonRatio", NU))}
    obs = [SimpleNamespace(id=q, quantity=q, unit=u, case=None, location=None)
           for q, u in (("max_displacement", "mm"), ("tip_radial_displacement", "mm"), ("natural_frequency_1", "Hz"))]
    out = {}
    for tag, settings in (("full", {}), ("sector", {"cyclic_sectors": 6})):
        values = {}
        for physics, fn in (("structural_static", calculix.structural_static), ("modal", calculix.modal)):
            sim = SimpleNamespace(id=f"{tag}-{physics}", physics=physics, bodies=["wheel"], cases=[], inputs=inputs,
                                  settings={"mesh_size_mm": 1.5, "modes": 3, **settings}, levels=lambda: [SimpleNamespace(factor=1.0)])
            r = fn(sim, obs, geom, {})
            assert r["status"] == "ok", r
            values.update({k: v["value"] for k, v in r["observables"].items() if v.get("value") is not None})
            if settings:
                assert r["runs"][0]["cyclic"]["node_mismatch_mm"] < 1e-6
        out[tag] = values
    for q in ("max_displacement", "tip_radial_displacement", "natural_frequency_1"):
        assert out["sector"][q] == pytest.approx(out["full"][q], rel=0.01), q

    # a restart sets sim/ aside; a level whose inputs are unchanged is adopted, not meshed and solved again
    (tmp_path / "sim").rename(tmp_path / "sim.prev")
    monkeypatch.setattr(calculix, "_solid_deck", lambda *a: pytest.fail("a finished level was recomputed"))
    sim = SimpleNamespace(id="sector-modal", physics="modal", bodies=["wheel"], cases=[], inputs=inputs,
                          settings={"mesh_size_mm": 1.5, "modes": 3, "cyclic_sectors": 6}, levels=lambda: [SimpleNamespace(factor=1.0)])
    r = calculix.modal(sim, obs, geom, {})
    assert r["runs"][0]["reused"] and r["observables"]["natural_frequency_1"]["value"] == out["sector"]["natural_frequency_1"]


@pytest.fixture
def cyclic_modal_ladder(tmp_path, monkeypatch):
    """Exercise the real deck selection, .dat parser, result persistence and reuse without meshing or ccx."""
    step = tmp_path / "wheel.step"
    step.write_text("unchanged geometry")

    def work_dir(name):
        work = tmp_path / "sim" / name
        work.mkdir(parents=True, exist_ok=True)
        return work

    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": []}, work_dir=work_dir,
                           previous_dir=lambda name: tmp_path / "sim.prev" / name, contract=SimpleNamespace(boundaries=[]))
    sim = SimpleNamespace(id="modal", physics="modal", bodies=["wheel"], cases=[], inputs={},
                          settings={"cyclic_sectors": 29, "modes": 2},
                          levels=lambda: [SimpleNamespace(factor=f) for f in (1.4, 1.0, 0.7)])
    obs = [SimpleNamespace(id="f1", quantity="natural_frequency_1", unit="Hz", case=None, location=None)]
    state = SimpleNamespace(sim=sim, obs=obs, geom=geom, decks=[], frequencies={
        label: {nd: [1000.0 + nd, base + nd] for nd in range(15)}
        for label, base in (("level-1.4", 100.0), ("level-1", 90.0), ("level-0.7", 87.0))})

    def solid_deck(sim, geom, body, size, work):
        return SimpleNamespace(size={"nodes": 10}), ["*HEADING", "mock mesh"], np.array([1]), {"sectors": sim.settings["cyclic_sectors"]}

    def solve(work, deck, **kwargs):
        select = next(line for line in deck if line.startswith("*SELECT CYCLIC SYMMETRY MODES"))
        lo, hi = map(int, re.search(r"NMIN=(\d+), NMAX=(\d+)", select).groups())
        state.decks.append((work.name, lo, hi))
        work.mkdir(parents=True, exist_ok=True)
        (work / "job.inp").write_text("\n".join(deck) + "\n")
        blocks = []
        for nd in range(lo, hi + 1):
            rows = [f"{nd} {2 * k + j + 1} 0 0 {freq}" for k, freq in enumerate(state.frequencies[work.name].get(nd, [])) for j in range(2)]
            blocks.append("E I G E N V A L U E   O U T P U T\n\n" + "\n".join(rows) + "\n\n")
        (work / "job.dat").write_text("".join(blocks))
        return {"ok": True, "code": 0, "seconds": 0.0, "log_tail": ""}

    monkeypatch.setattr(calculix, "_solid_deck", solid_deck)
    monkeypatch.setattr(calculix, "run_ccx", solve)
    monkeypatch.setattr(calculix, "version", lambda: "mock")
    return state


@pytest.mark.parametrize(("sectors", "minimum_nd", "selected"), [
    (29, 0, [0, 1, 2]), (29, 7, [6, 7, 8]), (29, 14, [12, 13, 14]),
    (30, 15, [13, 14, 15]), (3, 0, [0, 1]),
])
def test_cyclic_modal_ladder_keeps_the_coarsest_minimum_and_its_neighbours(cyclic_modal_ladder, sectors, minimum_nd, selected):
    t = cyclic_modal_ladder
    t.sim.settings["cyclic_sectors"] = sectors
    full = list(range(sectors // 2 + 1))
    # Lists deliberately put the higher mode first; the middle level's argmin shifts to a window edge.
    t.frequencies["level-1.4"] = {nd: [1000.0 + nd, 100.0 + abs(nd - minimum_nd)] for nd in full}
    shifted_nd = selected[0] if minimum_nd != selected[0] else selected[-1]
    for label, base in (("level-1", 90.0), ("level-0.7", 87.0)):
        t.frequencies[label] = {nd: [1000.0 + nd, base + abs(nd - shifted_nd) if nd in selected else 1.0] for nd in full}
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    assert result["status"] == "ok"
    assert t.decks == [("level-1.4", 0, sectors // 2), ("level-1", selected[0], selected[-1]),
                       ("level-0.7", selected[0], selected[-1])]
    assert result["observables"]["f1"]["levels"] == [100.0, 90.0, 87.0]
    assert result["observables"]["f1"]["value"] == 87.0
    coarse, *fine = result["runs"]
    assert coarse["cyclic"]["nodal_diameters"] == full and "narrowed_from" not in coarse["cyclic"]
    minima = {str(nd): min(fs) for nd, fs in t.frequencies["level-1.4"].items()}
    for run in fine:
        cyclic = run["cyclic"]
        assert cyclic["nodal_diameters"] == selected
        assert set(run["frequencies_by_nodal_diameter"]) == {str(nd) for nd in selected}
        if selected != full:
            assert cyclic["narrowed_from"] == "1.4"
            assert cyclic["coarsest_min_frequencies_hz"] == minima
        else:
            assert "narrowed_from" not in cyclic
        saved = json.loads((t.geom.work_dir(t.sim.id) / f"level-{run['level']:g}" / "result.json").read_text())
        assert saved["run"]["cyclic"] == cyclic
        assert saved["values"]["f1"] == min(min(fs) for fs in run["frequencies_by_nodal_diameter"].values())


def test_cyclic_modal_full_sweep_override(cyclic_modal_ladder):
    t = cyclic_modal_ladder
    t.sim.settings["cyclic_full_sweep"] = True
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    assert result["status"] == "ok"
    assert t.decks == [("level-1.4", 0, 14), ("level-1", 0, 14), ("level-0.7", 0, 14)]
    assert result["observables"]["f1"]["levels"] == [100.0, 90.0, 87.0]
    assert all(run["cyclic"]["nodal_diameters"] == list(range(15)) and "narrowed_from" not in run["cyclic"] for run in result["runs"])


@pytest.mark.parametrize("bounds", [None, [4, 8]])
def test_cyclic_modal_single_level_keeps_its_sweep(cyclic_modal_ladder, bounds):
    t = cyclic_modal_ladder
    t.sim.levels = lambda: [SimpleNamespace(factor=1.0)]
    if bounds:
        t.sim.settings["nodal_diameters"] = bounds
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    lo, hi = bounds or [0, 14]
    assert t.decks == [("level-1", lo, hi)]
    assert result["runs"][0]["cyclic"]["nodal_diameters"] == list(range(lo, hi + 1))
    assert "narrowed_from" not in result["runs"][0]["cyclic"]


def test_cyclic_modal_ladder_respects_configured_diameters(cyclic_modal_ladder):
    t = cyclic_modal_ladder
    t.sim.settings["nodal_diameters"] = [4, 8]
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    assert t.decks == [("level-1.4", 4, 8), ("level-1", 4, 6), ("level-0.7", 4, 6)]
    assert result["observables"]["f1"]["levels"] == [104.0, 94.0, 91.0]


def test_cyclic_modal_reuses_the_coarse_sweep_and_adopts_a_finished_ladder(cyclic_modal_ladder, tmp_path, monkeypatch):
    t = cyclic_modal_ladder
    ladder = t.sim.levels
    t.sim.levels = lambda: [SimpleNamespace(factor=1.4)]
    calculix.modal(t.sim, t.obs, t.geom, {})
    t.sim.levels = ladder
    t.decks.clear()
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    assert result["runs"][0]["reused"]
    assert t.decks == [("level-1", 0, 2), ("level-0.7", 0, 2)]

    (tmp_path / "sim").rename(tmp_path / "sim.prev")
    monkeypatch.setattr(calculix, "_solid_deck", lambda *a: pytest.fail("a finished level was recomputed"))
    adopted = calculix.modal(t.sim, t.obs, t.geom, {})
    assert all(run["reused"] for run in adopted["runs"])
    assert adopted["observables"] == result["observables"]
    assert [run["cyclic"] for run in adopted["runs"]] == [run["cyclic"] for run in result["runs"]]
    assert all((t.geom.work_dir(t.sim.id) / name / "result.json").exists() for name in t.frequencies)


def test_cyclic_modal_reuse_key_distinguishes_full_and_narrowed_levels(cyclic_modal_ladder):
    t = cyclic_modal_ladder
    ladder = t.sim.levels
    t.sim.levels = lambda: [SimpleNamespace(factor=1.0)]
    calculix.modal(t.sim, t.obs, t.geom, {})
    path = t.geom.work_dir(t.sim.id) / "level-1" / "result.json"
    full = json.loads(path.read_text())
    t.sim.levels = ladder
    t.decks.clear()
    calculix.modal(t.sim, t.obs, t.geom, {})
    narrowed = json.loads(path.read_text())
    assert full["hash"] != narrowed["hash"]  # same settings, body, observables and factor; only the selection changed
    assert t.decks == [("level-1.4", 0, 14), ("level-1", 0, 2), ("level-0.7", 0, 2)]
    t.sim.levels = lambda: [SimpleNamespace(factor=1.0)]
    t.decks.clear()
    calculix.modal(t.sim, t.obs, t.geom, {})
    assert t.decks == [("level-1", 0, 14)]
    assert json.loads(path.read_text())["hash"] == full["hash"]


@pytest.mark.parametrize(("label", "nd", "expected_decks"), [
    ("level-1.4", 8, [("level-1.4", 0, 14)]),
    ("level-1", 1, [("level-1.4", 0, 14), ("level-1", 0, 2)]),
])
def test_cyclic_modal_rejects_an_incomplete_sweep(cyclic_modal_ladder, label, nd, expected_decks):
    t = cyclic_modal_ladder
    del t.frequencies[label][nd]
    result = calculix.modal(t.sim, t.obs, t.geom, {})
    assert result["status"] == "failed"
    assert "every selected nodal diameter" in result["error"]
    assert t.decks == expected_decks
    assert not (t.geom.work_dir(t.sim.id) / label / "result.json").exists()


def test_an_inverted_tet10_is_straightened_and_a_curved_one_kept():
    """axjet-c2 rotor_1: curved mid-edge nodes on its thin root blend gave CalculiX nonpositive Jacobians; only those elements go straight."""
    from opencad.sim.mesh import TET10_EDGES, Mesh, straighten_inverted, tet10_jacobians

    corners = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    mids = np.array([0.5 * (corners[a] + corners[b]) for a, b, _ in TET10_EDGES])
    good = np.vstack([corners, mids])
    good[4] += [0.0, -0.05, 0.0]  # a gently curved edge
    bad = np.vstack([corners, mids]) + [2.0, 0, 0]
    bad[4] = [2.5, 0.0, 0.9]  # mid-edge node of edge 1-2 pushed past the opposite corner
    nodes = np.vstack([good, bad])
    mesh = Mesh(order=2, nodes=nodes.copy(), ids=np.arange(1, 21), elements={"b": np.arange(1, 21).reshape(2, 10)})
    assert (tet10_jacobians(nodes.reshape(2, 10, 3))[1] <= 0).any() and (tet10_jacobians(nodes.reshape(2, 10, 3))[0] > 0).all()
    assert straighten_inverted(mesh, "b") == 1 and mesh.size["straightened:b"] == 1
    assert np.allclose(mesh.nodes[:10], good)
    assert np.allclose(mesh.nodes[14], [2.5, 0.0, 0.0])
    assert (tet10_jacobians(mesh.nodes.reshape(2, 10, 3)) > 0).all()


def test_straightening_a_cut_face_node_moves_its_periodic_image():
    """A sector's tie needs each cut-face node to stay the image of its partner: 0.13 mm apart on rotor_1 before this."""
    from opencad.sim.mesh import TET10_EDGES, Mesh, straighten_inverted

    corners = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    base = np.vstack([corners, [0.5 * (corners[a] + corners[b]) for a, b, _ in TET10_EDGES]])
    bad = base.copy()
    bad[4] = [0.5, 0.0, 0.9]  # inverted through the face opposite edge 1-2
    image = base + [5.0, 0, 0]
    image[4] = [5.5, 0.0, 0.2]  # the periodic copy is only mildly curved, so it stays valid on its own
    aff = np.eye(4)
    aff[0, 3] = 5.0
    mesh = Mesh(order=2, nodes=np.vstack([bad, image]), ids=np.arange(1, 21), elements={"b": np.arange(1, 21).reshape(2, 10)})
    assert straighten_inverted(mesh, "b", periodic=(np.array([4]), np.array([14]), aff)) == 1
    assert np.allclose(mesh.nodes[4], [0.5, 0, 0]) and np.allclose(mesh.nodes[14], [5.5, 0, 0])


def _disc_geom(tmp_path, monkeypatch, shape, drive):
    """A shape spun about z on a joint with the given drive, clamped on its r = 5 mm bore."""
    from build123d import export_step

    from opencad.assembly.domains import face_table
    from opencad.geomcheck.brep import read_step

    step = tmp_path / "disc.step"
    export_step(shape, str(step))
    bore = next(r for r in face_table(read_step(step)) if r["type"] == "cylinder" and abs(r["radius"] - 5.0) < 1e-6)
    rows = [{"label": "bore", "id": bore["id"], "centroid": bore["centroid"], "area": bore["area"]}]
    joint = SimpleNamespace(name="spin", rotates=True, drive=drive)
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (joint, np.zeros(3), np.array([0.0, 0.0, 1.0])))

    def work_dir(name):
        (tmp_path / "sim" / name).mkdir(parents=True, exist_ok=True)
        return tmp_path / "sim" / name

    return SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": rows}, work_dir=work_dir,
                           previous_dir=lambda name: tmp_path / "sim.prev" / name,
                           contract=SimpleNamespace(boundaries=[SimpleNamespace(name="bore", role="fixed", body="disc")]))


@pytest.mark.skipif(not calculix.available(), reason="ccx not installed")
def test_each_static_observable_is_solved_at_its_own_case_speed(tmp_path, monkeypatch):
    """axjet-v3: the drive's reference speed (44,000 rpm) was applied to the overspeed case (48,400 rpm). Linear centrifugal
    displacement scales with the square of the speed, so the two cases must differ by (33/30)^2."""
    from build123d import Box, Cylinder, Pos, Rot

    wheel = Cylinder(20, 4) - Cylinder(5, 4)
    for k in range(6):
        wheel += Rot(0, 0, 60 * k + 30) * Pos(27, 0, 0) * Box(16, 2, 4)
    geom = _disc_geom(tmp_path, monkeypatch, wheel, SimpleNamespace(speed=30000.0, case_value="speedRpm"))
    cases = {"design": SimpleNamespace(values={"speedRpm": 30000.0}), "overspeed": SimpleNamespace(values={"speedRpm": 33000.0})}
    inputs = {f"disc.{k}": SimpleNamespace(value=v) for k, v in (("density", RHO), ("youngsModulus", E), ("poissonRatio", NU))}
    obs = [SimpleNamespace(id=f"{q}_{c}", quantity=q, unit=u, case=c, location=None)
           for c in ("design", "overspeed") for q, u in (("tip_radial_displacement", "mm"), ("max_von_mises", "MPa"))]
    sim = SimpleNamespace(id="spin", physics="structural_static", bodies=["disc"], cases=["design", "overspeed"], inputs=inputs,
                          settings={"mesh_size_mm": 1.5, "cyclic_sectors": 6}, levels=lambda: [SimpleNamespace(factor=1.0)])
    r = calculix.structural_static(sim, obs, geom, cases)
    assert r["status"] == "ok", r
    v = {k: o["value"] for k, o in r["observables"].items()}
    for q in ("tip_radial_displacement", "max_von_mises"):
        assert v[f"{q}_overspeed"] / v[f"{q}_design"] == pytest.approx(1.21, rel=1e-6), q
    assert [s["rpm"] for s in r["runs"][0]["solves"]] == [30000.0, 33000.0]
    assert all(s["stress"]["peak"]["von_mises_Pa"] > 0 for s in r["runs"][0]["solves"])


@pytest.mark.skipif(not calculix.available(), reason="ccx not installed")
@pytest.mark.parametrize("sectors", [0, 8])
def test_a_bore_free_to_grow_matches_the_rotating_annular_disc(tmp_path, monkeypatch, sectors):
    """Thin annulus a = 5, b = 20 mm, held only tangentially and axially on its bore: plane-stress rim growth
    u(b) = b/E (3+v)/4 rho w^2 (a^2 + (1-v)/(3+v) b^2) and bore hoop stress (3+v)/4 rho w^2 (b^2 + (1-v)/(3+v) a^2)
    (Timoshenko and Goodier, Theory of Elasticity, section 32)."""
    from build123d import Cylinder

    a, b, rpm = 5e-3, 20e-3, 30000.0
    geom = _disc_geom(tmp_path, monkeypatch, Cylinder(20, 1) - Cylinder(5, 1), SimpleNamespace(speed=rpm, case_value=None))
    inputs = {f"disc.{k}": SimpleNamespace(value=v) for k, v in (("density", RHO), ("youngsModulus", E), ("poissonRatio", NU))}
    obs = [SimpleNamespace(id=q, quantity=q, unit=u, case=None, location=None)
           for q, u in (("tip_radial_displacement", "mm"), ("max_von_mises", "Pa"))]
    obs.append(SimpleNamespace(id="bore", quantity="displacement", unit="mm", case=None, location=[0.0, 5.0, 0.0]))
    settings = {"mesh_size_mm": 0.6, "fixed_frame": "cylindrical", "fixed_dofs": [2, 3], **({"cyclic_sectors": sectors} if sectors else {})}
    sim = SimpleNamespace(id=f"annulus-{sectors}", physics="structural_static", bodies=["disc"], cases=[], inputs=inputs,
                          settings=settings, levels=lambda: [SimpleNamespace(factor=1.0)])
    r = calculix.structural_static(sim, obs, geom, {})
    assert r["status"] == "ok", r
    w2 = (rpm * 2 * math.pi / 60) ** 2
    k = (3 + NU) / 4 * RHO * w2
    growth = b / E * k * (a * a + (1 - NU) / (3 + NU) * b * b) * 1e3
    hoop = k * (b * b + (1 - NU) / (3 + NU) * a * a)
    assert r["observables"]["tip_radial_displacement"]["value"] == pytest.approx(growth, rel=0.02)
    assert r["observables"]["max_von_mises"]["value"] == pytest.approx(hoop, rel=0.05)
    # the held bore nodes print in their cylindrical frame unless the deck asks for global output; every node must parse
    assert r["observables"]["bore"]["value"] == pytest.approx(a * hoop / E * 1e3, rel=0.03)
    work = tmp_path / "sim" / f"annulus-{sectors}" / "level-1"
    assert len(next(iter(calculix.parse_dat(work / "job.dat", "displacements").values()))) == r["runs"][0]["mesh"]["nodes"]


def test_parse_dat_keeps_nodes_printed_in_a_local_system(tmp_path):
    dat = tmp_path / "job.dat"
    dat.write_text(" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
                   "         1  2.1E-05 -4.3E-09 -1.6E-07\n         3  7.3E-06  0.0E+00  0.0E+00 L\n         4  2.0E-05  1.0E-06  0.0E+00\n")
    block = next(iter(calculix.parse_dat(dat, "displacements").values()))
    assert sorted(block) == [1, 3, 4] and block[3][0] == pytest.approx(7.3e-6)


@pytest.mark.skipif(not calculix.available(), reason="ccx not installed")
def test_a_bore_that_turns_and_a_roller_on_a_line_make_a_simple_beam(tmp_path, monkeypatch):
    """axjet-v3-nozzle: a petal's hinge bore was clamped, and its first mode came out a fifth too high. A bar on a pin through its
    eye and on a line at its other end is a simply supported beam, f1 = pi/2 sqrt(EI / (rho A)) / L^2; clamped at both faces it
    is 2.27 times as stiff in frequency."""
    from build123d import Align, Box, Cylinder, Pos, Rot, export_step

    from opencad.assembly.domains import face_table
    from opencad.geomcheck.brep import read_step

    length, h, w = 60.0, 2.0, 8.0
    pin = Rot(90, 0, 0)
    bar = Box(length, w, h, align=(Align.MIN, Align.CENTER, Align.CENTER)) + pin * Cylinder(2.2, w) - pin * Cylinder(1.2, w + 2)
    step = tmp_path / "bar.step"
    export_step(Pos(0, 0, 0) * bar, str(step))
    table = face_table(read_step(step))
    bore = next(r for r in table if r["type"] == "cylinder" and abs(r["radius"] - 1.2) < 1e-6)
    end = max((r for r in table if r["type"] == "plane"), key=lambda r: r["centroid"][0])
    rows = [{"label": n, "id": r["id"], "centroid": r["centroid"], "area": r["area"]} for n, r in (("bore", bore), ("roller", end))]
    joint = SimpleNamespace(name="hinge", rotates=True, drive=None)
    monkeypatch.setattr(calculix, "_spin", lambda g, b: (joint, np.zeros(3), np.array([0.0, 1.0, 0.0])))

    def work_dir(name):
        (tmp_path / "sim" / name).mkdir(parents=True, exist_ok=True)
        return tmp_path / "sim" / name

    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": rows}, work_dir=work_dir,
                           previous_dir=lambda name: tmp_path / "sim.prev" / name,
                           contract=SimpleNamespace(boundaries=[SimpleNamespace(name=n, role="fixed", body="bar") for n in ("bore", "roller")]))
    inputs = {f"bar.{k}": SimpleNamespace(value=v) for k, v in (("density", RHO), ("youngsModulus", E), ("poissonRatio", NU))}
    obs = [SimpleNamespace(id="f1", quantity="natural_frequency_1", unit="Hz", case=None, location=None)]

    def first(name, settings):
        sim = SimpleNamespace(id=name, physics="modal", bodies=["bar"], cases=[], inputs=inputs, levels=lambda: [SimpleNamespace(factor=1.0)],
                              settings={"mesh_size_mm": 1.2, "modes": 3, **settings})
        r = calculix.modal(sim, obs, geom, {})
        assert r["status"] == "ok", r
        return r["observables"]["f1"]["value"], r["assumptions"]

    supports = {"bore": {"dofs": [1, 3], "toward": [0, 0, 1], "half_angle_deg": 60}, "roller": {"dofs": [2], "line": "far"}}
    f, notes = first("hinged", {"supports": supports})
    exact = math.pi / 2 * math.sqrt(E * h**2 * 1e-6 / 12 / RHO) / (length * 1e-3) ** 2
    assert f == pytest.approx(exact, rel=0.05)
    assert any("bore within 60 degrees" in n and "far edge" in n for n in notes)
    spread, notes = first("spread", {"supports": {**supports, "roller": {"dofs": [2], "spread": True}}})  # the end face's mean is held; it may tilt
    assert spread == pytest.approx(exact, rel=0.05) and spread <= f * 1.001
    assert any("roller as the mean of each half" in n for n in notes)
    clamped, _ = first("clamped", {})
    assert clamped / f > 2.0
    for wrong in ({"bore": supports["bore"]}, {**supports, "roller": {"dofs": [4]}}, {**supports, "roller": {"dofs": [2], "edge": "far"}},
                  {**supports, "roller": {"dofs": [3], "spread": True}}):
        with pytest.raises(ValueError, match=r"settings\.supports"):
            first("wrong", {"supports": wrong})


def test_a_level_is_reused_when_only_the_exports_product_number_and_time_changed(tmp_path):
    """axjet-v3: eight bodies added to the assembly renamed every later STEP product, and three hours of rotor solves ran again."""
    body = "FILE_NAME('rotor.step','{}',('opencad'),('opencad'));\n#7 = PRODUCT('Open CASCADE STEP translator 7.9 {}','x');\n#8 = POINT({});\n"
    step = tmp_path / "rotor.step"
    geom = SimpleNamespace(step=lambda b: step, boundaries=lambda b: {"faces": []}, contract=SimpleNamespace(boundaries=[]),
                           work_dir=lambda n: tmp_path / "sim" / n, previous_dir=lambda n: tmp_path / "sim.prev" / n)
    sim = SimpleNamespace(id="spin", physics="modal", settings={}, inputs={})

    def keys(*text):
        step.write_text(body.format(*text))
        return [calculix._level_key(sim, [], geom, "rotor", 1.0, None, raw=raw) for raw in (False, True)]

    before, after, moved = keys("2026-12-24", 33, "1.0"), keys("2026-12-25", 41, "1.0"), keys("2026-12-25", 41, "1.1")
    assert before[0] == after[0] != moved[0] and before[1] != after[1]
    old = tmp_path / "sim.prev" / "spin" / "level-1"
    old.mkdir(parents=True)
    (tmp_path / "sim" / "spin").mkdir(parents=True)
    calculix._finish(old, after[1], {"f1": 2.0}, {"level": 1.0})  # stored under the key over the file's own bytes
    assert calculix._reused(geom, "spin", "level-1", moved[0], moved[1]) is None
    done = calculix._reused(geom, "spin", "level-1", after[0], after[1])
    assert done["values"] == {"f1": 2.0} and calculix._reused(geom, "spin", "level-1", before[0])["values"] == {"f1": 2.0}
