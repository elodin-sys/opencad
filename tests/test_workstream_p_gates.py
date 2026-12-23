"""Unit tests for Workstream P: pipeline gate hardening (Items 10, 11, 12) and verified material/structural evaluators (Item 13)."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from opencad.assembly import AsmCtx, gates, verify
from opencad.geomcheck import assembly as geo
from opencad.io import dump_json
from opencad.schemas import AssemblyContract, ClearanceSpec, ObservableSpec, Quantity
from opencad.sim import structural_criteria as sc

# ---------------------------------------------------------------------------------------------------------------- helpers

def _gate_ctx(tmp_path, observables: list[ObservableSpec], sim_stage: dict | None, ver_stage: dict | None = None) -> AsmCtx:
    contract = SimpleNamespace(
        name="wp-test",
        parts=[SimpleNamespace(name="body_a", kind="modelled", design="wp-body-a", placed=True, role="solid", display="physical")],
        joints=[],
        simulations=[],
        observables=observables,
        references=[],
        acceptance=SimpleNamespace(clearances=[], agreement_volume_rel=1e-4, agreement_hausdorff=0.05),
        designs=lambda: ["wp-body-a"],
        expected_solids=lambda: 1,
        part=lambda n: SimpleNamespace(name=n, role="solid", display="physical", placed=True),
    )
    results = tmp_path / "results"
    results.mkdir(parents=True, exist_ok=True)
    actx = AsmCtx("wp-test", tmp_path / "design", contract, results, tmp_path / "parts", "build123d")
    dump_json(actx.stage_file("parts"), {"ok": True, "missing": [], "designs": {"wp-body-a": {"gates_ok": True, "handoff": "a.step", "step_sha256": "abc"}}})
    base_ver = {
        "ok": True,
        "program_executes": True,
        "solid_count": {"measured": 1, "expected": 1, "ok": True},
        "placements": {"bodies": ["body_a"], "missing": [], "non_rigid": {}, "ok": True},
        "agreement": {"ok": True, "bodies": {"body_a": {"ok": True, "volume_rel": 0.0, "hausdorff_mm": 0.0}}},
        "envelope": {"ok": True, "max_error": 0.0, "tolerance": 0.1},
        "hygiene": {"ok": True, "cad_refs": [], "truth_refs": []},
        "format": {"ok": True, "tool": "ruff format"},
        "lint": {"ok": True, "tool": "ruff check"},
        "clearances": {},
        "provenance": {"backend": "build123d"},
    }
    if ver_stage is not None:
        base_ver.update(ver_stage)
    dump_json(actx.stage_file("verify"), base_ver)
    dump_json(actx.stage_file("kinematics"), {"ok": True, "provenance": {"backend": "build123d"}})
    dump_json(actx.stage_file("domains"), {"ok": True, "provenance": {"backend": "build123d"}})
    if sim_stage is not None:
        dump_json(actx.stage_file("simulate"), {"provenance": {"backend": "build123d"}, **sim_stage})
    return actx


def _translate(shape, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0):
    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(dx, dy, dz))
    return BRepBuilderAPI_Transform(shape, tr, True).Shape()


def _cone_seat_pair(r1: float = 40.0, r2: float = 55.0, height: float = 30.0, outer_r: float = 65.0, axial_gap: float = 0.0):
    """A matching conical frustum seated inside a conical socket with optional axial gap along +z."""
    ax = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    outer = BRepPrimAPI_MakeCylinder(ax, outer_r, height).Shape()
    cavity = BRepPrimAPI_MakeCone(ax, r1, r2, height).Shape()
    socket = BRepAlgoAPI_Cut(outer, cavity).Shape()
    pin = BRepPrimAPI_MakeCone(ax, r1, r2, height).Shape()
    if axial_gap:
        pin = _translate(pin, dz=axial_gap)
    return pin, socket


# ---------------------------------------------------------------------------------------------------------------- Item 10

def test_item10_missing_bounded_prediction_makes_performance_incomplete(tmp_path):
    """Milestones 4/5 regression: passing petalMode1 cannot mask unavailable exitRadiusClosed/areaBandStep1."""
    obs_specs = [
        ObservableSpec(id="exitRadiusClosed", quantity="point_x", unit="mm", expected=Quantity(expected=63.5, tolerance=0.05)),
        ObservableSpec(id="areaBandStep1", quantity="point_x", unit="mm", min=65.0, max=67.4),
        ObservableSpec(id="exitRadiusStroke", quantity="point_x", unit="mm"),  # unbounded trace
        ObservableSpec(id="petalMode1", quantity="natural_frequency_1", unit="Hz", min=800.0),
    ]
    sim = {
        "observables": {
            "exitRadiusClosed": {"status": "unavailable", "note": "cam ratio unmeasured", "requirement": {"ok": None, "note": "no prediction"}},
            "areaBandStep1": {"status": "unavailable", "note": "cam ratio unmeasured", "requirement": {"ok": None, "note": "no prediction"}},
            "exitRadiusStroke": {"status": "unavailable", "note": "cam ratio unmeasured", "requirement": None},
            "petalMode1": {"status": "ok", "value": 827.4, "requirement": {"min": 800.0, "max": None, "value_band": [805.9, 848.9], "ok": True}},
        }
    }
    fb = gates.evaluate(_gate_ctx(tmp_path, obs_specs, sim))
    perf = next(g for g in fb["gates"] if g["id"] == "performance")
    assert perf["ok"] is False
    assert perf["status"] == "INCOMPLETE"
    assert perf["details"]["verdict"] == "INCOMPLETE"
    assert perf["details"]["missing"] == ["exitRadiusClosed", "areaBandStep1"]
    assert "exitRadiusStroke" not in perf["details"]["missing"]
    assert "INCOMPLETE" in perf["evidence"][0]
    assert fb["ok"] is False
    assert fb["verdict"] == "INCOMPLETE"
    assert fb["incomplete"] == ["performance"]
    assert "performance" in fb["failed"]
    assert "1 incomplete" in fb["summary"]


def test_item10_all_bounded_missing_or_null_value_never_passes_or_becomes_na(tmp_path):
    obs_specs = [
        ObservableSpec(id="thrust", quantity="thrust", unit="N", min=900.0),
        ObservableSpec(id="sfc", quantity="sfc", unit="kg/(N*h)", max=0.195),
        ObservableSpec(id="omittedBound", quantity="mass_flow", unit="kg/s", min=2.2, max=2.5),
    ]
    sim = {
        "observables": {
            "thrust": {"status": "unavailable", "requirement": {"ok": None, "note": "no prediction"}},
            "sfc": {"status": "ok", "value": None, "requirement": {"ok": None, "note": "no prediction"}},
        }
    }
    fb = gates.evaluate(_gate_ctx(tmp_path, obs_specs, sim))
    perf = next(g for g in fb["gates"] if g["id"] == "performance")
    assert perf["ok"] is False
    assert perf["status"] == "INCOMPLETE"
    assert perf["details"]["missing"] == ["thrust", "sfc", "omittedBound"]
    assert fb["ok"] is False and fb["verdict"] == "INCOMPLETE"


def test_item10_undetermined_band_is_incomplete_and_unmet_overrides_to_fail(tmp_path):
    obs_specs = [
        ObservableSpec(id="petalMode1", quantity="natural_frequency_1", unit="Hz", min=800.0),
        ObservableSpec(id="petalDefl", quantity="max_displacement", unit="mm", max=0.5),
    ]
    # Straddling numerical band alone -> INCOMPLETE (uncertainty never buys a pass)
    sim_undet = {
        "observables": {
            "petalMode1": {"status": "ok", "value": 827.5, "requirement": {"min": 800.0, "max": None, "value_band": [772.0, 883.1], "ok": None}},
            "petalDefl": {"status": "ok", "value": 0.31, "requirement": {"min": None, "max": 0.5, "value_band": [0.30, 0.32], "ok": True}},
        }
    }
    fb_u = gates.evaluate(_gate_ctx(tmp_path / "u", obs_specs, sim_undet))
    perf_u = next(g for g in fb_u["gates"] if g["id"] == "performance")
    assert perf_u["ok"] is False and perf_u["status"] == "INCOMPLETE"
    assert perf_u["details"]["undetermined"] == ["petalMode1"]
    assert fb_u["verdict"] == "INCOMPLETE"

    # Hard unmet requirement + missing prediction -> FAIL (not merely INCOMPLETE)
    sim_fail = {
        "observables": {
            "petalMode1": {"status": "unavailable", "requirement": {"ok": None, "note": "no prediction"}},
            "petalDefl": {"status": "ok", "value": 0.72, "requirement": {"min": None, "max": 0.5, "value_band": [0.70, 0.74], "ok": False}},
        }
    }
    fb_f = gates.evaluate(_gate_ctx(tmp_path / "f", obs_specs, sim_fail))
    perf_f = next(g for g in fb_f["gates"] if g["id"] == "performance")
    assert perf_f["ok"] is False and perf_f["status"] == "FAIL"
    assert perf_f["details"]["unmet"] == ["petalDefl"]
    assert perf_f["details"]["missing"] == ["petalMode1"]
    assert fb_f["verdict"] == "FAIL" and fb_f["incomplete"] == []


def test_item10_unbounded_unavailable_observables_do_not_block_pass(tmp_path):
    """Unavailable solver on an unbounded diagnostic observable must not break existing behavior."""
    obs_specs = [
        ObservableSpec(id="traceOnly", quantity="point_x", unit="mm"),
        ObservableSpec(id="petalDefl", quantity="max_displacement", unit="mm", max=0.5),
    ]
    sim = {
        "observables": {
            "traceOnly": {"status": "unavailable", "note": "optional solver missing", "requirement": None},
            "petalDefl": {"status": "ok", "value": 0.31, "requirement": {"min": None, "max": 0.5, "value_band": [0.30, 0.32], "ok": True}},
        }
    }
    fb = gates.evaluate(_gate_ctx(tmp_path / "mixed", obs_specs, sim))
    perf = next(g for g in fb["gates"] if g["id"] == "performance")
    assert perf["ok"] is True and perf["status"] == "PASS"
    assert fb["ok"] is True and fb["verdict"] == "PASS"

    # Only unbounded observables -> N/A
    fb_na = gates.evaluate(
        _gate_ctx(
            tmp_path / "only_unbounded",
            [ObservableSpec(id="traceOnly", quantity="point_x", unit="mm")],
            {"observables": {"traceOnly": {"status": "unavailable", "requirement": None}}},
        )
    )
    perf_na = next(g for g in fb_na["gates"] if g["id"] == "performance")
    assert perf_na["ok"] is None and perf_na["status"] == "N/A"
    assert fb_na["ok"] is True


# ---------------------------------------------------------------------------------------------------------------- Item 11

def test_item11_curved_conical_seat_uses_exact_brep_distance_not_false_stl_gap(monkeypatch):
    """A zero-gap conical seat forced through the mesh route must resolve to 0.000 mm B-rep distance and pass max_gap=0.001."""
    pin, socket = _cone_seat_pair(axial_gap=0.0)
    monkeypatch.setattr(geo, "EXACT_DISTANCE_FACES", 1)
    # Simulate a severe ~0.48 mm polygonal STL sagitta/sampling gap (like axjet-v3-r linerToCasing)
    monkeypatch.setattr(geo, "_mesh_distance_with_witness", lambda ma, mb, defl: (0.48, None))
    res = geo.clearance(pin, socket, min_gap=0.0, max_gap=0.001)
    assert res["ok"] is True
    assert res["gap_method"] == "brep"
    assert res["gap"] == pytest.approx(0.0, abs=1e-6)
    assert res["interference_volume"] <= 1e-3


def test_item11_curved_conical_seat_with_real_gap_fails_tight_max_gap(monkeypatch):
    """A genuine 0.05 mm axial offset on a conical seat must still fail max_gap=0.001 with exact normal gap."""
    r1, r2, height, dz = 40.0, 55.0, 30.0, 0.05
    pin, socket = _cone_seat_pair(r1=r1, r2=r2, height=height, axial_gap=dz)
    half_angle = math.atan2(r2 - r1, height)
    expected_normal_gap = dz * math.sin(half_angle)
    monkeypatch.setattr(geo, "EXACT_DISTANCE_FACES", 1)
    # Even if STL chords falsely report 0.0001 mm, exact B-rep distance must detect the real gap
    monkeypatch.setattr(geo, "_mesh_distance_with_witness", lambda ma, mb, defl: (0.0001, None))
    res = geo.clearance(pin, socket, min_gap=0.0, max_gap=0.001)
    assert res["ok"] is False
    assert res["gap_method"] == "brep"
    assert res["gap"] == pytest.approx(expected_normal_gap, abs=1e-4)


def test_item11_cylindrical_contact_seat_passes_0p001_mm_on_mesh_route(monkeypatch):
    """Coaxial cylindrical seat at exact contact passes max_gap=0.001 even when routed through complex-body path."""
    ax = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    pin = BRepPrimAPI_MakeCylinder(ax, 50.0, 40.0).Shape()
    bore = BRepAlgoAPI_Cut(
        BRepPrimAPI_MakeCylinder(ax, 60.0, 40.0).Shape(),
        BRepPrimAPI_MakeCylinder(ax, 50.0, 40.0).Shape(),
    ).Shape()
    monkeypatch.setattr(geo, "EXACT_DISTANCE_FACES", 1)
    monkeypatch.setattr(geo, "_mesh_distance_with_witness", lambda ma, mb, defl: (0.32, None))
    res = geo.clearance(pin, bore, min_gap=0.0, max_gap=0.001)
    assert res["ok"] is True
    assert res["gap"] == pytest.approx(0.0, abs=1e-6)
    assert res["gap_method"] == "brep"


# ---------------------------------------------------------------------------------------------------------------- Item 12

def _sweep_ctx(tmp_path, *, declared_clearances: list[ClearanceSpec] | None = None) -> AsmCtx:
    raw = {
        "name": "sweep-test",
        "intent": "synthetic assembly for all-pairs undeclared interference sweep",
        "frame": {"origin": "origin", "axes": {"x": "x", "y": "y", "z": "z"}},
        "envelope": {"min": [-50.0, -50.0, -50.0], "max": [150.0, 150.0, 150.0], "tolerance": 0.1},
        "datum_part": "base",
        "parts": [
            {"name": "base", "kind": "derived", "role": "solid", "display": "physical"},
            {"name": "touching_cap", "kind": "derived", "role": "solid", "display": "physical"},
            {"name": "collider", "kind": "derived", "role": "solid", "display": "physical"},
            {"name": "press_pin", "kind": "derived", "role": "solid", "display": "physical"},
            {"name": "env_proxy", "kind": "derived", "role": "solid", "display": "envelope"},
            {"name": "air_fluid", "kind": "derived", "role": "fluid", "display": "physical"},
        ],
        "joints": [
            {
                "name": f"fix_{name}",
                "kind": "rigid",
                "parent": "base",
                "child": name,
                "parent_frame": {"origin": [0.0, 0.0, 0.0], "ref": [1.0, 0.0, 0.0]},
                "child_frame": {"origin": [0.0, 0.0, 0.0], "ref": [1.0, 0.0, 0.0]},
            }
            for name in ("touching_cap", "collider", "press_pin", "env_proxy", "air_fluid")
        ],
        "acceptance": {"clearances": [c.model_dump() for c in (declared_clearances or [])]},
    }
    contract = AssemblyContract.model_validate(raw)
    results = tmp_path / "results"
    results.mkdir(parents=True, exist_ok=True)
    return AsmCtx("sweep-test", tmp_path / "design", contract, results, tmp_path / "parts", "build123d")


def test_item12_undeclared_interference_sweep_detects_overlaps_and_respects_skips(tmp_path, monkeypatch):
    """Detects undeclared overlaps, allows zero-volume touching faces, skips envelopes/fluids/declared interference pairs."""
    declared = [ClearanceSpec(name="pressFit", a="base", b="press_pin", min_gap=0.0, interference_tolerance=100.0)]
    actx = _sweep_ctx(tmp_path, declared_clearances=declared)
    bodies = {
        "base": BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(20, 20, 20)).Shape(),
        # Exact zero-gap face contact at x = 20 -> 0 mm3 overlap (must pass)
        "touching_cap": BRepPrimAPI_MakeBox(gp_Pnt(20, 0, 0), gp_Pnt(30, 20, 20)).Shape(),
        # Undeclared overlap with base: x in [15, 20], y in [0, 10], z in [0, 5] -> 250 mm3
        "collider": BRepPrimAPI_MakeBox(gp_Pnt(15, 0, 0), gp_Pnt(20, 10, 5)).Shape(),
        # Declared press-fit overlap with base: 5 x 4 x 2 = 40 mm3 (within interference_tolerance=100)
        "press_pin": BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(5, 4, 2)).Shape(),
        # Envelope proxy heavily overlapping everything -> must be skipped
        "env_proxy": BRepPrimAPI_MakeBox(gp_Pnt(-5, -5, -5), gp_Pnt(35, 25, 25)).Shape(),
        # Fluid domain overlapping base -> must be skipped
        "air_fluid": BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(20, 20, 20)).Shape(),
    }

    sweep = verify.undeclared_interferences(actx, bodies, tolerance_mm3=1.0)
    assert sweep["ok"] is False
    assert sweep["skipped_bodies"] == {"air_fluid": "role:fluid", "env_proxy": "envelope"}
    assert sweep["pairs_declared_skipped"] == 1
    assert len(sweep["overlaps"]) == 1
    ov = sweep["overlaps"][0]
    assert (ov["a"], ov["b"]) == ("base", "collider")
    assert ov["volume_mm3"] == pytest.approx(250.0, rel=1e-4)

    # Cached-mesh + localized B-rep branch (complex/freeform path) produces the same exact overlap
    monkeypatch.setattr(geo, "EXACT_DISTANCE_FACES", 1)
    sweep_mesh = verify.undeclared_interferences(actx, bodies, tolerance_mm3=1.0)
    assert sweep_mesh["ok"] is False and len(sweep_mesh["overlaps"]) == 1
    assert (sweep_mesh["overlaps"][0]["a"], sweep_mesh["overlaps"][0]["b"]) == ("base", "collider")
    assert sweep_mesh["overlaps"][0]["volume_mm3"] == pytest.approx(250.0, rel=1e-3)

    # Tolerance configurability: small 0.5 mm3 overlap passes at 1.0 mm3 and fails at 0.1 mm3
    monkeypatch.setattr(geo, "EXACT_DISTANCE_FACES", 100)
    bodies_small = {
        **bodies,
        "collider": BRepPrimAPI_MakeBox(gp_Pnt(19.5, 0, 0), gp_Pnt(20.0, 1.0, 1.0)).Shape(),  # 0.5 mm3
    }
    assert verify.undeclared_interferences(actx, bodies_small, tolerance_mm3=1.0)["ok"] is True
    tight = verify.undeclared_interferences(actx, bodies_small, tolerance_mm3=0.1)
    assert tight["ok"] is False and tight["overlaps"][0]["volume_mm3"] == pytest.approx(0.5, rel=1e-3)


def test_item12_clearances_gate_fails_on_undeclared_overlaps_and_reports_lines(tmp_path):
    """Undeclared overlaps fail the clearances gate even when all declared clearances pass (or none are declared)."""
    ver_with_overlap = {
        "clearances": {"seatA": {"a": "base", "b": "touching_cap", "interference_volume": 0.0, "gap": 0.0, "ok": True}},
        "undeclared_interferences": {
            "ok": False,
            "tolerance_mm3": 1.0,
            "pairs_total": 6,
            "pairs_aabb_overlapping": 2,
            "overlaps": [{"a": "diffuser_tunnel", "b": "ngv_ring", "volume_mm3": 6509.1}],
        },
    }
    fb = gates.evaluate(_gate_ctx(tmp_path / "with_cl", [], {"observables": {}}, ver_stage=ver_with_overlap))
    cl_gate = next(g for g in fb["gates"] if g["id"] == "clearances")
    assert cl_gate["ok"] is False
    assert cl_gate["details"]["undeclared_overlaps"][0]["volume_mm3"] == pytest.approx(6509.1)
    assert "diffuser_tunnel/ngv_ring" in cl_gate["evidence"][1]
    assert "clearances" in fb["failed"] and fb["ok"] is False

    # Even with zero declared clearances, undeclared overlaps fail the clearances gate
    ver_empty_cl = {**ver_with_overlap, "clearances": {}}
    fb_empty = gates.evaluate(_gate_ctx(tmp_path / "no_cl", [], {"observables": {}}, ver_stage=ver_empty_cl))
    cl_gate_empty = next(g for g in fb_empty["gates"] if g["id"] == "clearances")
    assert cl_gate_empty["ok"] is False and "clearances" in fb_empty["failed"]

    # Clean sweep passes clearances gate
    ver_clean = {
        "clearances": {},
        "undeclared_interferences": {"ok": True, "tolerance_mm3": 1.0, "pairs_total": 6, "pairs_aabb_overlapping": 1, "overlaps": []},
    }
    fb_clean = gates.evaluate(_gate_ctx(tmp_path / "clean", [], {"observables": {}}, ver_stage=ver_clean))
    cl_gate_clean = next(g for g in fb_clean["gates"] if g["id"] == "clearances")
    assert cl_gate_clean["ok"] is True

    # verify.lines surfaces FAIL undeclared interference
    report_lines = verify.lines(ver_with_overlap)
    assert any(ln.startswith("FAIL undeclared interference diffuser_tunnel / ngv_ring") for ln in report_lines)


# ---------------------------------------------------------------------------------------------------------------- Item 13

def test_item13_material_tables_and_sources():
    for canonical, alias in (("IN713LC", "in713lc"), ("2618-T61", "ams-4132"), ("Ti-6Al-4V", "ti64")):
        card = sc.get_material(canonical)
        assert sc.get_material(alias) == card
        assert card.sources and card.specification
        assert card.density_kg_m3 > 0 and 0 < card.poisson_ratio < 0.5

    # IN713LC (Nickel Institute / INCO Pub. 393, June 2021 + AMS 5377)
    assert sc.modulus_gpa("IN713LC", 21.0) == pytest.approx(197.0)
    assert sc.modulus_gpa("IN713LC", 830.0) == pytest.approx(152.7, abs=0.05)
    assert sc.modulus_gpa("IN713LC", 982.0) == pytest.approx(136.0)
    assert sc.cte_per_k("IN713LC", 760.0) == pytest.approx(16.2e-6)
    assert sc.conductivity_w_m_k("IN713LC", 760.0) == pytest.approx(20.0)
    assert sc.yield_strength_mpa("IN713LC", 21.0, basis="typical") == pytest.approx(750.0)
    assert sc.yield_strength_mpa("IN713LC", 21.0, basis="s_basis") == pytest.approx(690.0)
    assert sc.uts_mpa("IN713LC", 21.0, basis="s_basis") == pytest.approx(758.0)
    assert sc.uts_mpa("IN713LC", 760.0, basis="typical") == pytest.approx(950.0)

    # 2618-T61 (MIL-HDBK-5J Table 3.2.13.0(c) AMS 4132 S-basis LT & AA typical)
    assert sc.yield_strength_mpa("2618-T61", 24.0, basis="s_basis") == pytest.approx(289.58, abs=0.1)
    assert sc.uts_mpa("2618-T61", 24.0, basis="s_basis") == pytest.approx(379.21, abs=0.1)
    assert sc.yield_strength_mpa("2618-T61", 129.4, basis="s_basis") == pytest.approx(257.4, abs=0.5)
    assert sc.uts_mpa("2618-T61", 129.4, basis="s_basis") == pytest.approx(324.9, abs=0.5)
    assert sc.yield_strength_mpa("2618-T61", 165.7, basis="s_basis") == pytest.approx(206.6, abs=0.5)
    assert sc.yield_strength_mpa("2618-T61", 20.0, basis="s_basis") == pytest.approx(289.58, abs=0.1)  # RT tolerance

    # Ti-6Al-4V annealed (MIL-HDBK-5J / TIMET)
    ti = sc.get_material("Ti-6Al-4V")
    assert ti.poisson_ratio == pytest.approx(0.31)
    assert sc.modulus_gpa("Ti-6Al-4V", 20.0) == pytest.approx(110.3)
    assert sc.modulus_gpa("Ti-6Al-4V", 149.0) == pytest.approx(101.4)
    assert sc.yield_strength_mpa("Ti-6Al-4V", 130.0, basis="typical") == pytest.approx(760.0)
    assert sc.yield_strength_mpa("Ti-6Al-4V", 130.0, basis="s_basis") == pytest.approx(691.5, abs=0.5)

    # Rejects unsafe hot extrapolation by default
    with pytest.raises(ValueError, match="exceeds tabulated range"):
        sc.yield_strength_mpa("2618-T61", 260.0, basis="s_basis")


def test_item13_robinson_burst_larson_miller_and_yield_utilization():
    # Robinson burst margin (IN713LC turbine disc: 173 MPa overspeed mean hoop)
    assert sc.robinson_burst_margin(173.0, 950.0) == pytest.approx(2.096, rel=1e-3)
    assert sc.robinson_burst_margin(173.0, 758.0) == pytest.approx(1.872, rel=1e-3)
    assert sc.robinson_burst_margin(173.0, 750.0, utilization=0.8) == pytest.approx(1.862, rel=1e-3)
    with pytest.raises(ValueError):
        sc.robinson_burst_margin(0.0, 950.0)
    with pytest.raises(ValueError):
        sc.robinson_burst_margin(173.0, 950.0, utilization=1.2)

    # IN713LC Larson-Miller creep-rupture life (Pub. 393 quadratic fit)
    assert sc.in713lc_larson_miller_life_h(341.5, 800.0) == pytest.approx(1240.0, rel=0.01)
    assert sc.in713lc_larson_miller_life_h(341.5, 830.0) == pytest.approx(292.0, rel=0.01)
    assert sc.in713lc_larson_miller_life_h(341.5, 850.0) == pytest.approx(116.2, rel=0.01)
    # Lower-bound -15% cast strength knockdown (effective stress 401.8 MPa)
    assert sc.in713lc_larson_miller_life_h(341.5, 800.0, strength_knockdown=0.85) == pytest.approx(289.4, rel=0.01)
    assert sc.in713lc_larson_miller_life_h(341.5, 830.0, strength_knockdown=0.85) == pytest.approx(70.9, rel=0.01)
    assert sc.in713lc_larson_miller_life_h(341.5, 850.0, strength_knockdown=0.85) == pytest.approx(28.9, rel=0.01)
    # Life scatter factor divisor (>= 1.0)
    assert sc.in713lc_larson_miller_life_h(341.5, 830.0, scatter_factor=4.0) == pytest.approx(292.0 / 4.0, rel=0.01)
    # Lower stress increases life strongly (300 MPa at 830 C -> ~846 h typ / ~221 h lower-bound)
    assert sc.in713lc_larson_miller_life_h(300.0, 830.0) == pytest.approx(846.3, rel=0.01)
    assert sc.in713lc_larson_miller_life_h(300.0, 830.0, strength_knockdown=0.85) == pytest.approx(220.8, rel=0.01)
    with pytest.raises(ValueError, match="strength_knockdown"):
        sc.in713lc_larson_miller_life_h(341.5, 830.0, scatter_factor=0.85)

    # Yield utilization on 2618-T61 R2 bore (129.4 C): Revision A (277 MPa) > 1.0 S-basis; Revision B target (231 MPa) <= 0.90
    assert sc.yield_utilization(277.0, "2618-T61", 129.4, basis="s_basis") > 1.0
    assert sc.yield_utilization(231.0, "2618-T61", 129.4, basis="s_basis") <= 0.90
    assert sc.yield_utilization(277.0, "2618-T61", 129.4, basis="typical") < 0.85


def test_item13_calculix_material_card_formatter():
    card_k = sc.format_calculix_material_card("IN713LC", name="MIN713LC", temp_unit="K", elset="ETURBINE")
    assert "*MATERIAL, NAME=MIN713LC" in card_k
    assert "*DENSITY\n8.000000000e+03" in card_k
    assert "*ELASTIC" in card_k
    assert "1.970000000e+11,0.300000,294.15" in card_k
    assert "1.360000000e+11,0.300000,1255.15" in card_k
    assert "*EXPANSION, ZERO=2.931500000e+02" in card_k
    assert "*CONDUCTIVITY" in card_k
    assert "*SPECIFIC HEAT" in card_k
    assert "*SOLID SECTION, ELSET=ETURBINE, MATERIAL=MIN713LC" in card_k
    assert "Publication 393" in card_k

    # Verify strictly ascending temperatures in every multi-row keyword table
    lines = card_k.splitlines()
    for kw in ("*ELASTIC", "*EXPANSION", "*CONDUCTIVITY", "*SPECIFIC HEAT"):
        start = next(i for i, ln in enumerate(lines) if ln.startswith(kw)) + 1
        temps = []
        for ln in lines[start:]:
            if ln.startswith("*"):
                break
            temps.append(float(ln.split(",")[-1]))
        assert len(temps) >= 2 and temps == sorted(temps) and len(temps) == len(set(temps))

    # Celsius mode + 2618-T61 & Ti-6Al-4V cards
    card_ti = sc.format_calculix_material_card("Ti-6Al-4V", temp_unit="C", include_thermal=False)
    assert "*MATERIAL, NAME=TI_6AL_4V" in card_ti
    assert "1.103000000e+11,0.310000,20.00" in card_ti
    assert "*EXPANSION, ZERO=2.000000000e+01" in card_ti
    assert "*CONDUCTIVITY" not in card_ti

    card_al = sc.format_calculix_material_card("2618-T61", temp_unit="K")
    assert "*MATERIAL, NAME=2618_T61" in card_al
    assert "7.450000000e+10,0.330000" in card_al
    assert "2.230000000e-05" in card_al


def test_item10_measured_contract_accepts_verified_cam_rejects_unmeasured_gear():
    from opencad.assembly.simulate import measured_contract

    class _FakeModel:
        def __init__(self, **kw):
            self.__dict__.update(kw)

        def model_copy(self, *, update):
            return _FakeModel(**{**self.__dict__, **update})

    cam = _FakeModel(name="ringToPetal1", kind="cam", ratio=0.657)
    gear = _FakeModel(name="g1", kind="gear", ratio=-2.0)

    # Verified cam passes through with declared ratio
    a_cam = _FakeModel(transmissions=[cam])
    out, why = measured_contract(a_cam, {"transmissions": {"ringToPetal1": {"kind": "cam", "ok": True}}})
    assert why is None and out is not None and out.transmissions[0].ratio == pytest.approx(0.657)

    # Unverified cam is rejected
    out2, why2 = measured_contract(a_cam, {"transmissions": {"ringToPetal1": {"kind": "cam", "ok": False}}})
    assert out2 is None and "ringToPetal1" in (why2 or "")

    # Gear without ratio_measured is still rejected even if ok=True
    a_gear = _FakeModel(transmissions=[gear])
    out3, why3 = measured_contract(a_gear, {"transmissions": {"g1": {"kind": "gear", "ok": True}}})
    assert out3 is None and "g1" in (why3 or "")

    # Gear with ratio_measured adopts measured ratio
    out4, why4 = measured_contract(a_gear, {"transmissions": {"g1": {"kind": "gear", "ok": True, "ratio_measured": -2.0}}})
    assert why4 is None and out4 is not None and out4.transmissions[0].ratio == pytest.approx(-2.0)

