"""SU2 adapter and its passage meshers (OpenGrid's OH cascade, stacked OH rotor row and multizone stage of such rows):
grid spacing and folds, periodic sides, the blade slicer, the per-level artefacts and provenance, the reuse key, the
configuration, the driver's back-pressure search against a stand-in solver (no container), and short LS89 cascade and Rotor 37
passage solves (they need a running container runtime with the SU2 image; about a minute each)."""

import fnmatch
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.schemas import Simulation
from opencad.sim import runtime, su2, su2_boundary

ROOT = Path(__file__).resolve().parents[1]
LS89 = ROOT / "truth/cases/ls-89/inputs/ls89-vane.step"
RT = runtime.detect()
CONTAINER = pytest.mark.skipif(RT is None or not runtime.has_image(su2.IMAGE, RT), reason="no container runtime or SU2 image")


def test_exhausted_pressure_search_reports_the_untested_proposal_even_when_the_solver_succeeded():
    result = {"code": 5, "unresolved": {"reason": "pressure_search_exhausted", "last_attempted_pa": 123425.625, "pending_pressure_pa": 122412.625}}
    label, reason = su2.case_failure(result, "Exit Success")
    assert label == "pressure_search_exhausted" and "122412.625 Pa" in reason
    assert su2.case_failure({"code": 5}, "native exit 5") == ("numerical_failure", "native exit 5")
    assert su2.case_failure({"code": 3}, "last log")[0] == "numerical_stall"
    assert su2.case_failure({"code": 1}, "native error") == ("numerical_failure", "native error")


def test_every_passage_is_opengrids_oh_and_refuses_the_deleted_legacy_builders_settings(tmp_path):
    assert su2._topology(_sim(passage="rotor"), "rotor") == "oh" and su2._topology(_sim(), "cascade") == "oh"
    assert su2._topology(_sim(passage="stage"), "stage") == "oh"
    with pytest.raises(ValueError, match="takes no topology"):
        su2._topology(_sim(topology="oh"), "cascade")
    # a single rotor and a stage's rows: none of the legacy builder's settings, refused before the geometry is read
    for kind in ("rotor", "stage"):
        for legacy in ({"topology": "oh"}, {"section_closing_mm": 0.2}, {"gap_rows": 8}, {"mesher": "legacy"}):
            with pytest.raises(ValueError, match="OpenGrid's OH template"):
                su2._topology(_sim(passage=kind, **legacy), kind)
            r = su2.run(_sim(passage=kind, **legacy), [], None, {}, dry_root=tmp_path)
            assert r["status"] == "failed" and f"takes no {next(iter(legacy))}" in r["error"]


def test_stage_edge_table_becomes_source_backed_circular_radii():
    geom = SimpleNamespace(actx=SimpleNamespace(design_dir=ROOT / "designs/stage-35"))
    sim = SimpleNamespace(settings={
        "edge_elements_csv": json.dumps({"rotor": "sources/rotor35-elements.csv"}),
        "edge_blend_mm": 2.54,
    })
    record, source = su2.edge_regularization(geom, sim, "rotor")
    assert record["percent_span_from_tip"] == [0.0, 5.0, 10.0, 15.0, 30.0, 50.0, 70.0, 85.0, 90.0, 95.0, 100.0]
    assert record["leading_radius_mm"][0] == record["trailing_radius_mm"][0] == 0.125
    assert record["leading_radius_mm"][-1] == record["trailing_radius_mm"][-1] == 0.255
    assert record["blend_mm"] == 2.54 and source["path"] == "sources/rotor35-elements.csv"


def test_wall_face_angle_report_finds_a_nearly_flat_corner():
    points = np.array([[0, 0, 0], [1, 0, 0], [2, 0.01, 0], [0, 1, 0]], float)
    assert 170 < su2._maximum_face_angle(points, np.array([[0, 1, 2, 3]])) < 180
    assert su2._maximum_face_angle(np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float),
                                   np.array([[0, 1, 2, 3]])) == pytest.approx(90)


def test_iso_loops_slice_a_triangulated_surface_into_one_closed_loop():
    th, z = np.meshgrid(np.linspace(0, 2 * math.pi, 73)[:-1], np.linspace(0.0, 10.0, 11), indexing="ij")
    pts = np.column_stack([5.0 * np.cos(th).ravel(), 5.0 * np.sin(th).ravel(), z.ravel()])
    n_th, n_z = th.shape
    idx = np.arange(n_th * n_z).reshape(n_th, n_z)
    tris = []
    for i in range(n_th):
        j = (i + 1) % n_th
        for k in range(n_z - 1):
            tris += [[idx[i, k], idx[j, k], idx[j, k + 1]], [idx[i, k], idx[j, k + 1], idx[i, k + 1]]]
    loops = su2._iso_loops(pts, np.array(tris), pts[:, 2] - 4.3)
    assert len(loops) == 1 and len(loops[0]) == 2 * n_th  # each quad's two triangles: its vertical edge and its diagonal
    assert np.allclose(loops[0][:, 2], 4.3) and np.allclose(np.hypot(loops[0][:, 0], loops[0][:, 1]), 5.0, rtol=0.01)


def test_ranks_follow_the_cells_and_fit_the_cores():
    assert su2._rank_split([1.0, 2.0, 3.0], 12) == [2, 4, 6]
    r = su2._rank_split([1.0, 1.0, 50.0], 8)
    assert sum(r) == 8 and min(r) >= 1 and r[2] == max(r)


def _sim(**settings):
    return Simulation.model_validate({"id": "s", "physics": "cfd_compressible", "solver": "su2", "cases": ["a"], "bodies": ["air", "vane"],
                                      "settings": {"passage": "cascade", "pitch_mm": 57.5, **settings}, "refinement": [1.0]})


def _case(**kw):
    return {"p0": 143500.0, "t0": 420.0, "p_out": 90405.0, "mdot": None, "tu": 1.0, "angle": 0.0, "t_wall": None, "rpm": None, **kw}


@pytest.mark.parametrize(("settings", "override"), [({}, {}), ({"max_tangential_mm": 2}, {}),
                                                   ({"max_tangential_mm": 0.8}, {"max_tangential_mm": 0.8})])
def test_tangential_request_keeps_core_and_refinement_independent_in_cascade_and_rows(monkeypatch, settings, override):
    import opengrid

    sim = _sim(hmax_mm=2.0, **settings)
    sp = su2._spacing(sim)
    expected = override.get("max_tangential_mm", 2.0)
    assert sp.at(0.5).tangential == expected * 0.5
    assert sp.at(0.5).hmax == 1.0
    spec = su2._row_spec(sp, 0.5, sim, -10, 80)
    assert spec["refinement_factor"] == 2.0
    assert spec["spacing"]["max_tangential_m"] == expected * 1e-3
    assert spec["spacing"]["core_m"] == 0.002

    def capture(points, unit, inlet, outlet, pitch, spacing, level, profile, *, max_cells, **kwargs):
        assert spacing == (0.002, 2.0, 1.18, 0.05, 2.0) and level == 0.5
        assert kwargs == override
        raise StopIteration

    monkeypatch.setattr(opengrid, "mesh_cascade", capture)
    with pytest.raises(StopIteration):
        su2.cascade_mesh(np.empty((0, 2)), -10, 80, 25, sp, 0.5, source={})


@pytest.mark.parametrize("value", [0, -0.8, float("inf"), float("nan"), True, "wide"])
def test_invalid_tangential_setting_is_refused_before_geometry(tmp_path, value):
    result = su2.run(_sim(max_tangential_mm=value), [], None, {}, dry_root=tmp_path)
    assert result["status"] == "failed" and "max_tangential_mm" in result["error"]


def test_the_reuse_key_ignores_how_a_solve_got_there_but_not_where_it_stops():
    sim, meta, gs = _sim(), {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    cold = su2.config(_case(), meta, sim, gs, warm=False, rotor=None)
    warm = su2.config(_case(), meta, _sim(cfl=5, iterations=20000), gs, warm=True, rotor=None)
    assert su2.solve_key("m", cold) == su2.solve_key("m", warm)
    stricter = su2.config(_case(), meta, _sim(cauchy_eps=1e-8), gs, warm=False, rotor=None)
    assert su2.solve_key("m", stricter) != su2.solve_key("m", cold)
    assert su2.solve_key("m", su2.config(_case(p_out=90000.0), meta, sim, gs, warm=False, rotor=None)) != su2.solve_key("m", cold)


def test_the_cfl_floor_and_the_linear_solver_are_settings_whose_defaults_write_the_frozen_lines(tmp_path, monkeypatch):
    meta, gs = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    base = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    assert "CFL_ADAPT_PARAM= ( 0.5, 1.1, 2.5, 20 )" in base
    assert "LINEAR_SOLVER_ERROR= 1E-4" in base and "LINEAR_SOLVER_ITER= 10" in base
    fast = su2.config(_case(), meta, _sim(cfl_min=100, cfl_max=200, cfl_linear_tol=0.02, linear_solver_error=0.01, linear_solver_iter=30), gs,
                      warm=False, rotor=None)
    assert "CFL_ADAPT_PARAM= ( 0.5, 1.1, 100, 200, 0.02 )" in fast
    assert "LINEAR_SOLVER_ERROR= 0.01" in fast and "LINEAR_SOLVER_ITER= 30" in fast
    assert su2.solve_key("m", fast) != su2.solve_key("m", base)  # the linear solver is part of the method
    assert su2.solve_key("m", su2.config(_case(), meta, _sim(cfl_min=100, cfl_max=200), gs, warm=False, rotor=None)) == su2.solve_key("m", base)
    slower = _driver_functions(tmp_path, monkeypatch)["slower"]
    assert "CFL_ADAPT_PARAM= ( 0.5, 1.1, 50, 100, 0.02 )" in slower(fast, 0.5)  # a retry halves floor and ceiling, keeps the tolerance


def test_multigrid_is_off_by_default_and_writes_its_levels_and_the_coarse_giles_key_when_set():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    base = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    assert "MGLEVEL" not in base and "MG_" not in base and not su2.patched(base)
    assert su2.config(_case(), meta, _sim(multigrid=0), gs, warm=False, rotor=None) == base
    mg = su2.config(_case(), meta, _sim(multigrid=3), gs, warm=False, rotor=None)
    assert [ln for ln in mg.splitlines() if ln.startswith("MG")] == ["MGLEVEL= 3", "MGCYCLE= V_CYCLE", "MG_GILES_COARSE_BC= FROZEN_STATE"]
    assert su2.patched(mg) and [ln for ln in mg.splitlines() if not ln.startswith("MG")] == base.splitlines()
    assert su2.solve_key("m", mg) != su2.solve_key("m", base)
    full = su2.multigrid_lines({"multigrid": {"levels": 2, "cycle": "w", "pre_smooth": [1, 2, 2], "post_smooth": 1,
                                              "damp_restriction": 0.75, "giles_coarse": "none"}})
    assert full == ["MGLEVEL= 2", "MGCYCLE= W_CYCLE", "MG_PRE_SMOOTH= ( 1, 2, 2 )", "MG_POST_SMOOTH= ( 1, 1, 1 )",
                    "MG_DAMP_RESTRICTION= 0.75", "MG_GILES_COARSE_BC= NONE"]
    for bad, match in (({"levels": 3, "smooth": 1}, "multigrid takes"), ({"levels": 5}, "levels 1..4"), (True, "level count"),
                       ({"levels": 2, "pre_smooth": [1, 2]}, "3 counts"), ({"levels": 2, "damp_prolongation": 0.0}, r"\(0, 1\]")):
        with pytest.raises(ValueError, match=match):
            su2.multigrid_lines({"multigrid": bad})


def test_every_default_uses_one_patch_set_and_a_patch_key_refuses_an_unqualified_explicit_image():
    assert su2.solver_image({}, False, False) == su2.IMAGE and su2.solver_image({}, True, False) == su2.REMOTE_IMAGE
    assert su2.solver_image({}, False, True) == su2.IMAGE and su2.solver_image({}, True, True) == su2.REMOTE_IMAGE
    assert su2.solver_image({"image": su2.IMAGE}, False, True) == su2.IMAGE
    assert su2.solver_image({"image": su2.IMAGE}, False, False) == su2.IMAGE
    with pytest.raises(ValueError, match="requires the OpenCAD SU2 patch set"):
        su2.solver_image({"image": "registry.example/su2:stock"}, True, True)
    assert su2.patchset_of(su2.REMOTE_IMAGE) == su2.PATCHSET == su2.patchset_of(su2.IMAGE)
    assert su2.patchset_of("registry.example/cfd-worker-su2@sha256:" + "a" * 64) == su2.PATCHSET
    assert su2.patchset_of("registry.example/su2:stock") is None
    assert len(su2.PATCHSET["patches"]) == 11
    _, plain = su2.method_metadata(_sim(), "rotor", su2.REMOTE_IMAGE)
    model, notes = su2.method_metadata(_sim(multigrid=3), "rotor", su2.PATCHED_REMOTE_IMAGE)
    assert "8.5.0-oc1" in model and len(notes) == len(plain) + 1
    assert "3 coarse levels in a V CYCLE" in notes[-1] and "FROZEN_STATE" in notes[-1] and "8.5.0-oc1" in notes[-1]


def test_moving_wall_rothalpy_energy_defaults_on_for_rotating_passages_and_requires_patchset():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    # Stationary cascades stay free of patch-only keys by default.
    cascade_default = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    assert "MOVING_WALL_ROTHALPY_ENERGY" not in cascade_default
    assert not su2.patched(cascade_default)
    cascade_opt_in = su2.config(_case(), meta, _sim(moving_wall_rothalpy_energy=True), gs, warm=False, rotor=None)
    assert "MOVING_WALL_ROTHALPY_ENERGY= YES" in cascade_opt_in
    assert su2.patched(cascade_opt_in)

    # Rotating passages (rotor and stage) enable patch 0010 by default, with explicit False opt-out.
    rotor_meta = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    rotor_default = su2.config(_case(rpm=17188.7), rotor_meta, _sim(passage="rotor"), gs, warm=False, rotor=rotor)
    assert "MOVING_WALL_ROTHALPY_ENERGY= YES" in rotor_default
    assert su2.patched(rotor_default)
    rotor_opt_out = su2.config(_case(rpm=17188.7), rotor_meta, _sim(passage="rotor", moving_wall_rothalpy_energy=False), gs,
                               warm=False, rotor=rotor)
    assert "MOVING_WALL_ROTHALPY_ENERGY" not in rotor_opt_out
    assert not su2.patched(rotor_opt_out)
    assert su2.solve_key("m", rotor_default) != su2.solve_key("m", rotor_opt_out)

    stage_markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
                     "mixin2", "blade2", "hub2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    stage_master, stage_zones = su2.stage_config(
        _case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": stage_markers}, _sim(passage="stage"), gs,
        warm=False, rows=_rows(),
    )
    assert "MOVING_WALL_ROTHALPY_ENERGY= YES" in stage_master
    assert "MOVING_WALL_ROTHALPY_ENERGY= YES" in stage_zones["zone_1.cfg"]
    assert "MOVING_WALL_ROTHALPY_ENERGY" not in stage_zones["zone_2.cfg"]
    stage_off, stage_zones_off = su2.stage_config(
        _case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": stage_markers},
        _sim(passage="stage", moving_wall_rothalpy_energy=False), gs, warm=False, rows=_rows(),
    )
    assert "MOVING_WALL_ROTHALPY_ENERGY" not in stage_off
    assert all("MOVING_WALL_ROTHALPY_ENERGY" not in cfg for cfg in stage_zones_off.values())

    with pytest.raises(ValueError, match="requires the OpenCAD SU2 patch set"):
        su2.solver_image({"image": "registry.example/su2:stock"}, True, su2.patched(rotor_default))
    assert su2.solver_image({"image": "registry.example/su2:stock"}, True, su2.patched(rotor_opt_out)) == "registry.example/su2:stock"

    _, cascade_notes = su2.method_metadata(_sim(), "cascade", su2.IMAGE)
    _, rotor_notes = su2.method_metadata(_sim(passage="rotor"), "rotor", su2.IMAGE)
    _, rotor_off_notes = su2.method_metadata(_sim(passage="rotor", moving_wall_rothalpy_energy=False), "rotor", su2.IMAGE)
    assert not any("MOVING_WALL_ROTHALPY_ENERGY" in note for note in cascade_notes)
    assert any("MOVING_WALL_ROTHALPY_ENERGY= YES" in note for note in rotor_notes)
    assert not any("MOVING_WALL_ROTHALPY_ENERGY" in note for note in rotor_off_notes)
    assert "moving_wall_rothalpy_energy" in su2.DOC

    with pytest.raises(TypeError, match="moving_wall_rothalpy_energy must be a boolean"):
        su2.config(_case(), meta, _sim(moving_wall_rothalpy_energy="yes"), gs, warm=False, rotor=None)


def test_the_turbulence_and_transition_models_are_settings_and_part_of_the_reuse_key():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    sst = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    lm = su2.config(_case(), meta, _sim(transition_model="LM"), gs, warm=False, rotor=None)
    sa = su2.config(_case(), meta, _sim(turbulence_model="sa"), gs, warm=False, rotor=None)
    enhanced = su2.config(_case(), meta, _sim(sst_options="V2003m,KATO-LAUNDER"), gs, warm=False, rotor=None)
    equips = su2.config(
        _case(), meta, _sim(sst_options="UQ", uq_component=2, uq_permute=True, uq_urlx=0.1, uq_delta_b=1.0),
        gs, warm=False, rotor=None,
    )
    assert "KIND_TURB_MODEL= SST" in sst and "KIND_TRANS_MODEL" not in sst
    assert "KIND_TURB_MODEL= SST" in lm and "KIND_TRANS_MODEL= LM" in lm and "LM_OPTIONS= ( MENTER_LANGTRY )" in lm
    assert "KIND_TURB_MODEL= SA" in sa
    assert "SST_OPTIONS= V2003m, KATO-LAUNDER" in enhanced
    assert "SST_OPTIONS= UQ" in equips and "UQ_COMPONENT= 2" in equips and "UQ_PERMUTE= YES" in equips
    assert len({su2.solve_key("m", t) for t in (sst, lm, sa, enhanced, equips)}) == 5
    for bad in ({"turbulence_model": "kepsilon"}, {"transition_model": "LM", "turbulence_model": "SA"},
                {"sst_options": "NOT-A-MODEL"}, {"sst_options": "KATO-LAUNDER", "turbulence_model": "SA"}):
        with pytest.raises(ValueError):
            su2.config(_case(), meta, _sim(**bad), gs, warm=False, rotor=None)
    with pytest.raises(ValueError, match="EQUiPS"):
        su2.config(_case(), meta, _sim(sst_options="UQ", uq_component=4), gs, warm=False, rotor=None)


def test_sa_rotation_option_has_exact_su2_spelling_and_method_and_solve_identity():
    meta = {"markers": ["inlet", "outlet", "blade", "hub", "hub_static", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(rpm=17188.7)
    base_sim = _sim(passage="rotor", turbulence_model="SA")
    base = su2.config(case, meta, base_sim, su2.gas(base_sim), warm=False, rotor=rotor)
    assert su2.config(case, meta, _sim(passage="rotor", turbulence_model="SA", sa_options=""),
                      su2.gas(base_sim), warm=False, rotor=rotor) == base

    rotation_sim = _sim(passage="rotor", turbulence_model="SA", sa_options="rotation")
    rotation = su2.config(case, meta, rotation_sim, su2.gas(rotation_sim), warm=False, rotor=rotor)
    assert [line for line in rotation.splitlines() if not line.startswith("SA_OPTIONS=")] == base.splitlines()
    assert [line for line in rotation.splitlines() if line.startswith("SA_OPTIONS=")] == ["SA_OPTIONS= ROTATION"]
    assert su2.solve_key("mesh", rotation) != su2.solve_key("mesh", base)
    model, assumptions = su2.method_metadata(rotation_sim, "rotor", su2.IMAGE)
    assert "Spalart-Allmaras (SA) [ROTATION]" in model
    assert "Spalart-Allmaras (SA) [ROTATION]" in assumptions[0]

    for bad in (
        {"turbulence_model": "SST", "sa_options": "ROTATION"},
        {"turbulence_model": "SA", "sa_options": "NEGATIVE"},
        {"turbulence_model": "SA", "sa_options": "ROTATION,ROTATION"},
    ):
        with pytest.raises(ValueError, match="sa_options"):
            su2.config(case, meta, _sim(passage="rotor", **bad), su2.gas(base_sim), warm=False, rotor=rotor)


def test_rotor_marker_temperatures_keep_only_the_shroud_isothermal_and_preserve_legacy_bytes():
    meta = {"markers": ["inlet", "outlet", "blade", "hub", "hub_static", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(rpm=17188.7)
    base_sim = _sim(passage="rotor")
    base = su2.config(case, meta, base_sim, su2.gas(base_sim), warm=False, rotor=rotor)
    empty_sim = _sim(passage="rotor", wall_temperatures_k="{}")
    assert su2.config(case, meta, empty_sim, su2.gas(empty_sim), warm=False, rotor=rotor) == base
    assert "MARKER_HEATFLUX= ( blade, 0.0, hub, 0.0, hub_static, 0.0, shroud, 0.0 )" in base

    partial_sim = _sim(passage="rotor", wall_temperatures_k='{"shroud": 288.15}')
    partial = su2.config(case, meta, partial_sim, su2.gas(partial_sim), warm=False, rotor=rotor)
    expected = base.replace(
        "MARKER_HEATFLUX= ( blade, 0.0, hub, 0.0, hub_static, 0.0, shroud, 0.0 )",
        "MARKER_ISOTHERMAL= ( shroud, 288.15 )\n"
        "MARKER_HEATFLUX= ( blade, 0.0, hub, 0.0, hub_static, 0.0 )",
    )
    assert partial == expected
    assert su2.solve_key("mesh", partial) != su2.solve_key("mesh", base)

    legacy = su2.config(_case(rpm=17188.7, t_wall=288.15), meta, base_sim, su2.gas(base_sim), warm=False, rotor=rotor)
    assert "MARKER_ISOTHERMAL= ( blade, 288.15, hub, 288.15, hub_static, 288.15, shroud, 288.15 )" in legacy
    assert "MARKER_HEATFLUX" not in legacy


def test_stage_logical_shroud_temperature_expands_per_zone_and_leaves_blades_and_hubs_adiabatic():
    markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
               "mixin2", "blade2", "hub2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    meta = {"markers": markers}
    case = _case(p_out=None, mdot_passage=0.5, rpm=17188.7)
    base_sim = _sim(passage="stage")
    base, base_zones = su2.stage_config(case, meta, base_sim, su2.gas(base_sim), warm=False, rows=_rows())
    empty_sim = _sim(passage="stage", wall_temperatures_k="{}")
    assert su2.stage_config(case, meta, empty_sim, su2.gas(empty_sim), warm=False, rows=_rows()) == (base, base_zones)

    partial_sim = _sim(passage="stage", wall_temperatures_k='{"shroud": 288.15}')
    partial, zones = su2.stage_config(case, meta, partial_sim, su2.gas(partial_sim), warm=False, rows=_rows())
    assert "MARKER_ISOTHERMAL= ( shroud1, 288.15, shroud2, 288.15 )" in partial
    assert "MARKER_HEATFLUX= ( blade1, 0.0, hub1, 0.0, blade2, 0.0, hub2, 0.0 )" in partial
    assert zones == base_zones
    assert su2.solve_key("mesh", partial) != su2.solve_key("mesh", base)


@pytest.mark.parametrize(
    "setting, match",
    [
        ("[]", "JSON mapping"),
        ("{", "JSON mapping"),
        ('{"casing": 288.15}', "logical wall marker"),
        ('{"hub_static": 288.15}', "logical wall marker"),
        ('{"shroud": 0}', "greater than zero"),
        ('{"shroud": -1}', "greater than zero"),
        ('{"shroud": NaN}', "greater than zero"),
        ('{"shroud": true}', "greater than zero"),
    ],
)
def test_marker_wall_temperatures_refuse_bad_maps_markers_and_kelvin(setting, match):
    meta = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    sim = _sim(passage="rotor", wall_temperatures_k=setting)
    with pytest.raises((TypeError, ValueError), match=match):
        su2.config(_case(rpm=17188.7), meta, sim, su2.gas(sim), warm=False, rotor=rotor)


def test_marker_wall_temperatures_refuse_cascade_and_all_wall_conflicts():
    cascade_meta = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}
    cascade = _sim(wall_temperatures_k='{"blade": 288.15}')
    with pytest.raises(ValueError, match="rotor and stage"):
        su2.config(_case(), cascade_meta, cascade, su2.gas(cascade), warm=False, rotor=None)

    rotor_meta = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    sim = _sim(passage="rotor", wall_temperatures_k='{"shroud": 288.15}')
    with pytest.raises(ValueError, match="cannot be combined"):
        su2.config(_case(rpm=17188.7, t_wall=300.0), rotor_meta, sim, su2.gas(sim), warm=False, rotor=rotor)


def test_spatial_fourier_enables_nonreflecting_modes_and_nonzero_fourier_relaxation():
    meta = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}
    base = su2.config(_case(), meta, _sim(), su2.gas(_sim()), warm=False, rotor=None)
    fourier = su2.config(_case(), meta, _sim(spatial_fourier=True), su2.gas(_sim()), warm=False, rotor=None)
    assert "SPATIAL_FOURIER= NO" in base and "0, 1, 0 )" in base
    assert "SPATIAL_FOURIER= YES" in fourier and "0, 1, 1 )" in fourier
    assert su2.solve_key("mesh", base) != su2.solve_key("mesh", fourier)
    with pytest.raises(ValueError):
        su2.config(_case(), meta, _sim(spatial_fourier=True, giles_fourier_relaxation=1.1),
                   su2.gas(_sim()), warm=False, rotor=None)


def test_stock_giles_mass_flow_outlet_is_an_explicit_nonzero_diagnostic_and_preserves_default_bytes():
    meta = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(p_out=None, mdot=20.52, mdot_passage=20.52 / 36, rpm=17188.7)
    default_sim = _sim(passage="rotor")
    default = su2.config(case, meta, default_sim, su2.gas(default_sim), warm=False, rotor=rotor)
    disabled_sim = _sim(passage="rotor", giles_mass_flow_outlet=False)
    assert su2.config(case, meta, disabled_sim, su2.gas(disabled_sim), warm=False, rotor=rotor) == default

    sim = _sim(passage="rotor", giles_mass_flow_outlet=True, giles_mass_flow_gain=0.25)
    treatment = su2_boundary.from_settings(sim.settings)
    assert treatment.kind == "giles-mass-flow" and treatment.role == "diagnostic" and treatment.mass_flow_gain == 0.25
    assert treatment.record()["cache_namespace"] == "diagnostics" and not treatment.record()["scorable"]
    cfg = su2.config(case, meta, sim, su2.gas(sim), warm=False, rotor=rotor)
    exact = ("MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 143500, 420, 1, 0, 0.0, 1, 0, "
             "outlet, MASS_FLOW_OUTLET, 0.57, 0.25, 0.0, 0.0, 0.0, 1, 0 )")
    assert exact in cfg and "STATIC_PRESSURE_1D" not in cfg
    assert su2.solve_key("mesh", cfg) != su2.solve_key("mesh", default)
    other = su2.config(case, meta, _sim(passage="rotor", giles_mass_flow_outlet=True, giles_mass_flow_gain=0.1),
                       su2.gas(sim), warm=False, rotor=rotor)
    assert su2.solve_key("mesh", cfg) != su2.solve_key("mesh", other)
    _, assumptions = su2.method_metadata(sim, "rotor", su2.IMAGE)
    assert any("diagnostic-only stock SU2 8.5" in text and "does not qualify" in text for text in assumptions)


@pytest.mark.parametrize(
    "settings",
    [
        {"giles_mass_flow_outlet": True},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": 0.0},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": -0.1},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": float("nan")},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": float("inf")},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": True},
        {"giles_mass_flow_gain": 0.1},
        {"giles_mass_flow_outlet": "yes", "giles_mass_flow_gain": 0.1},
        {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": 0.1, "spatial_fourier": True},
    ],
)
def test_giles_mass_flow_outlet_refuses_missing_zero_or_incompatible_gain(settings):
    with pytest.raises((TypeError, ValueError), match="giles_mass_flow|Giles mass-flow"):
        su2_boundary.from_settings(settings)


def test_giles_mass_flow_outlet_refuses_cascade_and_fixed_pressure_cases():
    meta = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}
    settings = {"giles_mass_flow_outlet": True, "giles_mass_flow_gain": 0.1}
    with pytest.raises(ValueError, match="rotor or stage"):
        su2.config(_case(p_out=None, mdot_passage=0.57), meta, _sim(**settings), su2.gas(_sim()), warm=False, rotor=None)
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    sim = _sim(passage="rotor", **settings)
    for case in (_case(rpm=17188.7), _case(p_out=None, mdot_passage=0.57, p_fixed=135000.0, rpm=17188.7)):
        with pytest.raises(ValueError, match="target-flow case"):
            su2.config(case, meta, sim, su2.gas(sim), warm=False, rotor=rotor)
        with pytest.raises(ValueError, match="target-flow case"):
            su2.target_controls(case, sim)


def test_measured_outlet_profile_is_typed_diagnostic_only_and_cannot_use_prediction_cache():
    with pytest.raises(ValueError, match="diagnostic"):
        su2_boundary.from_settings({"outlet_pressure_profile": "measured.csv"})
    treatment = su2_boundary.from_settings(
        {"outlet_pressure_profile": "measured.csv", "outlet_profile_diagnostic": True,
         "outlet_profile_source": "published LS89 outlet taps"}
    )
    record = treatment.record()
    assert treatment.kind == "measured-profile" and not record["scorable"]
    assert record["cache_namespace"] == "diagnostics"
    with pytest.raises(ValueError, match="isolated"):
        su2.config(
            _case(),
            {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5},
            _sim(outlet_pressure_profile="measured.csv", outlet_profile_diagnostic=True),
            su2.gas(_sim()),
            warm=False,
            rotor=None,
        )


def test_method_provenance_reports_the_effective_model_topology_leak_and_image():
    sim = _sim(passage="rotor", topology="oh", turbulence_model="SA")
    leak = {"row": 1, "mass_flow_kgs": 0.0505, "gap_mm": 0.75}
    model, assumptions = su2.method_metadata(
        sim, "rotor", "registry.example/su2:8.6.0@sha256:abc", leak=leak, clearance_mm=0.342
    )
    assert "SU2 8.6.0" in model and "Spalart-Allmaras (SA)" in model and "k-omega SST" not in model
    text = "\n".join(assumptions)
    assert "structured O-H grid" in text and "0.0505 kg/s" in text and "0.75 mm" in text and "0.342 mm" in text
    assert "(OpenGrid OH grid)" in model and "opengrid.mesh_row" in text and "v5 construction" in text and "opengrid.intake" in text
    assert "nominal strip's area" in text  # a single rotor's leak (D66)
    _, stage = su2.method_metadata(_sim(passage="stage"), "stage", su2.IMAGE, leak=leak)
    text = "\n".join(stage)
    assert "opengrid.mesh_row" in text and "multizone mesh by OpenGrid's writer" in text  # a stage's rows are OpenGrid's
    assert "0.0505 kg/s" in text and "nominal strip's area" in text  # and its leak the nominal strip (D70)
    transition_model, transition_assumptions = su2.method_metadata(_sim(transition_model="LM"), "cascade", su2.IMAGE)
    assert "k-omega SST with Langtry-Menter transition" in transition_model
    assert "fully turbulent" not in "\n".join(transition_assumptions)
    assert "(OpenGrid OH grid)" in transition_model and "OpenGrid's OH template" in "\n".join(transition_assumptions)


def test_stationary_cascade_sampling_writes_only_surface_on_its_requested_cadence():
    meta = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}
    def cfg(warm=False, level=1.0, **settings):
        sim = _sim(**settings)
        return su2.config(_case(t_wall=301.15), meta, sim, su2.gas(sim), rotor=None, warm=warm, level=level)
    for warm in (False, True):
        base = cfg(warm, 0.5)
        sampling = cfg(warm, 0.5, cascade_surface_interval=37)
        assert sampling == base.replace("OUTPUT_WRT_FREQ= 16000\n",
                                       "OUTPUT_WRT_FREQ= ( 16000, 37 )\nWRT_SURFACE_OVERWRITE= NO\n")
        assert "OUTPUT_FILES= ( RESTART, SURFACE_TECPLOT_ASCII )" in sampling
        assert "WRT_RESTART_OVERWRITE" not in sampling
        assert "*/surface_flow_*.dat" in su2.PULL
        assert su2.solve_key("mesh", base) != su2.solve_key("mesh", sampling)
        assert su2.solve_key("mesh", sampling) != su2.solve_key("mesh", cfg(warm, 0.5, cascade_surface_interval=38))
    old = cfg()
    monitored = cfg(cascade_surface_convergence=True)
    assert su2.solve_key("m", old) == su2.solve_key("m", cfg(min_iterations=2000))
    assert su2.solve_key("m", monitored) != su2.solve_key("m", cfg(cascade_surface_convergence=True, min_iterations=2000))
    sampled = cfg(cascade_surface_interval=20)
    assert su2.solve_key("m", sampled) == su2.solve_key("m", cfg(cascade_surface_interval=20, iterations=20000))


@pytest.mark.parametrize("invalid", [0, -1, None, True, False, 2.5, "3", 2**64])
def test_invalid_stationary_cascade_surface_interval(invalid):
    with pytest.raises(ValueError, match="positive unsigned integer"):
        su2.cascade_surface_interval({"cascade_surface_interval": invalid}, "cascade")


def test_rotating_passages_reject_stationary_surface_sampling():
    sim = _sim(cascade_surface_interval=40)
    with pytest.raises(ValueError, match="stationary cascade"):
        su2.config(_case(), {}, sim, su2.gas(sim), warm=True, rotor={})
    with pytest.raises(ValueError, match="stationary cascade"):
        su2.stage_config(_case(), {}, sim, su2.gas(sim), warm=True, rows=[{}, {}])


def test_cascade_surface_samples_require_the_requested_timeline_and_terminal_alias(tmp_path):
    history = tmp_path / "history.csv"
    history.write_text("Inner_Iter,HF\n0,1\n1,2\n2,3\n3,4\n4,5\n5,6\n")
    def surface(index):
        return (f'VARIABLES = "x","y","Pressure"\nZONE NODES= 2, ELEMENTS= 1, DATAPACKING=POINT, ZONETYPE=FELINESEG\n'
                f'0 0 {index}\n1 0 {index}\n1 2\n').encode()

    for index in (2, 4, 5, 20):  # the last file cannot belong to this accepted native history
        (tmp_path / f"surface_flow_{index:06d}.dat").write_bytes(surface(index))
    (tmp_path / "surface_flow.dat").write_bytes(surface(5))
    expected = [f"surface_flow_{index:06d}.dat" for index in (2, 4, 5)]
    assert su2.cascade_surface_samples(tmp_path, 2) == expected
    assert su2.cascade_surface_samples(tmp_path, 20) == [expected[-1]]
    path = tmp_path / expected[0]
    # A shortened point, a missing face, a partial face, and an out-of-range vertex.
    for damaged in (surface(2).replace(b"1 0 2", b"1 0"), surface(2)[:-4], surface(2)[:-2],
                    surface(2).replace(b"1 2\n", b"1 3\n")):
        path.write_bytes(damaged)
        with pytest.raises(ValueError, match="000002"):
            su2.cascade_surface_samples(tmp_path, 2)
    path.unlink()
    with pytest.raises(ValueError, match="000002"):
        su2.cascade_surface_samples(tmp_path, 2)
    (tmp_path / "surface_flow.dat").write_bytes(b"another run")
    with pytest.raises(ValueError, match="terminal numbered"):
        su2.cascade_surface_samples(tmp_path, 20)
    history.write_text("Inner_Iter,HF\n0,1\n2,3\n")
    with pytest.raises(ValueError, match="consecutive"):
        su2.cascade_surface_samples(tmp_path, 20)


def test_stationary_cascade_surface_convergence_reads_global_flow_and_blade_outputs():
    meta = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}
    sim = _sim(cascade_surface_convergence=True)
    for wall, fields in [(None, "SURFACE_MASSFLOW, FORCE_X, FORCE_Y"),
                         (301.15, "SURFACE_MASSFLOW, FORCE_X, FORCE_Y, TOTAL_HEATFLUX")]:
        case = _case(t_wall=wall)
        for warm in (False, True):
            old = su2.config(case, meta, _sim(), su2.gas(sim), warm=warm, rotor=None)
            new = su2.config(case, meta, sim, su2.gas(sim), warm=warm, rotor=None)
            assert "MARKER_ANALYZE= ( outlet )" in new and "MARKER_MONITORING= ( blade )" in new
            assert f"CONV_FIELD= ( {fields} )" in new
            assert f"HISTORY_OUTPUT= ( ITER, RMS_RES, TURBO_PERF, {fields}, CAUCHY )" in new
            assert "CONV_FIELD= ( MassFlowOut_1 )" in old and "MARKER_ANALYZE" not in old
            assert su2.solve_key("mesh", new) != su2.solve_key("mesh", old)
    with pytest.raises(ValueError, match="requires a boolean"):
        su2.config(_case(), meta, _sim(cascade_surface_convergence="false"), su2.gas(sim), warm=True, rotor=None)
    with pytest.raises(ValueError, match="stationary cascade"):
        su2.config(_case(), meta, sim, su2.gas(sim), warm=True, rotor={})
    with pytest.raises(ValueError, match="stationary cascade"):
        su2.stage_config(_case(), meta, sim, su2.gas(sim), warm=True, rows=[{}, {}])


def test_cascade_surface_report_requires_matching_native_deck_and_each_verdict():
    meta = {"markers": ["inlet", "outlet", "blade", "periodic1", "periodic2"], "pitch_mm": 57.5}
    sim = _sim(cascade_surface_convergence=True, min_iterations=1500, cauchy_window=1000, cauchy_eps=1e-7)
    config = su2.config(_case(t_wall=301.15), meta, sim, su2.gas(sim), warm=True, rotor=None)
    hot, start, window, eps = su2.cascade_surface_criteria(config)
    assert (hot, start, window, eps) == (True, 1500, 1000, 1e-7)
    criteria = (start, window, eps)
    log = ("Begin convergence monitoring at iteration 1500.\nNumber of Cauchy elements: 1000.\n"
           "Cauchy series min. value: 1e-07.\nSolver Exit\nAll convergence criteria satisfied.\n")
    h = {"Inner_Iter": np.arange(1501)}
    for name in ("Avg_Massflow", "CFx", "CFy", "HF"):
        h[f"Cauchy[{name}]"] = np.full(1501, 3.1234567e-8)
        log += f"| Cauchy[{name}]| 3.12346e-08| < 1e-07| Yes|\n"
    assert su2.cascade_surface_report(log, h, isothermal=hot, criteria=criteria)["passed"]
    for wrong in ((2500, 1000, eps), (1500, 500, eps), (1500, 1000, 1e-9)):
        assert not su2.cascade_surface_report(log, h, isothermal=hot, criteria=wrong)["passed"]
    terminal = {k: values[-1:] for k, values in h.items()}
    assert not su2.cascade_surface_report(log, terminal, isothermal=hot, criteria=criteria)["eligible"]
    assert su2.cascade_surface_report(log, terminal, isothermal=hot, criteria=criteria, terminal_only=True)["passed"]
    short = {**terminal, "Inner_Iter": [20]}
    assert not su2.cascade_surface_report(log, short, isothermal=hot, criteria=criteria, terminal_only=True)["eligible"]
    drift = log.replace("Cauchy[HF]| 3.12346e-08| < 1e-07| Yes", "Cauchy[HF]| 2e-06| < 1e-07| No")
    h["Cauchy[HF]"][-1] = 2e-6
    assert not su2.cascade_surface_report(drift, h, isothermal=hot, criteria=criteria)["passed"]
    assert not su2.cascade_surface_report(log, h, isothermal=hot, criteria=criteria)["passed"]
    assert not su2.cascade_surface_report("", h, isothermal=hot, criteria=criteria)["passed"]
    with pytest.raises(ValueError, match="surface convergence"):
        su2.cascade_surface_criteria(config.replace("MARKER_MONITORING= ( blade )", "MARKER_MONITORING= ( inlet )"))
    with pytest.raises(ValueError, match="surface convergence"):
        su2.cascade_surface_criteria(config.replace(", TOTAL_HEATFLUX", ""))


def test_cascades_and_rotors_keep_the_edge_limiter_active():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    cascade = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    assert "LIMITER_ITER= 999999" in cascade and "STATIC_PRESSURE_1D, 90405" in cascade
    assert "MARKER_PERIODIC= ( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0575, 0 )" in cascade
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    r = su2.config(_case(p_out=None, mdot_passage=0.57, rpm=17188.7), meta, _sim(passage="rotor"), gs, warm=False, rotor=rotor)
    assert "LIMITER_ITER= 999999" in r and "RAMP_MOTION_FRAME= YES" in r and "MARKER_SHROUD= ( shroud )" in r
    assert "ROTATION_RATE= 0 0 1799.99" in r and ", 0, 0, 10, 0.0, 0.0, 0.0 )" in r
    assert "STATIC_PRESSURE_1D, 143500" in r  # a target-mass-flow case starts its search from the inlet total pressure
    assert su2.target_controls(_case(p_out=None, mdot_passage=0.57), _sim())["target"] == 0.57
    assert su2.target_controls(_case(), _sim()) == {"p_out": 90405.0}


def test_a_fixed_back_pressure_holds_a_target_case_at_one_outlet_pressure_in_the_target_cases_configuration():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    values = {"speedRpm": 17188.7, "inletTotalPressurePa": 101325.0, "inletTotalTemperatureK": 288.15}
    peak = SimpleNamespace(id="peak", values={**values, "massFlowKgs": 20.52})
    searched_sim, held_sim = _sim(passage="rotor"), _sim(passage="rotor", back_pressure_fixed=135527.88372268248)
    searched, held = su2.case_values(searched_sim, peak, None, "rotor"), su2.case_values(held_sim, peak, None, "rotor")
    for v in (searched, held):
        v["mdot_passage"] = 20.52 / 36
    assert held["p_fixed"] == 135527.88372268248 and held["p_out"] is None and "p_fixed" not in searched
    cold = {name: su2.config(v, meta, sim, gs, warm=False, rotor=rotor) for name, v, sim in
            (("searched", searched, searched_sim), ("held", held, held_sim))}
    # the target case's configuration but for its outlet value: the same free stream (p0 * 0.9), rotation ramp and numerics
    differ = [(a, b) for a, b in zip(cold["held"].splitlines(), cold["searched"].splitlines(), strict=True) if a != b]
    assert len(differ) == 1 and "STATIC_PRESSURE_1D, 135527.884," in differ[0][0] and "STATIC_PRESSURE_1D, 101325," in differ[0][1]
    assert "FREESTREAM_PRESSURE= 91192.5" in cold["held"] and "RAMP_MOTION_FRAME= YES" in cold["held"]
    # its own reuse key: neither the search's nor an outlet-pressure case's at the same pressure
    outlet_case = su2.config({**searched, "p_out": 135527.88372268248}, meta, searched_sim, gs, warm=False, rotor=rotor)
    assert len({su2.solve_key("m", text) for text in (cold["held"], cold["searched"], outlet_case)}) == 3
    ctl = su2.target_controls(held, held_sim)
    assert ctl["fixed"] == 135527.88372268248 and ctl["p_start"] == 101325.0 and "target" not in ctl
    assert (ctl["dp"], ctl["dp_max"]) == (pytest.approx(4053.0), pytest.approx(15198.75))
    with pytest.raises(KeyError, match="sets its own outlet pressure"):
        su2.case_values(held_sim, SimpleNamespace(id="choke", values={**values, "outletStaticPressurePa": 100000.0}), None, "rotor")


def test_a_rotor_takes_green_gauss_and_a_stronger_entropy_fix_while_both_use_the_edge_limiter():
    meta, gs = {"markers": ["inlet", "outlet", "blade", "hub", "shroud", "periodic1", "periodic2"], "pitch_mm": 57.5}, su2.gas(_sim())
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    cascade = su2.config(_case(), meta, _sim(), gs, warm=False, rotor=None)
    assert "NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES" in cascade and "ENTROPY_FIX_COEFF= 0.05" in cascade
    r = su2.config(_case(p_out=None, mdot_passage=0.57, rpm=17188.7), meta, _sim(passage="rotor"), gs, warm=False, rotor=rotor)
    assert "NUM_METHOD_GRAD= GREEN_GAUSS" in r and "ENTROPY_FIX_COEFF= 0.2" in r
    own = su2.config(_case(rpm=17188.7), meta, _sim(gradient="weighted_least_squares", entropy_fix=0.1), gs, warm=False, rotor=rotor)
    assert "NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES" in own and "ENTROPY_FIX_COEFF= 0.1" in own
    low_entropy = su2.config(_case(p_out=None, mdot_passage=0.57, rpm=17188.7), meta,
                             _sim(passage="rotor", entropy_fix=0.05), gs, warm=False, rotor=rotor)
    changed = [(before, after) for before, after in zip(r.splitlines(), low_entropy.splitlines(), strict=True) if before != after]
    assert changed == [("ENTROPY_FIX_COEFF= 0.2", "ENTROPY_FIX_COEFF= 0.05")]
    assert su2.solve_key("mesh", low_entropy) != su2.solve_key("mesh", r)
    assert "SLOPE_LIMITER_FLOW= VAN_ALBADA_EDGE" in cascade and "SLOPE_LIMITER_FLOW= VAN_ALBADA_EDGE" in r
    with pytest.raises(ValueError):
        su2.config(_case(), meta, _sim(gradient="least_squares"), gs, warm=False, rotor=None)
    with pytest.raises(ValueError):
        su2.config(_case(), meta, _sim(limiter="minmod"), gs, warm=False, rotor=None)


FAKE_SOLVER = r'''#!/usr/bin/env python3
"""Stand-in for mpirun SU2_CFD: a choked passage passing 0.58 kg/s up to 115 kPa back pressure, 0.004 kg/s less per kPa above,
stalling above STALL Pa; the mass flow relaxes from its start solution's (initial*.dat on a restart, else 0.1) with time
constant TAU iterations, SLOW times longer from a solution separated above SEPARATE Pa and not yet recovered; a restart whose
back pressure jumps by more than JUMP Pa from its solution's without an outlet ramp diverges; a stage loses LOSS of its flow
at the mixing plane."""
import math, os, re, struct, sys
text = open(sys.argv[-1]).read()
p = float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", text).group(1))
n = int(re.search(r"^(?:OUTER_)?ITER= *([0-9]+)", text, re.M).group(1))
stall, tau = float(os.environ["STALL"]), float(os.environ["TAU"])
separate, slow = float(os.environ.get("SEPARATE", "1e12")), float(os.environ.get("SLOW", "1"))
jump, loss = float(os.environ.get("JUMP", "1e12")), float(os.environ.get("LOSS", "0"))
long_offset = float(os.environ.get("LONG", "0"))  # a long run settles this much above a step's steady flow
ramp = re.search(r"^RAMP_OUTLET_COEFF= *\(([0-9.eE+-]+)", text, re.M) if re.search(r"^RAMP_OUTLET= YES", text, re.M) else None
with open("calls", "a") as fh:
    fh.write(f"{p:.1f} {ramp.group(1) if ramp else '-'}\n")
steady = (0.58 if p <= 115e3 else 0.58 - 0.004 * (p - 115e3) / 1e3) + (long_offset if 100 <= n <= 200 else 0.0)
stage = "MULTIZONE= YES" in text  # two rows, the second of 1.25 times the blades: its passage passes 0.8 of the first's
start = "initial_0.dat" if stage else "initial.dat"
last, separated, p_last = (0.1, 0.0, p)
if "RESTART_SOL= YES" in text and os.path.exists(start):
    with open(start, "rb") as f:
        if f.read(4) == struct.pack("<i", 535532):
            f.seek(20 + 33 * 3)
            last, separated, p_last = struct.unpack("<3d", f.read(24))
        else:
            f.seek(0)
            last, separated, p_last = map(float, f.read().split())
if not ramp and abs(p - p_last) > jump:
    sys.exit(1)  # NaN
tau *= slow if separated and p <= separate else 1.0
lag = float(os.environ.get("LAG", "0"))  # choked: the inlet flow is the steady one at once, the outlet recovers over LAG iterations
leak = float(os.environ.get("LEAK", "0"))  # a hub leak: the outlet passes it on top of the inlet's flow
with open(os.path.splitext(sys.argv[-1])[0] + ".csv" if stage else "history.csv", "w") as fh:
    fh.write('"Outer_Iter","MassFlowIn_1[1]","MassFlowIn_2[1]","MassFlowOut_1[1]","MassFlowOut_2[1]"\n' if stage else
             '"Inner_Iter","MassFlowIn_1","MassFlowOut_1"\n')
    for i in range(n):
        m = last * max(0.02, 1 - i / n) if p > stall else steady + (last - steady) * math.exp(-(i + 1) / tau)
        m_out = steady + (last - steady) * math.exp(-(i + 1) / lag) - 0.004 * math.exp(-(i + 1) / lag) if lag else m
        m_in = steady if lag else m
        k = 0.8 * (1 - loss)  # the second row's passage, behind the mixing plane
        fh.write(f"{i},{m_in:.8f},{k * (m_in + leak):.8f},{m_out + leak:.8f},{k * (m_out + leak):.8f}\n" if stage
                 else f"{i},{m_in:.8f},{m_out + leak:.8f}\n")
end = m_out if lag else m
still = p > separate or (separated and abs(end - steady) > 0.005)
for name in (["restart_0.dat", "restart_1.dat"] if stage else ["restart.dat"]):
    points = 2 if name == "restart_1.dat" else 1
    fields = b"flow".ljust(33, b"\0") + b"separated".ljust(33, b"\0") + b"pressure".ljust(33, b"\0")
    with open(name, "wb") as out:
        out.write(struct.pack("<5i", 535532, 3, points, 0, 0) + fields + struct.pack("<3d", end, int(still), p) * points)
'''


# the stand-in solver, also logging the mixing planes' relaxation and the configuration of each run
RELAXED_SOLVER = FAKE_SOLVER + r'''
with open("relax", "a") as fh:
    fh.write(re.search(r"^GILES_EXTRA_RELAXFACTOR= \( ([0-9.]+),", text, re.M).group(1) + " " + os.path.basename(sys.argv[-1]) + "\n")
'''
START_RELAX, TARGET_RELAX = "GILES_EXTRA_RELAXFACTOR= ( 0.05, 0.05 )\n", "GILES_EXTRA_RELAXFACTOR= ( 1, 0.05 )\n"


def _drive(tmp_path, target, stall=1e9, tau=5.0, stage=False, lag=0.0, separate=1e12, slow=1.0, jump=1e12, loss=0.0, rows=None,
           long=0.0, hint=None, leak=0.0, fixed=None, first_order=None, resume=None, resume_iterations=150, seed=None, resume_from=None,
           same_mesh=None, final=False, terminal=None, max_steps=14):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    solver = RELAXED_SOLVER if final else FAKE_SOLVER
    if terminal:
        solver += '\nopen("surface_flow.dat","w").write(f"terminal surface {p}")\nprint("terminal",p)\n'
        if terminal == "reject_correction":
            solver += 'if sys.argv[-1]=="run.cfg" and n<200: sys.exit(1)\n'
    (bin_dir / "mpirun").write_text(solver)
    (bin_dir / "mpirun").chmod(0o755)
    case = tmp_path / "level" / "peak"
    case.mkdir(parents=True)
    cfg = ("RESTART_SOL= NO\n" + ("MULTIZONE= YES\nOUTER_ITER= 200\n" if stage else "ITER= 200\n")
           + "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1e5, 288, 1, 0, 0, 1, 0, outlet, STATIC_PRESSURE_1D, 100000, 0.0, 0, 0, 0, 1, 0 )\n"
           + (START_RELAX if final else ""))
    if "MULTIZONE= YES" in cfg:
        cfg += "SOLUTION_FILENAME= initial.dat\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n"
        for zone in (1, 2):
            (case / f"zone_{zone}.cfg").write_text("% scalar test zone\n")
    (case / "case.cfg").write_text(cfg)
    (case / "warm.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES"))
    if final:  # the settle's configuration at the target relaxation
        (case / "final.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES").replace(START_RELAX, TARGET_RELAX))
    if seed is not None:  # the solution a held case resumes from: its own restart, or one carried from a coarser level
        (case / ("restart.dat" if resume == "restart" else "initial.dat")).write_text(seed)
    ctl = su2.target_controls({"p0": 100000.0, "p_out": None, "mdot_passage": target, "p_fixed": fixed},
                              SimpleNamespace(settings={"step_iterations": 60, "max_steps": max_steps}))
    more = {"resume": resume, "resume_iterations": resume_iterations, **({"resume_from": resume_from} if resume_from else {})} if resume else {}
    if same_mesh is not None:  # a case not held, its same-mesh solution in place (seed) at that back pressure
        more = {"same_mesh": True, "same_mesh_pressure": same_mesh}
    (tmp_path / "level" / "cases.json").write_text(json.dumps({"cases": [{"dir": "peak", "run": True, "outlet_scale": 1.25 if stage else 1.0,
                                                                          "row_scales": rows, "p_hint": hint, "first_order": first_order,
                                                                          "leak": {"row": 1, "kgs": leak} if leak else None, **ctl, **more}]}))
    if terminal:
        from opencad.sim import su2_terminal
        level = tmp_path / "level"
        (level / "su2_terminal.py").write_bytes(Path(su2_terminal.__file__).read_bytes())
        manifest = json.loads((level / "cases.json").read_bytes())
        manifest["cases"][0].update(terminal_identity={"occurrence":"a"*32,"case":"peak","key":"fixture","level":"1"},
                                    settle_stop=su2.settle_stop(SimpleNamespace(settings={"settle_stop":True}),[{"blade_count":1}],{"gamma":1.4},False))
        (level / "cases.json").write_text(json.dumps(manifest))
    (tmp_path / "level" / "drive.py").write_text(su2.DRIVER)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "OPENCAD_RANKS": "1", "STALL": str(stall), "TAU": str(tau),
           "LAG": str(lag), "SEPARATE": str(separate), "SLOW": str(slow), "JUMP": str(jump), "LOSS": str(loss), "LONG": str(long),
           "LEAK": str(leak)}
    subprocess.run([sys.executable, "drive.py"], cwd=tmp_path / "level", env=env, check=True, capture_output=True)
    return json.loads((case / "done.json").read_text())


@pytest.mark.parametrize("stage", [False, True])
def test_a_cold_blade_row_runs_first_order_through_its_ramp_then_second_order_from_that_solution(tmp_path, stage):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "mpirun").write_text(FAKE_SOLVER)
    (bin_dir / "mpirun").chmod(0o755)
    case = tmp_path / "level" / "choke"
    case.mkdir(parents=True)
    cfg = ("RESTART_SOL= NO\nMUSCL_FLOW= YES\n" + ("MULTIZONE= YES\nOUTER_ITER= 200\n" if stage else "ITER= 200\n")
           + "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1e5, 288, 1, 0, 0, 1, 0, outlet, STATIC_PRESSURE_1D, 100000, 0.0, 0, 0, 0, 1, 0 )\n")
    if "MULTIZONE= YES" in cfg:
        cfg += "SOLUTION_FILENAME= initial.dat\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n"
        for zone in (1, 2):
            (case / f"zone_{zone}.cfg").write_text("% scalar test zone\n")
    (case / "case.cfg").write_text(cfg)
    (case / "warm.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES"))
    sim = SimpleNamespace(settings={"ramp_iterations": 100})
    assert su2.first_order_iterations(sim, "cascade") == 0
    entry = {"dir": "choke", "run": True, "outlet_scale": 1.0, "first_order": su2.first_order_iterations(sim, "stage" if stage else "rotor"),
             **su2.target_controls({"p0": 1e5, "p_out": 1e5}, sim)}
    (tmp_path / "level" / "cases.json").write_text(json.dumps({"cases": [entry]}))
    (tmp_path / "level" / "drive.py").write_text(su2.DRIVER)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "OPENCAD_RANKS": "1", "STALL": "1e9", "TAU": "5"}
    subprocess.run([sys.executable, "drive.py"], cwd=tmp_path / "level", env=env, check=True, capture_output=True)
    done = json.loads((case / "done.json").read_text())
    start, run = (case / "start.cfg").read_text(), (case / "run.cfg").read_text()
    assert "MUSCL_FLOW= NO" in start and re.search(r"^(OUTER_)?ITER= 1100$", start, re.MULTILINE) and "RESTART_SOL= NO" in start
    assert "MUSCL_FLOW= YES" in run and "RESTART_SOL= YES" in run  # second order, from the first-order solution
    assert done["code"] == 0 and done["first_order"] == 0
    assert len((case / "calls").read_text().splitlines()) == 2


@pytest.mark.parametrize("stage", [False, True])
@pytest.mark.parametrize("fixed", [None, 121e3])
def test_a_cold_search_or_throttle_spins_up_at_first_order_and_steps_on_at_second_order_from_it(tmp_path, stage, fixed):
    # Stage 35 on OpenGrid's mesh went to NaN in the cold first search step, spun up at second order (order 088)
    done = _drive(tmp_path, target=0.57, fixed=fixed, jump=2000.0, stage=stage, rows=[1.0, 1.25] if stage else None, first_order=1100)
    case = tmp_path / "level" / "peak"
    start = (case / "start.cfg").read_text()
    assert re.search(r"^(OUTER_)?ITER= 1100$", start, re.MULTILINE) and "RESTART_SOL= NO" in start
    assert "STATIC_PRESSURE_1D, 100000," in start  # at the first step's back pressure
    assert done["code"] == 0 and done["first_order"] == 0
    steps = done["steps"]
    assert steps[0]["p"] == pytest.approx(100e3) and steps[0]["start"] == pytest.approx(100e3)  # from the first-order solution
    calls = [line.split() for line in (case / "calls").read_text().splitlines()]
    assert [float(c[0]) for c in calls[:2]] == pytest.approx([100e3, 100e3]) and calls[1][1] == "-"
    assert len(calls) == 1 + sum(s["passes"] for s in steps) + 1  # the first-order run, the steps, the long run
    assert done["outlet_pressure"] == pytest.approx(121e3 if fixed else 117.5e3, rel=0.003)
    assert not [f for f in os.listdir(case) if f.startswith(("step", "seed", "first")) and f.endswith(".dat")]


@pytest.mark.parametrize("long", [0.0, 0.004])
@pytest.mark.parametrize("fixed", [None, 121e3])
def test_a_ramped_stage_searches_at_the_start_relaxation_and_settles_at_the_target_from_the_searchs_solution(tmp_path, long, fixed):
    done = _drive(tmp_path, target=0.57, fixed=fixed, jump=2000.0, stage=True, rows=[1.0, 1.25], first_order=1100, long=long, final=True)
    case = tmp_path / "level" / "peak"
    relax = [line.split() for line in (case / "relax").read_text().splitlines()]
    steps = done["steps"]
    assert relax[0] == ["0.05", "start.cfg"] and relax[1:1 + sum(s["passes"] for s in steps)] == [["0.05", "step.cfg"]] * sum(s["passes"] for s in steps)
    settle = relax[1 + sum(s["passes"] for s in steps):]
    assert settle and all(r == ["1", "run.cfg"] for r in settle)  # the long run and any correction
    assert len(settle) == 1 + (len(done["corrections"]) - 1 if long and not fixed else 0)
    assert "RESTART_SOL= YES" in (case / "run.cfg").read_text()  # warm, from the search's solution
    assert done["code"] == 0 and done["first_order"] == 0 and done["final"] == {"start_relax_step": None}
    assert done["outlet_pressure"] == pytest.approx(121e3 if fixed else (118.5e3 if long else 117.5e3), rel=0.003)


def test_a_ramped_cold_outlet_pressure_stage_goes_on_at_the_start_relaxation_before_it_settles_at_the_target(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "mpirun").write_text(RELAXED_SOLVER)
    (bin_dir / "mpirun").chmod(0o755)
    case = tmp_path / "level" / "choke"
    case.mkdir(parents=True)
    cfg = ("RESTART_SOL= NO\nMUSCL_FLOW= YES\nMULTIZONE= YES\nOUTER_ITER= 200\n"
           "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1e5, 288, 1, 0, 0, 1, 0, outlet, STATIC_PRESSURE_1D, 100000, 0.0, 0, 0, 0, 1, 0 )\n"
           + START_RELAX)
    if "MULTIZONE= YES" in cfg:
        cfg += "SOLUTION_FILENAME= initial.dat\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n"
        for zone in (1, 2):
            (case / f"zone_{zone}.cfg").write_text("% scalar test zone\n")
    (case / "case.cfg").write_text(cfg)
    (case / "warm.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES"))
    (case / "final.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES").replace(START_RELAX, TARGET_RELAX))
    sim = SimpleNamespace(settings={"ramp_iterations": 100})
    entry = {"dir": "choke", "run": True, "outlet_scale": 1.0, "first_order": su2.first_order_iterations(sim, "stage"),
             "start_relax_iterations": 60, "retain_stage_states": True,
             **su2.target_controls({"p0": 1e5, "p_out": 1e5}, sim)}
    (tmp_path / "level" / "cases.json").write_text(json.dumps({"cases": [entry]}))
    (tmp_path / "level" / "drive.py").write_text(su2.DRIVER)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "OPENCAD_RANKS": "1", "STALL": "1e9", "TAU": "5"}
    subprocess.run([sys.executable, "drive.py"], cwd=tmp_path / "level", env=env, check=True, capture_output=True)
    done = json.loads((case / "done.json").read_text())
    assert [line.split() for line in (case / "relax").read_text().splitlines()] == [["0.05", "start.cfg"], ["0.05", "step.cfg"], ["1", "run.cfg"]]
    step, run = (case / "step.cfg").read_text(), (case / "run.cfg").read_text()
    assert "MUSCL_FLOW= YES" in step and "RESTART_SOL= YES" in step and re.search(r"^OUTER_ITER= 60$", step, re.MULTILINE)
    assert "RESTART_SOL= YES" in run and re.search(r"^OUTER_ITER= 200$", run, re.MULTILINE)
    assert done["code"] == 0 and done["first_order"] == 0 and done["final"] == {"start_relax_step": 0}
    assert done["retained_states"] == ["first", "relax", "restart"]
    assert all((case / f"{state}_{zone}.dat").is_file() for state in ("first", "relax", "restart") for zone in (0, 1))


def test_a_ramped_stage_started_from_its_same_mesh_solution_settles_at_the_target_at_once_or_searches_at_the_start(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "mpirun").write_text(RELAXED_SOLVER)
    (bin_dir / "mpirun").chmod(0o755)
    case = tmp_path / "level" / "choke"
    case.mkdir(parents=True)
    cfg = ("RESTART_SOL= NO\nMULTIZONE= YES\nOUTER_ITER= 200\n"
           "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1e5, 288, 1, 0, 0, 1, 0, outlet, STATIC_PRESSURE_1D, 100000, 0.0, 0, 0, 0, 1, 0 )\n"
           + START_RELAX)
    if "MULTIZONE= YES" in cfg:
        cfg += "SOLUTION_FILENAME= initial.dat\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n"
        for zone in (1, 2):
            (case / f"zone_{zone}.cfg").write_text("% scalar test zone\n")
    (case / "case.cfg").write_text(cfg)
    (case / "warm.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES"))
    (case / "final.cfg").write_text(cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES").replace(START_RELAX, TARGET_RELAX))
    for zone in (0, 1):
        su2.write_restart(case / f"initial_{zone}.dat", ["flow", "separated", "pressure"], np.tile([0.58, 0, 100000.0], (zone + 1, 1)))
    sim = SimpleNamespace(settings={"ramp_iterations": 100})
    entry = {"dir": "choke", "run": True, "outlet_scale": 1.0, "first_order": su2.first_order_iterations(sim, "stage"),
             "start_relax_iterations": 60, "same_mesh": True, "same_mesh_pressure": None, **su2.target_controls({"p0": 1e5, "p_out": 1e5}, sim)}
    (tmp_path / "level" / "cases.json").write_text(json.dumps({"cases": [entry]}))
    (tmp_path / "level" / "drive.py").write_text(su2.DRIVER)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "OPENCAD_RANKS": "1", "STALL": "1e9", "TAU": "5"}
    subprocess.run([sys.executable, "drive.py"], cwd=tmp_path / "level", env=env, check=True, capture_output=True)
    done = json.loads((case / "done.json").read_text())
    # continued from a converged solution of the same case: no first-order or start-relaxation start-up, one settle at the target
    assert [line.split() for line in (case / "relax").read_text().splitlines()] == [["1", "run.cfg"]]
    assert "RESTART_SOL= YES" in (case / "run.cfg").read_text() and not (case / "start.cfg").exists() and not (case / "step.cfg").exists()
    assert done["code"] == 0 and done["same_mesh"] and done["first_order"] is None and done["final"] == {"start_relax_step": None}
    # a target search from its same-mesh solution steps at the start relaxation and settles at the target
    (tmp_path / "search").mkdir()
    done = _drive(tmp_path / "search", target=0.57, jump=2000.0, seed="0.57 0 117500.0", same_mesh=117500.0, final=True)
    relax = [line.split() for line in (tmp_path / "search" / "level" / "peak" / "relax").read_text().splitlines()]
    passes = sum(s["passes"] for s in done["steps"])
    assert relax == [["0.05", "step.cfg"]] * passes + [["1", "run.cfg"]]
    assert done["code"] == 0 and done["same_mesh"] and done["first_order"] is None and done["final"] == {"start_relax_step": None}


def test_the_driver_steps_the_back_pressure_until_the_passage_passes_the_target(tmp_path):
    done = _drive(tmp_path, target=0.57)
    assert done["code"] == 0
    assert done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.003)  # where the stand-in passes 0.57 kg/s
    masses = [s["mass_flow"] for s in done["steps"]]
    assert abs(masses[-1] - 0.57) <= 0.002 * 0.57 and len(done["steps"]) <= 8


def test_an_in_band_first_pressure_does_not_end_the_search_without_a_true_bracket(tmp_path):
    done = _drive(tmp_path, target=0.579)
    steps = done["steps"]
    band = 0.002 * 0.579
    assert abs(steps[0]["mass_flow"] - 0.579) <= band
    assert len(steps) > 1
    assert any(step["mass_flow"] > 0.579 for step in steps)
    assert any(step["mass_flow"] < 0.579 for step in steps)
    assert done["code"] == 0 and abs(steps[-1]["mass_flow"] - 0.579) <= band


@pytest.mark.parametrize("max_steps, tested, pending", [(1, [100000], 104000), (2, [100000, 104000], 110000)])
def test_single_row_target_exhaustion_keeps_only_the_last_tested_pressure(tmp_path, monkeypatch, max_steps, tested, pending):
    # An unrelated multizone CSV from a previous solve must never supply a single-row measurement.
    monkeypatch.setitem(globals(), "FAKE_SOLVER", FAKE_SOLVER + '\nopen("step.csv", "w").write("stale multizone history")\n')
    done = _drive(tmp_path, target=0.5, max_steps=max_steps)
    case = tmp_path / "level" / "peak"
    assert done["code"] == 5 and done["outlet_pressure"] is None and not (case / "run.cfg").exists()
    assert [step["p"] for step in done["steps"]] == tested
    assert done["unresolved"]["pending_pressure_pa"] == pending and done["unresolved"]["last_attempted_pa"] == tested[-1]
    assert all(float(line.split()[0]) in tested for line in (case / "calls").read_text().splitlines())
    link = done["unresolved"]["restart_manifest"]
    manifest = case / link["path"]
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == link["sha256"]
    evidence = json.loads(manifest.read_bytes())
    assert evidence["selection_index"] == max_steps - 1 and evidence["measurement"] == done["steps"][-1]
    assert evidence["commanded_pressure_pa"] == tested[-1]
    assert set(evidence["files"]) == {"step.cfg", "history.csv", "restart.dat"}
    for name, metadata in evidence["files"].items():
        raw = (manifest.parent / name).read_bytes()
        assert metadata == {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        assert any(fnmatch.fnmatch(f"peak/{manifest.parent.name}/{name}", pattern) for pattern in su2.PULL)
    assert f"STATIC_PRESSURE_1D, {tested[-1]}," in (manifest.parent / "step.cfg").read_text()
    assert struct.unpack("<d", (manifest.parent / "restart.dat").read_bytes()[-8:])[0] == tested[-1]
    assert not (case / "restart.dat").exists()


def test_single_row_exhaustion_after_a_stall_keeps_the_earlier_healthy_field(tmp_path):
    done = _drive(tmp_path, target=0.5, max_steps=2, stall=103000.)
    case = tmp_path / "level" / "peak"
    assert done["code"] == 5 and not (case / "run.cfg").exists()
    assert [step["stalled"] for step in done["steps"]] == [False, True]
    result = done["unresolved"]
    assert result["last_attempted_pa"] == 104000 and 100000 < result["pending_pressure_pa"] < 104000
    manifest = case / result["restart_manifest"]["path"]
    evidence = json.loads(manifest.read_bytes())
    assert evidence["selection_index"] == 0 and evidence["measurement"] == done["steps"][0]
    assert evidence["commanded_pressure_pa"] == struct.unpack("<d", (manifest.parent / "restart.dat").read_bytes()[-8:])[0] == 100000


def test_a_single_row_target_met_on_the_last_short_trial_runs_the_final_at_that_pressure(tmp_path):
    # the search that brackets 0.57 kg/s and lands on it at its last allowed step is complete, not exhausted
    (tmp_path / "free").mkdir()
    free = _drive(tmp_path / "free", target=0.57)
    done = _drive(tmp_path, target=0.57, max_steps=len(free["steps"]))
    case = tmp_path / "level" / "peak"
    assert done["code"] == 0 and "unresolved" not in done and done["steps"] == free["steps"]
    last = done["steps"][-1]
    assert last["settled"] and abs(last["mass_flow"] - 0.57) <= 0.002 * 0.57 and done["outlet_pressure"] == last["p"]
    assert f"STATIC_PRESSURE_1D, {last['p']:.9g}," in (case / "run.cfg").read_text()


def test_single_row_search_cache_key_includes_its_target_and_policy():
    case = {"p0": 100000., "p_out": None, "mdot_passage": 0.57}
    sim = SimpleNamespace(settings={})
    key = su2.single_row_key_text("deck", case, sim)
    decks = [key, "deck", su2.single_row_key_text("deck", {**case, "mdot_passage": 0.58}, sim),
             su2.single_row_key_text("deck", case, SimpleNamespace(settings={"mass_flow_tolerance": 0.01}))]
    assert len({su2.solve_key("mesh", deck) for deck in decks}) == 4
    assert su2.single_row_key_text("deck", case, SimpleNamespace(settings={"max_steps": 1})) == key
    for fixed in ({"p_out": 123000}, {"p_fixed": 123000}):
        assert su2.single_row_key_text("deck", {**case, **fixed}, sim) == "deck"


def test_a_step_that_stalls_the_passage_is_rolled_back_with_half_the_step(tmp_path):
    done = _drive(tmp_path, target=0.52, stall=132e3)
    stalled = [s for s in done["steps"] if s["stalled"]]
    assert stalled and all(s["p"] > 132e3 for s in stalled)
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(130e3, rel=0.003)


def test_a_target_beyond_the_stall_is_bisected_onto_the_stall_pressure_and_stops(tmp_path):
    done = _drive(tmp_path, target=0.50, stall=132e3)  # 0.50 kg/s needs 135 kPa
    steps = done["steps"]
    first = next(k for k, s in enumerate(steps) if s["stalled"])
    for k in range(first + 1, len(steps)):
        top = max(s["p"] for s in steps[:k] if not s["stalled"])
        stall = min(s["p"] for s in steps[:k] if s["stalled"])
        if stall - top <= 0.02 * top:
            assert steps[k]["p"] <= 1.005 * top + 1, "within 2 % of a stall, no step of more than 0.5 %"
    assert done["code"] == 0 and 131.8e3 <= done["outlet_pressure"] <= 132e3
    assert 132e3 < done["stall_pressure"] <= 1.001 * done["outlet_pressure"]
    assert len(steps) < su2.target_controls({"p0": 1e5, "p_out": None, "mdot_passage": 0.5}, SimpleNamespace(settings={}))["max_steps"]
    search = json.loads((tmp_path / "level" / "peak" / "search.json").read_text())
    assert len(search["steps"]) == len(steps), "the search is on disk after every step"


def test_numerical_boundary_uses_credible_flow_and_inclusive_terminal_band():
    # Run the functions shipped in the guest. A rejected settling sequence can still leave a printed flow.
    import ast
    import math

    selectors = {"credible_flow", "incomplete_pressure_trial", "pressure_boundary_reason"}
    tree = ast.parse(su2.DRIVER)
    funcs = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in selectors], type_ignores=[])
    guest = {}
    exec(compile(funcs, "drive.py", "exec"), guest)
    check = guest["pressure_boundary_reason"]
    target, tol, held, failed = 0.5055555555555555, 0.002, 142686.411328125, 142775.4234375
    high = {"p": held, "code": 0, "settled": True, "stalled": False, "mass_flow": 0.5720568296565334, "drift": 0.0002}
    upper = {"p": failed, "code": 1, "settled": False, "stalled": True, "mass_flow": None, "drift": None}
    beyond = "target_beyond_numerical_boundary"
    assert check([high, upper], held, failed, target, tol) == beyond
    assert check([high, {**upper, "code": 0}], held, failed, target, tol) is None
    assert check([high, {**upper, "code": -15}], held, failed, target, tol) is None
    in_band = target * (1 + 2 * tol)
    for flow, expected in ((in_band, None), (math.nextafter(in_band, math.inf), beyond)):
        assert check([{**high, "mass_flow": flow}, upper], held, failed, target, tol) == expected
    ambiguous = {**high, "p": held - 100, "mass_flow": target, "drift": 0.01, "settled": False}
    assert check([ambiguous, high, upper], held, failed, target, tol) == beyond
    assert check([{**ambiguous, "settled": True}, high, upper], held, failed, target, tol) is None
    assert check([{**ambiguous, "mass_flow": 0.49, "drift": 0.0002}, high, upper], held, failed, target, tol) is None


@pytest.mark.parametrize("stage", [False, True])
@pytest.mark.parametrize("ambiguous", [False, True])
def test_unmeasured_upper_pressure_cannot_justify_an_off_target_final(tmp_path, monkeypatch, stage, ambiguous):
    # The usual stall fixture returns measured, collapsing flow. Here exactly the same pressure makes MPI fail.
    normally = 'if not ramp and abs(p - p_last) > jump:'
    solver = FAKE_SOLVER.replace(normally, "if p > stall or (not ramp and abs(p - p_last) > jump):")
    if ambiguous:
        # No settled flow at the last pressure that ran. Its last-quarter mean is above the target but still drifting.
        solver = solver.replace("m_in = steady if lag else m", "m_in = m_out = 0.48 + 0.04 * i / (n - 1)")
    monkeypatch.setitem(globals(), "FAKE_SOLVER", solver)
    done = _drive(tmp_path, target=0.50, stall=100e3 if ambiguous else 132e3, stage=stage, rows=[1.0, 1.25] if stage else None)
    case = tmp_path / "level" / "peak"
    stop = done["unresolved"]
    assert done["code"] == 5 and done["outlet_pressure"] is None and not (case / "run.cfg").exists()
    assert done["stall_pressure"] > stop["pending_pressure_pa"]
    expected = "insufficient_credible_flow" if ambiguous else "target_beyond_numerical_boundary"
    assert su2.case_failure(done, "")[0] == stop["reason"] == expected
    manifest = json.loads((case / stop["restart_manifest"]["path"]).read_bytes())
    assert manifest["measurement"]["code"] == 0 and manifest["measurement"]["p"] == stop["pending_pressure_pa"]
    names = {"restart_0.dat", "restart_1.dat"} if stage else {"restart.dat"}
    assert names <= set(manifest["files"]) and all(not (case / name).exists() for name in names)


@pytest.mark.parametrize("status, expected, calls", [(1, "no_usable_pressure_below_failure", 3),
                                                    (124, "pressure_trial_incomplete", 1),
                                                    (143, "pressure_trial_incomplete", 1)])
def test_unmeasured_first_pressure_reports_process_outcome(tmp_path, monkeypatch, status, expected, calls):
    error = f'with open("calls", "a") as f: f.write("attempt\\n")\nraise SystemExit({status})\n'
    monkeypatch.setitem(globals(), "FAKE_SOLVER", "#!/usr/bin/env python3\n" + error)
    done = _drive(tmp_path, target=0.50)
    case = tmp_path / "level" / "peak"
    assert done["code"] == 5 and not (case / "run.cfg").exists()
    assert done["unresolved"]["restart_manifest"] is None and done["steps"][0]["code"] == status
    assert su2.case_failure(done, "")[0] == expected
    assert len((case / "calls").read_text().splitlines()) == calls


def test_a_step_whose_mass_flow_is_still_moving_runs_on_before_it_counts(tmp_path):
    done = _drive(tmp_path, target=0.57, tau=40.0)
    calls = (tmp_path / "level" / "peak" / "calls").read_text().splitlines()
    assert len(calls) > len(done["steps"]) + 1  # settling runs at the same pressure, then the final solve
    assert done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.005)


def test_a_step_whose_outlet_flow_still_lags_its_choked_inlet_runs_on_before_it_counts(tmp_path):
    done = _drive(tmp_path, target=0.57, lag=40.0)
    calls = (tmp_path / "level" / "peak" / "calls").read_text().splitlines()
    assert len(calls) > len(done["steps"]) + 1  # the imbalance, not the flat inlet flow, decided the settling runs
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.005)


def test_a_step_starts_from_below_so_a_separation_at_a_higher_back_pressure_is_never_carried_down(tmp_path):
    done = _drive(tmp_path, target=0.55, separate=125e3, slow=40.0)
    assert any(s["p"] > 125e3 for s in done["steps"])  # the search overshot into the separating range
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(122.5e3, rel=0.003)
    assert all(s["start"] is None or s["start"] <= s["p"] for s in done["steps"])
    last = done["steps"][-1]
    assert last["settled"] and last["passes"] >= 2 and abs(last["mass_flow"] - 0.55) <= 0.002 * 0.55
    assert not [f for f in os.listdir(tmp_path / "level" / "peak") if f.startswith(("step", "seed")) and f.endswith(".dat")]


def test_a_back_pressure_step_ramps_the_outlet_up_from_its_start_solution(tmp_path):
    done = _drive(tmp_path, target=0.55, jump=2000.0)  # an unramped jump of 2 kPa diverges; the search steps 4 to 13.5 kPa
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(122.5e3, rel=0.003)
    assert not any(s["stalled"] for s in done["steps"])
    calls = [line.split() for line in (tmp_path / "level" / "peak" / "calls").read_text().splitlines()]
    assert len(calls) == sum(s["passes"] for s in done["steps"]) + 1
    i = 0
    for s in done["steps"]:
        first = calls[i]
        if s["start"] is not None and abs(s["start"] - s["p"]) > 1e-6:
            assert float(first[1]) == pytest.approx(s["start"])  # from the solution it started from
        else:
            assert first[1] == "-"
        assert all(c[1] == "-" for c in calls[i + 1:i + s["passes"]])  # settling at the same pressure needs no ramp
        i += s["passes"]


def test_a_long_final_run_that_settles_off_the_target_is_corrected_onto_it(tmp_path):
    done = _drive(tmp_path, target=0.57, long=0.004)  # a long run passes 0.004 kg/s more than the settled steps say
    first, last = done["corrections"][0], done["corrections"][-1]
    assert first["p"] == pytest.approx(117.5e3, rel=0.003) and first["mass_flow"] == pytest.approx(0.574, abs=0.001)
    assert abs(last["mass_flow"] - 0.57) <= 0.002 * 0.57 and done["outlet_pressure"] == pytest.approx(118.5e3, rel=0.003)
    assert not os.path.exists(tmp_path / "level" / "peak" / "kept")


@pytest.mark.parametrize("stage", [False, True])
def test_a_fixed_back_pressure_is_throttled_up_as_the_search_opens_and_then_held_there(tmp_path, stage):
    # an unramped jump of 2 kPa diverges
    done = _drive(tmp_path, target=0.57, fixed=121e3, jump=2000.0, stage=stage, rows=[1.0, 1.25] if stage else None)
    steps = done["steps"]
    assert [s["p"] for s in steps] == pytest.approx([100e3, 104e3, 110e3, 119e3])  # 4 % of p0, growing 1.5 times, below 121 kPa
    assert steps[0]["start"] is None and all(s["start"] == pytest.approx(below["p"]) for below, s in itertools.pairwise(steps))
    assert done["code"] == 0 and done["outlet_pressure"] == 121e3 and done["corrections"] == [] and done["first_order"] is None
    case = tmp_path / "level" / "peak"
    calls = [line.split() for line in (case / "calls").read_text().splitlines()]
    assert [float(c[0]) for c in calls] == pytest.approx([100e3, 104e3, 110e3, 119e3, 121e3])  # one run per step, then the long one
    assert calls[0][1] == "-" and [float(c[1]) for c in calls[1:]] == pytest.approx([100e3, 104e3, 110e3, 119e3])  # ramped from below
    run = (case / "run.cfg").read_text()
    assert "STATIC_PRESSURE_1D, 121000," in run and "RESTART_SOL= YES" in run and not (case / "start.cfg").exists()
    assert json.loads((case / "search.json").read_text())["steps"] == steps
    assert not [f for f in os.listdir(case) if f.startswith(("step", "seed")) and f.endswith(".dat")]


@pytest.mark.parametrize("resume", ["restart", "initial"])
def test_a_held_case_resumes_at_its_pressure_from_its_own_or_a_carried_solution_without_throttling(tmp_path, resume):
    # an unramped jump of 2 kPa diverges: the held case starts from a solution at its own pressure, so it takes no ramp
    done = _drive(tmp_path, target=0.57, fixed=121e3, jump=2000.0, resume=resume, seed="0.5655 0 121000.0")
    case = tmp_path / "level" / "peak"
    assert [line.split() for line in (case / "calls").read_text().splitlines()] == [["121000.0", "-"]]  # one solve, no throttle
    run = (case / "run.cfg").read_text()
    assert "RESTART_SOL= YES" in run and re.search(r"^ITER= 150$", run, re.MULTILINE) and "STATIC_PRESSURE_1D, 121000," in run
    assert done["code"] == 0 and done["resume"] == resume and done["warm"] and done["steps"] == [] and done["outlet_pressure"] == 121e3
    assert (case / "initial.dat").read_text() == "0.5655 0 121000.0"  # its own restart carried to initial.dat, or the carried one kept
    h = su2.read_history(case / "history.csv")
    steady = 0.58 - 0.004 * 6.0
    assert len(h["Inner_Iter"]) == 150 and h["MassFlowIn_1"][0] == pytest.approx(steady + (0.5655 - steady) * math.exp(-1 / 5.0), abs=1e-8)


def test_a_held_case_resumed_from_its_solution_at_another_back_pressure_ramps_the_outlet_to_its_own(tmp_path):
    # an unramped jump of 2 kPa diverges: the solution held at 123.5 kPa is ramped down to 121 kPa in the one solve
    done = _drive(tmp_path, target=0.57, fixed=121e3, jump=2000.0, resume="initial", seed="0.5615 0 123500.0", resume_from=123500.0)
    case = tmp_path / "level" / "peak"
    assert [line.split() for line in (case / "calls").read_text().splitlines()] == [["121000.0", "123500"]]  # one solve, no throttle
    run = (case / "run.cfg").read_text()
    assert "RAMP_OUTLET= YES" in run and "RAMP_OUTLET_COEFF= (123500, 10, 300)" in run and re.search(r"^ITER= 150$", run, re.MULTILINE)
    assert done["code"] == 0 and done["resume"] == "initial" and done["steps"] == [] and done["outlet_pressure"] == 121e3


def test_a_target_search_starts_its_first_step_from_its_same_mesh_solution_at_that_solutions_back_pressure(tmp_path):
    # the same case converged at 117.5 kPa on the same mesh bytes under an earlier key: the search opens there, from that
    # solution (no throttle from p_start, no coarser level's hint, no ramp), settles on the target at its first step, and
    # (an in-band step alone is no bracket) closes on it with one step past it
    done = _drive(tmp_path, target=0.57, jump=2000.0, hint=110e3, seed="0.57 0 117500.0", same_mesh=117500.0)
    case = tmp_path / "level" / "peak"
    calls = [line.split() for line in (case / "calls").read_text().splitlines()]
    assert calls[:2] == [["117500.0", "-"]] * 2  # its first step at that pressure, unramped (settled over two passes)
    assert all(float(c[0]) < 120e3 and float(c[0]) > 110e3 for c in calls)  # never thrown back to p_start or the hint
    first = done["steps"][0]
    assert (first["p"], first["start"], first["settled"]) == (117500.0, 117500.0, True)
    assert any(s["mass_flow"] > 0.57 for s in done["steps"]) and len(done["steps"]) <= 4
    assert done["code"] == 0 and done["same_mesh"] and done["warm"] and done["first_order"] is None
    assert done["outlet_pressure"] == pytest.approx(117500.0, rel=0.003)
    assert "RESTART_SOL= YES" in (case / "run.cfg").read_text() and not (case / "start.cfg").exists()
    assert not [f for f in os.listdir(case) if f.startswith(("step", "seed")) and f.endswith(".dat")]
    # the same search with no such solution is throttled up cold from p_start
    (tmp_path / "cold").mkdir()
    cold = _drive(tmp_path / "cold", target=0.57, jump=2000.0)
    assert cold["steps"][0]["p"] == pytest.approx(100e3) and len(cold["steps"]) > 3 and not cold["same_mesh"]


def test_a_held_case_with_no_solution_to_resume_from_runs_nothing(tmp_path):
    done = _drive(tmp_path, target=0.57, fixed=121e3, resume="restart")
    assert done["code"] == 4 and not (tmp_path / "level" / "peak" / "calls").exists()


def test_a_held_runs_finished_jobs_are_kept_in_order_and_read_as_one_run(tmp_path):
    def job(its, flow):
        (tmp_path / "history.csv").write_text('"Inner_Iter","MassFlowIn_1"\n' + "".join(f"{i},{flow + i}\n" for i in range(its)))
        for name in ("result.json", "done.json"):
            (tmp_path / name).write_text(json.dumps({"job": flow}))
        (tmp_path / "log.su2").write_text("log\n")

    job(4, 10.0)
    (tmp_path / "history_m1.csv").write_text('"Inner_Iter"\n0\n')  # not a job's
    assert su2.keep_job(tmp_path) == 1
    assert {p.name for p in tmp_path.iterdir()} == {"history_1.csv", "result_1.json", "done_1.json", "log_1.su2", "history_m1.csv"}
    job(3, 20.0)
    assert su2.keep_job(tmp_path) == 2 and json.loads((tmp_path / "result_2.json").read_text()) == {"job": 20.0}
    job(2, 30.0)
    h = su2.held_history(tmp_path)  # SU2 numbers each job from 0
    assert h["Inner_Iter"].tolist() == [0, 1, 2, 3, 0, 1, 2, 0, 1] and h["MassFlowIn_1"].tolist() == [10, 11, 12, 13, 20, 21, 22, 30, 31]


def _driver_functions(tmp_path, monkeypatch) -> dict:
    """The driver's functions, its case loop run on no case."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "cases.json").write_text('{"cases": []}')
    ns: dict = {}
    exec(compile(su2.DRIVER, "drive.py", "exec"), ns)  # noqa: S102 -- execute the embedded driver's own source under test
    return ns


ROTOR_COLUMNS = ("TotPressureIn_1", "TotPressureOut_1", "TotTemperatureIn_1", "TotTemperatureOut_1", "MassFlowIn_1", "MassFlowOut_1",
                 "AbsFlowAngleOut_1")


def _rotor_rows(n, tau, noise=0.0, drift=0.0, seed=0):
    """A rotor passage's turbomachinery history: pressure ratio 2.0, temperature ratio 1.27, 0.58 kg/s and 50 deg, settling
    from 10 % off with time constant tau, with white noise of the given relative size and a steady relative drift per
    iteration."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        f = 1 + 0.1 * math.exp(-i / tau) + drift * i
        e = lambda: 1 + noise * rng.standard_normal()
        out.append([1e5, 2e5 * f * e(), 288.0, 288.0 * 1.27 * (1 + 0.1 * math.exp(-i / tau)) * e(), 0.58 * f * e(), -0.58 * f, 50.0 * f])
    return out


def test_the_settle_stop_is_off_by_default_and_names_the_monitors_flow_and_bounds():
    gs = {"gamma": 1.4}
    assert su2.settle_stop(SimpleNamespace(settings={}), [{"blade_count": 36}], gs, True) is None
    stop = su2.settle_stop(SimpleNamespace(settings={"settle_stop": True}), [{"blade_count": 36}], gs, True)
    assert {k: stop[k] for k in su2.SETTLE_STOP} == su2.SETTLE_STOP and stop["mass"] == ["MassFlowIn", 36] and stop["rows"] == [36]
    assert stop["machine"] == "compressor" and stop["bounds"]["isentropic_efficiency"] == 1e-5 and stop["bounds"]["exit_flow_angle"] == 0.01
    stage = su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"window": 500}}), [{"blade_count": 36}, {"blade_count": 46}], gs, False)
    assert stage["window"] == 500 and stage["hits"] == 3 and stage["mass"] == ["MassFlowOut", 46] and stage["rows"] == [36, 46]
    with pytest.raises(ValueError, match="settle_stop takes"):
        su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"windows": 500}}), [], gs, False)
    with pytest.raises(ValueError, match="window >= 100"):
        su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"window": 10}}), [], gs, False)
    assert stop["drop"] == 3.0
    with pytest.raises(ValueError, match="drop >= 0"):
        su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"drop": -1}}), [], gs, False)


def test_the_settle_stop_passes_a_settled_history_holds_a_drifting_one_and_judges_noise_on_its_scatter(tmp_path, monkeypatch):
    ns = _driver_functions(tmp_path, monkeypatch)
    stop = {**su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"window": 200, "hits": 2, "every": 20, "start": 400, "drop": 0}}),
                              [{"blade_count": 36}], {"gamma": 1.4}, True)}
    head = ",".join(f'"{c}"' for c in ("Inner_Iter", *ROTOR_COLUMNS))

    def series(rows):
        path = tmp_path / "history.csv"
        path.write_text(head + "\n" + "".join(",".join(str(x) for x in [i, *r]) + "\n" for i, r in enumerate(rows)) + "1,2,")  # a row being written
        return ns["monitors"](path, stop)

    s = series(_rotor_rows(3000, tau=100.0))
    assert set(s) == {"total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency", "mass_flow", "exit_flow_angle"}
    assert len(s["mass_flow"]) == 3000 and s["mass_flow"][-1] == pytest.approx(0.58 * 36)
    passed, at = ns["settled_at"](s, stop)
    # the pressure ratio's window means differ by 0.2 e^(-i/100) (1 - e^-2) of 0.01 at most (5e-5 per 1,000 over 200): about i = 1,300
    assert passed and 1000 < at < 1700
    assert ns["settled_at"](series(_rotor_rows(3000, tau=100.0, drift=1e-7)), stop) == (False, 3000)  # 0.02 % per 1,000 its
    noisy = series(_rotor_rows(3000, tau=100.0, noise=1e-4, seed=1))
    assert ns["settled_at"](noisy, {**stop, "noise": 0.0}) == (False, 3000)  # scatter beyond the bounds never holds them
    passed, at = ns["settled_at"](noisy, stop)
    assert passed and at < 2000
    assert ns["settled_at"](series(_rotor_rows(3000, tau=100.0, noise=1e-4, drift=2e-6, seed=1)), stop) == (False, 3000)


def test_the_settle_stop_also_needs_the_residual_three_decades_under_the_cases_peak(tmp_path, monkeypatch):
    ns = _driver_functions(tmp_path, monkeypatch)
    stop = su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"window": 200, "hits": 2, "every": 20, "start": 400}}),
                           [{"blade_count": 36}], {"gamma": 1.4}, True)
    i = np.arange(3000)
    s = {"total_pressure_ratio": list(2.0 * (1 + 0.1 * np.exp(-i / 100)))}  # settled from about 1,300 (the scalar test above)
    stalled = list(-6.4 - 1.8 * (1 - np.exp(-i / 300)))  # order 105's d1: a limit cycle 1.8 decades under its own peak
    falling = list(-6.1 - 4.8 * (1 - np.exp(-i / 300)))  # c2: 4.7 decades by its stop
    assert ns["settled_at"](s, stop, stalled) == (False, 3000) and ns["settled_at"](s, stop) == (False, 3000)
    passed, at = ns["settled_at"](s, stop, falling)
    assert passed and 1000 < at < 1700
    # the peak of the case's solves before (its first-order start) counts: d1 sat 2.3 decades under d0's, still short
    assert ns["settled_at"](s, {**stop, "peak": -5.88}, stalled) == (False, 3000)
    passed, at = ns["settled_at"](s, {**stop, "peak": -4.0}, stalled)
    assert passed and at < 1700
    history = tmp_path / "history.csv"
    history.write_text('"Inner_Iter", "rms[Rho]" ,"rms[RhoE]"\n' + "".join(f"{k},{r},0\n" for k, r in enumerate(falling[:5])) + "5,")
    assert ns["residual"](history) == falling[:5] and ns["residual"](tmp_path / "none.csv") == []


def test_the_settle_stop_reads_a_stages_rows_and_its_mixing_plane_flux_defects(tmp_path, monkeypatch):
    ns = _driver_functions(tmp_path, monkeypatch)
    stop = su2.settle_stop(SimpleNamespace(settings={"settle_stop": True}), [{"blade_count": 36}, {"blade_count": 46}], {"gamma": 1.4}, True)
    side = ("TotalEntahalpyIn", "TotalEnthalpyOut", "TotPressureIn", "TotPressureOut", "TotTemperatureIn", "TotTemperatureOut",
            "DensityIn", "DensityOut", "NormalVelocityIn", "NormalVelocityOut", "TangentialVelocityIn", "TangentialVelocityOut",
            "MassFlowIn", "MassFlowOut", "PressureIn", "PressureOut", "AbsFlowAngleOut")
    cols = [f"{c}_{k}[1]" for k in (1, 2) for c in side]
    row = {"TotalEntahalpyIn": 3e5, "TotalEnthalpyOut": 3.3e5, "TotPressureIn": 1e5, "TotPressureOut": 1.8e5, "TotTemperatureIn": 288.0,
           "TotTemperatureOut": 345.0, "DensityIn": 1.2, "DensityOut": 1.6, "NormalVelocityIn": 150.0, "NormalVelocityOut": 140.0,
           "TangentialVelocityIn": 10.0, "TangentialVelocityOut": 200.0, "MassFlowIn": 0.5, "MassFlowOut": 0.5, "PressureIn": 9e4,
           "PressureOut": 1.5e5, "AbsFlowAngleOut": 30.0}
    second = {**row, "MassFlowIn": 0.5 * 36 / 46 * 1.001, "TotalEntahalpyIn": 3.3e5, "DensityIn": 1.6, "NormalVelocityIn": 140.0,
              "TangentialVelocityIn": 200.0, "PressureIn": 1.5e5, "TotPressureOut": 1.75e5}
    values = [row[c] for c in side] + [second[c] for c in side]
    (tmp_path / "run.csv").write_text('"Outer_Iter",' + ",".join(f'"{c} "' for c in cols) + "\n"
                                      + "".join(",".join(str(x) for x in [i, *values]) + "\n" for i in range(5)))
    s = ns["monitors"](tmp_path / "run.csv", stop)
    assert s["total_pressure_ratio"][0] == pytest.approx(1.75) and s["total_temperature_ratio"][0] == pytest.approx(345 / 288)
    assert s["mass_flow"][0] == pytest.approx(18.0) and s["exit_flow_angle"][0] == 30.0  # the first row's inlet; the last row's angle
    assert s["defect_mass_1"][0] == pytest.approx(0.001 / 1.001) and s["defect_total_enthalpy_1"][0] == pytest.approx(0.001 / 1.001)
    assert {"defect_axial_momentum_1", "defect_tangential_momentum_1"} <= set(s)


PROGRESSIVE_SOLVER = r'''#!/usr/bin/env python3
"""Stand-in for mpirun SU2_CFD writing its history an iteration at a time, settling with time constant 100 iterations; SIGTERM
ends it at the next iteration with its restart written, as SU2's handler does."""
import math, re, signal, sys, time
text = open(sys.argv[-1]).read()
n = int(re.search(r"^ITER= *([0-9]+)", text, re.M).group(1))
stop = []
signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
with open("history.csv", "w") as fh:
    fh.write('"Inner_Iter","rms[Rho]","TotPressureIn_1","TotPressureOut_1","TotTemperatureIn_1","TotTemperatureOut_1","MassFlowIn_1","MassFlowOut_1","AbsFlowAngleOut_1"\n')
    for i in range(n):
        if stop:
            break
        f = 1 + 0.1 * math.exp(-i / 100)
        fh.write(f"{i},{-6 - 5 * (1 - math.exp(-i / 300))},1e5,{2e5 * f},288,{288 * 1.27 * f},{0.58 * f},{-0.58 * f},{50 * f}\n")
        fh.flush()
        time.sleep(0.0005)
open("restart.dat", "w").write(str(i))
print("All convergence criteria satisfied." if stop else "Maximum number of iterations reached")
'''


def test_the_driver_stops_a_final_solve_once_it_settles_and_records_where(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "mpirun").write_text(PROGRESSIVE_SOLVER)
    (bin_dir / "mpirun").chmod(0o755)
    case = tmp_path / "level" / "choke"
    case.mkdir(parents=True)
    (case / "case.cfg").write_text("RESTART_SOL= NO\nITER= 20000\n")
    stop = su2.settle_stop(SimpleNamespace(settings={"settle_stop": {"window": 200, "hits": 2, "every": 20, "start": 400}}),
                           [{"blade_count": 36}], {"gamma": 1.4}, True)
    (tmp_path / "level" / "cases.json").write_text(json.dumps({"cases": [{"dir": "choke", "run": True, "outlet_scale": 1.0, "settle_stop": stop,
                                                                          **su2.target_controls({"p0": 1e5, "p_out": 1e5}, SimpleNamespace(settings={}))}]}))
    (tmp_path / "level" / "drive.py").write_text(su2.DRIVER)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "OPENCAD_RANKS": "1", "OPENCAD_SETTLE_POLL_S": "0.05"}
    subprocess.run([sys.executable, "drive.py"], cwd=tmp_path / "level", env=env, check=True, capture_output=True, timeout=120)
    done = json.loads((case / "done.json").read_text())
    rows = len((case / "history.csv").read_text().splitlines()) - 1
    assert done["code"] == 0 and len(done["settle_stops"]) == 1 and done["settle_stops"][0]["config"] == "run.cfg"
    assert 1000 < done["settle_stops"][0]["settled_at"] <= rows < 20000 and (case / "restart.dat").exists()
    assert 3.0 <= done["settle_stops"][0]["residual_drop"] < 5.0
    assert "All convergence criteria satisfied" in (case / "log.su2").read_text()


def test_the_settle_test_passes_a_settled_held_run_and_names_what_still_moves():
    i = np.arange(12000)
    run = {"isentropic_efficiency": 0.86 - 2e-3 * np.exp(-i / 1500), "total_pressure_ratio": 2.03 + 5e-3 * np.exp(-i / 1500),
           "total_temperature_ratio": 1.26 + 1e-3 * np.exp(-i / 1500), "mass_flow": 20.6 - 0.1 * np.exp(-i / 1500)}
    s = su2.settle(run)
    assert s["settled"] and s["monitors_within"] and s["last_jobs_within"] is None and s["iterations"] == 12000
    # a pressure ratio still drifting 8e-5 per 1,000 iterations, over its bound of 5e-5
    s = su2.settle(dict(run, total_pressure_ratio=run["total_pressure_ratio"] + 8e-5 * i / 1000))
    assert not s["settled"] and not s["monitors"]["total_pressure_ratio"]["within"] and s["monitors"]["mass_flow"]["within"]
    assert s["monitors"]["total_pressure_ratio"]["change_per_1000"] == pytest.approx(8e-5, rel=0.05)
    # a slow decay: 5.5e-6 per 1,000 iterations at its end, under the efficiency's bound, with 3e-5 still to go (identifiable)
    j = np.arange(30000)
    slow = {q: np.interp(j, i, y) for q, y in run.items()} | {"isentropic_efficiency": 0.86 - 3e-5 * np.exp(-(j - 30000) / 8000)}
    s = su2.settle(slow)
    eta = s["monitors"]["isentropic_efficiency"]
    assert not s["settled"] and abs(eta["change_per_1000"]) < 1e-5 and eta["remaining"] and max(eta["remaining"]) == pytest.approx(3e-5, rel=0.05)
    # between the last two jobs the reduced values must hold within 5e-5 too
    final = {"isentropic_efficiency": 0.86, "total_pressure_ratio": 2.03}
    assert su2.settle(run, final, {"isentropic_efficiency": 0.86 - 4e-5, "total_pressure_ratio": 2.03})["settled"]
    s = su2.settle(run, final, {"isentropic_efficiency": 0.86, "total_pressure_ratio": 2.03 - 6e-5})
    assert s["last_jobs_within"] is False and not s["settled"] and s["monitors_within"]
    assert s["last_jobs_change"]["total_pressure_ratio"] == pytest.approx(6e-5)


def _held_cycle(amplitude, tau=None, drift=0.0, n=30000, phase=0.7):
    """A held run settling onto its mean while it oscillates (period 2,300) with 064's level-0.64 amplitudes times `amplitude`,
    damped with time constant tau, its pressure ratio's mean still drifting by `drift` per 1,000 iterations."""
    i = np.arange(n, dtype=float)
    s = np.sin(2 * math.pi * i / 2300 + phase) * (1.0 if tau is None else np.exp(-i / tau))
    e = np.exp(-i / 1500)
    return {"isentropic_efficiency": 0.86 - 2e-3 * e + amplitude * 1.8e-4 * s,
            "total_pressure_ratio": 2.03 + 5e-3 * e + amplitude * 2.7e-4 * s + drift * i / 1000,
            "total_temperature_ratio": 1.26 + 1e-3 * e + amplitude * 5.7e-5 * s, "mass_flow": 20.6 - 0.1 * e + amplitude * 9e-4 * s}


@pytest.mark.parametrize("kind", ["sustained", "damped"])
def test_the_settle_test_judges_a_held_oscillation_on_its_period_means(kind):
    run = _held_cycle(1.0) if kind == "sustained" else _held_cycle(1.5, tau=25000)
    if kind == "sustained":  # judged at its last iteration the efficiency reads the cycle's phase: 1.15e-5 per 1,000 against 1e-5
        assert abs(su2.iterative_change(run["isentropic_efficiency"])["change_per_1000"]) > 1e-5
    s = su2.settle(run)
    assert s["settled"] and s["monitors_within"]
    for q, amp in {"isentropic_efficiency": 1.8e-4, "total_pressure_ratio": 2.7e-4, "total_temperature_ratio": 5.7e-5, "mass_flow": 9e-4}.items():
        m = s["monitors"][q]
        mean = {"isentropic_efficiency": 0.86, "total_pressure_ratio": 2.03, "total_temperature_ratio": 1.26, "mass_flow": 20.6}[q]
        assert m["oscillation"]["identified"] and m["oscillation"]["period"] == pytest.approx(2300, rel=0.01)
        assert abs(m["period_mean"] - mean) < 0.02 * amp and m["last"] == run[q][-1]
        # the last period's half peak-to-peak is the level's iterative u
        envelope = 1.0 if kind == "sustained" else 1.5 * math.exp(-(30000 - 1150) / 25000)  # at the last period's middle
        assert m["u_oscillation"] == pytest.approx(amp * envelope, rel=0.05)
    # a period mean still drifting 8e-5 per 1,000 iterations is not settled, and its rate is the period means'
    s = su2.settle(_held_cycle(1.0, drift=8e-5))
    pr = s["monitors"]["total_pressure_ratio"]
    assert not s["settled"] and not pr["within"] and pr["change_per_1000"] == pytest.approx(8e-5, rel=0.02) and s["monitors"]["mass_flow"]["within"]


def test_an_oscillating_held_runs_last_two_jobs_compare_their_period_means():
    first, second = _held_cycle(1.0, n=20000), _held_cycle(1.0, n=26000)
    run = {q: np.concatenate([first[q], second[q][20000:]]) for q in first}
    # the reduced values at the two jobs' ends sit at other phases of the cycle: 1.6e-4 apart in efficiency
    final = {"isentropic_efficiency": 0.86 + 1.8e-4 * 0.9, "total_pressure_ratio": 2.03 + 2.7e-4 * 0.9}
    previous = {"isentropic_efficiency": 0.86, "total_pressure_ratio": 2.03}
    assert su2.settle(run, final, previous)["last_jobs_within"] is False  # without the job boundary: the end snapshots
    s = su2.settle(run, final, previous, previous_end=20000)
    assert s["last_jobs_within"] and s["settled"] and all(abs(x) < 1e-6 for x in s["last_jobs_change"].values())


def test_a_held_run_with_no_identifiable_oscillation_is_judged_as_before():
    i, j = np.arange(12000), np.arange(30000)
    run = {"isentropic_efficiency": 0.86 - 2e-3 * np.exp(-i / 1500), "total_pressure_ratio": 2.03 + 5e-3 * np.exp(-i / 1500),
           "total_temperature_ratio": 1.26 + 1e-3 * np.exp(-i / 1500), "mass_flow": 20.6 - 0.1 * np.exp(-i / 1500)}
    slow = {q: np.interp(j, i, y) for q, y in run.items()} | {"isentropic_efficiency": 0.86 - 3e-5 * np.exp(-(j - 30000) / 8000)}
    rng = np.random.default_rng(3)
    noisy = {q: y + rng.normal(0.0, 2e-7 * abs(y[-1]), len(y)) for q, y in slow.items()}
    for r, settled in ((run, True), (slow, False), (noisy, False)):
        s = su2.settle(r)
        assert s["settled"] is settled
        for q, m in s["monitors"].items():
            a = su2.iterative_change(np.asarray(r[q], float))
            assert not m["oscillation"]["identified"] and "u_oscillation" not in m and "period_mean" not in m
            assert (m["change_per_1000"], m["remaining"], m["last"]) == (a["change_per_1000"], a["remaining"], a["last"])


def test_the_064_level_064_cycle_is_judged_on_its_period_mean():
    # order 064's level-0.64 held run of Rotor 37 at 135,527.88 Pa (26,000 iterations, one job; its history.csv `15d831a5…`):
    # a self-sustained cycle of about 2,200 iterations
    h = dict(np.load(ROOT / "tests/fixtures/su2-held/064-level-0.64-history.npz"))
    pr, tr = h["TotPressureOut_1"] / h["TotPressureIn_1"], h["TotTemperatureOut_1"] / h["TotTemperatureIn_1"]
    run = {"total_pressure_ratio": pr, "total_temperature_ratio": tr, "mass_flow": np.abs(h["MassFlowIn_1"]) * 36,
           "isentropic_efficiency": (pr ** (0.4 / 1.4) - 1) / (tr - 1)}
    # judged at its last iteration the temperature ratio's remaining change reads the cycle's phase: +3.3e-5 against 1e-5
    assert max(su2.iterative_change(run["total_temperature_ratio"])["remaining"]) == pytest.approx(3.3e-5, rel=0.05)
    s = su2.settle(run)
    for q, half in {"isentropic_efficiency": 1.75e-4, "total_pressure_ratio": 2.67e-4, "total_temperature_ratio": 5.65e-5, "mass_flow": 9.27e-4}.items():
        o = s["monitors"][q]["oscillation"]
        assert o["identified"] and 2150 < o["period"] < 2300 and o["fit"] > 0.95 and s["monitors"][q]["u_oscillation"] == pytest.approx(half, rel=0.02)
    m = s["monitors"]
    assert m["total_temperature_ratio"]["within"] and m["total_pressure_ratio"]["within"] and m["mass_flow"]["within"]
    # its efficiency's period means still rise (+3.3e-6 per 1,000, 2.2e-5 to 2.6e-5 to go): not settled, on the mean flow
    eta = m["isentropic_efficiency"]
    assert not s["settled"] and not eta["within"] and abs(eta["change_per_1000"]) < 1e-5 and min(eta["remaining"]) > 1e-5


def _turning(axis, angle):
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    k = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * k @ k


@pytest.mark.parametrize("frame", ["z", "turned"])
def test_a_carried_solution_takes_each_point_from_the_coarser_mesh_and_its_periodic_images(tmp_path, frame):
    # one 10-degree passage of an axisymmetric scalar field and a rotating-frame vector field, on a coarse lattice; the target
    # points spill 4 degrees past both periodic sides, where only the images (their vectors turned) hold the right values
    r, th, z = np.meshgrid(np.linspace(0.18, 0.24, 25), np.radians(np.linspace(0.0, 10.0, 21)), np.linspace(-0.04, 0.1, 15), indexing="ij")
    rng = np.random.default_rng(7)
    tr, tt, tz = rng.uniform(0.185, 0.235, 4000), np.radians(rng.uniform(-4.0, 14.0, 4000)), rng.uniform(-0.035, 0.095, 4000)
    omega = 1800.0

    def fields(r_, t_, z_):
        x, y = r_ * np.cos(t_), r_ * np.sin(t_)
        return np.column_stack([x, y, z_]), np.column_stack([1.0 + 2.0 * r_ + 0.5 * z_, -omega * y, omega * x, 50.0 + 10.0 * z_, 2.5e5 + 1e3 * r_,
                                                             np.full(len(r_), 1e-5), -omega * y, omega * x, np.zeros(len(r_))])

    rot, origin = (np.eye(3), np.zeros(3)) if frame == "z" else (_turning([0.3, -1.0, 0.4], 0.8), np.array([0.1, -0.2, 0.3]))
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde", "Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z"]

    def placed(xyz, f):
        out = f.copy()
        for c in (1, 6):
            out[:, c:c + 3] = f[:, c:c + 3] @ rot.T
        return xyz @ rot.T + origin, out

    sx, sf = placed(*fields(r.ravel(), th.ravel(), z.ravel()))
    su2.write_restart(tmp_path / "restart.dat", names, np.column_stack([sx, sf]))
    tx, tf = placed(*fields(tr, tt, tz))
    rec = su2.carry_solution(tmp_path / "restart.dat", tx, tmp_path / "initial.dat", blade_count=36, origin=origin, axis=rot @ [0.0, 0.0, 1.0])
    got_names, got = su2.read_restart(tmp_path / "initial.dat")
    assert got_names == names and np.array_equal(got[:, :3], tx) and rec["points"] == 4000 and rec["source_points"] == r.size
    assert rec["sha256"] == hashlib.sha256((tmp_path / "initial.dat").read_bytes()).hexdigest()
    assert np.abs(got[:, 3] / tf[:, 0] - 1).max() < 5e-3 and np.all(got[:, 8] == pytest.approx(1e-5))
    for c in (4, 9):  # momentum and grid velocity, inside the passage and past both periodic sides
        err = np.linalg.norm(got[:, c:c + 3] - tf[:, c - 3:c], axis=1) / np.linalg.norm(tf[:, c - 3:c], axis=1)
        assert err.max() < 0.03, (c, err.max())


def test_a_remote_level_brings_its_last_solution_back_but_not_its_start():
    assert "*/restart.dat" in su2.PULL and not any(fnmatch.fnmatch("peak/restart.dat", x) for x in su2.PULL_EXCLUDE)
    assert any(fnmatch.fnmatch("peak/initial.dat", x) for x in su2.PULL_EXCLUDE) and "mesh.su2" in su2.PULL_EXCLUDE


def test_a_cold_search_is_throttled_up_from_p_start_not_dropped_at_its_hint(tmp_path):
    done = _drive(tmp_path, target=0.57, hint=130e3)  # no earlier case to start from: a hint alone must not set a cold step
    assert done["steps"][0]["p"] == pytest.approx(100e3) and done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.003)


def test_a_stage_with_a_steady_mixing_plane_loss_settles_on_its_first_rows_inlet_flow(tmp_path):
    done = _drive(tmp_path, target=0.57, stage=True, loss=0.01, rows=[1.0, 1.25])
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.003)
    assert done["steps"][-1]["settled"] and len(done["steps"]) <= 8
    assert "*/surface_flow_*.dat" in su2.PULL  # a remote stage brings back one surface file per zone


def test_the_driver_reduces_each_zones_restart_to_its_conserved_fields_in_float32(tmp_path):
    from opencad.sim import flowviz

    ns: dict = {}
    source = "import array, os, re, struct\n" + "".join(
        re.search(rf"^{name}.*?(?=^\S)", su2.DRIVER, re.MULTILINE | re.DOTALL).group(0)
        for name in ("FIELDS = ", "def reduce_fields")
    )
    exec(source, ns)  # noqa: S102 -- execute the embedded driver's own source under test
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde", "Pressure"]
    rng = np.random.default_rng(3)
    data = {}
    for zone in (0, 1):
        data[zone] = rng.uniform(0.5, 2.0e5, (7, len(names)))
        (tmp_path / f"restart_{zone}.dat").write_bytes(struct.pack("<5i", 535532, len(names), 7, 0, 0)
                                                       + b"".join(n.encode().ljust(33, b"\0") for n in names) + data[zone].astype("<f8").tobytes())
    (tmp_path / "restart_2.dat").write_text("0.5 0 100000")  # not an SU2 restart: left alone
    ns["reduce_fields"](str(tmp_path))
    assert sorted(p.name for p in tmp_path.glob("fields*")) == ["fields_0.f32", "fields_1.f32"]
    for zone in (0, 1):
        got = flowviz.read_fields(tmp_path / f"fields_{zone}.f32")
        assert list(got) == ["Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"]
        for k, n in enumerate(names):
            if n in got:
                assert np.array_equal(got[n], data[zone][:, k].astype(np.float32))
    assert "*/fields*.f32" in su2.PULL and not any(fnmatch.fnmatch("peak/fields.f32", x) for x in su2.PULL_EXCLUDE)


def test_a_flow_path_bridges_a_narrow_cavity_and_names_the_body_bounding_each_station():
    z = np.linspace(0.0, 40.0, 161)
    disc = np.column_stack([np.linspace(0.0, 16.0, 30), np.linspace(57.6, 61.0, 30)])
    ring = np.column_stack([np.linspace(20.0, 40.0, 30), np.linspace(61.0, 64.5, 30)])
    shaft = np.column_stack([z, np.full(len(z), 50.0)])
    r, who = su2._profile([disc, ring, shaft], [0, 1, 2], z, "max", bridge_mm=6.0)
    gap = (z > 16.5) & (z < 19.5)
    assert np.all(r[gap] > 60.5) and np.all(who[gap] == -1)  # the 4 mm mouth is bridged, not a dive to the shaft
    assert np.all(who[z < 15.0] == 0) and np.all(who[z > 21.0] == 1)
    assert su2._names('["rotor", "stator"]') == ["rotor", "stator"] == su2._names("rotor, stator") == su2._names(["rotor", "stator"])


def test_the_driver_keeps_the_complete_two_zone_start_when_the_source_has_one_zone(tmp_path, monkeypatch):
    driver = _driver_functions(tmp_path, monkeypatch)
    case = tmp_path / "case"
    case.mkdir()
    driver["c"] = {"dir": str(case), "row_scales": [1, 1]}
    for zone in (0, 1):
        su2.write_restart(case / f"initial_{zone}.dat", ["density"], np.array([[float(zone + 1)]]))
    original = {path.name: path.read_bytes() for path in case.glob("initial_*.dat")}
    su2.write_restart(case / "restart_0.dat", ["density"], np.array([[3.0]]))
    with pytest.raises(ValueError, match="restart zone roster"):
        driver["carry"](str(case), "restart", str(case), "initial")
    assert {path.name: path.read_bytes() for path in case.glob("initial_*.dat")} == original


def test_a_stage_search_reads_the_multizone_history_and_counts_the_last_row_in_first_row_passages(tmp_path):
    done = _drive(tmp_path, target=0.57, stage=True)
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.003)
    assert (tmp_path / "level" / "peak" / "history.csv").exists() and (tmp_path / "level" / "peak" / "initial_1.dat").exists()


def _rows() -> list[dict]:
    ax = np.array([0.0, 0.0, 1.0])
    return [{"blade_count": 36, "origin": np.zeros(3), "axis": ax, "rotates": True},
            {"blade_count": 46, "origin": np.zeros(3), "axis": ax, "rotates": False}]


def test_stage35_peak_and_nearstall_mass_flow_diagnostic_uses_last_row_passage_and_keeps_leak_on_the_outlet():
    markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
               "mixin2", "blade2", "hub2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    settings = {
        "passage": "stage",
        "giles_mass_flow_outlet": True,
        "giles_mass_flow_gain": 0.05,
        "hub_leakage": '{"mass_flow_kgs": 0.0505, "gap_mm": 0.75, "density_kgm3": 1.02}',
        "mixing_plane_relax": 1.0,
        "mixing_plane_endwall_relax": 1.0,
        "mixing_plane_start_relax": 0.3,
        "mixing_plane_start_endwall_relax": 0.05,
    }
    sim = _sim(**settings)
    cases = {
        "peak": _case(p0=101300.0, t0=288.2, p_out=None, mdot=20.82, mdot_passage=20.82 / 36, rpm=17119.1),
        "nearstall": _case(p0=101300.0, t0=288.2, p_out=None, mdot=18.2, mdot_passage=18.2 / 36, rpm=17218.5),
    }
    expected = {"peak": "0.453706522", "nearstall": "0.39675"}
    decks = {}
    for name, case in cases.items():
        master, _ = su2.stage_config(case, {"markers": markers}, sim, su2.gas(sim), warm=False, rows=_rows())
        decks[name] = master
        line = next(line for line in master.splitlines() if line.startswith("MARKER_GILES="))
        fields = line.removeprefix("MARKER_GILES= ( ").removesuffix(" )").split(", ")
        assert len(fields) == 4 * 9  # inlet, two mixing-plane sides, outlet; COptionGiles requires nine each
        assert fields[-9:] == ["outlet", "MASS_FLOW_OUTLET", expected[name], "0.05", "0.0", "0.0", "0.0", "1.0", "0.0"]
        target = su2.giles_mass_flow_target(case, sim, _rows())
        assert target * 46 == pytest.approx(case["mdot"] + 0.0505)
        controls = su2.target_controls(case, sim)
        assert "target" not in controls and controls["diagnostic_target"] * 36 == pytest.approx(case["mdot"])
        assert controls["outlet_treatment"]["cache_namespace"] == "diagnostics"
        assert su2.terminal_flow_check(controls, 36, case["mdot"])["ok"]

    default_sim = _sim(passage="stage", hub_leakage=settings["hub_leakage"])
    disabled_sim = _sim(passage="stage", hub_leakage=settings["hub_leakage"], giles_mass_flow_outlet=False)
    default, _ = su2.stage_config(cases["peak"], {"markers": markers}, default_sim, su2.gas(default_sim), warm=False, rows=_rows())
    disabled, _ = su2.stage_config(cases["peak"], {"markers": markers}, disabled_sim, su2.gas(disabled_sim), warm=False, rows=_rows())
    assert disabled == default and "outlet, STATIC_PRESSURE_1D, 101300" in default
    assert su2.solve_key("mesh", decks["peak"]) != su2.solve_key("mesh", default)


def test_stage_stations_and_row_clearances_are_explicit_and_ordered():
    rows = ["r1", "s1", "r2", "s2", "r3", "s3"]
    settings = {
        "station_planes_mm": [-10, 18, 39, 58, 82, 98, 130],
        "station_ids": ["station2", "r1_exit", "s1_exit", "r2_exit", "s2_exit", "r3_exit", "station3"],
        "row_clearances_mm": {"r1": 0.15, "s1": 0.0, "r2": 0.15, "s2": 0.0, "r3": 0.15, "s3": 0.0},
    }
    planes, ids = su2.stage_station_planes(-20, 140, rows, settings)
    assert planes == [-10, 18, 39, 58, 82, 98, 130]
    assert ids[0] == "station2" and ids[-1] == "station3"
    assert su2.stage_row_clearances(rows, settings) == [0.15, 0.0, 0.15, 0.0, 0.15, 0.0]
    with pytest.raises(ValueError, match="strictly increasing"):
        su2.stage_station_planes(-20, 140, rows, {**settings, "station_planes_mm": [-10, 18, 39, 39, 82, 98, 130]})
    with pytest.raises(ValueError, match="mapping must name exactly"):
        su2.stage_row_clearances(rows, {"row_clearances_mm": {"r1": 0.15}})


def test_single_rotor_interior_stations_are_explicit_ordered_and_strictly_inside_boundaries():
    settings = {
        "interior_station_planes_mm": [-41.9, 106.7],
        "interior_station_ids": ["station1", "station4"],
    }
    assert su2.rotor_interior_stations(-60.0, 130.0, settings) == (
        [-41.9, 106.7],
        ["station1", "station4"],
    )
    bad = [
        ({**settings, "interior_station_planes_mm": [-41.9, -41.9]}, "duplicate"),
        ({**settings, "interior_station_planes_mm": [106.7, -41.9]}, "strictly increasing"),
        ({**settings, "interior_station_planes_mm": [-60.0, 106.7]}, "strictly inside"),
        ({**settings, "interior_station_planes_mm": [-41.9, 130.0]}, "strictly inside"),
        ({**settings, "interior_station_ids": ["station1", "station1"]}, "unique"),
        ({"interior_station_planes_mm": [-41.9, 106.7]}, "specified together"),
    ]
    for supplied, message in bad:
        with pytest.raises(ValueError, match=message):
            su2.rotor_interior_stations(-60.0, 130.0, supplied)


def test_interior_observable_source_requires_exactly_two_planes_without_rejecting_declared_line_outputs():
    setting = {"observable_station_source": "interior"}
    assert su2.observable_station_source("rotor", {}, [-41.9, 106.7]) == "boundary"
    assert su2.observable_station_identity("boundary") == {}
    assert su2.observable_station_source("rotor", setting, [-41.9, 106.7]) == "interior"
    assert su2.observable_station_identity("interior") == {
        "observable_station_source": "interior",
        "observable_station_reduction": "native-conservative-exact-plane/1",
    }
    for planes in ([], [-41.9], [-41.9, 0.0, 106.7]):
        with pytest.raises(ValueError, match="exactly two"):
            su2.observable_station_source("rotor", setting, planes)
    with pytest.raises(ValueError, match="single rotor"):
        su2.observable_station_source("stage", setting, [-41.9, 106.7])
    line = SimpleNamespace(id="station4Profile", line=((0, 0, 106.7), (1, 0, 106.7)))
    assert line.line and su2.observable_station_source("rotor", setting, [-41.9, 106.7]) == "interior"
    assert su2.observable_station_source("rotor", {}, [-41.9, 106.7]) == "boundary"


def test_interior_station_settings_leave_default_row_spec_bytes_and_boundary_markers_unchanged():
    sim = _sim(passage="rotor")
    spacing = su2._spacing(sim)
    default = su2._row_spec(spacing, 1.0, sim, -60.0, 130.0)
    empty = su2._row_spec(spacing, 1.0, sim, -60.0, 130.0, [])
    assert json.dumps(default, separators=(",", ":")) == json.dumps(empty, separators=(",", ":"))
    assert "interior_stations_m" not in default["row"]

    configured = _sim(
        passage="rotor",
        interior_station_planes_mm=[-41.9, 106.7],
        interior_station_ids=["station1", "station4"],
    )
    meta = {
        "markers": ["inlet", "outlet", "blade", "hub", "hub_static", "shroud", "periodic1", "periodic2"],
        "interior_station_planes_mm": [-41.9, 106.7],
        "interior_station_ids": ["station1", "station4"],
    }
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(p_out=100000.0, rpm=17188.7)
    deck = su2.config(case, meta, configured, su2.gas(configured), warm=False, rotor=rotor)
    giles = next(line for line in deck.splitlines() if line.startswith("MARKER_GILES="))
    turbo = next(line for line in deck.splitlines() if line.startswith("MARKER_TURBOMACHINERY="))
    assert "station1" not in giles + turbo and "station4" not in giles + turbo
    assert turbo == "MARKER_TURBOMACHINERY= ( inlet, outlet )"
    assert '% INTERIOR_STATIONS= {"planes_mm":[-41.9,106.7],"ids":["station1","station4"]}' in deck
    assert "nasa-rotor37-18-radius-rake@2" in deck
    selected_sim = _sim(
        passage="rotor",
        interior_station_planes_mm=[-41.9, 106.7],
        interior_station_ids=["station1", "station4"],
        observable_station_source="interior",
    )
    selected_deck = su2.config(case, meta, selected_sim, su2.gas(selected_sim), warm=False, rotor=rotor)
    assert selected_deck == deck + "% OBSERVABLE_STATION_SOURCE= interior native-conservative-exact-plane/1\n"
    assert su2.solve_key("mesh", selected_deck) != su2.solve_key("mesh", deck)
    assert su2.solve_key("mesh", deck) != su2.solve_key(
        "mesh", su2.config(case, {**meta, "interior_station_planes_mm": [], "interior_station_ids": []},
                           sim, su2.gas(sim), warm=False, rotor=rotor)
    )


def test_interior_station_geometry_contains_exact_faces_separate_from_physical_boundaries():
    levels = [-60.0, -41.9, 106.7, 130.0]
    points = np.asarray([
        [x, y, z * su2.MM]
        for z in levels
        for x, y in ((0.2, 0.0), (0.3, 0.0), (0.3, 0.1), (0.2, 0.1))
    ])
    cells = np.asarray([
        [4 * k, 4 * k + 1, 4 * k + 2, 4 * k + 3, 4 * (k + 1), 4 * (k + 1) + 1,
         4 * (k + 1) + 2, 4 * (k + 1) + 3]
        for k in range(3)
    ])
    row = SimpleNamespace(cells=cells, record_json=lambda: json.dumps({"interior_station_columns": [1, 2]}))
    intake = SimpleNamespace(record={"frame": {"origin_mm": [0, 0, 0], "axis": [0, 0, 1]}})
    patches = {
        "inlet": ({"type": "patch"}, np.asarray([[0, 1, 2, 3]])),
        "outlet": ({"type": "patch"}, np.asarray([[12, 13, 14, 15]])),
    }
    mesh = su2.RotorPassage(row, points, patches, intake, {})
    record = su2.rotor_interior_station_surfaces(mesh, [-41.9, 106.7], ["station1", "station4"])
    assert [station["structured_column"] for station in record["stations"]] == [1, 2]
    assert all(len(station["faces"]) == 1 and station["max_plane_error_mm"] < 1e-12 for station in record["stations"])
    assert set(record["stations"][0]["nodes"]).isdisjoint(np.unique(patches["inlet"][1]))
    assert set(record["stations"][1]["nodes"]).isdisjoint(np.unique(patches["outlet"][1]))


def test_exact_interior_face_layers_reduce_native_fields_and_expose_the_rotor37_dual_operator(tmp_path, monkeypatch):
    from opencad.sim import measurement

    blade_count = 36
    pitch = 2 * math.pi / blade_count
    radii = np.linspace(0.2, 0.3, 21)
    theta = np.linspace(-pitch / 2, pitch / 2, 25)
    planes = [-41.9, 106.7]
    points = []
    faces = []
    plane_nodes = []
    nr, nt = len(radii), len(theta)
    for plane_index, plane_mm in enumerate(planes):
        base = len(points)
        for radius in radii:
            for angle in theta:
                points.append([radius * math.cos(angle), radius * math.sin(angle), plane_mm * su2.MM])
        plane_nodes.append(list(range(base, len(points))))
        faces.append([
            [base + i * nt + j, base + (i + 1) * nt + j, base + (i + 1) * nt + j + 1, base + i * nt + j + 1]
            for i in range(nr - 1) for j in range(nt - 1)
        ])
    points = np.asarray(points)
    stations = {
        "schema": 1,
        "kind": "structured-interior-stations",
        "origin_m": [0.0, 0.0, 0.0],
        "axis": [0.0, 0.0, 1.0],
        "stations": [
            {"id": station_id, "plane_mm": plane, "nodes": nodes, "faces": station_faces}
            for station_id, plane, nodes, station_faces in zip(("station1", "station4"), planes, plane_nodes, faces)
        ],
    }
    gamma, gas_constant = 1.4, 287.058
    cp = gamma * gas_constant / (gamma - 1)
    rho, momentum, energy = [], [], []
    for plane_index in range(2):
        pressure, temperature, axial = (100000.0, 300.0, 100.0) if plane_index == 0 else (160000.0, 330.0, 100.0)
        density = pressure / (gas_constant * temperature)
        count = nr * nt
        rho.extend([density] * count)
        momentum.extend([[0.0, 0.0, density * axial]] * count)
        energy.extend([pressure / (gamma - 1) + 0.5 * density * axial**2] * count)
    restart = tmp_path / "restart.dat"
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"]
    values = np.column_stack([points, rho, np.asarray(momentum), energy])
    su2.write_restart(restart, names, values)
    report = su2.rotor_station_report(
        points,
        restart,
        stations,
        blade_count,
        {"gamma": gamma, "R": gas_constant, "cp": cp},
        measurement_operator=measurement.ROTOR37_RAKE,
    )
    conservative = report["conservative"]
    assert [row["plane_mm"] for row in conservative["stations"]] == planes
    assert conservative["stations"][0]["velocity_m_s"] == pytest.approx([0.0, 0.0, 100.0])
    assert conservative["performance"]["total_pressure_ratio"] > 1.5
    assert conservative["performance"]["total_temperature_ratio"] > 1.0
    assert report["measurement"]["operator"] == measurement.ROTOR37_RAKE.record()
    assert report["measurement"]["performance"]["inlet_id"] == "station1"
    assert report["measurement"]["performance"]["outlet_id"] == "station4"
    assert report["source"]["kind"] == "su2-native-conservative-restart"
    assert "values" not in report  # a separate report; boundary-reduced scoring remains the default
    report["measurement"]["performance"]["total_pressure_ratio"] = 99.0
    selected, selected_inlet, selected_outlet = su2.interior_observable_values(
        report,
        gamma=gamma,
        machine="compressor",
        inlet_scale=blade_count,
        outlet_scale=blade_count,
        inlet_flow=True,
    )
    assert selected["total_pressure_ratio"] == pytest.approx(conservative["performance"]["total_pressure_ratio"])
    assert selected["total_pressure_ratio"] != report["measurement"]["performance"]["total_pressure_ratio"]
    assert selected["mass_flow"] == pytest.approx(conservative["stations"][0]["mass_flow_kgs"])
    assert selected_inlet["p0"] == pytest.approx(conservative["stations"][0]["p0_pa"])
    assert selected_outlet["p0"] == pytest.approx(conservative["stations"][1]["p0_pa"])
    assert selected_outlet["angle"] == pytest.approx(0.0, abs=1e-12)
    assert su2.boundary_mass_conservation(20.0, 20.05, 0.05) == pytest.approx({
        "inlet_kgs": 20.0, "outlet_kgs": 20.05, "hub_leak_kgs": 0.05, "relative_balance": 0.0,
    })
    assert "boundary_mass_conservation" not in report

    def unavailable(*_args, **_kwargs):
        raise ValueError("diagnostic rake unavailable")

    monkeypatch.setattr(measurement, "sample_annular_surface", unavailable)
    degraded = su2.rotor_station_report(
        points,
        restart,
        stations,
        blade_count,
        {"gamma": gamma, "R": gas_constant, "cp": cp},
        measurement_operator=measurement.ROTOR37_RAKE,
    )
    assert degraded["conservative"] == conservative
    assert degraded["measurement"]["status"] == "unavailable"


@pytest.mark.parametrize("warm", [False, True])
def test_stage_flow_limiter_is_inherited_by_both_zones_and_changes_the_reuse_key(warm):
    meta = {"markers": ["inlet", "blade1", "hub1", "shroud1", "mixout1", "mixin2", "blade2", "hub2", "shroud2", "outlet"]}
    case = _case(p_out=None, mdot_passage=0.5, rpm=1000.0)

    def decks(**settings):
        sim = _sim(passage="stage", **settings)
        return su2.stage_config(case, meta, sim, su2.gas(sim), warm=warm, rows=_rows())

    original, zones = decks()
    assert (original, zones) == decks(limiter="VAN_ALBADA_EDGE")
    supplied, updated_zones = decks(limiter="barth_jespersen")
    default_line = "SLOPE_LIMITER_FLOW= VAN_ALBADA_EDGE"
    assert original.splitlines().count(default_line) == 1
    assert supplied == original.replace(default_line, "SLOPE_LIMITER_FLOW= BARTH_JESPERSEN")
    assert updated_zones == zones and len(zones) == 2
    assert all("SLOPE_LIMITER_FLOW" not in deck for deck in zones.values())
    assert su2.solve_key("mesh", supplied) != su2.solve_key("mesh", original)
    with pytest.raises(ValueError, match="limiter"):
        decks(limiter="invalid-limiter")


def test_a_stage_joins_its_rows_by_mixing_planes_and_turns_only_the_rotor_frame():
    gs = su2.gas(_sim())
    markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
               "mixin2", "blade2", "hub2", "hub_static2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    master, zones = su2.stage_config(_case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": markers}, _sim(passage="stage"), gs,
                                     warm=False, rows=_rows())
    assert "MULTIZONE= YES" in master and "CONFIG_LIST= ( zone_1.cfg, zone_2.cfg )" in master
    assert "periodic1_1, periodic2_1, 0, 0, 0, 0, 0, 10, 0.0, 0.0, 0.0, periodic1_2, periodic2_2, 0, 0, 0, 0, 0, 7.82608695652, 0.0, 0.0, 0.0 )" in master
    assert "MARKER_MIXINGPLANE_INTERFACE= ( mixout1, mixin2 )" in master and "MARKER_TURBOMACHINERY= ( inlet, mixout1, mixin2, outlet )" in master
    assert "mixout1, MIXING_OUT" in master and "mixin2, MIXING_IN" in master and "outlet, STATIC_PRESSURE_1D, 143500" in master
    assert "CONV_FIELD= ( MassFlowOut_2[1] )" in master and "MARKER_SHROUD= ( shroud1 )" in master and "OUTER_ITER=" in master
    assert "\nITER=" not in master and "GRID_MOVEMENT" not in master
    assert "ROTATING_FRAME" in zones["zone_1.cfg"] and "RAMP_MOTION_FRAME= YES" in zones["zone_1.cfg"]
    assert "GRID_MOVEMENT= NONE" in zones["zone_2.cfg"] and "MARKER_MOVING= ( hub2 )" in zones["zone_2.cfg"]  # the drum under the vanes
    _, warm = su2.stage_config(_case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": markers}, _sim(passage="stage"), gs,
                               warm=True, rows=_rows())
    assert set(warm) == {"zone_1_warm.cfg", "zone_2_warm.cfg"} and "RAMP_MOTION_FRAME" not in warm["zone_1_warm.cfg"]
    nearest, _ = su2.stage_config(
        _case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": markers},
        _sim(passage="stage", mixing_plane_kind="NEAREST_SPAN"), gs, warm=False, rows=_rows(),
    )
    assert "MIXINGPLANE_INTERFACE_KIND= NEAREST_SPAN" in nearest
    with pytest.raises(ValueError, match="mixing_plane_kind"):
        su2.stage_config(
            _case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": markers},
            _sim(passage="stage", mixing_plane_kind="CUBIC"), gs, warm=False, rows=_rows(),
        )


def test_the_mixing_plane_relaxation_and_its_endwall_ramp_are_settings_with_unchanged_defaults():
    gs = su2.gas(_sim())
    markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
               "mixin2", "blade2", "hub2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    case = _case(p_out=None, mdot_passage=0.5, rpm=17188.7)
    default, _ = su2.stage_config(case, {"markers": markers}, _sim(passage="stage"), gs, warm=False, rows=_rows())
    assert "GILES_EXTRA_RELAXFACTOR= ( 0.05, 0.05 )" in default
    assert "mixout1, MIXING_OUT, 0.0, 0.0, 0.0, 0.0, 0.0, 0.3, 0.0" in default and "mixin2, MIXING_IN, 0.0, 0.0, 0.0, 0.0, 0.0, 0.3, 0.0" in default
    full, _ = su2.stage_config(case, {"markers": markers}, _sim(passage="stage", mixing_plane_relax=1.0, mixing_plane_endwall_relax=1.0,
                                                                mixing_plane_endwall_span=0.02), gs, warm=False, rows=_rows())
    assert "GILES_EXTRA_RELAXFACTOR= ( 1, 0.02 )" in full
    assert "mixout1, MIXING_OUT, 0.0, 0.0, 0.0, 0.0, 0.0, 1, 0.0" in full and "mixin2, MIXING_IN, 0.0, 0.0, 0.0, 0.0, 0.0, 1, 0.0" in full
    for bad in ({"mixing_plane_relax": 0.0}, {"mixing_plane_relax": 1.5}, {"mixing_plane_endwall_relax": -0.1},
                {"mixing_plane_endwall_span": 0.0}, {"mixing_plane_endwall_span": 0.5}):
        with pytest.raises(ValueError, match="mixing_plane_"):
            su2.stage_config(case, {"markers": markers}, _sim(passage="stage", **bad), gs, warm=False, rows=_rows())


def test_a_stage_starts_up_at_the_mixing_planes_start_relaxation_and_keys_and_settles_at_its_target():
    # OpenGrid's Stage 35 level 0.64 diverged in its cold second-order step at relaxation 1.0 and passed it at 0.3 (orders 082, 091)
    gs = su2.gas(_sim())
    markers = ["inlet", "blade1", "hub1", "shroud1", "periodic1_1", "periodic2_1", "mixout1",
               "mixin2", "blade2", "hub2", "shroud2", "periodic1_2", "periodic2_2", "outlet"]
    case, meta = _case(p_out=None, mdot_passage=0.5, rpm=17188.7), {"markers": markers}

    def files(**settings):
        return su2.stage_case(case, meta, _sim(passage="stage", **settings), gs, rows=_rows())

    default, keyed = files()
    cold, zones = su2.stage_config(case, meta, _sim(passage="stage"), gs, warm=False, rows=_rows())
    hot, zones_hot = su2.stage_config(case, meta, _sim(passage="stage"), gs, warm=True, rows=_rows())
    assert default == {"case.cfg": cold, "warm.cfg": hot, **zones, **zones_hot}  # no final.cfg: today's files
    assert keyed == cold + "".join(zones[k] for k in sorted(zones))  # and today's key
    ramped, ramped_keyed = files(mixing_plane_relax=1.0, mixing_plane_endwall_relax=1.0)
    assert {k: v for k, v in ramped.items() if k != "final.cfg"} == default  # the start-up and the search run at 0.3 and 0.05
    full, _ = su2.stage_config(case, meta, _sim(passage="stage", mixing_plane_relax=1.0, mixing_plane_endwall_relax=1.0), gs, warm=True,
                               rows=_rows())
    assert ramped["final.cfg"] == full and "GILES_EXTRA_RELAXFACTOR= ( 1, 0.05 )" in full and "RESTART_SOL= YES" in full
    assert su2.solve_key("m", ramped_keyed) != su2.solve_key("m", keyed)  # the key follows the target, not the start
    direct, direct_keyed = files(mixing_plane_relax=1.0, mixing_plane_endwall_relax=1.0, mixing_plane_start_relax=1.0,
                                 mixing_plane_start_endwall_relax=1.0)
    assert "final.cfg" not in direct and direct["warm.cfg"] == full and direct_keyed == ramped_keyed  # a steady answer, not its path
    started, _ = files(mixing_plane_start_relax=0.5)
    assert "mixout1, MIXING_OUT, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0" in started["case.cfg"] and started["final.cfg"] == hot
    for bad in ({"mixing_plane_start_relax": 0.0}, {"mixing_plane_start_endwall_relax": 1.5}):
        with pytest.raises(ValueError, match="mixing_plane_start_"):
            files(**bad)


def test_stage_interface_conservation_uses_production_blade_counts_and_mixed_out_fluxes():
    n = 100
    history = {
        "MassFlowOut_1[0]": np.full(n, 20.0 / 36),
        "TotalEnthalpyOut_1[0]": np.full(n, 340_000.0),
        "PressureOut_1[0]": np.full(n, 120_000.0),
        "DensityOut_1[0]": np.full(n, 1.2),
        "NormalVelocityOut_1[0]": np.full(n, 200.0),
        "TangentialVelocityOut_1[0]": np.full(n, 80.0),
        "MassFlowIn_2[1]": np.full(n, 20.0 / 46),
        "TotalEntahalpyIn_2[1]": np.full(n, 340_000.0),
        "PressureIn_2[1]": np.full(n, 120_000.0),
        "DensityIn_2[1]": np.full(n, 1.2),
        "NormalVelocityIn_2[1]": np.full(n, 200.0),
        "TangentialVelocityIn_2[1]": np.full(n, 80.0),
    }
    row = su2.stage_interface_balance(history, [36, 46])[0]
    assert row["mass_upstream_kgs"] == pytest.approx(20.0) == row["mass_downstream_kgs"]
    assert all(row[name] == pytest.approx(0.0) for name in ("mass", "total_enthalpy", "axial_momentum", "tangential_momentum"))
    history["MassFlowIn_2[1]"] *= 0.99
    lost = su2.stage_interface_balance(history, [36, 46])[0]
    assert lost["mass"] == pytest.approx(0.01)
    assert lost["total_enthalpy"] == pytest.approx(0.01)


def test_interface_conservation_is_judged_only_on_a_converged_history():
    row = {"mass": 0.0, "total_enthalpy": 0.0, "axial_momentum": 0.0, "tangential_momentum": 0.0}
    judged = su2.stage_interface_checks([row], {})
    assert judged["mass"]["ok"] and judged["mass"]["judged_at"] == "converged_state"
    withheld = su2.stage_interface_checks([{**row, "history_converged": False}], {})
    assert withheld["mass"]["value"] == 0.0 and withheld["mass"]["ok"] is False
    assert withheld["mass"]["judged_at"] == "not_converged"
    assert su2.stage_interface_checks([{**row, "history_converged": True}], {})["mass"]["ok"]


@pytest.mark.parametrize("stage", [False, True])
def test_the_driver_counts_a_hub_leak_in_the_balance_and_settles_on_the_inlet_flow(tmp_path, stage):
    done = _drive(tmp_path, target=0.57, stage=stage, rows=[1.0, 1.25] if stage else None, leak=0.0014)
    assert done["code"] == 0 and done["outlet_pressure"] == pytest.approx(117.5e3, rel=0.003)  # the inlet passes 0.57 kg/s there
    assert done["steps"][-1]["settled"] and len(done["steps"]) <= 8


def test_a_multizone_history_takes_the_stage_inlet_from_the_first_row_and_its_outlet_from_the_last():
    h = {"Outer_Iter": np.arange(3.0), "MassFlowIn_1[1]": np.ones(3), "MassFlowIn_2[1]": 2 * np.ones(3),
         "MassFlowOut_1[1]": 3 * np.ones(3), "MassFlowOut_2[1]": 4 * np.ones(3), "TotPressureOut_2[1]": 5 * np.ones(3)}
    out = su2.stage_history(h)
    assert out["MassFlowIn_1"][0] == 1 and out["MassFlowOut_1"][0] == 4 and out["TotPressureOut_1"][0] == 5


def test_the_blade_series_takes_sides_of_different_length_from_their_shared_leading_edge():
    """A 10 mm circle: the +pitch side (bottom) in six arcs of 30 deg, the other (top) in three of 60 deg, both from the
    leading-edge node 0 to the trailing-edge node 6, as an OpenGrid passage's rows run."""
    up = np.linspace(math.pi, 0.0, 7)
    down = np.linspace(math.pi, 2 * math.pi, 4)[1:-1]
    pts = 10.0 * su2.MM * np.vstack([np.column_stack([np.cos(up), np.sin(up)]), np.column_stack([np.cos(down), np.sin(down)])])
    rows = {"bottom": np.arange(7), "top": np.array([0, 7, 8, 6])}
    p = np.where(pts[:, 1] > 0, 0.9e5, 1.1e5)  # the +pitch side carries the lower pressure: the suction side
    p[0] = 1.3e5
    ser = su2.blade_series({"x": pts[:, 0], "y": pts[:, 1], "Pressure": p}, {}, pts, rows, 1.4e5, 420.0, None, su2.gas(_sim()))
    x, y = np.asarray(ser["isentropic_mach"]["x"]), np.asarray(ser["isentropic_mach"]["y"])
    assert len(x) == 7 + 4 - 1 and np.all(np.diff(x) > 0)
    assert np.flatnonzero(x == 0).tolist() == [3]  # one zero, at the shared node, the pressure side's three points before it
    assert x[-1] == pytest.approx(6 * 20.0 * math.sin(math.pi / 12)) and x[0] == pytest.approx(-3 * 20.0 * math.sin(math.pi / 6))
    assert y[3] == pytest.approx(math.sqrt(5 * ((1.4 / 1.3) ** (0.4 / 1.4) - 1)))  # the leading edge's own pressure


R37_HUB, R37_CASE, R37_Z = 0.191425576, 0.240919, 0.1067  # Rotor 37's station 4 (m)
AIR = {"gamma": 1.4, "R": 287.058, "cp": 1.4 * 287.058 / 0.4}


def _outlet_surface(xyz: np.ndarray, vel: np.ndarray, t0: np.ndarray, p0: np.ndarray) -> dict[str, np.ndarray]:
    """SU2 surface fields (2-D or 3-D) of an outlet whose nodes carry these velocities and totals."""
    g, cp = AIR["gamma"], AIR["cp"]
    t = t0 - np.einsum("ij,ij->i", vel, vel) / (2 * cp)
    p = p0 * (t / t0) ** (g / (g - 1))
    axes = "xyz"[:xyz.shape[1]]
    return ({c: xyz[:, k] for k, c in enumerate(axes)} | {f"Velocity_{c}": vel[:, k] for k, c in enumerate(axes)}
            | {"Pressure": p, "Temperature": t, "Density": p / (AIR["R"] * t)})


def _sector_strips(theta0_deg: float, prs: list[float], *, pitch_deg: float = 10.0, rows: int = 2, cols: int = 6,
                   frame: tuple[np.ndarray, np.ndarray] | None = None):
    """One periodic sector (theta0 .. theta0 + pitch about +z through the origin, or about `frame`'s rotated axis through its
    origin) of an outlet plane at R37_Z between R37_HUB and R37_CASE, in len(prs) radial strips of equal width. Each strip has
    its own nodes and a uniform state: total pressure prs[k] * 101325 Pa, total temperature 288.15 (1.2 + 0.004 k) K, axial
    velocity 150 m/s and swirl 40 + 5 k m/s. Returns the surface, its quads and every node's index."""
    edges = np.linspace(R37_HUB, R37_CASE, len(prs) + 1)
    th = np.radians(theta0_deg + np.linspace(0.0, pitch_deg, cols + 1))
    xyz, vel, t0, p0, quads = [], [], [], [], []
    base = 0
    for k, pr in enumerate(prs):
        r, t = (a.ravel() for a in np.meshgrid(np.linspace(edges[k], edges[k + 1], rows + 1), th, indexing="ij"))
        node = base + np.arange(len(r)).reshape(rows + 1, cols + 1)
        quads.append(np.column_stack([node[:-1, :-1].ravel(), node[1:, :-1].ravel(), node[1:, 1:].ravel(), node[:-1, 1:].ravel()]))
        xyz.append(np.column_stack([r * np.cos(t), r * np.sin(t), np.full(len(r), R37_Z)]))
        swirl = 40.0 + 5.0 * k
        vel.append(np.column_stack([-swirl * np.sin(t), swirl * np.cos(t), np.full(len(r), 150.0)]))
        t0.append(np.full(len(r), 288.15 * (1.2 + 0.004 * k)))
        p0.append(np.full(len(r), pr * 101325.0))
        base += len(r)
    xyz, vel = np.vstack(xyz), np.vstack(vel)
    if frame is not None:
        rot, origin = frame
        xyz, vel = xyz @ rot.T + origin, vel @ rot.T
    return _outlet_surface(xyz, vel, np.concatenate(t0), np.concatenate(p0)), np.vstack(quads), np.arange(base)


def _sector_smooth(theta0_deg: float = 74.0, pitch_deg: float = 10.0, nr: int = 23, nt: int = 9):
    """A continuous sector of the same outlet (shared nodes, clustered at the walls) with a wake and radial gradients."""
    th = np.radians(theta0_deg + np.linspace(0.0, pitch_deg, nt + 1))
    radii = R37_HUB + (R37_CASE - R37_HUB) * 0.5 * (1 - np.cos(np.linspace(0.0, math.pi, nr + 1)))
    r, t = (a.ravel() for a in np.meshgrid(radii, th, indexing="ij"))
    s, phi = (r - R37_HUB) / (R37_CASE - R37_HUB), (t - th[0]) / (th[-1] - th[0])
    wake = np.exp(-(((phi - 0.4) / 0.15) ** 2))
    va, vt, vr = 140.0 + 30.0 * np.sin(math.pi * s) - 25.0 * wake, 90.0 + 40.0 * s, 3.0 * np.sin(2 * math.pi * s)
    vel = np.column_stack([vr * np.cos(t) - vt * np.sin(t), vr * np.sin(t) + vt * np.cos(t), va])
    node = np.arange(len(r)).reshape(nr + 1, nt + 1)
    quads = np.column_stack([node[:-1, :-1].ravel(), node[1:, :-1].ravel(), node[1:, 1:].ravel(), node[:-1, 1:].ravel()])
    xyz = np.column_stack([r * np.cos(t), r * np.sin(t), np.full(len(r), R37_Z)])
    surf = _outlet_surface(xyz, vel, 288.15 * (1.25 + 0.03 * s + 0.01 * wake), 101325.0 * (2.0 + 0.1 * np.sin(math.pi * s) - 0.05 * wake))
    return surf, quads, np.arange(len(r))


def _cascade_outlet(n: int = 31):
    """A linear cascade's 2-D outlet (x = 0.12 m, y = -0.01 .. 0.05 m) with a wake at y = 0.02 m."""
    y = np.linspace(-0.01, 0.05, n + 1)
    wake = np.exp(-(((y - 0.02) / 0.006) ** 2))
    surf = _outlet_surface(np.column_stack([np.full(n + 1, 0.12), y]), np.column_stack([200.0 - 60.0 * wake, 80.0 + 300.0 * (y - 0.02)]),
                           420.0 - 2.0 * wake, 143500.0 * (1.0 - 0.04 * wake))
    return surf, np.column_stack([np.arange(n), np.arange(1, n + 1)]), np.arange(n + 1)


def _radial_line(deg: float, z: tuple[float, float] = (R37_Z, R37_Z)) -> tuple[np.ndarray, np.ndarray]:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([R37_HUB * c, R37_HUB * s, z[0]]), np.array([R37_CASE * c, R37_CASE * s, z[1]])


@pytest.mark.parametrize("line_deg", [0.0, 79.0, 200.0, -95.0])
def test_a_rotor_outlet_is_binned_by_radius_between_the_lines_end_radii_wherever_the_line_lies_round_the_axis(line_deg):
    prs = [1.6 + 0.02 * k for k in range(20)]
    surf, quads, ids = _sector_strips(74.0, prs)  # the passage at 74..84 deg, as Rotor 37's
    out = su2.plane_averages(surf, quads, ids, AIR, np.array([0.0, 0.0, 1.0]), 3, origin=np.zeros(3), line=_radial_line(line_deg))
    prof = out["profile"]
    assert [b["span_pct"] for b in prof] == pytest.approx([2.5 + 5 * k for k in range(20)])
    assert [b["p0"] / 101325.0 for b in prof] == pytest.approx(prs, rel=1e-12)
    assert [b["t0"] for b in prof] == pytest.approx([288.15 * (1.2 + 0.004 * k) for k in range(20)], rel=1e-12)
    half_cell = math.radians(10.0 / 6) / 2  # a face's mean velocity turns its swirl by the cosine of half its angle
    assert [b["angle"] for b in prof] == pytest.approx([math.degrees(math.atan2((40.0 + 5.0 * k) * math.cos(half_cell), 150.0))
                                                         for k in range(20)], abs=1e-9)
    assert sum(b["mass_flow"] for b in prof) == pytest.approx(out["mass_flow"], rel=1e-12)


def test_any_rotor_bins_by_radius_about_its_own_axis_and_a_line_from_the_casing_reverses_the_series():
    k = np.array([1.0, -2.0, 0.5]) / math.sqrt(5.25)
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    rot = np.eye(3) + math.sin(1.1) * kx + (1 - math.cos(1.1)) * kx @ kx  # +z turned 1.1 rad about k
    origin = np.array([0.4, -0.3, 1.2])
    prs = [1.9 - 0.015 * k for k in range(20)]
    surf, quads, ids = _sector_strips(200.0, prs, frame=(rot, origin))
    hub, case = (origin + rot @ p for p in _radial_line(30.0, z=(R37_Z - 0.002, R37_Z + 0.0005)))  # ends at different axial stations
    axis = rot @ np.array([0.0, 0.0, 1.0])
    out = su2.plane_averages(surf, quads, ids, AIR, axis, 3, origin=origin, line=(hub, case))
    assert [b["p0"] / 101325.0 for b in out["profile"]] == pytest.approx(prs, rel=1e-12)
    back = su2.plane_averages(surf, quads, ids, AIR, axis, 3, origin=origin, line=(case, hub))
    assert [b["p0"] / 101325.0 for b in back["profile"]] == pytest.approx(prs[::-1], rel=1e-12)
    with pytest.raises(ValueError, match="radial extent"):  # a line round the axis at one radius spans nothing
        su2.plane_averages(surf, quads, ids, AIR, axis, 3, origin=origin,
                           line=(origin + rot @ _radial_line(30.0)[1], origin + rot @ _radial_line(60.0)[1]))


def test_a_rotor_outlet_face_spanning_bins_is_shared_among_them_in_proportion_to_its_overlap():
    # 8 strips of one face row each: every face spans 2.5 of the 20 bins, so most bins take shares of two strips' faces
    prs = [1.7 + 0.05 * s for s in range(8)]
    surf, quads, ids = _sector_strips(74.0, prs, rows=1)
    z, k = np.array([0.0, 0.0, 1.0]), 0.4 / 1.4
    out = su2.plane_averages(surf, quads, ids, AIR, z, 3, origin=np.zeros(3), line=_radial_line(0.0))
    per_strip = len(ids) // 8
    strips = [su2.plane_averages(surf, quads, ids[s * per_strip:(s + 1) * per_strip], AIR, z, 3, origin=np.zeros(3)) for s in range(8)]
    assert [s["p0"] / 101325.0 for s in strips] == pytest.approx(prs, rel=1e-12)  # each strip is uniform
    prof = out["profile"]
    assert [b["span_pct"] for b in prof] == pytest.approx([2.5 + 5 * b for b in range(20)])  # by centroid, 12 bins would be empty
    for b, got in enumerate(prof):
        share = [max(0.0, min((s + 1) / 8, (b + 1) / 20) - max(s / 8, b / 20)) * 8 for s in range(8)]
        mass = [sh * st["mass_flow"] for sh, st in zip(share, strips)]
        assert got["mass_flow"] == pytest.approx(sum(mass), rel=1e-12)
        assert got["p0"] == pytest.approx((sum(m_ * st["p0"] ** k for m_, st in zip(mass, strips)) / sum(mass)) ** (1 / k), rel=1e-12)
        assert got["t0"] == pytest.approx(sum(m_ * st["t0"] for m_, st in zip(mass, strips)) / sum(mass), rel=1e-12)
    assert prof[0]["p0"] == pytest.approx(strips[0]["p0"], rel=1e-12) and prof[2]["p0"] > strips[0]["p0"]  # inside one strip; across two


@pytest.mark.parametrize("ends", [(0.0, 0.0), (0.003, -0.002)])  # the outlet's own radii, and a line inside them
def test_a_rotor_outlets_shared_bins_keep_the_planes_totals(ends):
    surf, quads, ids = _sector_smooth()  # wall-clustered rows: mid-span faces span two bins, wall faces a fraction of one
    z, k = np.array([0.0, 0.0, 1.0]), 0.4 / 1.4
    line = (np.array([R37_HUB + ends[0], 0.0, R37_Z]), np.array([R37_CASE + ends[1], 0.0, R37_Z]))
    out = su2.plane_averages(surf, quads, ids, AIR, z, 3, origin=np.zeros(3), line=line)
    prof = out["profile"]
    mass = np.array([b["mass_flow"] for b in prof])
    assert len(prof) == 20 and (mass > 0).all() and mass.sum() == pytest.approx(out["mass_flow"], rel=1e-12)
    assert (mass @ np.array([b["p0"] for b in prof]) ** k / mass.sum()) ** (1 / k) == pytest.approx(out["p0"], rel=1e-12)
    assert mass @ np.array([b["t0"] for b in prof]) / mass.sum() == pytest.approx(out["t0"], rel=1e-12)
    assert mass @ np.array([b["angle"] for b in prof]) / mass.sum() == pytest.approx(out["angle"], rel=1e-12)


ROTOR_PLANE = [0.497540957137101, 365.34932946465369, 207998.93256302777, 35.7836577008704]  # mass flow, T0, p0, angle
CASCADE_PLANE = [11.793549538280377, 419.69856028241202, 142628.41627701349, 22.86853837793489]
CASCADE_BINS = [143478.70927453032, 419.99258357575462, 4.0077923070015755, 141099.69770240985, 419.16607813551769, 1.7574786099024595,
                140641.6614502483, 419.00724889643709, 2.0449301986879735, 143457.31617784634, 419.98513070113916, 1.9912934041885819,
                143499.9927001684, 419.9999974565049, 1.9920550184997885]  # p0, T0, mass flow per bin


def test_the_plane_averages_and_a_cascades_bins_along_its_line_keep_their_values():
    z = np.array([0.0, 0.0, 1.0])
    surf, quads, ids = _sector_smooth()
    plane = su2.plane_averages(surf, quads, ids, AIR, z, 3, origin=np.zeros(3))
    lined = su2.plane_averages(surf, quads, ids, AIR, z, 3, origin=np.zeros(3), line=_radial_line(0.0))
    assert {k: lined[k] for k in plane} == plane
    assert [plane[k] for k in ("mass_flow", "t0", "p0", "angle")] == pytest.approx(ROTOR_PLANE, rel=1e-12)
    surf, segments, ids = _cascade_outlet()
    out = su2.plane_averages(surf, segments, ids, AIR, np.array([1.0, 0.0, 0.0]), 2,
                             line=(np.array([0.12, 0.0, 0.0]), np.array([0.12, 0.06, 0.0])), bins=6)
    assert [out[k] for k in ("mass_flow", "t0", "p0", "angle")] == pytest.approx(CASCADE_PLANE, rel=1e-12)
    assert [b["span_pct"] for b in out["profile"]] == pytest.approx([100 * (2 * k + 1) / 12 for k in range(5)])
    assert [v for b in out["profile"] for v in (b["p0"], b["t0"], b["mass_flow"])] == pytest.approx(CASCADE_BINS, rel=1e-12)


def _ls89_geometry(work: Path, outlet_x: float = 70.0) -> SimpleNamespace:
    from opencad.geomcheck.brep import bbox, read_step

    shape = read_step(LS89)
    contract = SimpleNamespace(boundaries=[SimpleNamespace(name="inlet", role="inlet", body="air", select="plane", point=(-55.0, 0.0, 50.0)),
                                           SimpleNamespace(name="outlet", role="outlet", body="air", select="plane", point=(outlet_x, 0.0, 50.0))],
                               part=lambda b: SimpleNamespace(role="fluid" if b == "air" else "solid"))
    return SimpleNamespace(contract=contract, shape=lambda _b: shape, bbox=lambda _b: bbox(shape), step=lambda _b: LS89,
                           boundaries=lambda _b: {"faces": []}, work_dir=lambda name: (work / name).mkdir(parents=True, exist_ok=True) or work / name,
                           previous_dir=lambda name: work / "prev" / name, joint_of=lambda _b: None)


def _ls89_run(work: Path, levels, iterations, *, dry: bool, dry_root: Path | None = None, p_out: float = 90405.0, **settings):
    sim = Simulation.model_validate({
        "id": "ls89", "physics": "cfd_compressible", "solver": "su2", "cases": ["MUR43"], "bodies": ["air", "vane"],
        "settings": {"passage": "cascade", "blade_body": "vane", "pitch_mm": 57.5, "pitch_axis": "y", "span_axis": "z", "machine": "turbine",
                     "iterations": iterations, "min_iterations": 200, "cauchy_window": 200, **settings}, "refinement": levels, "outputs": ["mis"]})
    cases = {"MUR43": SimpleNamespace(id="MUR43", values={"inletTotalPressurePa": 143500.0, "inletTotalTemperatureK": 420.0,
                                                         "outletStaticPressurePa": p_out, "inletTurbulencePct": 1.0})}
    obs = [SimpleNamespace(id="mis", quantity="isentropic_mach", unit="-", case="MUR43", line=None)]
    return su2.run(sim, obs, _ls89_geometry(work), cases, dry_root=dry_root or (work / "dry" if dry else None))


def _vane_mesh(work: Path, f: float, outlet_x: float):
    geom = _ls89_geometry(work)
    loop = su2.cascade_section(geom, "vane", 2, 1, 0)
    mesh, meta = su2.cascade_mesh(loop, -55.0, outlet_x, 57.5, su2.Spacing(wall=0.002, le=0.05), f,
                                  source=su2.cascade_provenance(geom, "vane", 2, 1, 0))
    return loop, mesh, meta


@pytest.mark.parametrize("f, outlet_x", [(1.0, 53.0), (0.5, 53.0), (0.5, 70.0)])
def test_the_vane_passage_has_only_convex_cells_where_its_suction_side_turns_pitchwise(tmp_path, f, outlet_x):
    _, _, meta = _vane_mesh(tmp_path, f, outlet_x)
    assert meta["quality"]["nonpositive"] == 0 and meta["quality"]["nonconvex"] == 0 and meta["quality"]["failed_gates"] == []


def test_the_vane_passage_keeps_the_legacy_markers_and_its_blade_rows_start_at_the_legacy_leading_edge(tmp_path):
    loop, mesh, meta = _vane_mesh(tmp_path, 2.0, 70.0)
    pts = np.asarray(mesh.points) / su2.MM
    assert set(mesh.markers) == set(su2.CASCADE_MARKERS)
    bottom, top = meta["blade_rows"]["bottom"], meta["blade_rows"]["top"]
    le = loop[np.argmin(loop[:, 0])]  # the section's most upstream point along the axial direction
    assert bottom[0] == top[0] and bottom[-1] == top[-1] and len(bottom) != len(top)  # one LE node, sides of their own length
    assert np.array_equal(pts[bottom[0]], le) and meta["edges"]["leading_edge"]["point_mm"] == pytest.approx(le, abs=1e-12)
    assert pts[bottom[len(bottom) // 2], 1] > pts[top[len(top) // 2], 1]  # bottom runs on the +pitch side
    assert set(bottom) | set(top) == set(np.unique(mesh.markers["blade"]).tolist())
    from scipy.spatial import cKDTree

    low, high = (pts[np.unique(mesh.markers[k])] for k in ("periodic1", "periodic2"))
    assert len(low) == len(high) and cKDTree(high).query(low + [0.0, 57.5])[0].max() < 1e-9  # periodic2 is periodic1 a pitch on
    assert np.allclose(pts[np.unique(mesh.markers["inlet"]), 0], -55.0) and np.allclose(pts[np.unique(mesh.markers["outlet"]), 0], 70.0)


def test_a_dry_run_meshes_every_level_of_the_vane_passage_with_its_manifest_and_provenance_keyed_on_opengrids_build(tmp_path, monkeypatch):
    from opencad.sim.interchange import MeshProvenance

    r = _ls89_run(tmp_path, [2.0, 1.6], 1000, dry=True)
    assert r["status"] == "dry-run"
    cells = [x["cells_estimate"] for x in r["runs"]]
    assert len(cells) == 2 and 0 < cells[0] < cells[1]
    assert [m["built"] for m in r["meshes"]] == [True, True] and all(m["seconds"] >= m["mesher_seconds"] > 0 for m in r["meshes"])
    for m in r["meshes"]:
        level = tmp_path / "dry" / "ls89" / f"level-{m['label']}"
        assert {p.name for p in level.iterdir()} >= {"mesh.su2", "points.npy", "markers.json", "blade_rows.json", "mesh.json",
                                                     "manifest.json", "provenance.json"}
        meta, manifest = (json.loads((level / f).read_text()) for f in ("mesh.json", "manifest.json"))
        provenance = MeshProvenance.model_validate_json((level / "provenance.json").read_text())
        assert provenance.generator == "opengrid" and provenance.topology == "OH" and provenance.cells == meta["cells"] == m["cells"]
        assert provenance.manifest_semantic_sha256 == manifest["semantic_sha256"] == meta["manifest_semantic_sha256"]
        assert provenance.files["mesh.su2"] == hashlib.sha256((level / "mesh.su2").read_bytes()).hexdigest()
        assert {s["name"] for s in provenance.perf["stages"]} >= {"smooth_2d", "audit_exact"}
        assert manifest["spec"]["refinement_factor"] == pytest.approx(1.0 / m["factor"])
        assert list(json.loads((level / "markers.json").read_text())) == list(su2.CASCADE_MARKERS) == meta["markers"]
        assert np.load(level / "points.npy").shape == (provenance.points, 2)
        assert meta["opengrid_build"] == su2.opengrid_build()
    again = _ls89_run(tmp_path, [2.0, 1.6], 1000, dry=True, max_tangential_mm=1.0)
    assert [(m["built"], m["seconds"]) for m in again["meshes"]] == [(False, m["seconds"]) for m in r["meshes"]]
    with monkeypatch.context() as patch:
        def require_new_mesh(*args, **kwargs):
            raise ValueError("new tangential spacing reached the mesher")
        patch.setattr(su2, "cascade_mesh", require_new_mesh)
        changed = _ls89_run(tmp_path, [2.0], 1000, dry=True, max_tangential_mm=0.8)
        assert changed["status"] == "failed" and "new tangential spacing reached the mesher" in changed["error"]
    # another OpenGrid build is another mesh, as for a rotor or a stage: every level rebuilds under a new key
    keys = [json.loads((tmp_path / "dry" / "ls89" / f"level-{m['label']}" / "mesh.json").read_text())["key"] for m in r["meshes"]]
    other = {"version": "0.1.0", "sha256": "0" * 64}
    monkeypatch.setattr(su2, "opengrid_build", lambda: other)
    rebuilt = _ls89_run(tmp_path, [2.0, 1.6], 1000, dry=True)
    assert [m["built"] for m in rebuilt["meshes"]] == [True, True]
    for m, key in zip(rebuilt["meshes"], keys):
        meta = json.loads((tmp_path / "dry" / "ls89" / f"level-{m['label']}" / "mesh.json").read_text())
        assert meta["key"] != key and meta["opengrid_build"] == other


def _stand_in_runtime(monkeypatch) -> list[dict]:
    """A container runtime that runs nothing: each launch's first case, as its level's cases.json gives it the driver."""
    launched = []

    def runtime_run(image, argv, *, mounts, **_kw):
        launched.append(json.loads((Path(next(iter(mounts))) / "cases.json").read_text())["cases"][0])
        return {"code": 0, "runtime": "container", "image": image, "digest": None, "seconds": 0.0}

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda image, rt: True)
    monkeypatch.setattr(runtime, "run", runtime_run)
    return launched


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_solution_files_keep_iteration_checkpoints_out_of_restart_and_initial_sets(tmp_path):
    saves = ("000000", "000099", "099999", "100000", "1000000", "0_000099")
    for stem in ("restart", "initial"):
        for suffix in (*saves, "01", "65535", "99999"):
            (tmp_path / f"{stem}_{suffix}.dat").write_bytes(b"checkpoint or invalid zone")
        assert su2.solution_files(tmp_path, stem) == []
        names = [f"{stem}_{zone}.dat" for zone in (0, 1, 11, 65534)]
        for name in names:
            (tmp_path / name).write_bytes(b"canonical")
        assert [p.name for p in su2.solution_files(tmp_path, stem)] == sorted(names)


def test_a_cascade_case_on_a_new_key_starts_from_its_same_mesh_solution_at_the_same_settings(tmp_path, monkeypatch):
    """LS-89's outlet-pressure case (not held) under another OpenGrid build: the same mesh bytes under a new key start from the
    old key's solution of the same case at the same settings, ahead of the previous case's; other settings, another model or
    other bytes never; settings.same_mesh_from's archive (mesh.su2.sha256 for its mesh) is read where it lies, never written."""
    live, archive = tmp_path / "ls89", tmp_path / "archive"
    old_build, new_build = su2.opengrid_build(), {"version": "0.1.0", "sha256": "1" * 64}
    names = ["x", "y", "Density", "Momentum_x", "Momentum_y", "Energy", "Nu_Tilde"]

    def solve(level: Path) -> tuple[str, str]:
        pts = np.load(level / "points.npy")
        one = np.ones(len(pts))
        su2.write_restart(level / "MUR43" / "restart.dat", names, np.column_stack([pts, 1.2 * one, 100.0 * one, 0 * one, 2.5e5 * one, 1e-5 * one]))
        (level / "MUR43" / "restart_000099.dat").write_bytes(b"earlier iteration")
        key = su2.solve_key(json.loads((level / "mesh.json").read_text())["key"], (level / "MUR43" / "case.cfg").read_text())
        (level / "MUR43" / "result.json").write_text(json.dumps({"hash": key, "iterations": 1000, "converged": True, "outlet_pressure": None}))
        return key, _sha(level / "MUR43" / "restart.dat")

    monkeypatch.setattr(su2, "opengrid_build", lambda: old_build)
    _ls89_run(tmp_path, [2.0], 1000, dry=True, dry_root=tmp_path)
    level = live / "level-2"
    old_mesh_key = json.loads((level / "mesh.json").read_text())["key"]
    old_key, old_sha = solve(level)
    mesh_sha = _sha(level / "mesh.su2")
    shutil.copytree(level, archive / "level-2")  # an archive of the old levels keeps the mesh's SHA-256, not the mesh
    (archive / "level-2" / "mesh.su2").unlink()
    (archive / "level-2" / "mesh.su2.sha256").write_text(f"{mesh_sha}  mesh.su2\n")
    monkeypatch.setattr(su2, "opengrid_build", lambda: new_build)
    same = {"kind": "same-mesh", "source_key": old_key, "source_iterations": 1000, "settled": False, "source_sha256": old_sha,
            "mesh_sha256": mesh_sha, "source": str(level / "MUR43"), "iterations": 1000}

    # a dry run builds the new key aside on the same bytes and starts from the live level's old solve, moving nothing
    before = _tree(live)
    planned = _ls89_run(tmp_path, [2.0], 1000, dry=True)
    assert [m["built"] for m in planned["meshes"]] == [True] and planned["runs"][0]["start"] == same and _tree(live) == before
    assert _sha(tmp_path / "dry" / "ls89" / "level-2" / "mesh.su2") == mesh_sha
    # another operating point or another turbulence model is another solve: no start from it
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True, p_out=95000.0)["runs"][0]["start"] is None
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True, turbulence_model="SA")["runs"][0]["start"] is None  # its default is SST
    # other mesh bytes neither
    real = (level / "mesh.su2").read_bytes()
    (level / "mesh.su2").write_bytes(real + b"% another mesh\n")
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True)["runs"][0]["start"] is None
    (level / "mesh.su2").write_bytes(real)

    # in place: the remesh sets the old solution aside, and the case starts from it instead of cold
    launched = _stand_in_runtime(monkeypatch)
    stash = live / su2.SAME_MESH / "level-2" / "MUR43"
    r = _ls89_run(tmp_path, [2.0], 1000, dry=False)
    assert r["runs"][0]["start"] == same | {"source": str(stash)}
    assert launched[-1]["same_mesh"] is True and launched[-1]["same_mesh_pressure"] is None and "resume" not in launched[-1]
    assert json.loads((level / "mesh.json").read_text())["key"] != old_mesh_key and _sha(level / "mesh.su2") == mesh_sha
    assert _sha(level / "MUR43" / "initial.dat") == _sha(stash / "restart.dat") == old_sha
    # once the case has a result of its own under the new key it is reused and the stash goes
    new_key, _ = solve(level)
    assert new_key != old_key
    _ls89_run(tmp_path, [2.0], 1000, dry=False)
    assert len(launched) == 1 and not (live / su2.SAME_MESH).exists()

    # a fresh study with no earlier solve of its own reads the archive named by settings.same_mesh_from where it lies
    shutil.rmtree(live)
    shutil.rmtree(tmp_path / "dry")
    named = same | {"source": str(archive / "level-2" / "MUR43")}
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True)["runs"][0]["start"] is None
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True, same_mesh_from=str(archive))["runs"][0]["start"] == named
    kept = _tree(archive)
    r = _ls89_run(tmp_path, [2.0], 1000, dry=False, same_mesh_from=json.dumps([str(tmp_path / "elsewhere"), str(archive)]))
    assert r["runs"][0]["start"] == named and launched[-1]["same_mesh"] is True
    assert _sha(level / "MUR43" / "initial.dat") == old_sha and _tree(archive) == kept and not (live / su2.SAME_MESH).exists()
    assert not (level / "MUR43" / "initial_000099.dat").exists()
    # an archive whose recorded mesh hash is another mesh's is no start
    (archive / "level-2" / "mesh.su2.sha256").write_text("0" * 64 + "  mesh.su2\n")
    shutil.rmtree(tmp_path / "dry", ignore_errors=True)
    assert _ls89_run(tmp_path, [2.0], 1000, dry=True, same_mesh_from=str(archive))["runs"][0]["start"] is None


@CONTAINER
def test_a_coarse_ls89_passage_solves_and_reports_its_blade_mach_series(tmp_path):
    r = _ls89_run(tmp_path, [2.5], 1500, dry=False)
    assert r["status"] == "ok", r.get("error")
    assert r["method_identity"]["mesh_rev"] == su2.MESH_REV["cascade"] and r["meshes"][0]["cells"] == r["runs"][0]["cells"]
    mis = r["observables"]["mis"]
    xs, ys = np.asarray(mis["series"]["x"]), np.asarray(mis["series"]["y"])
    assert np.all(np.diff(xs) > 0) and xs[0] < 0 < xs[-1]  # pressure side negative, suction side positive
    assert np.count_nonzero(xs == 0) == 1  # both sides start at the one leading-edge node
    assert 0.0 <= ys.min() < 0.3 and 0.7 < ys.max() < 1.3
    assert r["conservation"]["mass_balance"]["value"] < 0.05


R37 = ROOT / "opengrid/tests/fixtures/opencad-rows/rotor-37-rotor"
# coarse enough for a test, fine enough for every hard gate of OpenGrid's su2 profile (QT-6 on the blade too) at levels 1 and 1.25
R37_TEST_SPACING = {"wall_um": 20.0, "growth": 1.3, "hmax_mm": 2.0, "le_mm": 0.1, "inlet_mm": 4.0, "span_hmax_mm": 2.0}


def _r37_row() -> tuple[dict, dict]:
    """Rotor 37's rotor as su2.rotor_geometry returns it, from order 056's frozen output (bit-identical to rotor_geometry on the
    placed rotor; no CAD at test time), and the fixture's mapping (stations, leak, sources)."""
    from opengrid.intake import read_rotor_geometry

    g = read_rotor_geometry(R37)
    fp = g["flowpath"]
    rg = {"origin": np.asarray(g["origin"], float), "axis": np.asarray(g["axis"], float), "u": np.asarray(g["u"], float),
          "v": np.asarray(g["v"], float), "flowpath": su2.Flowpath(*(np.asarray(fp[k], float) for k in ("hub_z", "hub_r", "case_z", "case_r"))),
          "rotating": [tuple(r) for r in g["rotating"]], "clearance": g["clearance"], "hub_clearance": g["hub_clearance"],
          "fractions": np.asarray(g["fractions"], float), "sections": g["sections"], "blade_count": g["blade_count"],
          "theta_ref": g["theta_ref"], "rotates": True}
    return rg, g


def _r37_sim(levels, **settings) -> Simulation:
    return Simulation.model_validate({
        "id": "r37", "physics": "cfd_compressible", "solver": "su2", "cases": ["choke"], "bodies": ["air", "rotor", "casing"],
        "settings": {"passage": "rotor", "blade_body": "rotor", "shroud_body": "casing", "blade_count": 36, "turbulence_model": "SA",
                     "hub_leakage": json.dumps({"mass_flow_kgs": 0.0505, "gap_mm": 0.75, "density_kgm3": 1.02}), **R37_TEST_SPACING,
                     **settings}, "refinement": levels, "outputs": ["pr", "prSpan"]})


def _r37_geometry(work: Path, boundaries: tuple[float, float] = (-41.9, 106.7)) -> SimpleNamespace:
    """What su2.run reads of the placed machine besides rotor_geometry (stubbed to the fixture): the fluid's planes, the rotor's
    spinning joint and a STEP per body (the fixture's own files stand in)."""
    joint = SimpleNamespace(name="rotorSpin", rotates=True, parent="casing", child="rotor", drive=None)
    planes = [SimpleNamespace(name=role, role=role, body="air", select="plane", point=(0.0, 0.0, z))
              for role, z in zip(("inlet", "outlet"), boundaries)]
    contract = SimpleNamespace(boundaries=planes, part=lambda b: SimpleNamespace(role="fluid" if b == "air" else "solid"))
    steps = {"rotor": R37 / "sections-zrt.npy", "casing": R37 / "geometry.json"}
    return SimpleNamespace(contract=contract, joint_of=lambda b: joint if b == "rotor" else None,
                           joint_axis=lambda _name: (np.zeros(3), np.array([0.0, 0.0, 1.0])), step=lambda b: steps[b],
                           work_dir=lambda name: (work / name).mkdir(parents=True, exist_ok=True) or work / name,
                           previous_dir=lambda name: work / "prev" / name)


def _r37_run(work: Path, levels, monkeypatch, *, dry: bool, rpm: float = 17188.7, dry_root: Path | None = None, held: float | None = None,
             boundaries: tuple[float, float] = (-41.9, 106.7), **settings):
    """held: a target-mass-flow case held at that back pressure (back_pressure_fixed) instead of the outlet-pressure case."""
    monkeypatch.setattr(su2, "rotor_geometry", lambda *_a, **_k: _r37_row()[0])
    outlet = {"massFlowKgs": 20.5} if held is not None else {"outletStaticPressurePa": 100000.0}
    settings |= {"back_pressure_fixed": held} if held is not None else {}
    cases = {"choke": SimpleNamespace(id="choke", values={"speedRpm": rpm, "inletTotalPressurePa": 101325.0,
                                                          "inletTotalTemperatureK": 288.15, **outlet})}
    line = ((191.425576, 0.0, 106.7), (240.919, 0.0, 106.7))  # the design's, at theta = 0, away from the passage (near +y)
    obs = [SimpleNamespace(id="pr", quantity="total_pressure_ratio", unit="-", case="choke", line=None),
           SimpleNamespace(id="prSpan", quantity="total_pressure_ratio", unit="-", case="choke", line=line)]
    return su2.run(_r37_sim(levels, **settings), obs, _r37_geometry(work, boundaries), cases,
                   dry_root=dry_root or (work / "dry" if dry else None))


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def test_a_rotor_mesh_key_follows_opengrids_build_and_a_dry_run_reads_the_live_and_previous_levels(tmp_path, monkeypatch):
    live = tmp_path / "r37" / "level-1.25"
    first = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path)  # a dry run rooted where the run keeps its levels
    assert first["meshes"][0]["built"] and json.loads((live / "mesh.json").read_text())["opengrid_build"] == su2.opengrid_build()
    assert not (live / "interior-stations.json").exists()
    assert set(json.loads((live / "provenance.json").read_text())["files"]) == {
        "mesh.su2", "manifest.json", "row-spec.json", "row-intake.json",
    }
    # a finished case on record: the hash of the configuration this level writes, the iteration ceiling reached
    key = su2.solve_key(json.loads((live / "mesh.json").read_text())["key"], (live / "choke" / "case.cfg").read_text())
    (live / "choke" / "result.json").write_text(json.dumps({"hash": key, "iterations": 8000, "converged": False}))
    before = _tree(tmp_path / "r37")
    again = _r37_run(tmp_path, [1.25], monkeypatch, dry=True)
    assert [m["built"] for m in again["meshes"]] == [False] and again["runs"][0]["reuse"] == str(live / "choke")
    scratch = tmp_path / "dry" / "r37" / "level-1.25"
    assert [p.name for p in scratch.iterdir()] == ["choke"] and (scratch / "choke" / "case.cfg").read_text() == (live / "choke" / "case.cfg").read_text()
    # another OpenGrid build is another mesh: rebuilt aside, and its solve computes
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "0.1.0", "sha256": "0" * 64})
    rebuilt = _r37_run(tmp_path, [1.25], monkeypatch, dry=True)
    assert [m["built"] for m in rebuilt["meshes"]] == [True] and rebuilt["runs"][0]["reuse"] is None
    assert _tree(tmp_path / "r37") == before  # the dry runs left the live level as it was
    # the previous attempt's level, which a run would adopt, is read where it lies too
    monkeypatch.undo()
    (tmp_path / "prev" / "r37").mkdir(parents=True)
    live.rename(tmp_path / "prev" / "r37" / "level-1.25")
    previous = _r37_run(tmp_path, [1.25], monkeypatch, dry=True)
    assert [m["built"] for m in previous["meshes"]] == [False] and previous["runs"][0]["reuse"] == str(tmp_path / "prev" / "r37" / "level-1.25" / "choke")


def test_single_rotor_dry_run_keeps_physical_boundaries_and_writes_exact_interior_station_provenance(tmp_path, monkeypatch):
    result = _r37_run(
        tmp_path,
        [1.25],
        monkeypatch,
        dry=True,
        dry_root=tmp_path,
        boundaries=(-60.0, 130.0),
        interior_station_planes_mm=[-41.9, 106.7],
        interior_station_ids=["station1", "station4"],
    )
    assert result["status"] == "dry-run"
    summary, = result["meshes"]
    assert summary["interior_station_planes_mm"] == [-41.9, 106.7]
    assert [station["plane_mm"] for station in summary["interior_stations"]["stations"]] == [-41.9, 106.7]
    assert summary["quality"]["nonpositive"] == 0
    level = tmp_path / "r37/level-1.25"
    meta = json.loads((level / "mesh.json").read_text())
    stations = json.loads((level / "interior-stations.json").read_text())
    markers = json.loads((level / "markers.json").read_text())
    points = np.load(level / "points.npy")
    assert meta["interior_station_planes_mm"] == [-41.9, 106.7]
    assert meta["interior_station_ids"] == ["station1", "station4"]
    assert np.allclose(points[markers["inlet"], 2] / su2.MM, -60.0)
    assert np.allclose(points[markers["outlet"], 2] / su2.MM, 130.0)
    assert [station["plane_mm"] for station in stations["stations"]] == [-41.9, 106.7]
    for station in stations["stations"]:
        nodes = np.asarray(station["nodes"])
        assert np.max(np.abs(points[nodes, 2] / su2.MM - station["plane_mm"])) < 1e-9
        assert station["faces"]
    manifest = json.loads((level / "manifest.json").read_text())
    assert manifest["spec"]["row"]["interior_stations_m"] == pytest.approx([-0.0419, 0.1067])
    provenance = json.loads((level / "provenance.json").read_text())
    assert "interior-stations.json" in provenance["files"]
    config = (level / "choke/case.cfg").read_text()
    assert "MARKER_TURBOMACHINERY= ( inlet, outlet )" in config
    assert "station1" in config.split("% INTERIOR_STATIONS=", 1)[1]


def test_selected_interior_scalars_proceed_while_line_is_censored_and_boundaries_stay_separate(tmp_path, monkeypatch):
    from opencad.sim import cli, remote
    from opencad.truth import performance
    from opencad.truth.manifest import PerformanceObservable

    declared = _r37_sim(
        [1.0, 0.8],
        interior_station_planes_mm=[-41.9, 106.7],
        interior_station_ids=["station1", "station4"],
        observable_station_source="interior",
    )
    sim = cli.simulation(SimpleNamespace(simulations=[declared]), "r37", "choke", hosts="fixture")
    sim.settings.pop("hub_leakage")
    cases = {"choke": SimpleNamespace(id="choke", values={
        "speedRpm": 17188.7,
        "inletTotalPressurePa": 101325.0,
        "inletTotalTemperatureK": 288.15,
        "outletStaticPressurePa": 100000.0,
    })}
    obs = [
        SimpleNamespace(id="pr", quantity="total_pressure_ratio", unit="-", case="choke", line=None),
        SimpleNamespace(id="flow", quantity="mass_flow", unit="kg/s", case="choke", line=None),
        SimpleNamespace(id="angle", quantity="exit_flow_angle", unit="deg", case="choke", line=None),
        SimpleNamespace(id="prSpan", quantity="total_pressure_ratio", unit="-", case="choke",
                        line=((0.20, 0.0, 106.7), (0.30, 0.0, 106.7))),
    ]
    monkeypatch.setattr(su2, "rotor_geometry", lambda *_a, **_k: _r37_row()[0])
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "fixture", "sha256": "a" * 64})
    def rotor_mesh(_rg, _zin, _zout, _spacing, factor, _sim, **_kwargs):
        return (
            SimpleNamespace(row=SimpleNamespace(cell_count=round(3000 / factor**3))),
            {"quality": {}, "passage": "rotor", "interior_station_planes_mm": [-41.9, 106.7],
             "interior_station_ids": ["station1", "station4"]},
        )

    monkeypatch.setattr(su2, "rotor_mesh", rotor_mesh)
    plane_mm = [-60.0, -41.9, 106.7, 130.0]
    section = ((0.20, 0.00), (0.30, 0.00), (0.30, 0.10), (0.20, 0.10))
    points = np.asarray([[x, y, z * su2.MM] for z in plane_mm for x, y in section])
    station_geometry = {
        "schema": 1,
        "kind": "structured-interior-stations",
        "origin_m": [0.0, 0.0, 0.0],
        "axis": [0.0, 0.0, 1.0],
        "stations": [
            {"id": "station1", "plane_mm": -41.9, "nodes": [4, 5, 6, 7], "faces": [[4, 5, 6, 7]]},
            {"id": "station4", "plane_mm": 106.7, "nodes": [8, 9, 10, 11], "faces": [[8, 9, 10, 11]]},
        ],
    }

    def write_mesh(_mesh, level, _stations=None):
        (level / "mesh.su2").write_text("fixture mesh")
        np.save(level / "points.npy", points)
        (level / "interior-stations.json").write_text(json.dumps(station_geometry))
        return {"inlet": list(range(4)), "outlet": list(range(12, 16))}

    monkeypatch.setattr(su2, "write_rotor", write_mesh)

    def diagnostic_rake(_fields, _geometry, _blades, _gas, _axis, _origin, operator, _machine):
        return {
            "status": "ok",
            "operator": operator.record(),
            "stations": [],
            "performance": {"total_pressure_ratio": 99.0},
            "profile": [{"span_pct": 50.0, "total_pressure_ratio": 99.0}],
        }

    monkeypatch.setattr(su2, "_measurement_station_report", diagnostic_rake)
    native_plane_averages = su2.plane_averages
    boundary_profile_lines = []

    def plane_averages(*args, **kwargs):
        boundary_profile_lines.append(kwargs.get("line"))
        return native_plane_averages(*args, **kwargs)

    monkeypatch.setattr(su2, "plane_averages", plane_averages)

    def native_restart(path):
        gamma, gas_constant = 1.4, 287.058
        states = [
            (90000.0, 290.0, 80.0),
            (100000.0, 300.0, 100.0),
            (190000.0, 340.0, 120.0),
            (150000.0, 320.0, 90.0),
        ]
        rows = []
        for pressure, temperature, axial in states:
            density = pressure / (gas_constant * temperature)
            energy = pressure / (gamma - 1.0) + 0.5 * density * axial**2
            rows.extend([[*point, density, 0.0, 0.0, density * axial, energy] for point in points[len(rows):len(rows) + 4]])
        su2.write_restart(
            path,
            ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"],
            np.asarray(rows),
        )

    def surface(path):
        rows = []
        for ids, pressure, temperature, axial in (
            (range(4), 90000.0, 290.0, 80.0),
            (range(12, 16), 150000.0, 320.0, 90.0),
        ):
            density = pressure / (287.058 * temperature)
            rows.extend(" ".join(map(str, [*points[index], density, pressure, temperature, 0.0, 0.0, axial])) for index in ids)
        path.write_text(
            'VARIABLES= "x","y","z","Density","Pressure","Temperature","Velocity_x","Velocity_y","Velocity_z"\n'
            'ZONE NODES= 8, ELEMENTS= 2, ZONETYPE=FEQUADRILATERAL\n'
            + "\n".join(rows) + "\n1 2 3 4\n5 6 7 8\n"
        )

    def returns(jobs, _spec):
        for job in jobs:
            case = job["case_dir"] / "choke"
            surface(case / "surface_flow.dat")
            native_restart(case / "restart.dat")
            (case / "history.csv").write_text(
                "Inner_Iter,MassFlowIn_1,MassFlowOut_1\n" + "".join(f"{i},1.0,0.9\n" for i in range(30))
            )
            (case / "log.su2").write_text("All convergence criteria satisfied.\n")
            (case / "done.json").write_text('{"code":0,"outlet_pressure":100000.0}')
        return [{"code": 0, "image": job["image"], "runtime": "remote"} for job in jobs]

    monkeypatch.setattr(remote, "run_many", returns)
    result = su2.run(sim, obs, _r37_geometry(tmp_path, (-60.0, 130.0)), cases)
    assert result["status"] == "ok", result.get("error")
    assert len(result["runs"]) == 2
    run = result["runs"][-1]
    conservative = run["interior_station_report"]["conservative"]
    assert run["values"]["total_pressure_ratio"] == pytest.approx(conservative["performance"]["total_pressure_ratio"])
    assert run["values"]["total_temperature_ratio"] == pytest.approx(conservative["performance"]["total_temperature_ratio"])
    assert run["values"]["isentropic_efficiency"] == pytest.approx(conservative["performance"]["isentropic_efficiency"])
    assert run["values"]["mass_flow"] == pytest.approx(conservative["performance"]["mass_flow_out_kgs"])
    assert run["values"]["exit_flow_angle"] == pytest.approx(conservative["stations"][-1]["absolute_flow_angle_deg"])
    assert run["values"]["total_pressure_ratio"] != pytest.approx(
        run["physical_boundary_reductions"]["outlet"]["p0"] / run["physical_boundary_reductions"]["inlet"]["p0"]
    )
    assert run["boundary_mass_conservation"] == pytest.approx({
        "inlet_kgs": 36.0, "outlet_kgs": 32.4, "hub_leak_kgs": 0.0, "relative_balance": 0.1,
    })
    assert result["conservation"]["mass_balance"]["value"] == pytest.approx(0.1)
    assert run["interior_station_report"]["measurement"]["status"] == "ok"
    assert run["interior_station_report"]["measurement"]["performance"]["total_pressure_ratio"] == 99.0
    assert run["observable_station_source"] == "interior"
    assert result["method_identity"]["observable_station_source"] == "interior"
    assert set(result["observables"]) == {"pr", "flow", "angle", "prSpan"}
    assert result["observables"]["pr"]["value"] == pytest.approx(run["values"]["total_pressure_ratio"])
    assert result["observables"]["flow"]["value"] == pytest.approx(run["values"]["mass_flow"])
    assert result["observables"]["angle"]["value"] == pytest.approx(run["values"]["exit_flow_angle"])
    unavailable = result["observables"]["prSpan"]
    assert unavailable["status"] == "unavailable" and unavailable["branch_status"] == "censored"
    assert unavailable["reason"] == su2.INTERIOR_PROFILE_UNAVAILABLE
    assert unavailable["resolved"] is False and unavailable["scorable"] is False
    assert "value" not in unavailable and "series" not in unavailable
    assert boundary_profile_lines and all(line is None for line in boundary_profile_lines)
    assert result["refinement"]["ok"]
    assert "prSpan" not in result["refinement"]["observables"]
    assert result["refinement"]["skipped"] == []
    reference = PerformanceObservable(
        id="prSpan",
        quantity="total_pressure_ratio",
        unit="-",
        evidence="C",
        value=2.0,
        tolerance=0.01,
    )
    assert performance.check(reference, unavailable, tmp_path)["status"] == "no-prediction"


@pytest.mark.parametrize("carry_walls", [False, True, "legacy"])
def test_a_held_rotor_level_starts_from_the_coarser_levels_settled_run_and_continues_its_own(tmp_path, monkeypatch, carry_walls):
    held, live = 121000.0, tmp_path / "r37"
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    first = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, held=held)  # a dry run rooted where the levels live
    assert first["runs"][0]["start"] == {"kind": "throttled", "iterations": 8000}
    coarse = live / "level-1.25"
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde"]

    def solution(points: np.ndarray) -> np.ndarray:  # axisymmetric, so its periodic images agree
        r = np.hypot(points[:, 0], points[:, 1])
        return np.column_stack([points, 1.0 + 2.0 * r, -1800.0 * points[:, 1], 1800.0 * points[:, 0], 150.0 + 0 * r, 2.5e5 + 1e3 * r, 1e-5 + 0 * r])

    def result(path: Path, key: str, iterations: int, settled: bool) -> None:
        path.write_text(json.dumps({"hash": key, "iterations": iterations, "converged": False, "settle": {"settled": settled},
                                    "values": {"isentropic_efficiency": 0.86, "total_pressure_ratio": 2.03}}))

    su2.write_restart(coarse / "choke" / "restart.dat", names, solution(np.load(coarse / "points.npy")))
    key = su2.solve_key(json.loads((coarse / "mesh.json").read_text())["key"], (coarse / "choke" / "case.cfg").read_text())
    result(coarse / "choke" / "result.json", key, 8000, False)
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"]["kind"] == "throttled"  # not settled
    result(coarse / "choke" / "result.json", key, 8000, True)
    planned = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)
    assert planned["runs"][0]["start"] == {"kind": "carried", "from_level": "1.25", "source_iterations": 8000, "iterations": 8000}
    other = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held + 1000.0)  # another back pressure: another solve key
    assert other["runs"][0]["start"]["kind"] == "throttled"
    # the run carries it to the finer level's points and resumes there (a stand-in runtime records what it was asked to run)
    launched = []

    def runtime_run(image, argv, *, mounts, **_kw):
        launched.append(json.loads((Path(next(iter(mounts))) / "cases.json").read_text())["cases"][0])
        return {"code": 0, "runtime": "container", "image": image, "digest": None, "seconds": 0.0}

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda image, rt: True)
    monkeypatch.setattr(runtime, "run", runtime_run)
    if carry_walls == "legacy":
        (coarse / "markers.json").unlink()
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held, carry_wall_conditions=bool(carry_walls))
    fine = live / "level-1" / "choke"
    assert launched[-1]["resume"] == "initial" and launched[-1]["resume_iterations"] == 8000 and "start" not in launched[-1]
    start = r["runs"][0]["start"]
    assert start["kind"] == "carried" and start["carry"]["sha256"] == hashlib.sha256((fine / "initial.dat").read_bytes()).hexdigest()
    got_names, got = su2.read_restart(fine / "initial.dat")
    expected = solution(np.load(live / "level-1" / "points.npy"))
    assert got_names == names and np.array_equal(got[:, :3], expected[:, :3]) and np.abs(got[:, 3] / expected[:, 3] - 1).max() < 1e-2
    rg = _r37_row()[0]  # from the coarse level's restart, about the rotor's own axis
    su2.carry_solution(coarse / "choke" / "restart.dat", expected[:, :3], tmp_path / "check.dat", blade_count=36, origin=rg["origin"] * su2.MM,
                       axis=rg["axis"])
    if carry_walls is True:
        report = start["carry"]["wall_conditions"]
        assert report["protected"] > 0 and report["skipped"] > 0
        markers = json.loads((fine.parent / "markers.json").read_text())
        changed = np.zeros(len(got), dtype=bool)
        changed[np.unique(np.concatenate([markers[name] for name in ("blade", "hub", "hub_static", "shroud")]))] = True
        _, ordinary = su2.read_restart(tmp_path / "check.dat")
        assert np.array_equal(got[~changed], ordinary[~changed]) and np.array_equal(got[:, :4], ordinary[:, :4])
        # Nonzero source SA is outside the proven zero-wall rule.
        assert np.array_equal(got[:, 8], ordinary[:, 8])
        def internal(a):
            return a[:, 7] / a[:, 3] - 0.5 * np.square(a[:, 4:7] / a[:, 3, None]).sum(axis=1)
        np.testing.assert_allclose(internal(got), internal(ordinary), rtol=1e-13, atol=1e-8)
    else:
        if carry_walls == "legacy":
            report = start["carry"]["wall_conditions"]
            assert report["scope"] == "legacy" and report["protected"] == 0 and "missing native mesh" in report["reason"]
        else:
            assert "wall_conditions" not in start["carry"]
        assert (tmp_path / "check.dat").read_bytes() == (fine / "initial.dat").read_bytes()
    # its own job ended at its ceiling and the ceiling is raised: continued from its restart, the finished job kept
    key1 = su2.solve_key(json.loads((live / "level-1" / "mesh.json").read_text())["key"], (fine / "case.cfg").read_text())
    for name, text in (("history.csv", '"Inner_Iter"\n0\n'), ("done.json", json.dumps({"code": 0})), ("log.su2", "log\n")):
        (fine / name).write_text(text)  # with started.json of the same key, which alone once reused a finished case
    su2.write_restart(fine / "restart.dat", got_names, got)
    result(fine / "result.json", key1, 8000, False)
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held, iterations=10000)
    assert launched[-1]["resume"] == "restart" and launched[-1]["resume_iterations"] == 2000
    assert r["runs"][0]["start"] == {"kind": "continued", "held_iterations": 8000, "iterations": 2000}
    assert {"history_1.csv", "result_1.json", "done_1.json", "log_1.su2", "restart.dat"} <= {p.name for p in fine.iterdir()}
    assert json.loads((fine / "result_1.json").read_text())["iterations"] == 8000
    # done at its ceiling: reused (a fresh dry-run scratch, as the CLI's)
    result(fine / "result.json", key1, 10000, False)
    shutil.rmtree(tmp_path / "dry")
    again = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, iterations=10000)
    assert again["runs"][0]["reuse"] == str(fine) and [m["built"] for m in again["meshes"]] == [False]


def test_a_held_rotor_level_carries_from_a_named_coarser_levels_latest_solution_settled_or_not(tmp_path, monkeypatch):
    held, live = 121000.0, tmp_path / "r37"
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, held=held)
    coarse = live / "level-1.25"
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde"]
    pts = np.load(coarse / "points.npy")
    r_ = np.hypot(pts[:, 0], pts[:, 1])
    su2.write_restart(coarse / "choke" / "restart.dat", names, np.column_stack([pts, 1.0 + 2.0 * r_, -1800.0 * pts[:, 1], 1800.0 * pts[:, 0],
                                                                                150.0 + 0 * r_, 2.5e5 + 1e3 * r_, 1e-5 + 0 * r_]))
    restart_sha = hashlib.sha256((coarse / "choke" / "restart.dat").read_bytes()).hexdigest()
    key = su2.solve_key(json.loads((coarse / "mesh.json").read_text())["key"], (coarse / "choke" / "case.cfg").read_text())
    (coarse / "choke" / "result.json").write_text(json.dumps({"hash": key, "iterations": 103000, "converged": False,
                                                              "settle": {"settled": False}}))
    # the default start stays the settled-source rule: an unsettled coarser level is no start
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == {"kind": "throttled", "iterations": 8000}
    planned = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, carry_from=1.25)
    assert planned["runs"][0]["start"] == {"kind": "carried", "from_level": "1.25", "source_iterations": 103000, "iterations": 8000,
                                           "source": "carry_from", "settled": False, "source_sha256": restart_sha}
    # a named level that cannot give a start is an error, never another start
    for named, why in ((0.8, "not coarser"), (1.5, "no level with a solution")):
        r = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, carry_from=named)
        assert r["status"] == "failed" and why in r["error"]
    other = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held + 1000.0, carry_from=1.25)  # another solve key at 1.25
    assert other["status"] == "failed" and "no level with a solution" in other["error"]
    # the run carries it (provenance kept with the carry's own record); carry_from is no part of the level's solve key, so the
    # next job continues the level's own run with or without it
    launched = []

    def runtime_run(image, argv, *, mounts, **_kw):
        launched.append(json.loads((Path(next(iter(mounts))) / "cases.json").read_text())["cases"][0])
        return {"code": 0, "runtime": "container", "image": image, "digest": None, "seconds": 0.0}

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda image, rt: True)
    monkeypatch.setattr(runtime, "run", runtime_run)
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held, carry_from=1.25)
    fine = live / "level-1" / "choke"
    start = r["runs"][0]["start"]
    assert launched[-1]["resume"] == "initial" and launched[-1]["resume_iterations"] == 8000
    assert {k: start[k] for k in ("kind", "from_level", "source_iterations", "source", "settled", "source_sha256")} == {
        "kind": "carried", "from_level": "1.25", "source_iterations": 103000, "source": "carry_from", "settled": False, "source_sha256": restart_sha}
    assert start["carry"]["source_sha256"] == restart_sha and start["carry"]["sha256"] == hashlib.sha256((fine / "initial.dat").read_bytes()).hexdigest()
    key1 = su2.solve_key(json.loads((live / "level-1" / "mesh.json").read_text())["key"], (fine / "case.cfg").read_text())
    (fine / "restart.dat").write_bytes((fine / "initial.dat").read_bytes())
    for name, text in (("history.csv", '"Inner_Iter"\n0\n'), ("done.json", json.dumps({"code": 0})), ("log.su2", "log\n")):
        (fine / name).write_text(text)
    (fine / "result.json").write_text(json.dumps({"hash": key1, "iterations": 8000, "converged": False, "settle": {"settled": False}}))
    shutil.rmtree(tmp_path / "dry")  # a fresh dry-run scratch, as the CLI's
    for extra in ({"carry_from": 1.25}, {}):
        nxt = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, iterations=10000, **extra)
        assert nxt["runs"][0]["start"] == {"kind": "continued", "held_iterations": 8000, "iterations": 2000}


def test_named_held_checkpoint_at_current_mesh_key_starts_at_pressure_with_fresh_history(tmp_path, monkeypatch):
    pressure = 137000.0
    image = "example.invalid/cfd-worker-su2@sha256:" + "a" * 64
    archive = tmp_path / "verified-source"
    remote_settings = {"remote": "azure:eastus:Standard_HB368rs_v5", "image": image}
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, held=pressure)
    level = tmp_path / "r37/level-1.25"
    seed = archive / su2.SAME_MESH / level.name / "choke"
    seed.mkdir(parents=True)
    original = b"verified held checkpoint"
    (seed / "restart.dat").write_bytes(original)
    (seed / "history.csv").write_text('"Inner_Iter"\n0\n')  # source history is diagnostic only
    rec = {"key": "b" * 64, "mesh_key": json.loads((level / "mesh.json").read_bytes())["key"],
           "mesh_sha256": su2._file_hash(level / "mesh.su2"),
           "fields": su2.solution_fields((level / "choke/case.cfg").read_text()),
           "image_digest": image.split("@")[1], "outlet_pressure": pressure, "iterations": 303, "settled": False}
    source = seed / "source.json"

    def plan(update, held=pressure):
        source.write_text(json.dumps(rec | update))
        return _r37_run(tmp_path, [1.25], monkeypatch, dry=True, held=held,
                        same_mesh_from=str(archive), **remote_settings)["runs"][0]

    for bad in ({"mesh_sha256": "0" * 64}, {"fields": ["KIND_TURB_MODEL= SST"]}, {"image_digest": "other"}):
        assert plan(bad)["start"]["kind"] == "throttled"
    assert plan({}, held=136791.479)["start"]["from_pressure"] == pressure
    row = plan({})
    assert row["reuse"] is None and row["start"]["kind"] == "same-mesh"
    assert row["start"]["source_iterations"] == 303 and row["start"]["iterations"] == 8000
    assert row["start"]["source_sha256"] == hashlib.sha256(original).hexdigest()

    def observe(_image, _argv, *, mounts, **_kw):
        directory = Path(next(iter(mounts)))
        issued = json.loads((directory / "cases.json").read_bytes())["cases"][0]
        assert issued["resume"] == "initial" and issued["resume_iterations"] == 8000
        assert issued["fixed"] == pressure and "resume_from" not in issued
        assert (directory / "choke/initial.dat").read_bytes() == original
        assert not list((directory / "choke").glob("history*.csv"))
        raise RuntimeError("stopped before solver")

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda *_: True)
    monkeypatch.setattr(runtime, "run", observe)
    with pytest.raises(RuntimeError, match="stopped before solver"):
        _r37_run(tmp_path, [1.25], monkeypatch, dry=False, held=pressure, same_mesh_from=str(archive), image=image)
    assert (seed / "restart.dat").read_bytes() == original
    assert not (tmp_path / "r37" / su2.SAME_MESH).exists()


def test_a_held_rotor_level_at_another_back_pressure_starts_from_its_own_run_there_set_aside(tmp_path, monkeypatch):
    held, lower, live = 121000.0, 118500.0, tmp_path / "r37"
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, held=held)
    level = live / "level-1.25"
    case = level / "choke"
    key = su2.solve_key(json.loads((level / "mesh.json").read_text())["key"], (case / "case.cfg").read_text())
    own = {"history.csv": '"Inner_Iter"\n0\n', "history_1.csv": '"Inner_Iter"\n0\n', "done.json": json.dumps({"code": 0}),
           "log.su2": "log\n", "restart.dat": "solution at 121 kPa\n"}
    for name, text in own.items():
        (case / name).write_text(text)
    (level / "remote.json").write_text(json.dumps({"vm": "a"}))

    def result(path: Path, hash_: str, settled: bool = True) -> None:
        path.write_text(json.dumps({"hash": hash_, "iterations": 8000, "converged": False, "settle": {"settled": settled},
                                    "outlet_pressure": held, "values": {"isentropic_efficiency": 0.86}}))

    result(case / "result.json", "0" * 64)  # not this study's run at that pressure (other settings): no start of its own
    assert _r37_run(tmp_path, [1.25], monkeypatch, dry=True, held=lower)["runs"][0]["start"]["kind"] == "throttled"
    result(case / "result.json", key, settled=False)
    before = _tree(live)
    planned = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, held=lower)
    assert planned["runs"][0]["start"] == {"kind": "rebased", "from_pressure": held, "source_iterations": 8000, "settled": False,
                                           "iterations": 8000}
    assert _tree(live) == before  # a dry run moves nothing
    assert _r37_run(tmp_path, [1.25], monkeypatch, dry=True, held=held)["runs"][0]["reuse"] == str(case)  # at its own pressure: reused
    launched = []

    def runtime_run(image, argv, *, mounts, **_kw):
        launched.append(json.loads((Path(next(iter(mounts))) / "cases.json").read_text())["cases"][0])
        return {"code": 0, "runtime": "container", "image": image, "digest": None, "seconds": 0.0}

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda image, rt: True)
    monkeypatch.setattr(runtime, "run", runtime_run)
    r = _r37_run(tmp_path, [1.25], monkeypatch, dry=False, held=lower)
    aside = live / "held-121000.00" / "level-1.25"
    assert launched[-1]["resume"] == "initial" and launched[-1]["resume_iterations"] == 8000 and launched[-1]["resume_from"] == held
    start = r["runs"][0]["start"]
    assert start["kind"] == "rebased" and start["source"] == str(aside / "choke")
    assert start["source_sha256"] == hashlib.sha256(b"solution at 121 kPa\n").hexdigest() == hashlib.sha256((case / "initial.dat").read_bytes()).hexdigest()
    # the run at the old pressure is kept whole beside the levels, its jobs and its VM records; the case starts a run of its own
    assert {p.name for p in (aside / "choke").iterdir()} == {*own, "result.json"} and (aside / "remote.json").exists()
    assert json.loads((aside / "choke" / "result.json").read_text())["hash"] == key
    assert not list(case.glob("history*.csv")) and not (case / "restart.dat").exists() and not (level / "remote.json").exists()
    assert {"case.cfg", "warm.cfg", "initial.dat", "started.json"} <= {p.name for p in case.iterdir()}
    # the job failed before a result of its own: run again, it starts from the run set aside
    again = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, held=lower)
    assert again["runs"][0]["start"] == {"kind": "rebased", "from_pressure": held, "source_iterations": 8000, "settled": False,
                                         "iterations": 8000}


def test_a_held_rotor_level_on_a_new_key_starts_from_its_last_solution_only_on_byte_identical_mesh_bytes(tmp_path, monkeypatch):
    """A new mesh key (MESH_REV, OpenGrid's build) on the same mesh.su2 bytes: the held case starts from its own last solution
    under the old key (same-mesh) before any coarser level's; other bytes or other solution fields never start from it; with no
    such solution the existing starts apply in their order (settled_source, or carry_from when named)."""
    held, live, prev = 121000.0, tmp_path / "r37", tmp_path / "prev" / "r37"
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde"]
    old_build, new_build = su2.opengrid_build(), {"version": "0.1.0", "sha256": "1" * 64}

    def sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def solve(level: Path, iterations: int, settled: bool, scale: float) -> tuple[str, str]:
        """The level's case solved: its restart and result under the level's current keys; (solve key, restart SHA-256)."""
        pts = np.load(level / "points.npy")
        r_ = np.hypot(pts[:, 0], pts[:, 1])
        su2.write_restart(level / "choke" / "restart.dat", names, np.column_stack(
            [pts, scale + 2.0 * r_, -1800.0 * pts[:, 1], 1800.0 * pts[:, 0], 150.0 + 0 * r_, 2.5e5 + 1e3 * r_, 1e-5 + 0 * r_]))
        key = su2.solve_key(json.loads((level / "mesh.json").read_text())["key"], (level / "choke" / "case.cfg").read_text())
        (level / "choke" / "result.json").write_text(json.dumps({"hash": key, "iterations": iterations, "converged": False,
                                                                 "settle": {"settled": settled}, "outlet_pressure": held}))
        return key, sha(level / "choke" / "restart.dat")

    # level 1.25 settled under the new build (the coarser start), level 1 solved under the old one: 30,000 held, settled
    monkeypatch.setattr(su2, "opengrid_build", lambda: new_build)
    _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, held=held)
    solve(live / "level-1.25", 8000, True, 1.0)
    monkeypatch.setattr(su2, "opengrid_build", lambda: old_build)
    _r37_run(tmp_path, [1.0], monkeypatch, dry=True, dry_root=tmp_path, held=held)
    fine = live / "level-1"
    old_mesh_key = json.loads((fine / "mesh.json").read_text())["key"]
    old_key, old_sha = solve(fine, 30000, True, 3.0)
    mesh_sha = sha(fine / "mesh.su2")
    monkeypatch.setattr(su2, "opengrid_build", lambda: new_build)
    same = {"kind": "same-mesh", "source_key": old_key, "source_iterations": 30000, "settled": True, "source_sha256": old_sha,
            "mesh_sha256": mesh_sha, "source": str(fine / "choke"), "iterations": 8000}
    carried = {"kind": "carried", "from_level": "1.25", "source_iterations": 8000, "iterations": 8000}

    # a dry run builds the new key aside, finds the same bytes and starts from the old key's solution, moving nothing
    before = _tree(live)
    planned = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)
    assert [m["built"] for m in planned["meshes"]] == [True] and planned["runs"][0]["start"] == same
    assert sha(tmp_path / "dry" / "r37" / "level-1" / "mesh.su2") == mesh_sha and _tree(live) == before
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, carry_from=1.25)["runs"][0]["start"] == same
    # other mesh bytes start cold from it, never warm: the coarser level's settled solution instead
    real = (fine / "mesh.su2").read_bytes()
    (fine / "mesh.su2").write_bytes(real + b"% another mesh\n")
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == carried
    (fine / "mesh.su2").write_bytes(real)
    # other solution fields (another turbulence model) neither: and no coarser solve at those settings, so throttled
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, turbulence_model="SST")["runs"][0]["start"]["kind"] == "throttled"
    # no solution under the old key: the existing starts, settled_source by default, carry_from when named
    (fine / "choke" / "restart.dat").rename(tmp_path / "restart.dat")
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == carried
    named = _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, carry_from=1.25)["runs"][0]["start"]
    assert named["kind"] == "carried" and named["source"] == "carry_from" and named["settled"] is True
    (tmp_path / "restart.dat").rename(fine / "choke" / "restart.dat")
    # the previous attempt's level, which a stage restart sets aside, is read where it lies
    prev.mkdir(parents=True)
    fine.rename(prev / "level-1")
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == same | {"source": str(prev / "level-1" / "choke")}
    (prev / "level-1").rename(fine)

    # the runs (a stand-in runtime records what each was asked to run) copy the kept solution to the case's start
    launched = []

    def runtime_run(image, argv, *, mounts, **_kw):
        launched.append(json.loads((Path(next(iter(mounts))) / "cases.json").read_text())["cases"][0])
        return {"code": 0, "runtime": "container", "image": image, "digest": None, "seconds": 0.0}

    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda image, rt: True)
    monkeypatch.setattr(runtime, "run", runtime_run)
    stash = live / su2.SAME_MESH / "level-1" / "choke"
    # a truth run rotates sim to sim.prev and drops it at the stage's end: the source is kept beside the levels first
    shutil.copytree(fine, tmp_path / "old-level-1")
    prev.mkdir(parents=True, exist_ok=True)
    fine.rename(prev / "level-1")
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held)
    assert r["runs"][0]["start"] == same | {"source": str(stash)} and sha(fine / "choke" / "initial.dat") == old_sha
    assert launched[-1]["resume"] == "initial" and launched[-1]["resume_iterations"] == 8000
    shutil.rmtree(tmp_path / "prev")
    shutil.rmtree(tmp_path / "dry", ignore_errors=True)
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == same | {"source": str(stash)}
    shutil.rmtree(fine)
    shutil.rmtree(live / su2.SAME_MESH)
    (tmp_path / "old-level-1").rename(fine)
    # a study in place (sim study) remeshes the level under its new key: the old solution is set aside before the wipe
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held)
    assert r["runs"][0]["start"] == same | {"source": str(stash)}
    assert launched[-1]["resume"] == "initial" and launched[-1]["resume_iterations"] == 8000 and "resume_from" not in launched[-1]
    assert json.loads((fine / "mesh.json").read_text())["key"] != old_mesh_key and sha(fine / "mesh.su2") == mesh_sha
    assert sha(fine / "choke" / "initial.dat") == sha(stash / "restart.dat") == old_sha and not (fine / "choke" / "restart.dat").exists()
    # the job left no result of its own: the next run starts from the stash again; a stash on other bytes is no start
    shutil.rmtree(tmp_path / "dry")
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == same | {"source": str(stash)}
    record = json.loads((stash / "source.json").read_text())
    (stash / "source.json").write_text(json.dumps(record | {"mesh_sha256": "0" * 64}))
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["start"] == carried
    (stash / "source.json").write_text(json.dumps(record))
    # once the level's own run has a result it continues that run, and the stash goes
    new_key, _ = solve(fine, 8000, False, 3.0)
    assert new_key != old_key
    r = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held, iterations=10000)
    assert r["runs"][0]["start"] == {"kind": "continued", "held_iterations": 8000, "iterations": 2000}
    assert not (live / su2.SAME_MESH).exists()


def _inward_hub_duals(points, strip):
    """Independently sum the median-dual corner polygons on the public +z-axis fixture."""
    xyz = points[strip]
    center = xyz.mean(axis=1)
    nodes = np.unique(strip)
    normal = np.zeros((len(nodes), 3))
    for i in range(4):
        vertex = xyz[:, i]
        next_mid = (vertex + xyz[:, (i + 1) % 4]) / 2
        prev_mid = (vertex + xyz[:, (i - 1) % 4]) / 2
        area = (np.cross(next_mid - vertex, center - vertex) + np.cross(center - vertex, prev_mid - vertex)) / 2
        area *= np.sign(np.sum(area[:, :2] * center[:, :2], axis=1))[:, None]
        np.add.at(normal, np.searchsorted(nodes, strip[:, i]), area)
    return normal


def test_a_single_rotor_meshes_through_opengrids_row_intake_with_the_legacy_markers_and_leak_record():
    rg, g = _r37_row()
    sim = _r37_sim([1.25])
    leak = su2.hub_leakage(sim, rg)
    source = {"name": "r37-rotor", "sources": g["sources"], "deflection_mm": g["deflection_mm"], "extraction": g["extraction"]}
    mesh, meta = su2.rotor_mesh(rg, -41.9, 106.7, su2._spacing(sim), 1.25, sim, leak=leak, source=source)
    q = meta["quality"]
    assert q["nonpositive"] == 0 and q["distorted"] == 0 and q["failed_gates"] == [] and q["profile"] == "su2"
    assert all(w["chordal_max_m"] <= w["chordal_threshold_m"] for w in q["walls"]) and q["walls"][0]["patch"] == "blade"  # QT-6
    assert meta["mesher"].startswith("opengrid") and meta["clearance_construction"] == "v5" and meta["gap_layers"] > 0
    assert json.loads(mesh.row.manifest_json())["spec"]["refinement_factor"] == pytest.approx(0.8)  # opencad level f: OpenGrid 1/f
    # the legacy marker names: a gap's blade_tip joins blade, every other OpenGrid patch keeps its name
    assert set(mesh.patches) == {"inlet", "outlet", "blade", "hub_leak", "hub", "hub_static", "shroud", "periodic1", "periodic2"}
    assert len(mesh.patches["blade"][1]) == len(mesh.row.patches["blade"]) + len(mesh.row.patches["blade_tip"])
    assert meta["blade_patches"] == ["blade", "blade_tip"]
    # the assembly frame (here the spec's own: axis +z through the origin) and the fluid body's planes as the stations
    assert np.array_equal(mesh.points, mesh.intake.to_assembly(np.asarray(mesh.row.points)))
    z = mesh.points[:, 2] / su2.MM
    assert np.allclose(z[np.unique(mesh.patches["inlet"][1])], -41.9) and np.allclose(z[np.unique(mesh.patches["outlet"][1])], 106.7)
    hub = np.unique(mesh.patches["hub"][1])  # the rotating hub, split at the rotating range's ends
    assert z[hub].min() >= rg["rotating"][0][0] - 3.0 and z[hub].max() <= rg["rotating"][0][1] + 3.0
    # the leak record leak_state reads (D66): the nominal strip re-carved from the stationary hub's faces, its nodes, free
    # unless on a wall or a periodic node whose image is not free, each one's injecting fraction and the free nodes' dual area,
    # with OpenGrid's own band beside it
    lm = meta["leak"]
    strip = mesh.patches["hub_leak"][1]
    nodes = np.unique(strip)
    walls = np.concatenate([mesh.patches[n][1].ravel() for n in ("blade", "hub", "hub_static", "shroud")])
    free = np.asarray(lm["free_mask"], bool)
    cyclic = mesh.patches["periodic1"][0]
    images = su2.periodic_images(mesh.points, mesh.patches["periodic1"][1], mesh.patches["periodic2"][1], nodes, np.array([0.0, 0.0, 1.0]),
                                 np.zeros(3), cyclic["transform"]["angle_rad"], cyclic["match_tolerance"])
    free_nodes = set(nodes[free].tolist())
    held = nodes[~free & ~np.isin(nodes, walls)]
    assert np.allclose(np.asarray(lm["xyz"]), mesh.points[nodes]) and lm["nodes"] == len(nodes) == len(lm["free_mask"]) == len(lm["fraction"])
    assert not np.isin(nodes[free], walls).any() and 0 < lm["free"] < lm["nodes"]
    assert all(images.get(n, n) in free_nodes for n in free_nodes) and all(images[n] not in free_nodes for n in held.tolist())
    own = json.loads(mesh.row.record_json())["hub_leak"]
    band = lm["opengrid_band"]
    assert band["area_mm2"] * su2.MM ** 2 == pytest.approx(own["free_area_m2"], rel=1e-12) and band["free"] == own["free_nodes"]
    nominal = leak["gap_mm"] * 2 * math.pi * float(rg["flowpath"].hub(np.array([leak["z_mm"]]))[0]) / 36
    assert lm["gap_area_mm2"] == pytest.approx(nominal) and lm["area_mm2"] >= nominal > band["area_mm2"]
    X = mesh.points[strip]
    dual = np.zeros(len(mesh.points))
    np.add.at(dual, strip.ravel(), np.repeat(0.125 * np.linalg.norm(np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1]), axis=1), 4))
    f = np.asarray(lm["fraction"])
    assert (f[~free] == 0).all() and float(f @ dual[nodes]) == pytest.approx(nominal * su2.MM ** 2)  # the nominal area, exactly
    zn = z[nodes]
    assert zn[f == 1].min() >= zn[free & (f < 1)].max()  # filled from the rotating hub upstream
    assert zn.max() <= leak["z_mm"] + 1e-9 and not np.isin(strip, mesh.patches["hub"][1]).any()  # no strip node on the rotating hub
    # OpenGrid's stationary faces, split otherwise
    assert len(mesh.patches["hub_static"][1]) + len(strip) == len(mesh.row.patches["hub_static"]) + len(mesh.row.patches["hub_leak"])
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(p_out=None, mdot_passage=0.57, rpm=17188.7)
    st = su2.leak_state(case, lm, sim, su2.gas(sim), rotor)
    normals = _inward_hub_duals(mesh.points, strip)
    assert st["rho"] * np.einsum("ij,ij->", st["speed"][:, None] * st["dir"], normals) == pytest.approx(0.0505 / 36, rel=1e-10)
    assert np.array_equal(st["speed"] > 0, f > 0)
    cfg = su2.config(case, {"markers": list(mesh.patches), "leak": lm}, sim, su2.gas(sim), warm=False, rotor=rotor)
    assert "MARKER_INLET= ( hub_leak," in cfg and "MARKER_HEATFLUX= ( blade, 0.0, hub, 0.0, hub_static, 0.0, shroud, 0.0 )" in cfg


def test_a_stage_meshes_each_row_through_opengrid_into_one_multizone_mesh_with_the_nominal_leak_strip(tmp_path, monkeypatch):
    # Rotor 37's row twice (a real stage's rows take minutes at any spacing OpenGrid accepts): row 2 meshed between row 1's
    # stations without the leak, so each zone is a real OpenGrid row under the stage's names
    rg, g = _r37_row()
    sim = _r37_sim([1.25], passage="stage", hub_leakage=json.dumps({"mass_flow_kgs": 0.0505, "gap_mm": 0.75, "density_kgm3": 1.02,
                                                                   "row": 1}))
    source = {"name": "r37-rotor", "sources": g["sources"], "deflection_mm": g["deflection_mm"], "extraction": g["extraction"]}
    real = su2.rotor_mesh
    monkeypatch.setattr(su2, "rotor_mesh", lambda g_, _z_in, _z_out, *a, **k: real(g_, -41.9, 106.7, *a, **k))
    leak = su2.hub_leakage(sim, rg)
    built = su2.stage_mesh([rg, rg], [-41.9, 106.7, 200.0], su2._spacing(sim), 1.25, sim, leak=leak, sources=[source, source])
    zones, infos = [z for z, _ in built], [i for _, i in built]
    for k, (zone, info) in enumerate(built):
        q = info["quality"]
        assert q["profile"] == "su2" and q["failed_gates"] == [] and zone.cells == q["cells"] == zone.hexmesh.cell_count
        assert set(zone.patches) <= set(su2.zone_markers(k + 1, 2).values())  # inlet, mixout1 | mixin2, outlet, <marker><k>
        for kind, _faces in zone.patches.values():  # a cyclic pair names its partner in the same zone
            assert kind["type"] != "cyclic" or kind["neighbour"] in zone.patches
    assert {"inlet", "mixout1", "blade1", "hub_leak1", "periodic1_1", "periodic2_1"} <= set(zones[0].patches)
    assert {"mixin2", "outlet", "blade2", "periodic1_2", "periodic2_2"} <= set(zones[1].patches) and "hub_leak2" not in zones[1].patches
    z = zones[0].points[:, 2] / su2.MM  # the assembly frame, the row's own stations
    assert np.allclose(z[np.unique(zones[0].patches["inlet"][1])], -41.9) and np.allclose(z[np.unique(zones[0].patches["mixout1"][1])], 106.7)
    # the leak on its row, as the nominal strip (D70): the gap times the passage's share of the hub circumference, exactly
    lm = infos[0]["leak"]
    nominal = 0.75 * 2 * math.pi * float(rg["flowpath"].hub(np.array([leak["z_mm"]]))[0]) / 36
    strip, P = zones[0].patches["hub_leak1"][1], zones[0].points
    X = P[strip]
    dual = np.zeros(len(P))
    np.add.at(dual, strip.ravel(), np.repeat(0.125 * np.linalg.norm(np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1]), axis=1), 4))
    nodes = np.unique(strip)
    assert np.allclose(np.asarray(lm["xyz"]), P[nodes]) and lm["gap_area_mm2"] == pytest.approx(nominal)
    assert float(np.asarray(lm["fraction"]) @ dual[nodes]) == pytest.approx(nominal * su2.MM ** 2) and "leak" not in infos[1]
    # one SU2 multizone mesh by OpenGrid's writer, and the level's MeshProvenance hashing every file it names
    markers = su2.write_stage(zones, tmp_path)
    assert (tmp_path / "mesh.su2").read_text()[:20].startswith("NZONE= 2\nIZONE= 1\n")
    prov = json.loads((tmp_path / "provenance.json").read_text())
    assert prov["generator"] == "opengrid" and prov["cells"] == sum(z.cells for z in zones)
    assert set(prov["files"]) == {"mesh.su2"} | {f"{s}_{k}.json" for s in ("manifest", "row-spec", "row-intake") for k in (0, 1)}
    assert all(hashlib.sha256((tmp_path / n).read_bytes()).hexdigest() == h for n, h in prov["files"].items())
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([*prov["files"], "provenance.json", "points_0.npy", "points_1.npy"])
    # the writer's own stages beside the zones' manifests: the interface build (both sides' station faces) and write_su2
    stage = {st["name"]: st for st in prov["perf"]["stage"]["stages"]}
    assert len(prov["perf"]["zones"]) == 2 and list(stage) == ["interface", "write_su2"]
    faces = sum(len(zones[k].patches[m][1]) for k, m in ((0, "mixout1"), (1, "mixin2")))
    assert stage["interface"]["work"] == {"faces": faces} and "us_per_face" in stage["interface"]["rates"]
    assert set(markers) == {n for zone in zones for n in zone.patches}
    master, _ = su2.stage_config(_case(p_out=None, mdot_passage=0.5, rpm=17188.7),
                                 {"markers": list(markers), "zones": infos}, sim, su2.gas(sim), warm=False, rows=_rows())
    assert "MARKER_INLET= ( hub_leak1," in master and "MARKER_ANALYZE= ( hub_leak1 )" in master and "INLET_TYPE= MASS_FLOW" in master
    assert "hub_leak1, 0.0" not in master and "mixout1" in master and "mixin2" in master  # an inlet, not a wall


_ROTOR_MESH = su2.rotor_mesh


def _stage_run(work: Path, monkeypatch, *, dry: bool, dry_root: Path | None = None, mass_flow: float = 20.5, **settings):
    """A two-row stage (Rotor 37's row twice, each meshed between the row's own stations, as the stage mesh test does) at a
    target mass flow (the peak case's form)."""
    monkeypatch.setattr(su2, "rotor_geometry", lambda *_a, **_k: _r37_row()[0])
    monkeypatch.setattr(su2, "rotor_mesh", lambda g_, _z_in, _z_out, *a, **k: _ROTOR_MESH(g_, -41.9, 106.7, *a, **k))
    geom = _r37_geometry(work)
    steps = {"rotor": R37 / "sections-zrt.npy", "stator": R37 / "sections-zrt.npy", "casing": R37 / "geometry.json"}
    geom.step = lambda b: steps[b]
    sim = Simulation.model_validate({
        "id": "stage", "physics": "cfd_compressible", "solver": "su2", "cases": ["peak"], "bodies": ["air", "rotor", "stator", "casing"],
        "settings": {"passage": "stage", "rows": '["rotor", "stator"]', "blade_counts": [36, 36], "shroud_body": "casing",
                     "station_planes_mm": [-41.9, 30.0, 106.7], "turbulence_model": "SA", **R37_TEST_SPACING, **settings},
        "refinement": [1.25], "outputs": ["pr"]})
    cases = {"peak": SimpleNamespace(id="peak", values={"speedRpm": 17188.7, "inletTotalPressurePa": 101325.0,
                                                        "inletTotalTemperatureK": 288.15, "massFlowKgs": mass_flow})}
    obs = [SimpleNamespace(id="pr", quantity="total_pressure_ratio", unit="-", case="peak", line=None)]
    return su2.run(sim, obs, geom, cases, dry_root=dry_root or (work / "dry" if dry else None))


def test_a_stage_case_on_a_new_key_starts_its_search_from_its_same_mesh_solution_in_every_zone(tmp_path, monkeypatch):
    """A stage's target-mass-flow case (not held) under another OpenGrid build, on the same multizone mesh bytes: it starts from
    the old key's solution of the same case at the same settings, one file per zone, its search from that solution's back
    pressure; another target is another solve and takes no start from it."""
    live = tmp_path / "stage"
    old_build, new_build = su2.opengrid_build(), {"version": "0.1.0", "sha256": "1" * 64}

    def solve(level: Path) -> str:
        case = level / "peak"
        for k in (0, 1):
            (case / f"restart_{k}.dat").write_bytes(f"zone {k} solution".encode())
        text = (case / "case.cfg").read_text() + "".join((case / f"zone_{k}.cfg").read_text() for k in (1, 2)) \
            + f"\nSTAGE_TARGET_REV= {su2.TWO_ROW_TARGET_REV}"
        key = su2.solve_key(json.loads((level / "mesh.json").read_text())["key"], text)
        (case / "result.json").write_text(json.dumps({"hash": key, "iterations": 8000, "converged": True, "outlet_pressure": 117000.0}))
        # a result from before the target was recorded with it: the target the driver searched for, from its cases.json
        (level / "cases.json").write_text(json.dumps({"cases": [{"dir": "peak", "run": True, "target": 20.5 / 36}]}))
        return key

    def zones_sha(case: Path, stem: str) -> str:
        h = hashlib.sha256()
        for k in (0, 1):
            h.update(f"restart_{k}.dat".encode() + b"\0" + hashlib.sha256((case / f"{stem}_{k}.dat").read_bytes()).digest())
        return h.hexdigest()

    monkeypatch.setattr(su2, "opengrid_build", lambda: old_build)
    _stage_run(tmp_path, monkeypatch, dry=True, dry_root=tmp_path)
    level = live / "level-1.25"
    old_key = solve(level)
    mesh_sha = _sha(level / "mesh.su2")
    assert (level / "mesh.su2").read_text()[:9] == "NZONE= 2\n"
    monkeypatch.setattr(su2, "opengrid_build", lambda: new_build)
    same = {"kind": "same-mesh", "source_key": old_key, "source_iterations": 8000, "settled": False,
            "source_sha256": zones_sha(level / "peak", "restart"), "mesh_sha256": mesh_sha, "source": str(level / "peak"), "iterations": 8000}

    before = _tree(live)
    planned = _stage_run(tmp_path, monkeypatch, dry=True)
    assert [m["built"] for m in planned["meshes"]] == [True] and planned["runs"][0]["start"] == same and _tree(live) == before
    # the solve key holds the search's opening back pressure, not its target: another target is checked on its own
    assert _stage_run(tmp_path, monkeypatch, dry=True, mass_flow=20.0)["runs"][0]["start"] is None
    (level / "cases.json").rename(tmp_path / "cases.json")  # a source that records no target is no start for a search
    assert _stage_run(tmp_path, monkeypatch, dry=True)["runs"][0]["start"] is None
    (tmp_path / "cases.json").rename(level / "cases.json")

    # in place: every zone's solution is set aside before the remesh and becomes the case's initial solution
    launched = _stand_in_runtime(monkeypatch)
    stash = live / su2.SAME_MESH / "level-1.25" / "peak"
    r = _stage_run(tmp_path, monkeypatch, dry=False)
    assert r["runs"][0]["start"] == same | {"source": str(stash)} and _sha(level / "mesh.su2") == mesh_sha
    assert launched[-1]["same_mesh"] is True and launched[-1]["same_mesh_pressure"] == 117000.0 and launched[-1]["target"] > 0
    assert sorted(p.name for p in su2.solution_files(stash)) == ["restart_0.dat", "restart_1.dat"]
    assert zones_sha(level / "peak", "initial") == same["source_sha256"] and not su2.solution_files(level / "peak")
    assert json.loads((stash / "source.json").read_text())["target"] == pytest.approx(20.5 / 36)


def test_a_hub_leak_injects_its_passage_share_with_the_disks_swirl_at_its_radial_angle_and_reports_its_flow():
    rg, g = _r37_row()
    sim = _r37_sim([1.25], hub_leakage=json.dumps({"mass_flow_kgs": 0.05, "gap_mm": 0.75, "swirl": 0.5, "density_kgm3": 1.1,
                                                    "radial_angle_deg": 30.0}))
    source = {"name": "r37-rotor", "sources": g["sources"], "deflection_mm": g["deflection_mm"], "extraction": g["extraction"]}
    mesh, meta = su2.rotor_mesh(rg, -41.9, 106.7, su2._spacing(sim), 1.25, sim, leak=su2.hub_leakage(sim, rg), source=source)
    gs, lm = su2.gas(sim), meta["leak"]
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    case = _case(p_out=None, mdot_passage=0.57, rpm=17188.7)
    st = su2.leak_state(case, lm, sim, gs, rotor)
    fraction = np.asarray(lm["fraction"])
    free = fraction > 0
    assert st["rho"] == 1.1 and np.all(st["speed"][~free] == 0.0)
    normals = _inward_hub_duals(mesh.points, mesh.patches["hub_leak"][1])
    assert st["rho"] * np.einsum("ij,ij->", st["speed"][:, None] * st["dir"], normals) == pytest.approx(0.05 / 36, rel=1e-10)
    assert st["va"] == pytest.approx(st["vr"] / math.tan(math.radians(30.0)))  # the normal flow kept, plus a downstream part
    X = st["xyz"][free]
    r = np.hypot(X[:, 0], X[:, 1])
    v = st["speed"][free, None] * st["dir"][free]
    vt = (X[:, 0] * v[:, 1] - X[:, 1] * v[:, 0]) / r
    vr = (X[:, 0] * v[:, 0] + X[:, 1] * v[:, 1]) / r
    assert np.allclose(vt, 0.5 * 1799.99 * r, rtol=1e-4) and np.allclose(v[:, 2], fraction[free] * st["va"])
    assert np.allclose(vr, fraction[free] * st["vr"])  # each node over its injecting fraction
    text = su2.leak_profile(st, "hub_leak")
    assert text.startswith(f"NMARK= 1\nMARKER_TAG= hub_leak\nNROW= {lm['nodes']}\nNCOL= 9\n")  # x y z, rho, |V|, direction, nu_tilde
    cfg = su2.config(case, {"markers": list(mesh.patches), "leak": lm}, sim, gs, warm=False, rotor=rotor)
    assert "INLET_TYPE= MASS_FLOW" in cfg and "SPECIFIED_INLET_PROFILE= YES" in cfg and f"INLET_FILENAME= {su2.LEAK_PROFILE}" in cfg
    assert "MARKER_INLET= ( hub_leak, 1.1," in cfg and "MARKER_ANALYZE= ( hub_leak )" in cfg and "FLOW_COEFF" in cfg
    assert "hub_leak, 0.0" not in cfg and "MARKER_SHROUD= ( shroud, hub_static )" in cfg  # an inlet, not a wall
    sst = su2.leak_profile(su2.leak_state(case, lm, _sim(**{**sim.settings, "turbulence_model": "SST"}), gs, rotor), "hub_leak")
    assert "\nNCOL= 10\n" in sst
    plain = su2.config(case, {"markers": list(mesh.patches)}, sim, gs, warm=False, rotor=rotor)
    assert su2.solve_key("m", plain) != su2.solve_key("m", cfg)


def test_a_hub_leakage_setting_is_refused_unless_complete_and_on_a_rotating_hub():
    for bad in ({"gap_mm": 0.75}, {"mass_flow_kgs": 0.05, "gap_mm": 0.75, "width": 1}, {"mass_flow_kgs": -1, "gap_mm": 0.75}):
        with pytest.raises(ValueError):
            su2.hub_leakage(_sim(hub_leakage=json.dumps(bad)))
    with pytest.raises(ValueError, match="radial_angle_deg"):
        su2.hub_leakage(_sim(hub_leakage=json.dumps({"mass_flow_kgs": 0.05, "gap_mm": 0.75, "radial_angle_deg": 0})))
    with pytest.raises(ValueError):
        su2.hub_leakage(_sim(hub_leakage=json.dumps({"mass_flow_kgs": 0.05, "gap_mm": 0.75})), {"rotating": []})


def test_a_single_rotors_hub_leak_injects_the_nominal_strips_flow_and_momentum_on_every_level():
    """D66: OpenGrid's whole-face band (the legacy rule) carries a free area that moves with the level, and the leak's speed
    with it; the nominal strip injects the same mass flow and normal momentum through SU2's dual faces on every level."""
    rg, g = _r37_row()
    source = {"name": "r37-rotor", "sources": g["sources"], "deflection_mm": g["deflection_mm"], "extraction": g["extraction"]}
    case = _case(p_out=None, mdot_passage=0.57, rpm=17188.7)
    rotor = {"blade_count": 36, "origin": np.zeros(3), "axis": np.array([0.0, 0.0, 1.0])}
    got = []
    for f in (1.25, 1.0):
        sim = _r37_sim([f])
        mesh, meta = su2.rotor_mesh(rg, -41.9, 106.7, su2._spacing(sim), f, sim, leak=su2.hub_leakage(sim, rg), source=source)
        lm, strip = meta["leak"], mesh.patches["hub_leak"][1]
        st = su2.leak_state(case, lm, sim, su2.gas(sim), rotor)
        S = _inward_hub_duals(mesh.points, strip)
        vn = np.einsum("ij,ij->i", st["dir"] * st["speed"][:, None], S) / np.linalg.norm(S, axis=1)
        m = st["rho"] * vn * np.linalg.norm(S, axis=1)
        got.append((lm["opengrid_band"]["area_mm2"], float(m.sum()), float((m * vn).sum()), st["vr"]))
    (a1, m1, p1, v), (a2, m2, p2, _) = got
    assert abs(a1 - a2) > 0.2 * a2  # the legacy band's free area moves with the level (12.2 and 8.9 mm2 here)
    assert m1 == pytest.approx(0.0505 / 36, rel=1e-10) and m2 == pytest.approx(m1, rel=1e-10)
    assert p2 == pytest.approx(p1, rel=0.01) and p1 == pytest.approx(0.0505 / 36 * v, rel=0.06)


def test_the_nominal_hub_leak_strip_fills_from_the_rotating_hub_and_refuses_an_area_the_hub_cannot_carry():
    # a cylindrical hub of radius 100 mm over one 10-degree pitch in 1 mm rows; the hub rotates from z = 10 mm
    nz, nt = 21, 11
    th = np.radians(np.linspace(0.0, 10.0, nt))
    P = np.array([[0.1 * math.cos(t), 0.1 * math.sin(t), z * su2.MM] for z in np.linspace(0.0, 20.0, nz) for t in th])
    F = np.array([[i * nt + j, i * nt + j + 1, (i + 1) * nt + j + 1, (i + 1) * nt + j] for i in range(nz - 1) for j in range(nt - 1)])
    zc = P[F][..., 2].mean(axis=1)
    still, moving = F[zc < 10.0 * su2.MM], F[zc >= 10.0 * su2.MM]
    nominal = 0.75 * 2 * math.pi * 100.0 / 36  # mm2: 0.75 of a row
    band, rest, s = su2.nominal_strip(P, still, moving, np.zeros(0, np.int64), 10.0, 0.75, nominal)
    assert len(band) + len(rest) == len(still) and not np.isin(band, moving).any()
    z = np.round(P[s["nodes"], 2] / su2.MM, 9)
    # the row against the rotating hub touches it, so the band is the two rows before it, and its free nodes the row between
    assert sorted(set(z)) == [7.0, 8.0, 9.0] and set(z[s["free"]]) == {8.0}
    assert s["area_m2"] == pytest.approx(2 * math.pi * 0.1 / 36 * 1e-3, rel=1e-4)
    f = s["fraction"]
    assert (f[~s["free"]] == 0).all() and np.allclose(f[s["free"]], nominal * su2.MM ** 2 / s["area_m2"])  # the row fills together
    assert f[s["free"]][0] == pytest.approx(0.75, rel=1e-4)
    with pytest.raises(ValueError, match="carries the nominal strip"):
        su2.nominal_strip(P, still, moving, np.zeros(0, np.int64), 10.0, 0.75, 400.0)


def test_a_dry_run_meshes_every_level_of_the_rotor_passage_with_its_manifest_and_provenance(tmp_path, monkeypatch):
    from opencad.sim.interchange import MeshProvenance

    r = _r37_run(tmp_path, [1.25, 1.0], monkeypatch, dry=True)
    assert r["status"] == "dry-run", r.get("error")
    cells = [x["cells_estimate"] for x in r["runs"]]
    assert len(cells) == 2 and 0 < cells[0] < cells[1]
    assert [m["built"] for m in r["meshes"]] == [True, True] and all(m["seconds"] >= m["mesher_seconds"] > 0 for m in r["meshes"])
    for m in r["meshes"]:
        level = tmp_path / "dry" / "r37" / f"level-{m['label']}"
        assert {p.name for p in level.iterdir()} >= {"mesh.su2", "points.npy", "markers.json", "mesh.json", "manifest.json",
                                                     "provenance.json", "row-spec.json", "row-intake.json"}
        meta, manifest = (json.loads((level / f).read_text()) for f in ("mesh.json", "manifest.json"))
        provenance = MeshProvenance.model_validate_json((level / "provenance.json").read_text())
        assert provenance.generator == "opengrid" and provenance.topology == "OH" and provenance.cells == meta["cells"] == m["cells"]
        assert provenance.manifest_semantic_sha256 == manifest["semantic_sha256"] == meta["manifest_semantic_sha256"]
        assert all(provenance.files[f] == hashlib.sha256((level / f).read_bytes()).hexdigest() for f in provenance.files)
        assert {s["name"] for s in provenance.perf["stages"]} >= {"plan_3d_row", "smooth_2d", "stack", "plan_gap", "butterfly", "audit_exact"}
        assert manifest["spec"]["refinement_factor"] == pytest.approx(1.0 / m["factor"])
        assert manifest["spec"]["spacing"]["first_layer_m"] == pytest.approx(20e-6)  # the level-1 spacing, the factor applied by OpenGrid
        markers = json.loads((level / "markers.json").read_text())
        assert set(markers) == set(meta["markers"]) == {"inlet", "outlet", "blade", "hub_leak", "hub", "hub_static", "shroud",
                                                        "periodic1", "periodic2"}
        points = np.load(level / "points.npy")
        assert points.shape == (provenance.points, 3) and markers["hub_leak"] == sorted(markers["hub_leak"])
        assert np.allclose(points[markers["hub_leak"]], np.asarray(meta["leak"]["xyz"]))
        text = (level / "mesh.su2").read_text()
        assert f"NELEM= {meta['cells']}" in text and "NMARK= 9" in text and "MARKER_TAG= blade_tip" not in text
        record = json.loads((level / "row-intake.json").read_text())
        assert record["spec"]["semantic_sha256"] == meta["row_spec_semantic_sha256"] and record["stations_mm"] == [-41.9, 106.7]
        assert "MARKER_INLET= ( hub_leak," in (level / "choke" / "case.cfg").read_text()  # the leak is an inlet of its own
        assert (level / "choke" / su2.LEAK_PROFILE).read_text().startswith(f"NMARK= 1\nMARKER_TAG= hub_leak\nNROW= {meta['leak']['nodes']}\n")
        # a strip node on a periodic line is one SU2 node with its image: it injects on both sides or on neither (an inlet
        # against a wall image diverged at level 1.25 once F3's inlet columns moved the band's end onto a periodic pair)
        strip = np.asarray(markers["hub_leak"])
        injecting = set(strip[np.asarray(meta["leak"]["fraction"]) > 0].tolist())
        images = su2.periodic_images(points, np.asarray(markers["periodic1"]), np.asarray(markers["periodic2"]), strip,
                                     np.array([0.0, 0.0, 1.0]), np.zeros(3), math.radians(meta["pitch_deg"]), 1e-9)
        assert images and all(images[n] in injecting for n in injecting if n in images)
    again = _r37_run(tmp_path, [1.25, 1.0], monkeypatch, dry=True)
    assert [(m["built"], m["seconds"]) for m in again["meshes"]] == [(False, m["seconds"]) for m in r["meshes"]]


def test_a_rotor_mesh_that_fails_opengrids_su2_profile_is_refused(tmp_path, monkeypatch):
    # a 0.4 mm leading-edge cell at level 1.4: the blade's chordal deviation past QT-6 at the edges (spans cannot fix it, as
    # the span-fidelity stage fixes the spanwise bow of this spacing at level 1.4 alone)
    r = _r37_run(tmp_path, [1.4], monkeypatch, dry=True, le_mm=0.4)
    assert r["status"] == "failed" and "fails OpenGrid's su2 profile: wall_fidelity_chordal" in r["error"]


@CONTAINER
def test_a_coarse_rotor37_passage_solves_through_opengrid_with_its_hub_leak(tmp_path, monkeypatch):
    # half speed: at full speed this coarse spacing's leading-edge hub corner node collapses within a few hundred
    # second-order iterations on the legacy builder's passage as on OpenGrid's
    settings = {"rpm": 8594.35, "iterations": 400, "min_iterations": 100, "cauchy_window": 100, "ramp_iterations": 300,
                "first_order_iterations": 600}
    r = _r37_run(tmp_path, [1.25], monkeypatch, dry=False, **settings)
    assert r["status"] == "ok", r.get("error")
    run = r["runs"][0]
    assert r["method_identity"]["mesh_rev"] == su2.MESH_REV["rotor"] == "9" and r["method_identity"]["oh_rev"] is None
    assert r["meshes"][0]["cells"] == run["cells"] and run["code"] == 0 and run["mesh"]["leak"]["free"] > 0
    assert not run["reused"] and run["image"] == r["solver"]["image"] == su2.IMAGE and run["runtime"] == r["solver"]["runtime"] != "remote"
    v = run["values"]
    assert 1.0 < v["total_pressure_ratio"] < 2.0 and 1.0 < v["total_temperature_ratio"] < 1.3 and 0.0 < v["mass_flow"]
    xs = r["observables"]["prSpan"]["series"]["x"]
    assert len(xs) >= 10 and xs[0] < 10.0 and xs[-1] > 90.0  # the outlet's radial bins, hub to casing
    assert r["conservation"]["mass_balance"]["value"] < 0.05
    # every solve reused: the study keeps the solver the level's job recorded (here as a remote job records it), not the local image
    recorded = {"spec": "azure:eastus:Standard_HB368rs_v5", "size": "Standard_HB368rs_v5", "region": "eastus", "vm": "opencad-level-1.25-0",
                "image": su2.REMOTE_IMAGE, "digest": "opencadhpc65eca3.azurecr.io/su2@" + su2.REMOTE_IMAGE.split("@")[1],
                "provision_s": 1.0, "wall_s": 2.0, "code": 0}
    (tmp_path / "r37" / "level-1.25" / "remote.json").write_text(json.dumps(recorded))
    again = _r37_run(tmp_path, [1.25], monkeypatch, dry=False, **settings)
    assert again["runs"][0]["reused"] and again["runs"][0]["values"] == v
    assert again["solver"] == {"name": "su2", "image": su2.REMOTE_IMAGE, "runtime": "remote",
                               "digest": recorded["digest"], "patchset": su2.PATCHSET}
    assert again["method_identity"]["image"] == su2.REMOTE_IMAGE.split("@")[0] and again["method_identity"]["digest"] == recorded["digest"]
    assert again["runs"][0]["image"] == su2.REMOTE_IMAGE and again["runs"][0]["host"]["vm"] == recorded["vm"]


@pytest.mark.parametrize("spec", ["", "azure:eastus:Standard_HB368rs_v5"], ids=["local", "remote"])
def test_checkpoint_and_result_belong_to_the_selected_image(tmp_path, monkeypatch, spec):
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    stock = su2.QUALIFICATION_REMOTE_IMAGE
    other = stock.split("@", 1)[0] + "@sha256:" + "a" * 64
    study = {"remote": spec, "image": stock, "iterations": 100}
    result = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, dry_root=tmp_path, **study)
    assert result["status"] == "dry-run"
    level = tmp_path / "r37/level-1.25"
    case = level / "choke"
    mesh_key = json.loads((level / "mesh.json").read_text())["key"]
    cfg = (case / "case.cfg").read_text()
    key = su2.solve_key(mesh_key, cfg, image=stock)
    assert key != su2.solve_key(mesh_key, cfg, image=other)
    assert key != su2.solve_key(mesh_key, cfg)

    def reused(image):
        run = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, **{**study, "image": image})
        return bool(run["runs"][0]["reuse"])

    (case / "result.json").write_text(json.dumps({"hash": key, "iterations": 100}))
    assert reused(stock) and not reused(other)
    (case / "result.json").unlink()
    (case / "started.json").write_text(json.dumps({"hash": key}))
    (case / "done.json").write_text(json.dumps({"code": 0}))
    (case / "history.csv").write_text("Iter\n99\n")
    assert reused(stock) and not reused(other)
    if spec:
        unpinned = _r37_run(tmp_path, [1.25], monkeypatch, dry=True, **{**study, "image": stock.split("@")[0]})
        assert unpinned["status"] == "failed" and "immutable" in unpinned["error"]
    else:
        legacy = su2.solve_key(mesh_key, cfg, image=None)
        (case / "result.json").write_text(json.dumps({"hash": legacy, "iterations": 100}))
        (case / "started.json").unlink()
        assert not reused(stock) and not reused(su2.IMAGE)
        (case / "result.json").write_text(json.dumps({"hash": su2.solve_key(mesh_key, cfg), "iterations": 100}))
        assert reused(su2.IMAGE)


@pytest.mark.parametrize('axis,expected', [([0.,0.,1.],True),([1.,0.,0.],True),([1.,1.,1.],False)])
def test_configured_periodic_rotation_must_agree_with_both_su2_euler_transforms(axis, expected):
    from opencad.sim.su2_carry_walls import boundary_context, frame_matches
    axis=np.array(axis)/np.linalg.norm(axis); origin=np.array([10.,20.,30.])
    rotor={'blade_count':36,'origin':origin,'axis':axis}
    meta={'markers':['inlet','outlet','blade','shroud','periodic1','periodic2']}
    sim=_sim(passage='rotor',turbulence_model='SA')
    cfg=su2.config(_case(rpm=17188.7),meta,sim,su2.gas(sim),warm=True,rotor=rotor)
    markers={m:[i] for i,m in enumerate(meta['markers'])}
    b=boundary_context(markers,markers,cfg,cfg)
    assert b is not None and bool(frame_matches(b, origin*su2.MM, axis, 36)) is expected


def test_scoped_cell_registration_in_ordinary_held_study(tmp_path, monkeypatch):
    from opencad.sim.su2_carry_cells import CellRequest

    held = 121000.0
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    first = _r37_run(tmp_path, [1.25, 1.0], monkeypatch, dry=True, dry_root=tmp_path, held=held)
    assert first["status"] == "dry-run"
    old, new = (tmp_path / "r37" / level for level in ("level-1.25", "level-1"))
    field_names = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Nu_Tilde"]
    xyz = np.load(old / "points.npy")
    rho = 2.0 + xyz @ np.array([.26, -.45, .34])
    fields = np.column_stack((xyz, rho, np.tile([2., 5., 1.], (len(xyz), 1)), 2.5e5+rho, 0*rho))
    su2.write_restart(old/"choke/restart.dat", field_names, fields)

    def key(level):
        return su2.solve_key(json.loads((level/"mesh.json").read_text())["key"], (level/"choke/case.cfg").read_text())

    def settled(level, digest):
        (level/"choke/result.json").write_text(json.dumps({"hash": digest, "iterations": 8000, "converged": True,
                                                          "settle": {"settled": True}, "values": {"total_pressure_ratio": 2.0}}))

    settled(old, key(old))
    ordinary = key(new)
    settled(new, ordinary)  # A solved run for the ordinary initial state cannot stand in for the new registration.
    flags = json.loads((new/"markers.json").read_text())
    points = np.load(new/"points.npy")
    free = np.setdiff1d(np.arange(len(points)), np.unique(np.concatenate(list(flags.values()))))
    ids = [int(free[i]) for i in np.linspace(0, len(free)-1, 9, dtype=int)]
    boundary = int(flags["blade"][0])
    manifest = {"version": 1, "source_mesh_sha256": su2._file_hash(old/"mesh.su2"),
                "target_mesh_sha256": su2._file_hash(new/"mesh.su2"), "target_ids": [boundary, *ids]}
    reg = tmp_path/"cells.json"
    reg.write_text(json.dumps(manifest))
    settings = {"carry_cell_points": str(reg), "carry_wall_conditions": True}
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held)["runs"][0]["reuse"] is not None
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, **settings)["runs"][0]["reuse"] is None
    jobs = []
    monkeypatch.setattr(runtime, "detect", lambda: "container")
    monkeypatch.setattr(runtime, "has_image", lambda *_: True)
    def stand_in(image, argv, *, mounts, **_):
        jobs.append(next(iter(mounts)))
        return {"code": 0, "runtime": "fixture", "image": image, "digest": None, "seconds": 0.}
    monkeypatch.setattr(runtime, "run", stand_in)
    result = _r37_run(tmp_path, [1.0], monkeypatch, dry=False, held=held, **settings)
    carry = result["runs"][0]["start"]["carry"]
    assert len(jobs) == 1 and carry["wall_conditions"]["protected"] > 0
    receipt = carry["cell_points"]
    assert receipt["registration"] == CellRequest.read(reg).key() and receipt["applied"] > 0
    assert receipt["rows"][str(boundary)]["status"] == "target boundary"
    assert receipt["unrequested"] == len(points)-len(ids)-1
    assert carry["sha256"] == su2._file_hash(new/"choke/initial.dat") and carry["source_sha256"] == su2._file_hash(old/"choke/restart.dat")
    trial_key = json.loads((new/"choke/started.json").read_text())["hash"]
    assert trial_key != ordinary
    settled(new, trial_key)
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, **settings)["runs"][0]["reuse"] is not None
    reg.write_text(json.dumps({**manifest, "target_ids": [ids[0]]}))
    assert _r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, **settings)["runs"][0]["reuse"] is None
    reg.write_text(json.dumps({**manifest, "source_mesh_sha256": "f"*64}))
    assert "registered source" in str(_r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, **settings))
    reg.write_text(json.dumps({**manifest, "target_mesh_sha256": "f"*64}))
    assert "absent" in str(_r37_run(tmp_path, [1.0], monkeypatch, dry=True, held=held, **settings))


def test_off_target_terminal_flow_is_retained_but_cannot_validate_a_prediction(tmp_path, monkeypatch):
    from opencad.sim import cli, compressor_map, remote
    from opencad.truth import performance
    from opencad.truth.manifest import PerformanceObservable

    sim = cli.simulation(SimpleNamespace(simulations=[_r37_sim([1.0, 0.8])]), "r37", "choke", hosts="fixture")
    sim.settings.pop("hub_leakage")
    cases = {"choke": SimpleNamespace(id="choke", values={"speedRpm": 17188.7, "inletTotalPressurePa": 101325.,
                                                          "inletTotalTemperatureK": 288.15, "massFlowKgs": 36.})}
    obs = [SimpleNamespace(id="pr", quantity="total_pressure_ratio", unit="-", case="choke", line=None),
           SimpleNamespace(id="prSpan", quantity="total_pressure_ratio", unit="-", case="choke",
                           line=((100., 0., 106.7), (900., 0., 106.7)))]
    monkeypatch.setattr(su2, "rotor_geometry", lambda *a, **k: _r37_row()[0])
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "fixture", "sha256": "a" * 64})
    monkeypatch.setattr(su2, "rotor_mesh", lambda r, zi, zo, sp, factor, sim, **kw: (
        SimpleNamespace(row=SimpleNamespace(cell_count=round(4000 / factor**3))), {"quality": {}, "passage": "rotor"}))
    points = [[x, y, z] for z in (-.0419, .1067) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]

    def mesh(_mesh, level):
        (level / "mesh.su2").write_text("fixture mesh")
        np.save(level / "points.npy", points)
        return {"inlet": list(range(4)), "outlet": list(range(4, 8))}

    def surface(case, density):
        values = "".join(f"{x} {y} {z} {density} {100000 if z < 0 else 150000} {288 if z < 0 else 320} 0 0 1\n"
                         for x, y, z in points)
        (case / "surface_flow.dat").write_text(
            'VARIABLES = "x" "y" "z" "Density" "Pressure" "Temperature" "Velocity_x" "Velocity_y" "Velocity_z"\n'
            + "ZONE NODES= 8, ELEMENTS= 2, ZONETYPE=FEQUADRILATERAL\n" + values + "1 2 3 4\n5 6 7 8\n")

    def returns(jobs, spec):
        for job in jobs:
            case = job["case_dir"] / "choke"
            surface(case, 1 if "back_pressure_fixed" not in sim.settings else 1.01)
            (case / "history.csv").write_text("Inner_Iter,MassFlowIn_1,MassFlowOut_1\n" + "".join(f"{i},1,1\n" for i in range(30)))
            (case / "log.su2").write_text("All convergence criteria satisfied.")
            (case / "done.json").write_text(json.dumps({"code": 0, "outlet_pressure": 100000.}))
        return [{"code": 0, "image": job["image"], "runtime": "remote"} for job in jobs]

    monkeypatch.setattr(su2, "write_rotor", mesh)
    monkeypatch.setattr(remote, "run_many", returns)

    def read():
        return su2.run(sim, obs, _r37_geometry(tmp_path), cases)

    control = read()
    assert control["status"] == "ok", control.get("error")
    assert control["observables"]["pr"]["resolved"] and all(run["target_flow"]["ok"] for run in control["runs"])
    reference = PerformanceObservable(id="pr", quantity="total_pressure_ratio", unit="-", evidence="C",
                                      value=control["observables"]["pr"]["value"], tolerance=0.001)
    assert performance.check(reference, control["observables"]["pr"], tmp_path)["ok"]

    # Read the final station surfaces from the ordinary cache, with the same in-band search history and convergence log.
    monkeypatch.setattr(remote, "run_many", lambda *_: pytest.fail("cached station read launched a solver"))
    levels = [tmp_path / "r37" / ("level-" + label) / "choke" for label in ("1", "0.8")]
    surface(levels[1], 1.01)
    partial = read()
    good, miss = partial["runs"]
    assert all(r["reused"] for r in (good, miss)) and good["status"] == "ok"
    assert miss["status"] == "failed" and miss["branch_status"] == "censored" and miss["converged"]
    assert miss["values"]["mass_flow"] == pytest.approx(36.36)
    assert not miss["target_flow"]["ok"] and json.loads((levels[1] / "result.json").read_bytes())["target_flow"] == miss["target_flow"]
    assert len(compressor_map._level_rows(partial["runs"], "total_pressure_ratio")) == 1
    for name in ("pr", "prSpan"):
        assert not partial["observables"][name]["resolved"] and partial["observables"][name]["mesh_levels"] == ["1"]
    assert performance.check(reference, partial["observables"]["pr"], tmp_path)["status"] == "unresolved"
    surface(levels[0], 1.01)
    missed = read()
    assert missed["status"] == "failed" and missed["observables"] == {} and "outside the target range" in missed["error"]
    assert all(r["values"]["mass_flow"] == pytest.approx(36.36) for r in missed["runs"])

    sim.settings["back_pressure_fixed"] = 100000.
    monkeypatch.setattr(remote, "run_many", returns)
    held = read()
    assert all(r["status"] == "ok" and "target_flow" not in r for r in held["runs"])
    assert held["observables"]["pr"]["resolved"]


def test_terminal_flow_range_includes_both_exact_bounds():
    case = {"target": 0.57, "tolerance": .002}
    check = su2.terminal_flow_check(case, 36, 20.52)
    assert check["ok"]
    for bound, direction in (("min_kg_s", -math.inf), ("max_kg_s", math.inf)):
        assert su2.terminal_flow_check(case, 36, check[bound])["ok"]
        assert not su2.terminal_flow_check(case, 36, math.nextafter(check[bound], direction))["ok"]
    assert su2.terminal_flow_check({"fixed": 100000}, 36, 21.) is None


def test_single_rotor_search_evidence_survives_remote_pull_and_does_not_force_a_cached_search(tmp_path, monkeypatch):
    import tarfile
    from opencad.sim import cli, remote, su2_trials

    sim = cli.simulation(SimpleNamespace(simulations=[_r37_sim([1.0])]), "r37", "choke",
                         sets=["search_evidence_bytes=131072"], hosts="fixture")
    assert type(sim.settings["search_evidence_bytes"]) is int
    sim.settings.pop("hub_leakage")
    monkeypatch.setattr(su2, "rotor_geometry", lambda *a, **k: _r37_row()[0])
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "test", "sha256": "a" * 64})
    monkeypatch.setattr(su2, "rotor_mesh", lambda *a, **k: (SimpleNamespace(row=SimpleNamespace(cell_count=1)),
                                                             {"quality": {}, "passage": "rotor"}))
    points = np.array([[x, y, z] for z in (-.0419, .1067) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))])

    def mesh(_mesh, level):
        (level / "mesh.su2").write_text("synthetic mesh")
        np.save(level / "points.npy", points)
        return {"inlet": list(range(4)), "outlet": list(range(4, 8))}

    monkeypatch.setattr(su2, "write_rotor", mesh)
    binary = tmp_path / "SU2_CFD"
    binary.write_bytes(b"manufactured executable identity")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    cases = {"choke": SimpleNamespace(id="choke", values={"speedRpm": 17188.7, "inletTotalPressurePa": 101325.,
                      "inletTotalTemperatureK": 288.15, "massFlowKgs": 36.})}

    def run():
        return su2.run(sim, [], _r37_geometry(tmp_path), cases)["runs"][0]

    def return_search(jobs, _spec):
        job, = jobs
        level = job["case_dir"]
        case = level / "choke"
        spec = json.loads((level / "cases.json").read_bytes())["cases"][0]["search_evidence"]
        assert f"choke/searchtrial-{spec['occurrence']}-*.tar" in job["pull"]
        assert "searchtrial-*.tar" in job["upload_exclude"]
        assert (level / "su2_trials.py").read_bytes() == Path(su2_trials.__file__).read_bytes()
        recorder = su2_trials.TrialRecorder(case, spec, 8)
        deck = (case / "case.cfg").read_text()
        (case / "step.cfg").write_text(deck)
        assert recorder.before(0, deck) == str(binary.resolve())
        pressure = float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", deck)[1])
        values = "".join(f"{x} {y} {z} 1 {100000 if z < 0 else 150000} {288 if z < 0 else 320} 0 0 1\n" for x, y, z in points)
        (case / "surface_flow.dat").write_text(
            'VARIABLES = "x" "y" "z" "Density" "Pressure" "Temperature" "Velocity_x" "Velocity_y" "Velocity_z"\n'
            + "ZONE NODES= 8, ELEMENTS= 2, ZONETYPE=FEQUADRILATERAL\n" + values + "1 2 3 4\n5 6 7 8\n")
        (case / "history.csv").write_text("Inner_Iter,MassFlowIn_1,MassFlowOut_1\n" + "".join(f"{i},1,1\n" for i in range(30)))
        recorder.after(0)
        row = {"p": pressure, "code": 0, "settled": True, "stalled": False, "passes": 2, "mass_flow": 1., "drift": 0., "start": None}
        row["evidence"] = recorder.retain(0, row)
        assert row["evidence"]["status"] == "recorded"
        (case / "log.su2").write_text("convergence criteria satisfied\n")
        (case / "done.json").write_text(json.dumps({"code": 0, "outlet_pressure": pressure, "steps": [row], "trial_occurrence": spec["occurrence"]}))
        return [{"code": 0, "image": job["image"], "runtime": "remote"}]

    monkeypatch.setattr(remote, "run_many", return_search)
    result = run()
    report = result["search_evidence"]
    assert result["status"] == "ok" and report["status"] == "complete"
    assert "observable_station_source" not in result
    root = tmp_path / "r37"
    packet = root / report["records"][0]["path"]
    with tarfile.open(packet) as tar:
        spec = json.load(tar.extractfile("manifest.json"))["request"]
        raw = tmp_path / "retained-surface.dat"
        raw.write_bytes(tar.extractfile("surface_flow.dat").read())
    surface, faces = su2.read_tecplot_surface(raw)
    planes = {}
    with np.load(root / report["station_support"]["path"]) as stations:
        for name in ("inlet", "outlet"):
            xyz = stations[name + "_xyz"]
            ids = su2._marker_points(xyz, np.arange(len(xyz)), surface, 3)
            planes[name] = su2.plane_averages(surface, faces, ids, spec["gas"], np.array(spec["axis"]), 3, origin=np.array(spec["origin_m"]))
    assert planes["outlet"]["p0"] / planes["inlet"]["p0"] == result["values"]["total_pressure_ratio"]
    assert abs(planes["outlet"]["mass_flow"]) * spec["blade_count"] == result["values"]["mass_flow"]

    def refuse_repeat(*args):
        raise AssertionError("cache issued solver")
    monkeypatch.setattr(remote, "run_many", refuse_repeat)
    assert run()["search_evidence"] == report
    packet.unlink()
    current = run()
    assert current["status"] == "ok" and current["search_evidence"]["status"] == "partial"
    start = next(root.glob("level-*/choke/started.json"))
    identity = json.loads(start.read_bytes())
    identity.pop("search_evidence")
    start.write_text(json.dumps(identity))
    assert run()["search_evidence"]["status"] == "cached_without_evidence"

def test_opt_in_rotor_final_qualification_keeps_mesh_result_and_refuses_cached_search_evidence(tmp_path, monkeypatch):
    from opencad.sim import cli, remote, su2_terminal

    sim = cli.simulation(
        SimpleNamespace(simulations=[_r37_sim([1.0, 0.8])]),
        "r37",
        "choke",
        hosts="fixture",
        sets=["adaptive_terminal_case=choke", "settle_stop=true", "iterations=2000"],
    )
    sim.settings.pop("hub_leakage")
    monkeypatch.setattr(su2, "rotor_geometry", lambda *a, **k: _r37_row()[0])
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "test", "sha256": "a" * 64})
    monkeypatch.setattr(
        su2,
        "rotor_mesh",
        lambda rg, zi, zo, sp, factor, sim, **kw: (
            SimpleNamespace(row=SimpleNamespace(cell_count=round(4000 / factor**3))),
            {"quality": {}, "passage": "rotor"},
        ),
    )
    points = np.array([[x, y, z] for z in (-0.0419, 0.1067) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))])

    def mesh(_mesh, level):
        (level / "mesh.su2").write_text("fixture grid")
        np.save(level / "points.npy", points)
        return {"inlet": list(range(4)), "outlet": list(range(4, 8))}

    monkeypatch.setattr(su2, "write_rotor", mesh)
    cases = {
        "choke": SimpleNamespace(
            id="choke",
            values={
                "speedRpm": 17188.7,
                "inletTotalPressurePa": 101325.0,
                "inletTotalTemperatureK": 288.15,
                "massFlowKgs": 36.0,
            },
        )
    }
    obs = [SimpleNamespace(id="pr", quantity="total_pressure_ratio", unit="-", case="choke", line=None)]

    def returns(jobs, spec):
        reports = []
        for job in jobs:
            lv = job["case_dir"]
            c = lv / "choke"
            d = json.loads((lv / "cases.json").read_bytes())["cases"][0]
            assert "choke/run.cfg" in job["pull"] and (lv / "su2_terminal.py").is_file()
            deck = (c / "case.cfg").read_text()
            pr = float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", deck)[1])
            (c / "run.cfg").write_text(deck)
            v = 150000 if lv.name == "level-1" else 150001
            lines = "".join(
                f"{x} {y} {z} 1 {100000 if z < 0 else v} {288 if z < 0 else 320} 0 0 1\n" for x, y, z in points
            )
            (c / "surface_flow.dat").write_text(
                'VARIABLES = "x" "y" "z" "Density" "Pressure" "Temperature" "Velocity_x" "Velocity_y" "Velocity_z"\n'
                + "ZONE NODES= 8, ELEMENTS= 2, ZONETYPE=FEQUADRILATERAL\n"
                + lines
                + "1 2 3 4\n5 6 7 8\n"
            )
            # Middle reaches its native mass criterion with a flat, insufficient density-residual drop.
            # Coarse ends at a native cap between polls, with all actual final checks already satisfied.
            (c / "log.su2").write_text(
                "Maximum number of iterations reached"
                if lv.name == "level-1"
                else "All convergence criteria satisfied."
            )
            head = "Inner_Iter,rms[Rho],TotPressureIn_1,TotPressureOut_1,TotTemperatureIn_1,TotTemperatureOut_1,MassFlowIn_1,MassFlowOut_1,AbsFlowAngleOut_1\n"
            (c / "history.csv").write_text(head + "".join(f"{i},-5,100000,{v},288,320,1,1,10\n" for i in range(2279)))
            peak = 0.0 if lv.name == "level-1" else -4.0
            receipt = su2_terminal.capture(c, d["terminal_identity"], d["settle_stop"], peak, None, 0)
            (c / "done.json").write_text(
                json.dumps(
                    {
                        "code": 0,
                        "outlet_pressure": pr,
                        "steps": [{"settled": True}],
                        "terminal_admission": {**receipt, "outlet_pressure": pr},
                    }
                )
            )
            reports.append({"code": 0, "image": job["image"], "runtime": "remote"})
        return reports

    monkeypatch.setattr(remote, "run_many", returns)
    run = lambda: su2.run(sim, obs, _r37_geometry(tmp_path), cases)
    out = run()
    pred = out["observables"]["pr"]
    assert pred["mesh_resolved"] and not pred["resolved"] and pred["status"] == "ok"
    assert [r["terminal_admission"]["status"] for r in out["runs"]] == ["admitted", "not_admitted"]
    assert [r["converged"] for r in out["runs"]] == [False, True] and [r["branch_status"] for r in out["runs"]] == [
        "stable",
        "censored",
    ]

    # Exercise the host reader on a preserved ordinary cache without running a solver again.
    def refuse(*args):
        raise AssertionError("cached evidence caused a new search")

    monkeypatch.setattr(remote, "run_many", refuse)
    coarse = tmp_path / "r37/level-1/choke"
    coarse_done = json.loads((coarse / "done.json").read_bytes())
    complete_history = (coarse / "history.csv").read_text()
    header, lines = complete_history.splitlines()[0].split(","), complete_history.splitlines()[1:]
    for column in ("TotPressureIn_1", "TotTemperatureIn_1"):
        index = header.index(column)
        incomplete = [
            ",".join(v for i, v in enumerate(line.split(",")) if i != index) for line in complete_history.splitlines()
        ]
        # Refresh the hash to prove the physical schema itself fails, even when the receipt is authentic.
        path = coarse / "history.csv"
        path.write_text("\n".join(incomplete) + "\n")
        coarse_done["terminal_admission"]["files"]["history.csv"] = su2_terminal.file_hash(path)
        (coarse / "done.json").write_text(json.dumps(coarse_done))
        assert run()["runs"][0]["terminal_admission"]["status"] == "unverified"
    zero_total = lines[0].split(",")
    zero_total[header.index("TotTemperatureIn_1")] = "0"
    for malformed in (
        complete_history + "2279,-5\n",
        complete_history.replace(lines[0] + "\n", ",".join(zero_total) + "\n", 1),
        complete_history.replace("MassFlowIn_1,", "TotPressureIn_1,", 1),
    ):
        path.write_text(malformed)
        coarse_done["terminal_admission"]["files"]["history.csv"] = su2_terminal.file_hash(path)
        (coarse / "done.json").write_text(json.dumps(coarse_done))
        assert run()["runs"][0]["terminal_admission"]["status"] == "unverified"
    path.write_text(complete_history)
    coarse_done["terminal_admission"]["files"]["history.csv"] = su2_terminal.file_hash(path)
    (coarse / "done.json").write_text(json.dumps(coarse_done))
    prior = tmp_path / "r37/level-0.8/choke/done.json"
    obj = json.loads(prior.read_bytes())
    obj.pop("terminal_admission")
    prior.write_text(json.dumps(obj))
    again = run()["observables"]["pr"]
    assert (
        again["value"] == pred["value"]
        and again["terminal_admission"][1]["status"] == "unverified"
        and not again["resolved"]
    )
    # The original run contract still reports its ordinary mathematical mesh resolution without this policy.
    sim.settings.pop("adaptive_terminal_case")
    default = run()["observables"]["pr"]
    assert default["resolved"] and default["value"] == pred["value"] and "terminal_admission" not in default


@pytest.mark.parametrize("correction", ["accept_correction", "reject_correction"])
def test_rotor_terminal_receipt_follows_surviving_pressure_correction(tmp_path, monkeypatch, correction):
    from opencad.sim import su2_terminal

    monkeypatch.setenv("OPENCAD_SETTLE_POLL_S", ".01")
    done = _drive(tmp_path, target=0.57, long=0.004, terminal=correction)
    path = tmp_path / "level/peak"
    receipt = done["terminal_admission"]
    pressure = done["outlet_pressure"]
    assert receipt["outlet_pressure"] == pressure
    assert len(receipt["files"]) == 4 and receipt["files"] == {
        n: su2_terminal.file_hash(path / n) for n in su2_terminal.FILES
    }
    assert float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)", (path / "run.cfg").read_text())[1]) == float(
        "%.9g" % pressure
    )
    assert str(float("%.9g" % pressure)) in (path / "log.su2").read_text()
    assert (pressure == done["corrections"][0]["p"]) == (correction == "reject_correction")


def test_terminal_final_checks_require_last_checkpoints_and_every_mesh_level():
    from opencad.sim import su2_terminal as terminal

    policy = su2.settle_stop(
        SimpleNamespace(settings={"settle_stop": True}), [{"blade_count": 1}], {"gamma": 1.4}, True
    )
    curves = {k: [1.0] * 2600 for k in terminal.MONITORS}
    good = [-5.0] * 2600
    assert terminal.final_checks(policy, 0.0, curves, good)["status"] == "admitted"
    # Earlier passing windows do not qualify the later returned state.
    noisy = good[:2000] + [-1.0] * 600
    assert terminal.final_checks(policy, 0.0, curves, noisy)["status"] == "not_admitted"
    assert terminal.final_checks(policy, 0.0, curves, good[:-1])["status"] == "unverified"
    raw = {"resolved": True, "unresolved_because": []}

    def row(k):
        return {"case": "peak", "level": k, "status": "admitted", "reason": "verified"}

    assert terminal.qualify(raw, [row("c"), row("f")], ["c", "f"])["resolved"]
    assert not terminal.qualify(raw, [row("c"), row("c")], ["c", "f"])["resolved"]
    assert not terminal.qualify(raw, [row("c")], ["c", "f"])["resolved"]


def test_unconfigured_driver_solve_needs_no_terminal_capture(tmp_path, monkeypatch):
    functions = _driver_functions(tmp_path, monkeypatch)
    job = tmp_path / "one-row"
    job.mkdir()
    functions["checkpoint_suffixes"] = lambda: [""]
    monkeypatch.setattr(functions["subprocess"], "Popen", lambda *args, **kwargs: SimpleNamespace(wait=lambda: 0))
    assert functions["solve"](str(job), "ITER= 1\n", "run.cfg") == (0, 0)
    assert (job / "run.cfg").read_text() == "ITER= 1\n"
    assert functions["TERMINALS"] == {}


def test_terminal_window_uses_the_actual_return_after_the_last_scheduled_check():
    from opencad.sim import su2_terminal as terminal

    policy = su2.settle_stop(SimpleNamespace(settings={"settle_stop": True}), [{"blade_count": 1}], {"gamma": 1.4}, True)
    flat = {name: [1.] * 2279 for name in terminal.MONITORS}
    healthy = [-3.01] * 2279
    late_change = healthy[:2200] + [-2.] * 79
    assert -math.fsum(late_change[-1000:]) / 1000 == pytest.approx(2.93021)
    scheduled = terminal.final_checks(policy, 0., {k: values[:2200] for k, values in flat.items()}, late_change[:2200])
    assert scheduled["status"] == "admitted" and (scheduled["last_check"], scheduled["final_check"]) == (2200, 2200)
    passed = terminal.final_checks(policy, 0., flat, healthy)
    assert passed["status"] == "admitted" and (passed["last_check"], passed["final_check"]) == (2200, 2279)
    failed = terminal.final_checks(policy, 0., flat, late_change)
    assert (failed["status"], failed["reason"], failed["failed_window"]) == ("not_admitted", "density residual drop", "returned endpoint")
    assert (failed["first_check"], failed["last_check"], failed["final_check"], failed["failed_at"]) == (2000, 2200, 2279, 2279)


def test_cascade_remote_stop_rechecks_applied_deck_and_requested_surfaces(tmp_path, monkeypatch):
    from opencad.sim import remote

    issued = []
    deliver_deck = True
    truncate_intermediate = False

    def fake_remote(jobs, spec):
        job, = jobs
        level = job["case_dir"]
        case = level / "MUR43"
        issued.append(case)
        assert "MUR43/run.cfg" in job["pull"]
        assert not (case / "run.cfg").exists()  # each launch must collect its own applied policy
        if deliver_deck:
            shutil.copyfile(case / "case.cfg", case / "run.cfg")
        names = ["Cauchy[Avg_Massflow]", "Cauchy[CFx]", "Cauchy[CFy]"]
        (case / "history.csv").write_text(",".join(["Inner_Iter", "MassFlowIn_1", "MassFlowOut_1", *names]) + "\n"
                                          + "".join(f"{i},1,1,0,0,0\n" for i in range(4)))
        (case / "log.su2").write_text("Begin convergence monitoring at iteration 2.\nCauchy series min. value: 1e-07.\n"
                                      "Number of Cauchy elements: 2.\nSolver Exit\nAll convergence criteria satisfied.\n"
                                      + "".join(f"| {name} | 0 | < 1e-07 | Yes |\n" for name in names)
                                      + "Exit Success (SU2_CFD)\n")
        (case / "done.json").write_text('{"code":0}')
        # Two station segments and the blade nodes suffice for normal surface and Mach reduction.
        points = np.load(level / "points.npy")
        markers = json.loads((level / "markers.json").read_text())
        ids = []
        for name in ("inlet", "outlet"):
            side = sorted(markers[name], key=lambda i: points[i, 1])
            ids.extend([side[0], side[-1]])
        ids.extend(markers["blade"])
        rows = "".join(f"{points[i, 0]} {points[i, 1]} 1 {120000 if j < 2 else 90000} 300 80 0\n"
                       for j, i in enumerate(ids))
        surface = ('VARIABLES = "x" "y" "Density" "Pressure" "Temperature" "Velocity_x" "Velocity_y"\n'
                   + f"ZONE NODES= {len(ids)}, ELEMENTS= 2, ZONETYPE=FELINESEG\n" + rows + "1 2\n3 4\n")
        for name in ("surface_flow.dat", "surface_flow_000002.dat", "surface_flow_000003.dat"):
            (case / name).write_text(surface)
        if truncate_intermediate:
            (case / "surface_flow_000002.dat").write_text(surface[:-2])
        return [{"code": 0, "image": job["image"], "runtime": "remote"}]

    monkeypatch.setattr(remote, "run_many", fake_remote)

    def solve(*, unreadable=False):
        result = _ls89_run(tmp_path, [2.5], 4, dry=False, remote="fixture", min_iterations=2, cauchy_window=2,
                           cauchy_eps=1e-7, cascade_surface_convergence=True, cascade_surface_interval=2)
        if unreadable:
            assert result["status"] == "failed" and "surface_flow_000002.dat" in result["error"]
        else:
            assert result["status"] == "ok", result.get("error")
        return result["runs"][0]

    first = solve()
    case, = issued
    assert first["surface_convergence"]["passed"] and first["converged"]
    assert solve()["reused"] and len(issued) == 1
    # A previously passing result must lose its verdict when its applied deck no longer supports it.
    path = case / "run.cfg"
    path.write_text(path.read_text().replace("CONV_CAUCHY_EPS= 1e-07", "CONV_CAUCHY_EPS= 1e-06"))
    cached = solve()
    assert cached["reused"] and len(issued) == 1
    assert not cached["surface_convergence"]["passed"] and cached["branch_status"] == "censored"
    assert not json.loads((case / "result.json").read_text())["converged"]
    # Missing samples prevent reuse both with a cached result and with only started/done receipts.
    deliver_deck = False
    (case / "surface_flow_000002.dat").unlink()
    missing_deck = solve()
    assert len(issued) == 2 and not missing_deck["reused"] and not missing_deck["converged"]
    assert "run.cfg" in missing_deck["surface_convergence"]["reason"]
    deliver_deck = True
    (case / "result.json").unlink()
    (case / "surface_flow_000003.dat").unlink()
    repaired = solve()
    assert len(issued) == 3 and not repaired["reused"] and repaired["converged"]
    # The cached copy and its replacement each end in a partially written native line segment.
    truncate_intermediate = True
    intermediate = case / "surface_flow_000002.dat"
    intermediate.write_bytes(intermediate.read_bytes()[:-2])
    broken = solve(unreadable=True)
    assert len(issued) == 4 and not broken["reused"] and broken["status"] == "failed"
