"""The committed handoff retains the evidence needed to publish simulation predictions."""

import copy
import json
from types import SimpleNamespace

import pytest

from opencad.assembly import report, viz


def test_handoff_writes_deterministic_prediction_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "DOCS", tmp_path)
    (tmp_path / "validation-envelope.json").write_text(json.dumps({"envelope": [{
        "solver": "su2", "quantity": "pressure", "points": 2, "development": 1, "held_out": 1,
        "machines": ["test-case"], "bias": 0.01, "spread": 0.02, "passed": 1, "failed": 0,
        "unresolved": 1, "resolved": 1,
    }]}))
    contract = SimpleNamespace(
        simulations=[SimpleNamespace(id="flow", solver="su2")],
        observables=[SimpleNamespace(id=n, simulation="flow") for n in ("scalar", "curve", "missing")]
        + [SimpleNamespace(id="geometry", simulation=None)],
    )
    scalar = {
        "quantity": "pressure", "unit": "Pa", "case": "nominal", "simulation": "flow", "status": "ok",
        "value": 12.0, "u_numerical": 0.5, "u_iteration": 0.3, "u_discretisation": 0.4, "gci": 0.03,
        "resolved": False, "unresolved_because": ["not asymptotic"], "mesh_levels": ["coarse", "fine"],
        "levels": [11.0, 12.0], "cells": [100, 800], "requirement": {"ok": True, "value_band": [11.5, 12.5]},
        "source": "/private/simulation/scalar.csv",
    }
    curve = {**scalar, "value": None, "resolved": True, "unresolved_because": [],
             "series": {"x": [0.0, 1.0], "y": [10.0, 12.0], "file": "/private/simulation/curve.csv"}}
    sim = {
        "observables": {"scalar": scalar, "curve": curve,
                        "missing": {"quantity": "flow", "unit": "kg/s", "case": "nominal", "simulation": "flow", "status": "unavailable"},
                        "geometry": {"quantity": "volume", "status": "ok", "value": 2}},
        "simulations": {"flow": {"status": "ok", "solver": {"name": "su2", "binary": "/private/bin/SU2_CFD"},
                                 "model": "compressible RANS", "assumptions": ["steady flow"], "wall_s": 1.25,
                                 "conservation": {"mass": {"value": 0.001, "tolerance": 0.01, "ok": True}},
                                 "runs": [{"path": "/private/simulation/run"}]}},
    }
    before = copy.deepcopy(sim)
    ctx = SimpleNamespace(contract=contract, results_dir=tmp_path / "results", name="test-case")

    def no_visuals(*args, **kwargs):
        raise RuntimeError("viewer unavailable")

    monkeypatch.setattr(viz, "generate", no_visuals)
    result = report.handoff(ctx, {}, sim)
    path = ctx.results_dir / "handoff" / "validation.json"
    text = path.read_text()
    data = json.loads(text)
    rows = {r["id"]: r for r in data["observables"]}
    assert list(rows) == ["curve", "missing", "scalar"]
    assert rows["scalar"] == {
        "id": "scalar", **{k: scalar[k] for k in ("quantity", "unit", "case", "simulation", "status", "value",
                                                  "u_numerical", "u_iteration", "u_discretisation", "gci", "resolved",
                                                  "unresolved_because", "requirement")},
        "solver": "su2", "model": "compressible RANS", "levels": {"labels": ["coarse", "fine"], "values": [11.0, 12.0], "cells": [100, 800]},
        "series": None, "basis": report.validation_basis("su2", "pressure"),
    }
    assert rows["curve"]["series"] == {"x": [0.0, 1.0], "y": [10.0, 12.0]}
    assert rows["curve"]["resolved"] is True
    assert rows["missing"]["value"] is None and rows["missing"]["status"] == "unavailable"
    assert rows["missing"]["levels"] == {"labels": [], "values": [], "cells": []}
    assert rows["missing"]["basis"] == "unvalidated: no scored machine case uses su2 for flow"
    assert data["simulations"] == {"flow": {"status": "ok", "solver": "su2", "model": "compressible RANS",
                                          "assumptions": ["steady flow"], "wall_s": 1.25,
                                          "conservation": {"mass": {"value": 0.001, "tolerance": 0.01, "ok": True}}}}
    assert "/private/" not in text and "runs" not in text
    assert result["viz"] == {"error": "RuntimeError: viewer unavailable"}
    assert sim == before
    report.handoff(ctx, {}, sim)
    assert path.read_text() == text


def test_sidecar_without_simulations(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "DOCS", tmp_path)
    path = tmp_path / "handoff" / "validation.json"
    report.write_validation(SimpleNamespace(simulations=[], observables=[]), {}, path)
    assert json.loads(path.read_text()) == {"observables": [], "simulations": {}}


def test_handoff_can_skip_optional_visual_generation(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCAD_SKIP_REPORT_VIZ", "1")
    monkeypatch.setattr(viz, "generate", lambda *args, **kwargs: pytest.fail("visual generation must be skipped"))
    ctx = SimpleNamespace(
        contract=SimpleNamespace(simulations=[], observables=[]),
        results_dir=tmp_path / "results",
        name="test-case",
    )
    ctx.results_dir.mkdir(parents=True)
    for name in ("compressor-map.json", "compressor-map.csv", "map.html"):
        (ctx.results_dir / name).write_text(name)

    result = report.handoff(ctx, {}, {})

    assert result["viz"] == {"skipped": "OPENCAD_SKIP_REPORT_VIZ"}
    assert result["flow"] == {"skipped": "OPENCAD_SKIP_REPORT_VIZ"}
    assert all((ctx.results_dir / "handoff" / name).read_text() == name for name in ("compressor-map.json", "compressor-map.csv", "map.html"))
