"""Design-review site: discovery by section, viewer and download pages, link integrity, and a guarded output directory."""

import html
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import trimesh
import yaml


def _result(root: Path, backend: str, name: str, *, ok: bool = True, glb: bool = True, assembly: bool = False) -> Path:
    d = root / "results" / backend / name
    hd = d / "handoff"
    hd.mkdir(parents=True)
    (d / "report.md").write_text(f"# {name}\n")
    gates = [
        {
            "id": "envelope",
            "tier": "A",
            "title": "bbox",
            "ok": ok,
            "evidence": ["inspect.json bbox"],
            "failure_means": "wrong size",
        }
    ]
    (d / "gate_feedback.json").write_text(
        json.dumps(
            {
                "ok": ok,
                "passed": ["envelope"] if ok else [],
                "failed": [] if ok else ["envelope"],
                "not_applicable": [],
                "gates": gates,
            }
        )
    )
    box = trimesh.creation.box((10, 20, 5))
    box.export(hd / f"{name}.stl")
    (hd / f"{name}.step").write_text("ISO-10303-21;\n")
    if glb:
        box.export(hd / ("assembly-clips.glb" if assembly else f"{name}.glb"))
    if assembly:
        (hd / "assembly.html").write_text(
            '<script type="module" src="https://ajax.googleapis.com/ajax/libs/model-viewer/3.5.0/model-viewer.min.js">'
            '</script><model-viewer src="assembly-clips.glb"></model-viewer>'
        )
    (hd / "properties.json").write_text(json.dumps({"volume": 1000.0, "bbox_min": [0, 0, 0], "bbox_max": [10, 20, 5]}))
    return d


def _validation(root: Path) -> None:
    case = root / "truth" / "cases" / "validation-case"
    (case / "scorecards").mkdir(parents=True)
    (case / "truth").mkdir()
    (case / "truth" / "profile.csv").write_text(
        "Public experiment profile\nignored,velocity,radius\n99,1,0\n99,2,0.5\n99,1,1\n"
    )
    performance = [
        {
            "id": "pressure",
            "quantity": "pressure_rise",
            "unit": "Pa",
            "case": "design-flow",
            "split": "development",
            "evidence": "A",
            "required": True,
            "value": 100,
            "uncertainty": 3,
            "z_max": 2,
        },
        {
            "id": "torque",
            "quantity": "torque",
            "unit": "N m",
            "case": "design-flow",
            "split": "held_out",
            "evidence": "A",
            "required": True,
            "value": 4,
            "uncertainty": 0.2,
            "z_max": 2,
        },
        {
            "id": "profile",
            "quantity": "velocity",
            "unit": "m/s",
            "case": "design-flow",
            "split": "held_out",
            "evidence": "A",
            "required": True,
            "series": "truth/profile.csv",
            "x_column": 2,
            "y_column": 1,
            "skip": 2,
            "uncertainty": 0.2,
            "z_max": 2,
        },
    ]
    manifest = {
        "id": "validation-case",
        "title": "A public fan experiment",
        "kind": "machine",
        "role": "validation",
        "truth_class": "A",
        "source": {
            "citation": "Fan experiment, Example et al. (2026)",
            "urls": ["https://example.org/experiment", "https://example.org/data"],
            "license": "CC-BY-4.0",
            "accessed": "2026-10-01",
        },
        "intent": "Compare the fan predictions to a public experiment.",
        "inputs": [],
        "truth": [],
        "observables": [],
        "arms": [{"id": "experiment", "design": "validation-fan", "mode": "analysis", "inputs": []}],
        "performance": performance,
    }
    (case / "manifest.yaml").write_text(yaml.safe_dump(manifest))
    scored = [
        {
            **performance[0],
            "status": "scored",
            "prediction": 101,
            "reference": 100,
            "u_numerical": 2,
            "u_meas": 3,
            "z": 0.27735,
            "ok": True,
            "resolved": True,
            "gci": 0.02,
            "solver": "openfoam",
            "simulation": "flow",
        },
        {
            **performance[1],
            "status": "unresolved",
            "prediction": 4.5,
            "reference": 4,
            "u_numerical": 0.8,
            "u_meas": 0.2,
            "ok": None,
            "resolved": False,
            "gci": 0.5,
            "unresolved_because": "mesh ladder has not converged",
            "solver": "openfoam",
            "simulation": "flow",
        },
        {
            **performance[2],
            "status": "scored",
            "points": 3,
            "z_rms": 0.44721,
            "ok": True,
            "resolved": True,
            "gci": 0.01,
            "solver": "openfoam",
            "simulation": "flow",
            "u_numerical": 0.1,
        },
    ]
    card = {
        "case": "validation-case",
        "arm": "experiment",
        "backend": "build123d",
        "verdict": "INCOMPLETE",
        "scored_at": "2026-10-20T12:34:00Z",
        "performance": scored,
        "summary": {"required_pass": 7, "required_total": 8},
    }
    (case / "scorecards" / "experiment@build123d-latest.json").write_text(json.dumps(card))
    (case / "scorecards" / "experiment@zoo-latest.json").write_text(
        json.dumps({**card, "backend": "zoo", "verdict": "FAIL", "scored_at": "2026-10-21T00:00:00Z"})
    )
    (case / "scorecards" / "experiment@build123d-old.json").write_text(json.dumps({**card, "verdict": "FAIL"}))
    design = root / "designs" / "validation-fan"
    design.mkdir(parents=True)
    (design / "assembly.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "validation-fan",
                "intent": manifest["intent"],
                "parts": [],
                "simulations": [{"id": "flow", "solver": "openfoam", "model": "steady RANS"}],
            }
        )
    )
    result = _result(root, "build123d", "validation-fan", assembly=True)
    predictions = [{**row, "value": row.get("prediction"), "series": None} for row in scored]
    predictions[2]["series"] = {"x": [0, 0.5, 1], "y": [1.1, 1.9, 1.1]}
    sidecar = {
        "observables": predictions,
        "simulations": {
            "flow": {
                "status": "solved",
                "solver": "openfoam",
                "model": "steady RANS",
                "assumptions": ["steady flow"],
                "wall_s": 12,
                "conservation": {},
            }
        },
    }
    (result / "handoff" / "validation.json").write_text(json.dumps(sidecar))
    (result / "simulate.json").write_text("uncommitted runtime data must not be read by the site")
    (root / "docs").mkdir()
    envelope = {
        "generated": "2026-10-20T12:35:00Z",
        "envelope": [
            {
                "solver": "openfoam",
                "quantity": "pressure_rise",
                "points": 3,
                "development": 1,
                "held_out": 2,
                "bias": 0.01,
                "spread": 0.02,
                "max_z": 0.44721,
                "passed": 2,
                "failed": 0,
                "unresolved": 1,
                "resolved": 2,
                "no_mesh_estimate": 0,
            }
        ],
        "rows": scored,
    }
    (root / "docs" / "validation-envelope.json").write_text(json.dumps(envelope))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for name, spec in (
        (
            "rig",
            {
                "name": "rig",
                "intent": "A test rig. Second sentence.",
                "parts": [
                    {"name": "arm", "kind": "modelled", "design": "rig-arm"},
                    {"name": "bolt", "kind": "purchased"},
                ],
            },
        ),
        ("bracket", {"name": "bracket", "intent": "A printed bracket for a sensor."}),
        ("plate", {"name": "plate", "intent": "Rebuilt test plate."}),
    ):
        d = root / "designs" / name
        d.mkdir(parents=True)
        (d / ("assembly.yaml" if "parts" in spec else "contract.yaml")).write_text(yaml.safe_dump(spec))
    (root / "truth" / "cases" / "plate").mkdir(parents=True)
    rig = _result(root, "build123d", "rig", assembly=True)
    (rig / "handoff" / "map.html").write_text("<!doctype html><title>Map</title>")
    leaf = rig / "parts" / "arm" / "handoff"
    leaf.mkdir(parents=True)
    trimesh.creation.box((2, 2, 2)).export(leaf / "rig-arm.stl")
    _result(root, "build123d", "bracket")
    _result(root, "zoo", "bracket", ok=False, glb=False)
    _result(root, "build123d", "plate")
    _result(root, "_spikes", "scratch")
    _validation(root)
    return root


def test_required_backend_review_keeps_last_gallery_on_failure(repo, tmp_path):
    from opencad.site.build import MARKER, SiteBuildError, build_site

    out = tmp_path / "gallery"
    out.mkdir()
    (out / MARKER).touch()
    (out / "index.html").write_text("previous gallery")
    args = {"jobs": 1, "cache": tmp_path / "cache"}
    with pytest.raises(SiteBuildError, match="no public review for bracket/freecad"):
        build_site(repo, out, require_review=("bracket", "freecad"), **args)
    # A Git LFS pointer has the expected filename, but cannot load in the viewer.
    model = repo / "results/build123d/bracket/handoff/bracket.glb"
    model.write_text("version https://git-lfs.github.com/spec/v1\n")
    with pytest.raises(SiteBuildError, match="invalid handoff GLB"):
        build_site(repo, out, require_review=("bracket", "build123d"), **args)
    model.unlink()
    with pytest.raises(SiteBuildError, match="no handoff GLB"):
        build_site(repo, out, require_review=("bracket", "build123d"), **args)
    # A broken machine viewer detected at the final link check also preserves the previous site.
    (repo / "results/build123d/rig/handoff/assembly-clips.glb").unlink()
    with pytest.raises(SiteBuildError, match="broken links"):
        build_site(repo, out, require_review=("bracket", "zoo"), **args)
    assert (out / "index.html").read_text() == "previous gallery"


def test_build_publishes_sections_viewers_downloads_and_backend_tabs(repo, tmp_path):
    from opencad.site.build import build_site, check_links

    out = tmp_path / "site"
    designs = build_site(repo, out, cache=tmp_path / "cache", jobs=1, require_review=("bracket", "build123d"))
    assert {(d.name, d.section) for d in designs} == {
        ("rig", "machine"),
        ("bracket", "part"),
        ("plate", "corpus"),
        ("validation-fan", "validation"),
    }
    index = (out / "index.html").read_text()
    assert 'href="d/rig/build123d/"' in index and "A test rig." in index and "Second sentence" not in index
    assert (out / "d" / "rig" / "card.png").stat().st_size > 0

    viewer = (out / "d" / "rig" / "build123d" / "handoff" / "viewer.html").read_text()
    assert "../../../../assets/model-viewer.min.js" in viewer and "googleapis" not in viewer
    rig_page = (out / "d" / "rig" / "build123d" / "index.html").read_text()
    assert (
        'href="parts/arm/rig-arm.stl"' in rig_page
        and (out / "d" / "rig" / "build123d" / "parts" / "arm" / "rig-arm.stl").is_file()
    )
    assert 'href="handoff/map.html"' in rig_page and 'title="compressor map"' in rig_page
    assert (out / "d" / "rig" / "build123d" / "handoff" / "map.html").is_file()

    part_viewer = (out / "d" / "bracket" / "build123d" / "handoff" / "viewer.html").read_text()
    assert 'src="bracket.glb"' in part_viewer
    bracket = (out / "d" / "bracket" / "build123d" / "index.html").read_text()
    assert 'href="../zoo/"' in bracket and 'href="handoff/bracket.stl" download' in bracket
    zoo = (out / "d" / "bracket" / "zoo" / "index.html").read_text()
    assert "FAIL" in zoo and "Failing gates" in zoo and "<iframe" not in zoo, (
        "no GLB: the page shows the card image, not a viewer"
    )
    assert (
        'href="handoff/bracket.stl" download' in zoo
        and (out / "d" / "bracket" / "zoo" / "handoff" / "bracket.stl").is_file()
    ), "each backend page offers its own print files"
    assert "Assembled machine" in rig_page and 'href="handoff/rig.step" download' in rig_page
    assert "report.md" not in rig_page
    assert not (out / "d" / "scratch").exists()
    assert check_links(out) == []


def test_bakeoff_page_links_published_designs_in_the_gallery(repo, tmp_path):
    from opencad.site.build import build_site

    cell = {
        "verdict": "FAIL",
        "passed": 10,
        "failed": 1,
        "not_applicable": 1,
        "failed_gates": ["features"],
        "turns": 3,
        "tokens_input": 2_000_000,
        "codex_usd": 7.5,
        "zoo_credits": None,
        "zoo_usd": None,
        "wall_s": 4000,
    }
    entries = [
        {
            "part": "bracket",
            "date": "2026-10-16",
            "tags": {"zoo": "bakeoff-astra"},
            "note": "Every backend fails `features`.",
            "backends": {"zoo": {**cell, "zoo_credits": 12, "zoo_usd": 0.1}, "cadquery": cell},
        },
        {
            "part": "ghost",
            "date": "2026-10-14",
            "tags": {"zoo": "bakeoff-astra"},
            "note": "",
            "backends": {"zoo": cell},
        },
    ]
    (repo / "results" / "_bakeoff").mkdir()
    (repo / "results" / "_bakeoff" / "published.yaml").write_text(yaml.safe_dump({"entries": entries}))
    out = tmp_path / "site"
    build_site(repo, out, cache=tmp_path / "cache", jobs=1)
    page = (out / "bakeoff" / "index.html").read_text()
    assert page.index("Bracket") < page.index("Ghost"), "newest first"
    assert 'href="../d/bracket/build123d/"' in page and 'href="../d/ghost' not in page
    assert "<code>features</code>" in page and "12 credits, $0.10" in page and "1h 06m" in page
    index = (out / "index.html").read_text()
    assert 'href="bakeoff/index.html"' in index and "2 published comparisons" in index


def _table_rows(page: str) -> list[list[str]]:
    return [
        [
            html.unescape(re.sub(r"<[^>]*>", "", cell)).strip()
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.DOTALL)
        ]
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.DOTALL)
    ]


def test_validation_pages_publish_scores_envelope_and_series(repo, tmp_path):
    from opencad.site.build import build_site, check_links, discover_validation

    validation = discover_validation(repo)
    assert [case["id"] for case in validation["cases"]] == ["validation-case"]
    case = validation["cases"][0]
    assert [run["backend"] for run in case["runs"]] == ["build123d", "zoo"], (
        "site preference takes priority over score date"
    )
    assert case["runs"][0]["verdict"] == "INCOMPLETE"
    assert (case["runs"][0]["passed"], case["runs"][0]["scored"], case["runs"][0]["unresolved"]) == (2, 2, 1)
    assert validation["envelope"][0]["points"] == 3

    out = tmp_path / "site"
    designs = build_site(repo, out, cache=tmp_path / "cache", jobs=1)
    assert next(d for d in designs if d.name == "validation-fan").section == "validation"
    index = (out / "index.html").read_text()
    assert 'id="validation"' in index and 'href="validation/index.html"' in index
    assert index.count('href="validation/index.html"') >= 2, "the home page has navigation and a validation teaser"
    for path in (
        "index.html",
        "404.html",
        "bakeoff/index.html",
        "d/rig/build123d/index.html",
        "validation/index.html",
        "validation/validation-case/index.html",
    ):
        page = (out / path).read_text()
        header = re.search(r"<header\b.*?</header>", page, re.DOTALL).group()
        assert re.search(r'href="/?(?:\.\./)*validation/(?:index\.html)?"[^>]*>Validation</a>', header), path

    overview = (out / "validation" / "index.html").read_text()
    assert 'href="validation-case/' in overview and 'class="pill na">INCOMPLETE</span>' in overview
    summary = next(row for row in _table_rows(overview) if "A public fan experiment" in " ".join(row))
    assert "2 / 2" in summary and "1" in summary and "openfoam" in " ".join(summary)
    assert "2026-10-20" in " ".join(summary), "the preferred backend's date is shown"
    assert 'href="https://example.org/experiment"' in overview and 'href="https://example.org/data"' in overview
    assert "u_meas" in overview and "u_numerical" in overview and "u_input" in overview and "z_max" in overview
    assert "neither passes nor fails" in overview
    envelope = next(row for row in _table_rows(overview) if "pressure_rise" in row)
    assert "openfoam" in envelope and "3 (1 / 2)" in envelope and "2 / 0 / 1" in envelope
    assert any("2 of 3" in cell for cell in envelope)

    detail = (out / "validation" / "validation-case" / "index.html").read_text()
    assert 'href="../../d/validation-fan/build123d/"' in detail
    assert "CC-BY-4.0" in detail and "Compare the fan predictions to a public experiment." in detail
    assert "Fan experiment, Example et al. (2026)" in detail
    scalar = next(row for row in _table_rows(detail) if row and row[0] == "pressure")
    assert "pressure_rise" in scalar and "design-flow" in scalar and "development" in scalar and "A" in scalar
    assert any(re.search(r"101\s*±\s*2", cell) for cell in scalar)
    assert any(re.search(r"100\s*±\s*3", cell) for cell in scalar)
    scalar_text = " ".join(scalar)
    assert float(re.search(r"0\.277\d*", scalar_text).group()) == pytest.approx(0.27735, rel=0.001)
    assert "PASS" in scalar and "GCI" in scalar_text and "0.02" in scalar_text
    assert "resolved" in scalar_text.lower()
    unresolved = next(row for row in _table_rows(detail) if row and row[0] == "torque")
    assert "unresolved" in " ".join(unresolved).lower() and "PASS" not in unresolved and "FAIL" not in unresolved
    assert "mesh ladder has not converged" in " ".join(unresolved)
    profile = next(row for row in _table_rows(detail) if row and row[0] == "profile")
    assert "held out" in " ".join(profile).replace("_", " ").replace("-", " ")
    assert "0.447" in " ".join(profile)

    svg = ET.fromstring(re.search(r"<svg\b.*?</svg>", detail, re.DOTALL).group())
    points = [
        node
        for node in svg.iter()
        if node.tag.rsplit("}", 1)[-1] == "circle" and node.get("class") == "reference-point"
    ]
    assert len(points) == 3, "skip and the selected CSV columns yield three reference points"
    assert [float(p.get("cx")) for p in points] == sorted(float(p.get("cx")) for p in points)
    assert float(points[0].get("cy")) == float(points[2].get("cy")) > float(points[1].get("cy"))
    prediction = next(
        node for node in svg.iter() if node.tag.rsplit("}", 1)[-1] == "polyline" and node.get("class") == "prediction"
    )
    predicted_points = [tuple(map(float, pair.split(","))) for pair in prediction.get("points").split()]
    assert len(predicted_points) == 3
    assert predicted_points[0][1] < float(points[0].get("cy")) and predicted_points[1][1] > float(points[1].get("cy"))
    band = next(
        node
        for node in svg.iter()
        if node.tag.rsplit("}", 1)[-1] == "polygon" and node.get("class") == "numerical-band"
    )
    assert len(band.get("points").split()) == 6
    assert len([node for node in svg.iter() if node.get("class") == "reference-error"]) >= 3
    assert "m/s" in " ".join(svg.itertext())
    assert check_links(out) == []


def test_a_computed_flow_page_is_published_and_embedded_on_the_validation_case(repo, tmp_path):
    from opencad.site.build import build_site, check_links

    handoff = repo / "results" / "build123d" / "validation-fan" / "handoff"
    (handoff / "flow.html").write_text(
        "<!doctype html><title>flow</title><model-viewer src='flow-nominal.glb'></model-viewer>"
    )
    trimesh.creation.box().export(handoff / "flow-nominal.glb")
    out = tmp_path / "site"
    build_site(repo, out, cache=tmp_path / "cache", jobs=1)
    assert (out / "d" / "validation-fan" / "build123d" / "handoff" / "flow.html").is_file()
    assert (out / "d" / "validation-fan" / "build123d" / "handoff" / "flow-nominal.glb").is_file()
    detail = (out / "validation" / "validation-case" / "index.html").read_text()
    assert detail.count('src="../../d/validation-fan/build123d/handoff/flow.html"') == 1, (
        "only the backend that produced it embeds it"
    )
    assert "Computed flow" in detail and check_links(out) == []


def test_validation_without_a_scorecard_or_gallery_result_still_appears(repo, tmp_path):
    from opencad.site.build import build_site, check_links

    case = repo / "truth" / "cases" / "unrun-case"
    case.mkdir()
    manifest = yaml.safe_load((repo / "truth" / "cases" / "validation-case" / "manifest.yaml").read_text())
    manifest.update(
        id="unrun-case",
        title="Unrun turbine",
        arms=[{"id": "experiment", "design": "unbuilt-turbine", "inputs": []}],
        performance=manifest["performance"][:1],
    )
    (case / "manifest.yaml").write_text(yaml.safe_dump(manifest))
    overrides = tmp_path / "designs.yaml"
    overrides.write_text(
        yaml.safe_dump({"designs": {"validation-fan": {"hidden": True}, "bracket": {"section": "validation"}}})
    )
    out = tmp_path / "site"
    designs = build_site(repo, out, manifest=overrides, cache=tmp_path / "cache", jobs=1)
    assert next(d for d in designs if d.name == "bracket").section == "validation", (
        "the presentation override accepts validation"
    )
    overview = (out / "validation" / "index.html").read_text()
    row = next(row for row in _table_rows(overview) if "Unrun turbine" in " ".join(row))
    assert "not run" in row
    detail = (out / "validation" / "unrun-case" / "index.html").read_text()
    assert "not run" in detail and "unbuilt-turbine/" not in detail
    hidden = (out / "validation" / "validation-case" / "index.html").read_text()
    assert "../../d/validation-fan/" not in hidden, "a hidden design has no gallery page to link to"
    assert check_links(out) == []


def test_unscored_validation_uses_the_arm_with_a_published_sidecar(repo):
    from opencad.site.build import discover_validation

    case = repo / "truth" / "cases" / "validation-case"
    manifest_path = case / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    manifest["arms"].insert(0, {"id": "unbuilt", "design": "unbuilt-fan", "inputs": []})
    manifest_path.write_text(yaml.safe_dump(manifest))
    for scorecard in (case / "scorecards").glob("*-latest.json"):
        scorecard.unlink()
    run = discover_validation(repo)["cases"][0]["runs"][0]
    assert run["verdict"] == "not run" and run["scorecard"] == {}
    assert (run["arm"], run["design"], run["backend"]) == ("experiment", "validation-fan", "build123d")
    assert run["rows"][0]["prediction"] == 101
    assert run["rows"][2]["prediction_series"] == {"x": [0, 0.5, 1], "y": [1.1, 1.9, 1.1]}


def test_validation_navigation_is_absent_without_validation_cases(repo, tmp_path):
    from opencad.site.build import build_site

    (repo / "truth" / "cases" / "validation-case" / "manifest.yaml").unlink()
    out = tmp_path / "site"
    build_site(repo, out, cache=tmp_path / "cache", jobs=1)
    assert 'href="validation/index.html"' not in (out / "index.html").read_text()
    assert not (out / "validation" / "index.html").exists()


def test_overrides_hide_and_retitle_and_links_outside_the_output_are_caught(repo, tmp_path):
    from opencad.site.build import build_site, check_links

    manifest = tmp_path / "designs.yaml"
    manifest.write_text(
        yaml.safe_dump(
            {"designs": {"plate": {"hidden": True}, "bracket": {"title": "Sensor bracket", "featured": True}}}
        )
    )
    out = tmp_path / "site"
    designs = build_site(repo, out, manifest=manifest, cache=tmp_path / "cache", jobs=1)
    assert {d.name for d in designs} == {"rig", "bracket", "validation-fan"} and next(
        d for d in designs if d.featured
    ).title == "Sensor bracket"
    (out / "index.html").write_text('<a href="../outside.html">x</a><img src="missing.png">')
    assert check_links(out) == ["index.html -> ../outside.html", "index.html -> missing.png"]


def test_the_output_must_be_a_previous_build_or_empty(repo, tmp_path):
    from opencad.site.build import SiteBuildError, build_site

    out = tmp_path / "busy"
    out.mkdir()
    (out / "keep.txt").write_text("not a site")
    with pytest.raises(SiteBuildError, match="holds no previous site build"):
        build_site(repo, out, cache=tmp_path / "cache", jobs=1)
    with pytest.raises(SiteBuildError, match="contains the repository"):
        build_site(repo, repo.parent, cache=tmp_path / "cache", jobs=1)
    assert (out / "keep.txt").exists()


def test_local_discovery_respects_git_visibility_and_includes_new_handoffs(repo):
    from opencad.site.build import discover

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text("private-*\n/results/zoo/bracket/\n/designs/plate/\n")
    private = "private-new-variant"
    (repo / "designs" / private).mkdir()
    (repo / "designs" / private / "contract.yaml").write_text("intent: Private design")
    # An ignored verdict must be skipped before the site attempts to parse it.
    (_result(repo, "build123d", private) / "gate_feedback.json").write_text("invalid JSON")

    designs = {d.name: d for d in discover(repo, {})}
    assert set(designs) == {"rig", "bracket", "validation-fan"}
    assert set(designs["bracket"].results) == {"build123d"}


def test_public_build_excludes_same_name_private_files_and_rejects_private_paths(repo, tmp_path, monkeypatch):
    from opencad import workspace
    from opencad.site.build import SiteBuildError, build_site

    monkeypatch.setattr(workspace, "CODE_ROOT", repo)
    private = repo / "ocad"
    marker = b"synthetic-private-handoff-9401"
    for name in ("bracket", "private-only-fixture"):
        design = private / "designs" / name
        design.mkdir(parents=True)
        (design / "contract.yaml").write_text(f"intent: {marker.decode()}\n")
        package = _result(private, "build123d", name, ok=False)
        (package / "handoff" / f"{name}.step").write_bytes(marker)
    out, cache = tmp_path / "site", tmp_path / "cache"
    designs = build_site(repo, out, cache=cache, jobs=1, require_review=("bracket", "build123d"))
    assert {d.name for d in designs} == {"rig", "bracket", "plate", "validation-fan"}
    assert all(marker not in p.read_bytes() for p in out.rglob("*") if p.is_file())
    step = Path("results/build123d/bracket/handoff/bracket.step")
    assert (out / "d/bracket/build123d/handoff/bracket.step").read_bytes() == (repo / step).read_bytes()
    original = (out / "index.html").read_bytes()
    for source, dest, manifest, cards in (
        (private, out, None, cache),
        (repo, private / "_site", None, cache),
        (repo, out, private / "designs.yaml", cache),
        (repo, out, None, private / "card-cache"),
    ):
        with pytest.raises(SiteBuildError, match="private workspace"):
            build_site(source, dest, manifest=manifest, cache=cards)
    monkeypatch.setenv("OPENCAD_WORKSPACE", "ocad")
    with pytest.raises(SiteBuildError, match="private workspace"):
        build_site(repo, out, cache=cache)
    assert (out / "index.html").read_bytes() == original


@pytest.mark.parametrize(
    "source",
    [
        "designs/bracket/contract.yaml",
        "results/build123d/bracket/gate_feedback.json",
        "results/build123d/bracket/handoff/bracket.glb",
        "results/build123d/rig/parts/arm/handoff/rig-arm.stl",
        "truth/cases/validation-case/manifest.yaml",
        "truth/cases/validation-case/truth/profile.csv",
        "docs/validation-envelope.json",
        "results/_bakeoff/published.yaml",
    ],
)
def test_public_gallery_refuses_private_symlinks(repo, tmp_path, monkeypatch, source):
    from opencad.site import build

    private = repo / "ocad/classified"
    private.parent.mkdir()
    private.write_text("private test marker")
    link = repo / source
    link.parent.mkdir(exist_ok=True, parents=True)
    link.unlink(missing_ok=True)
    link.symlink_to(private)
    monkeypatch.setattr(build, "_cards", lambda *args: {})
    with pytest.raises(build.SiteBuildError):
        build.build_site(repo, tmp_path / "site", cache=tmp_path / "cache")
    assert not (tmp_path / "site").exists()


@pytest.mark.parametrize("viewer", ["assembly.html", "flow.html"])
def test_model_references_must_stay_inside_the_public_handoff(repo, tmp_path, monkeypatch, viewer):
    from opencad.site import build

    private = repo / "ocad/model.glb"
    private.parent.mkdir()
    private.write_bytes(b"private fixture model")
    handoff = repo / "results/build123d/rig/handoff"
    (handoff / viewer).write_text("<model-viewer src='../../../../ocad/model.glb'></model-viewer>")
    monkeypatch.setattr(build, "_cards", lambda *args: {})
    with pytest.raises(build.SiteBuildError, match="gallery input escapes"):
        build.build_site(repo, tmp_path / "site", cache=tmp_path / "cache")
    assert not (tmp_path / "site").exists()


def test_assembly_gallery_uses_initial_scene_and_packages_the_alternate(repo, tmp_path, monkeypatch):
    from opencad.site import build

    hd = repo / "results/build123d/rig/handoff"
    trimesh.creation.box().export(hd / "reference-scene.glb")
    (hd / "assembly.html").write_text(
        "<html><head></head><body><model-viewer src='reference-scene.glb' data-scored-src='assembly-clips.glb'>"
        "</model-viewer><select><option value='assembly-clips.glb'>Scored CAD</option></select></body></html>"
    )
    monkeypatch.setattr(build, "_cards", lambda *args: {})
    out = tmp_path / "site"
    designs = build.build_site(repo, out, cache=tmp_path / "cache")
    rig = next(d for d in designs if d.name == "rig")
    assert build._card_input(rig)[0] == hd / "reference-scene.glb"
    public_handoff = out / "d/rig/build123d/handoff"
    assert (public_handoff / "reference-scene.glb").read_bytes() == (hd / "reference-scene.glb").read_bytes()
    assert (public_handoff / "assembly-clips.glb").read_bytes() == (hd / "assembly-clips.glb").read_bytes()
    assert not build.check_links(out)
    (public_handoff / "assembly-clips.glb").unlink()
    assert any("assembly-clips.glb" in missing for missing in build.check_links(out))


def test_gallery_card_renders_visible_instances_and_keeps_physical_derived_solids(tmp_path):
    from opencad.site.build import _card_mesh, _hidden_bodies

    parts = [
        {"name": "air", "kind": "derived", "role": "fluid"},
        {"name": "box", "kind": "modelled", "display": "envelope"},
        {"name": "housing", "kind": "derived", "role": "solid"},
    ]
    hidden = _hidden_bodies({"parts": parts})
    assert hidden == ("air", "box")
    scene = trimesh.Scene()
    for item in parts:
        key = "body:" + item["name"]
        shape = trimesh.creation.box(extents=[1, 2, 1] if key == "body:housing" else [10, 10, 10])
        scene.add_geometry(shape, node_name=key, geom_name=key)
    scene.graph.update(frame_to="second instance", geometry="body:housing",
                       matrix=trimesh.transformations.translation_matrix([3, 0, 0]))
    file = tmp_path / "assembly.glb"
    scene.export(file)
    card = _card_mesh(str(file), hidden)
    assert card.extents == pytest.approx([4, 1, 2])
    assert len(card.faces) == 24
    with pytest.raises(ValueError, match="no visible triangle geometry"):
        _card_mesh(str(file), hidden + ("housing",))


@pytest.mark.parametrize("attr", ["data-scored-src", "option"])
def test_alternate_gallery_view_cannot_reference_private_assets(repo, tmp_path, monkeypatch, attr):
    from opencad.site import build

    hd = repo / "results/build123d/rig/handoff"
    escape = "../../../../ocad/secret.glb"
    page = (f"<model-viewer src='assembly-clips.glb' data-scored-src='{escape}'></model-viewer>"
            if attr == "data-scored-src" else
            f"<model-viewer src='assembly-clips.glb'></model-viewer><option value='{escape}'>Alternate</option>")
    (hd / "assembly.html").write_text(page)
    monkeypatch.setattr(build, "_cards", lambda *args: {})
    with pytest.raises(build.SiteBuildError, match="gallery input escapes"):
        build.build_site(repo, tmp_path / "site", cache=tmp_path / "cache")
