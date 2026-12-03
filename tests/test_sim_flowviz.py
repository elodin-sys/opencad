"""handoff/flow.html: the SU2 mesh and restart readers, the resampled field, the page, and what the generator skips."""

import base64
import json
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("matplotlib")


def _mesh(path: Path, nx: int = 9, ny: int = 5, pitch: float = 4.0) -> np.ndarray:
    """A rectangular passage of quads, 0..8 mm by one pitch, in metres."""
    xs, ys = np.linspace(0, 8e-3, nx), np.linspace(0, pitch * 1e-3, ny)
    pts = np.array([(x, y) for y in ys for x in xs])
    quads = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i) for j in range(ny - 1) for i in range(nx - 1)]
    lines = ["NDIME= 2", f"NELEM= {len(quads)}", *(f"9 {a} {b} {c} {d} {k}" for k, (a, b, c, d) in enumerate(quads)),
             f"NPOIN= {len(pts)}", *(f"{x:.9e} {y:.9e} {k}" for k, (x, y) in enumerate(pts)), "NMARK= 0"]
    path.write_text("\n".join(lines) + "\n")
    return pts


def _restart(path: Path, pts: np.ndarray, mach_of_x) -> None:
    """Air at rest temperature 300 K moving along x with the given Mach number, as SU2's binary restart."""
    rho, p = 1.2, 1.0e5
    a = np.sqrt(1.4 * p / rho)
    u = mach_of_x(pts[:, 0]) * a
    fields = {"x": pts[:, 0], "y": pts[:, 1], "Density": np.full(len(pts), rho), "Momentum_x": rho * u, "Momentum_y": np.zeros(len(pts)),
              "Energy": p / 0.4 + 0.5 * rho * u ** 2}
    names = b"".join(n.encode().ljust(33, b"\0") for n in fields)
    data = np.stack(list(fields.values()), axis=1).astype("<f8")
    path.write_bytes(struct.pack("<5i", 535532, len(fields), len(pts), 0, 0) + names + data.tobytes())


def test_the_field_is_the_restart_mach_number_resampled_over_two_pitches(tmp_path):
    from opencad.sim import flowviz

    pts = _mesh(tmp_path / "mesh.su2")
    _restart(tmp_path / "restart.dat", pts, lambda x: 0.2 + 100.0 * x)
    r = flowviz.read_restart(tmp_path / "restart.dat")
    assert set(r) >= {"Density", "Momentum_x", "Energy"} and len(r["x"]) == len(pts)
    f = flowviz.field(tmp_path / "mesh.su2", tmp_path / "restart.dat", pitch_mm=4.0)
    assert f["y1"] - f["y0"] == pytest.approx(8.0), "two pitches, the second through the periodic copy"
    assert f["mmax"] == pytest.approx(1.0)
    m = np.frombuffer(base64.b64decode(f["mach"]), dtype=np.uint8).reshape(f["ny"], f["nx"])
    assert (m < 255).all(), "every pixel of the periodic passage is fluid"
    row = m[f["ny"] // 2].astype(float) / 254 * f["mmax"]
    assert row[0] == pytest.approx(0.2, abs=0.01) and row[-1] == pytest.approx(1.0, abs=0.01)
    vel = np.frombuffer(base64.b64decode(f["vel"]), dtype="<f4").reshape(f["vy"], f["vx"], 2)
    assert (vel[..., 1] == 0).all() and vel[..., 0].min() > 0


def test_the_page_draws_each_case_and_every_mesh_level_without_references(tmp_path):
    from opencad.sim import flowviz

    pts = _mesh(tmp_path / "mesh.su2")
    _restart(tmp_path / "restart.dat", pts, lambda x: 0.5 + 0 * x)
    f = flowviz.field(tmp_path / "mesh.su2", tmp_path / "restart.dat", pitch_mm=4.0)
    levels = {lab: {"x": [-40, 0, 40], "y": [0.3, 0.1, 0.9 + k * 0.01]} for k, lab in enumerate(("0.64", "0.8", "1"))}
    out = flowviz.page("cascade", "lede", [{"case": "A", "field": f, "levels": levels, "series_label": "isentropic Mach number",
                                             "metrics": {"cells": 123}}, {"case": "B", "field": f}])
    assert out.count('<canvas class="f"') == 2 and "show('A')" in out and "show('B')" in out
    assert len(re.findall(r'<polyline points="[^"]+" class="lvl', out)) == 3 and "mesh level 1" in out
    data = json.loads(re.search(r"const DATA=(\{.*?\});\n", out).group(1))
    assert set(data) == {"A", "B"} and "reference" not in out.lower()


def test_generate_takes_each_cases_finest_level_with_a_restart_and_skips_other_solvers(tmp_path):
    from opencad.sim import flowviz

    root = tmp_path / "sim" / "cascade"
    for lab in ("0.8", "1"):
        (root / f"level-{lab}" / "A").mkdir(parents=True)
        pts = _mesh(root / f"level-{lab}" / "mesh.su2")
    _restart(root / "level-0.8" / "A" / "restart.dat", pts, lambda x: 0.3 + 0 * x)
    levels = [SimpleNamespace(label="0.8"), SimpleNamespace(label="1")]
    sims = [SimpleNamespace(id="cascade", solver="su2", settings={"pitch_mm": 4.0}, cases=["A", "B"], levels=lambda: levels),
            SimpleNamespace(id="beam", solver="calculix", settings={}, cases=[], levels=list)]
    actx = SimpleNamespace(name="cascade-case", results_dir=tmp_path, contract=SimpleNamespace(simulations=sims))
    sim = {"simulations": {"cascade": {"observables": {"isentropicMachA": {"case": "A", "series_levels": {"0.8": {"x": [0, 1], "y": [0.3, 0.3]}}}},
                                       "runs": [{"case": "A", "label": "0.8", "cells": 32, "values": {"exit_flow_angle": 74.1}}]}}}
    got = flowviz.generate(actx, tmp_path, sim)
    assert got["cases"] == ["A"], "the level-1 run kept no restart, and case B has none at all"
    page = (tmp_path / "flow.html").read_text()
    assert "74.10" in page and "mesh level 0.8" in page
    (tmp_path / "flow.html").unlink()
    assert flowviz.generate(SimpleNamespace(name="x", results_dir=tmp_path, contract=SimpleNamespace(simulations=sims[1:])), tmp_path, sim) == {}
    assert not (tmp_path / "flow.html").exists()


def test_generate_dispatches_openfoam_when_no_su2_field_is_retained(tmp_path, monkeypatch):
    from opencad.sim import flowviz, openfoam_viz

    analysis = SimpleNamespace(id="turbine", solver="openfoam", settings={}, cases=["nominal"], levels=list)
    actx = SimpleNamespace(name="turbine", results_dir=tmp_path, contract=SimpleNamespace(simulations=[analysis]))
    calls = []

    def generate(a, out, simulations):
        calls.append((a, out, simulations))
        return {"html": str(out / "flow.html"), "cases": ["nominal"]}

    monkeypatch.setattr(openfoam_viz, "generate", generate)
    simulations = {"turbine": {"status": "ok"}}
    result = flowviz.generate(actx, tmp_path, {"simulations": simulations})
    assert result["cases"] == ["nominal"]
    analysis.solver = "openfoam_sliding"
    assert flowviz.generate(actx, tmp_path, {"simulations": simulations})["cases"] == ["nominal"]
    assert calls == [(actx, tmp_path, simulations), (actx, tmp_path, simulations)]


NZ, NT, NR, TIP = 13, 9, 11, 8  # nodes along z, theta and r; the blade stands on the hub up to layer TIP


def _sector(path: Path) -> np.ndarray:
    """One 10-degree passage of an annulus (r 200..250 mm, z 0..60 mm) of hexahedra layered from hub to casing, a blade
    block standing on the hub up to layer TIP and the tip-gap fill above it; written as SU2 writes it, with one prism the
    reader skips. Returns the points (an unused node inside the blade included)."""
    z, t, r = np.meshgrid(np.linspace(0, 0.06, NZ), np.radians(np.linspace(-5, 5, NT)), np.linspace(0.20, 0.25, NR), indexing="ij")
    pts = np.column_stack([(r * np.cos(t)).ravel(), (r * np.sin(t)).ravel(), z.ravel()])
    node = lambda i, j, k: (i * NT + j) * NR + k
    hexes = [[node(i, j, k), node(i + 1, j, k), node(i + 1, j + 1, k), node(i, j + 1, k),
              node(i, j, k + 1), node(i + 1, j, k + 1), node(i + 1, j + 1, k + 1), node(i, j + 1, k + 1)]
             for i in range(NZ - 1) for j in range(NT - 1) for k in range(NR - 1) if not (5 <= i < 8 and 3 <= j < 6 and k < TIP)]
    lines = ["NDIME= 3", f"NELEM= {len(hexes) + 1}", *(f"12 {' '.join(map(str, h))} {e}" for e, h in enumerate(hexes)),
             f"13 0 1 2 3 4 5 {len(hexes)}", f"NPOIN= {len(pts)}", *(f"{x:.12e} {y:.12e} {w:.12e} {k}" for k, (x, y, w) in enumerate(pts)),
             "NMARK= 1", "MARKER_TAG= hub", "MARKER_ELEMS= 1", "9 0 1 2 3"]
    path.write_text("\n".join(lines) + "\n")
    return pts


def _fields(path: Path, pts: np.ndarray, w: float = 100.0) -> None:
    """Air at 1 bar and 1.2 kg/m3 flowing axially at w m/s, as the driver's float32 reduction of a restart."""
    rho, p = 1.2, 1.0e5
    f = {"Density": np.full(len(pts), rho), "Momentum_x": np.zeros(len(pts)), "Momentum_y": np.zeros(len(pts)),
         "Momentum_z": np.full(len(pts), rho * w), "Energy": np.full(len(pts), p / 0.4 + 0.5 * rho * w ** 2)}
    path.write_bytes(struct.pack("<2i", len(pts), len(f)) + b"".join(n.encode().ljust(33, b"\0") for n in f)
                     + np.stack(list(f.values())).astype("<f4").tobytes())


def test_a_passage_mesh_is_read_per_zone_and_layered_from_hub_to_casing_through_the_tip_fill(tmp_path):
    from opencad.sim import flowviz

    pts = _sector(tmp_path / "mesh.su2")
    ((P, H),) = flowviz.read_zones(tmp_path / "mesh.su2")
    assert np.allclose(P, pts) and H.shape == (12 * 8 * 10 - 3 * 3 * TIP, 8), "the prism and the marker are not cells"
    lay = flowviz.layers(len(P), H)
    used = np.unique(H)
    assert np.array_equal(lay[used], used % NR), "a node's layer is its radial index, the tip fill's included"
    assert [flowviz.span_layer(P[used], lay[used], f) for f in flowviz.SPANS] == [1, 5, 9]


def test_a_rotor_passage_draws_three_spans_in_the_rotor_frame_and_the_pitch_averaged_meridional_plane(tmp_path):
    from opencad.sim import flowviz

    level = tmp_path / "level-1"
    (level / "peak").mkdir(parents=True)
    pts = _sector(level / "mesh.su2")
    (level / "mesh.json").write_text(json.dumps({"passage": "rotor", "blade_count": 36}))
    (level / "peak" / "case.cfg").write_text("ROTATION_RATE= 0.0 0.0 1000.0\n")
    _fields(level / "peak" / "fields.f32", pts)
    views = flowviz.passage_views(level, {"peak": [level / "peak" / "fields.f32"]})["peak"]
    assert len(views) == 4 and views[0]["label"].startswith("relative Mach number, 10% span")
    r = 0.225  # mid span
    mach = np.hypot(100.0, 1000.0 * r) / np.sqrt(1.4 * 1.0e5 / 1.2)
    assert views[1]["hi"] == pytest.approx(mach, rel=1e-3)
    assert views[1]["pitches"][0][2] == pytest.approx(2 * np.pi * r * 1e3 / 36, rel=1e-6)
    blade = [np.frombuffer(base64.b64decode(v["s"]), np.uint8) == 255 for v in views[:3]]
    assert blade[0].any() and blade[1].any() and not blade[2].any(), "the blade cuts 10 and 50 % span; 90 % is over its tip"
    vel = np.frombuffer(base64.b64decode(views[1]["vel"]), "<f4").reshape(views[1]["vy"], views[1]["vx"], 2)
    fluid = vel[..., 0] != 0
    assert np.allclose(vel[fluid, 0], 100.0, rtol=1e-4) and np.allclose(vel[fluid, 1], -1000.0 * r, rtol=1e-3), "w = v - omega x r"
    meridional = views[3]
    assert meridional["lo"] == pytest.approx(1.0, abs=1e-5) and meridional["hi"] == pytest.approx(1.0, abs=1e-5), "no work done"
    assert meridional["y0"] == pytest.approx(200.0) and meridional["y1"] == pytest.approx(250.0)
    out = flowviz.passage_page("rotor", "lede", [{"name": "peak", "views": views, "metrics": {"total pressure ratio": "1.0000"}}])
    data = json.loads(re.search(r"const DATA=(\[.*?\]);\n", out).group(1))
    assert [p["name"] for p in data] == ["peak"] and "total pressure ratio" in data[0]["table"] and "reference" not in out.lower()


def test_generate_draws_a_rotor_from_the_finest_level_holding_a_solution(tmp_path):
    from opencad.sim import flowviz

    root = tmp_path / "sim" / "rotorRans"
    for lab in ("1", "0.8"):
        (root / f"level-{lab}" / "peak").mkdir(parents=True)
        pts = _sector(root / f"level-{lab}" / "mesh.su2")
        (root / f"level-{lab}" / "mesh.json").write_text(json.dumps({"passage": "rotor", "blade_count": 36}))
    _fields(root / "level-1" / "peak" / "fields.f32", pts)
    (root / "level-1" / "peak" / "case.cfg").write_text("ROTATION_RATE= 0.0 0.0 1000.0\n")
    levels = [SimpleNamespace(label="1"), SimpleNamespace(label="0.8")]
    sims = [SimpleNamespace(id="rotorRans", solver="su2", settings={"passage": "rotor"}, cases=["choke", "peak"], levels=lambda: levels)]
    actx = SimpleNamespace(name="rotor-case", results_dir=tmp_path, contract=SimpleNamespace(simulations=sims))
    sim = {"simulations": {"rotorRans": {"runs": [{"case": "peak", "label": "1", "cells": 933, "values": {"total_pressure_ratio": 1.2345}}]}}}
    got = flowviz.generate(actx, tmp_path, sim)
    assert got["cases"] == ["peak"], "level 0.8 kept no solution and the choke case has none"
    page = (tmp_path / "flow.html").read_text()
    assert "1.2345" in page and "relative Mach number" in page
