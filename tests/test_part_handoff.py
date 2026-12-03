from pathlib import Path

from opencad import report
from opencad.contract import template_contract
from opencad.io import dump_json, sha256_file
from opencad.orchestrator import Ctx


def test_report_links_portable_scored_viewer_and_refreshes_it_on_export_failure(tmp_path, monkeypatch):
    design = tmp_path / "designs" / "coupon"
    design.mkdir(parents=True)
    contract = template_contract().model_copy(update={"name": "coupon"})
    ctx = Ctx(
        "coupon",
        design,
        design / "contract.yaml",
        contract,
        tmp_path / "results",
        tmp_path / "parts",
        backend_id="build123d",
    )
    export = ctx.results_dir / "export"
    export.mkdir(parents=True)
    glb = export / "coupon.glb"
    glb.write_bytes(b"fixture GLB")
    dump_json(
        ctx.stage_file("export"),
        {
            "files": {
                "glb": {
                    "path": str(glb),
                    "sha256": sha256_file(glb),
                    "bytes": glb.stat().st_size,
                }
            }
        },
    )
    monkeypatch.setattr(report, "provenance", lambda extra=None: {"git": {}, **(extra or {})})
    gate = {
        "tier": "A",
        "id": "volume",
        "title": "Volume",
        "ok": True,
        "evidence": ["1 < 2"],
        "failure_means": "",
        "knob": "",
        "details": {},
    }
    feedback = {
        "ok": True,
        "gates": [gate],
        "passed": ["volume"],
        "failed": [],
        "not_applicable": [],
        "summary": {"pass": 1, "fail": 0, "not_applicable": 0},
    }

    built = report.build(ctx, feedback)
    viewer = Path(built["handoff"]["viewer"])
    assert 'href="handoff/viewer.html"' in Path(built["report_html"]).read_text()
    page = viewer.read_text()
    assert '<model-viewer id="mv" src="coupon.glb"' in page and (viewer.parent / glb.name).is_file()
    assert 'src="model-viewer.min.js"' in page and (viewer.parent / "model-viewer.min.js").stat().st_size > 0
    assert "1 passed, 0 failed, 0 not applicable" in page and "1 &lt; 2" in page

    glb.unlink()
    feedback.update(ok=False, passed=[], failed=["volume"], summary={"pass": 0, "fail": 1, "not_applicable": 0})
    gate["ok"] = False
    report.build(ctx, feedback)
    page = viewer.read_text()
    assert "0 passed, 1 failed" in page and "no GLB" in page
    assert "<model-viewer " not in page and not (viewer.parent / "model-viewer.min.js").exists()
    assert not (viewer.parent / glb.name).exists()
