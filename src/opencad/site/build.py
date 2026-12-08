"""Discover every design with a handoff, render its card, and write the static site: index, one page per design and backend,
model-viewer pages over the handoff GLBs, and the preferred backend's print files as downloads. Large files are hard-linked
into the output. Public result inputs are handoff/ and gate_feedback.json (see the root .gitignore)."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from opencad import workspace
from opencad.paths import leaf_name
from opencad.review_visibility import is_review_volume
from opencad.site import MODEL_VIEWER_CDN, VIEWER_RUNTIME
from opencad.site import templates as t

BACKENDS = ("build123d", "cadquery", "freecad", "prism", "zoo")
SECTIONS = ("machine", "part", "corpus", "validation")
MARKER = ".opencad-site"
STATIC = Path(__file__).parent / "static"
CARD_CACHE = Path.home() / ".cache" / "opencad" / "site-cards"
CARD_VERSION = "1"
PRINT_SUFFIXES = (".step", ".stp", ".stl")
OVERRIDE_KEYS = {"title", "summary", "intent", "featured", "section", "hidden"}
VIEWER_GLB_RE = re.compile(r"""<model-viewer[^>]*\ssrc=["']([^"']+\.glb)["']""")


class SiteBuildError(ValueError):
    pass


def _in_tree(root: Path, *parts: str | Path) -> Path:
    """Constrain a gallery input to its public tree, including the tree's own symlinks."""
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root.absolute()):
        raise SiteBuildError(f"gallery input escapes {root}: {path}")
    return path


def _component(name: str) -> str:
    if not isinstance(name, str) or not name or name in (".", "..") or Path(name).name != name:
        raise SiteBuildError(f"invalid gallery path component: {name!r}")
    return name


@dataclass
class Result:
    backend: str
    dir: Path
    feedback: dict[str, Any]

    @property
    def ok(self) -> bool:
        return bool(self.feedback.get("ok"))

    @property
    def counts(self) -> tuple[int, int, int]:
        fb = self.feedback
        return len(fb.get("passed") or []), len(fb.get("failed") or []), len(fb.get("not_applicable") or [])

    def handoff_file(self, name: str) -> Path:
        return _in_tree(self.dir / "handoff", name)

    def handoff(self) -> list[Path]:
        hd = _in_tree(self.dir, "handoff")
        return sorted(self.handoff_file(p.name) for p in hd.iterdir() if p.is_file()) if hd.is_dir() else []


@dataclass
class Design:
    name: str
    section: str
    title: str
    summary: str
    intent: str
    spec_path: Path
    spec: dict[str, Any]
    truth: bool
    featured: bool = False
    results: dict[str, Result] = field(default_factory=dict)

    @property
    def preferred(self) -> Result:
        return self.results[next(b for b in (*BACKENDS, *sorted(self.results)) if b in self.results)]

    @property
    def machine(self) -> bool:
        return self.spec_path.name == "assembly.yaml"

    def leaf_dirs(self, r: Result) -> list[tuple[str, Path]]:
        return [
            (design, _in_tree(r.dir / "parts", leaf_name(_component(design), self.name))) for design in self.leaves()
        ]

    def prints(self) -> list[Path]:
        """The preferred backend's print files: a part's handoff STEP and STLs, or each printable leaf's for a machine."""
        r = self.preferred
        if not self.machine:
            return [p for p in r.handoff() if p.suffix in PRINT_SUFFIXES]
        return [
            p
            for _, ldir in self.leaf_dirs(r)
            for p in Result(r.backend, ldir, {}).handoff()
            if p.suffix in PRINT_SUFFIXES
        ]

    def leaves(self) -> list[str]:
        """Modelled part designs a machine names, in assembly order."""
        out = [
            p.get("design") for p in self.spec.get("parts") or [] if isinstance(p, dict) and p.get("kind") == "modelled"
        ]
        return list(dict.fromkeys(d for d in out if d and d != self.name))


def _summary(intent: str, limit: int = 240) -> str:
    s = re.split(r"(?<=[.!?])\s+(?=[A-Z(])", intent, maxsplit=1)[0]
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def load_overrides(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text()) or {}
    out = raw.get("designs") or {}
    if not isinstance(out, dict):
        raise SiteBuildError(f"{path}: designs must be a mapping of design name to overrides")
    for name, o in out.items():
        bad = set(o or {}) - OVERRIDE_KEYS
        if bad:
            raise SiteBuildError(f"{path}: {name} has unknown keys {sorted(bad)}")
        if (o or {}).get("section", "machine") not in SECTIONS:
            raise SiteBuildError(f"{path}: {name} section must be one of {SECTIONS}")
    return {k: v or {} for k, v in out.items()}


def _gallery_inputs(repo: Path) -> set[Path] | None:
    """Match the Pages checkout while also including new, git-eligible designs in a local preview."""
    if not (repo / ".git").exists():
        return None
    patterns = (
        ":(glob)results/*/*/gate_feedback.json",
        ":(glob)designs/*/assembly.yaml",
        ":(glob)designs/*/contract.yaml",
    )
    try:
        listed = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *patterns],
            cwd=repo,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SiteBuildError(f"could not determine publishable design inputs in {repo}: {exc}") from exc
    return {repo / os.fsdecode(p) for p in listed.split(b"\0") if p}


def discover(repo: Path, overrides: dict[str, dict[str, Any]]) -> list[Design]:
    repo = repo.resolve()
    designs: dict[str, Design] = {}
    validation_designs = {arm["design"] for _, m in _validation_manifests(repo) for arm in m.get("arms") or []}
    eligible = _gallery_inputs(repo)
    results = _in_tree(repo / "results")
    for bdir in (
        sorted(p for p in results.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))
        if results.is_dir()
        else []
    ):
        _in_tree(results, bdir.name)
        for rdir in sorted(p for p in bdir.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
            name = rdir.name
            o = overrides.get(name, {})
            fb_path = rdir / "gate_feedback.json"
            if o.get("hidden") or (eligible is not None and fb_path not in eligible):
                continue
            _in_tree(rdir, "gate_feedback.json")
            ddir = _in_tree(repo / "designs", name)
            specs = (ddir / "assembly.yaml", ddir / "contract.yaml")
            spec_path = next(
                (p for p in specs if (eligible is None or p in eligible) and _in_tree(ddir, p.name).is_file()), None
            )
            if spec_path is None or not fb_path.is_file():
                continue
            res = Result(bdir.name, rdir, json.loads(fb_path.read_text()))
            if not any(p.suffix in (".glb", ".stl") for p in res.handoff()):
                continue
            if name not in designs:
                spec = yaml.safe_load(spec_path.read_text()) or {}
                intent = " ".join(str(spec.get("intent") or "").split())
                truth = name in validation_designs or _in_tree(repo / "truth", "cases", name).is_dir()
                section = o.get("section") or (
                    "validation"
                    if name in validation_designs
                    else "machine"
                    if spec_path.name == "assembly.yaml"
                    else "corpus"
                    if truth
                    else "part"
                )
                shown = " ".join(str(o["intent"]).split()) if o.get("intent") else intent
                designs[name] = Design(
                    name,
                    section,
                    o.get("title") or name.replace("-", " ").capitalize(),
                    o.get("summary") or _summary(shown),
                    shown,
                    spec_path,
                    spec,
                    truth,
                    bool(o.get("featured")),
                )
            designs[name].results[bdir.name] = res
    out = sorted(designs.values(), key=lambda d: (SECTIONS.index(d.section), d.title.lower()))
    if out and not any(d.featured for d in out):
        (next((d for d in out if d.name == "aleph-stack"), None) or out[0]).featured = True
    return out


def _validation_manifests(repo: Path) -> list[tuple[Path, dict[str, Any]]]:
    out = []
    cases = _in_tree(repo / "truth", "cases")
    for path in sorted(cases.glob("*/manifest.yaml")):
        case = _in_tree(cases, path.parent.name)
        _in_tree(case, path.name)
        manifest = yaml.safe_load(path.read_text()) or {}
        if manifest.get("kind") == "machine" and manifest.get("role") == "validation":
            _component(manifest.get("id", path.parent.name))
            out.append((path, manifest))
    return out


def _reference_series(case_dir: Path, row: dict[str, Any]) -> dict[str, Any] | None:
    if not row.get("series"):
        return None
    path = (case_dir / row["series"]).resolve()
    if not path.is_relative_to(case_dir.absolute()):
        raise SiteBuildError(f"{case_dir.name}: reference series must be inside the case directory")
    if not path.is_file():
        return None
    xcol, ycol, skip = row.get("x_column", 0), row.get("y_column", 1), row.get("skip", 1)
    try:
        rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
        points = [
            (float(r[xcol]), float(r[ycol]))
            for r in rows[skip:]
            if len(r) > max(xcol, ycol) and r[xcol].strip() and r[ycol].strip()
        ]
        if any(not math.isfinite(v) for p in points for v in p):
            raise ValueError("non-finite reference point")
    except (ValueError, IndexError) as exc:
        raise SiteBuildError(f"{case_dir.name}/{row['series']}: invalid reference series: {exc}") from exc
    header = rows[skip - 1] if skip and len(rows) >= skip else []
    return {
        "x": [p[0] for p in points],
        "y": [p[1] for p in points],
        "x_label": header[xcol] if len(header) > xcol else "x",
        "y_label": row.get("unit") or "dimensionless",
    }


def _solver_name(solver: Any) -> str:
    return str(solver.get("name") or "unknown") if isinstance(solver, dict) else str(solver or "unknown")


def _validation_run(
    repo: Path, manifest: dict[str, Any], backend: str, card: dict[str, Any], references: dict[str, Any]
) -> dict[str, Any]:
    arms = manifest.get("arms") or []
    arm = next((a for a in arms if a["id"] == card.get("arm")), arms[0] if arms else {})
    design = _component(card.get("design") or arm.get("design") or manifest["id"])
    handoff = _in_tree(repo / "results", backend, design, "handoff")
    sidecar = _in_tree(handoff, "validation.json")
    data = json.loads(sidecar.read_text()) if sidecar.is_file() else {}
    predictions = {r["id"]: r for r in data.get("observables") or []}
    scored = {r["id"]: r for r in card.get("performance") or []}
    spec_path = _in_tree(repo / "designs", design, "assembly.yaml")
    spec = (yaml.safe_load(spec_path.read_text()) or {}) if spec_path.is_file() else {}
    simulations = {s["id"]: s for s in spec.get("simulations") or []}
    declared = {o["id"]: o for o in spec.get("observables") or []}
    rows = []
    for p in manifest.get("performance") or []:
        pred, score = predictions.get(p["id"], {}), scored.get(p["id"], {})
        simulation = score.get("simulation") or pred.get("simulation") or declared.get(p["id"], {}).get("simulation")
        solver = (
            score.get("solver")
            or pred.get("solver")
            or (data.get("simulations") or {}).get(simulation, {}).get("solver")
            or (card.get("simulations") or {}).get(simulation, {}).get("solver")
            or simulations.get(simulation, {}).get("solver")
        )
        if not solver and p["id"] in declared and not simulation:
            solver = "evaluator"
        row = {
            "split": "development",
            "required": True,
            "z_max": 2.0,
            **p,
            **score,
            "status": score.get("status", "not run"),
            "solver": _solver_name(solver),
            "prediction": score.get("prediction", pred.get("value")),
            "reference": score.get("reference", p.get("value")),
            "u_numerical": score.get("u_numerical", pred.get("u_numerical")),
            "u_meas": score.get("u_meas", p.get("uncertainty")),
            # Resolution belongs to the scored snapshot; a newer handoff must not change an old verdict's basis.
            "resolved": (score if score else pred).get("resolved"),
            "gci": (score if score else pred).get("gci"),
            "unresolved_because": (score if score else pred).get("unresolved_because"),
            "reference_series": references.get(p["id"]),
            "prediction_series": pred.get("series"),
        }
        rows.append(row)
    required = [r for r in rows if r["required"] and r["status"] == "scored"]
    solvers = {
        _solver_name(s.get("solver"))
        for s in (
            *simulations.values(),
            *(data.get("simulations") or {}).values(),
            *(card.get("simulations") or {}).values(),
        )
    }
    solvers.update(r["solver"] for r in rows)
    return {
        "backend": backend,
        "arm": card.get("arm") or arm.get("id"),
        "design": design,
        "scorecard": card,
        "rows": rows,
        "flow": _in_tree(handoff, "flow.html").is_file(),
        "solver": ", ".join(sorted(solvers - {"unknown"})) or "unknown",
        "verdict": card.get("verdict") or "not run",
        "passed": sum(r.get("ok") is True for r in required),
        "scored": len(required),
        "unresolved": sum(r["status"] == "unresolved" for r in rows),
        "scored_at": card.get("scored_at"),
    }


def discover_validation(repo: Path) -> dict[str, Any]:
    """Read publishable manifests, latest scorecards, reference CSVs and handoff sidecars; never local simulation stages."""
    repo = repo.resolve()
    cases = []
    for path, manifest in _validation_manifests(repo):
        manifest = {"id": path.parent.name, **manifest}
        references = {
            p["id"]: _reference_series(path.parent, p) for p in manifest.get("performance") or [] if p.get("series")
        }
        cards: dict[str, tuple[str, str, dict[str, Any]]] = {}
        scorecards = _in_tree(path.parent, "scorecards")
        for cp in sorted(scorecards.glob("*@*-latest.json")):
            _in_tree(scorecards, cp.name)
            arm, backend = cp.name.removesuffix("-latest.json").rsplit("@", 1)
            card = {"arm": arm, **json.loads(cp.read_text())}
            candidate = (card.get("scored_at") or "", cp.name, card)
            if backend not in cards or candidate[:2] > cards[backend][:2]:
                cards[backend] = candidate
        order = list(dict.fromkeys((*BACKENDS, *sorted(cards))))
        runs = [_validation_run(repo, manifest, b, cards[b][2], references) for b in order if b in cards]
        if not runs:
            arms = manifest.get("arms") or [{"id": None, "design": manifest["id"]}]
            backend, arm = next(
                (
                    (b, a)
                    for b in order
                    for a in arms
                    if _in_tree(repo / "results", b, _component(a["design"]), "handoff", "validation.json").is_file()
                ),
                (BACKENDS[0], arms[0]),
            )
            run = _validation_run(repo, manifest, backend, {"arm": arm["id"], "design": arm["design"]}, references)
            run["scorecard"] = {}
            runs = [run]
        cases.append(
            {
                "id": manifest["id"],
                "title": manifest.get("title") or manifest["id"],
                "source": manifest.get("source") or {},
                "intent": manifest.get("intent") or "",
                "runs": runs,
            }
        )
    envelope = _in_tree(repo / "docs", "validation-envelope.json")
    data = json.loads(envelope.read_text()) if envelope.is_file() else {}
    return {"cases": cases, "envelope": data.get("envelope") or [], "generated": data.get("generated")}


def _place(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


@contextmanager
def _site_output(out: Path, repo: Path) -> Iterator[Path]:
    """Build and check beside the current gallery, then install it. Serialize concurrent rebuilds in this directory."""
    if out.is_symlink():
        raise SiteBuildError(f"refusing to replace a symlink: {out}")
    out = out.resolve()
    if out == repo.resolve() or repo.resolve().is_relative_to(out):
        raise SiteBuildError(f"refusing to replace {out}: it contains the repository")
    out.parent.mkdir(parents=True, exist_ok=True)
    directory = os.open(out.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if out.exists() and (not out.is_dir() or (any(out.iterdir()) and not (out / MARKER).is_file())):
            raise SiteBuildError(f"{out} is not empty and holds no previous site build ({MARKER})")
        with TemporaryDirectory(dir=out.parent, prefix=f".{out.name}-") as scratch:
            staging = Path(scratch) / "site"
            staging.mkdir()
            (staging / MARKER).write_text("generated by python -m opencad.site build\n")
            yield staging
            previous = Path(scratch) / "previous"
            if out.exists():
                out.rename(previous)
            try:
                staging.rename(out)
            except OSError:
                if previous.exists():
                    previous.rename(out)
                raise
    finally:
        os.close(directory)


class _ViewerModels(HTMLParser):
    """A presentation can open a reference model first, then switch to the scored model."""

    def __init__(self) -> None:
        super().__init__()
        self.default: list[str] = []
        self.alternates: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag == "model-viewer":
            if name := fields.get("src"):
                self.default.append(name)
            if name := fields.get("data-scored-src"):
                self.alternates.append(name)
        elif tag == "option":
            if (name := fields.get("value")) and name.lower().endswith(".glb"):
                self.alternates.append(name)


def viewer_files(r: Result, name: str) -> list[Path]:
    """The native viewer and its local models, with the initial scene first."""
    html = r.handoff_file("assembly.html")
    if html.is_file():
        models = _ViewerModels()
        models.feed(html.read_text())
        sources = []
        for url in dict.fromkeys([*models.default, *models.alternates]):
            path = unquote(urlsplit(url).path)
            if not path.lower().endswith(".glb"):
                continue
            model = r.handoff_file(path)
            if model.is_file():
                _component(path)
                sources.append(model)
        return [html, *sources]
    glbs = [p for p in r.handoff() if p.suffix == ".glb"]
    glb = next((p for p in glbs if p.stem == name), glbs[0] if glbs else None)
    return [glb] if glb else []


def _hidden_bodies(spec: dict[str, Any]) -> tuple[str, ...]:
    """Cards and native viewers open with physical bodies visible, including derived hardware."""
    return tuple(
        p["name"]
        for p in (spec.get("parts") or [])
        if isinstance(p, dict) and p.get("name") and is_review_volume(p.get("role", "solid"), p.get("display", "physical"))
    )


def _card_input(d: Design) -> tuple[Path, tuple[str, ...]] | None:
    """A machine card renders its viewer GLB without analysis bodies; a part card its preferred print STL."""
    if d.machine:
        glb = next((p for p in viewer_files(d.preferred, d.name) if p.suffix == ".glb"), None)
        return (glb, _hidden_bodies(d.spec)) if glb else None
    stls = [p for p in d.prints() if p.suffix == ".stl"]
    stl = next((p for p in stls if p.stem == d.name), max(stls, key=lambda p: p.stat().st_size) if stls else None)
    return (stl, ()) if stl else None


def _card_mesh(src: str, exclude: tuple[str, ...]):
    import trimesh

    if not src.endswith(".glb"):
        return trimesh.load(src, force="mesh")
    scene = trimesh.load(src, force="scene")
    drop = {f"body:{n}" for n in exclude}
    kept = []
    for node in scene.graph.nodes_geometry:
        transform, name = scene.graph[node]
        geometry = scene.geometry[name]
        if not isinstance(geometry, trimesh.Trimesh):
            continue  # reference scenes can include line outlines
        material = getattr(geometry.visual, "material", None)
        color = getattr(material, "baseColorFactor", None)
        if node in drop or name in drop or getattr(material, "name", None) in drop:
            continue
        if getattr(material, "alphaMode", None) == "BLEND" and color is not None and color[3] == 0:
            continue
        mesh = geometry.copy()
        mesh.apply_transform(transform)
        kept.append(mesh)
    if not kept:
        raise ValueError("no visible triangle geometry for gallery card")
    mesh = trimesh.util.concatenate(kept)
    # GLBs use a Y-up frame; the technical drawing renderer expects Z-up.
    mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    return mesh


def render_card(src: str, out: str, exclude: tuple[str, ...] = ()) -> str:
    """Render visible mesh instances from the initial presentation scene."""
    from PIL import Image

    from opencad.render import _fine, render_view

    m = _card_mesh(src, exclude)
    # subdivision keeps the painter's sort right on long wall triangles; past ~750k faces it costs more than it fixes
    fine = _fine(m, rel_edge=0.01, max_faces=1_500_000) if len(m.faces) < 750_000 else m
    render_view(m, "iso", Path(out), px=900, fine=fine, creases=False)
    im = Image.open(out)
    w, h = im.size
    im.crop((int(w * 0.02) + 3, int(h * 0.02) + 3, int(w * 0.98) - 3, int(h * 0.98) - 3)).save(out)
    return out


def _cards(designs: list[Design], out: Path, cache: Path, jobs: int) -> dict[str, str]:
    """Card image per design: a cached render of committed geometry, so a clean clone builds the same cards."""
    cache.mkdir(parents=True, exist_ok=True)
    todo: dict[str, tuple[Path, Path, tuple[str, ...]]] = {}
    for d in designs:
        chosen = _card_input(d)
        if chosen is None:
            continue
        src, exclude = chosen
        blob = src.read_bytes()
        version = "glb-instances-v2" if src.suffix == ".glb" else CARD_VERSION
        prefix = f"{version}\0{chr(0).join(exclude)}\0".encode() if exclude else version.encode()
        key = hashlib.sha256(prefix + blob).hexdigest()
        card = cache / f"{key}.png"
        if card.is_symlink():
            raise SiteBuildError(f"refusing to use a symlink as a gallery card: {card}")
        todo[d.name] = (src, card, exclude)
    missing = {n: v for n, v in todo.items() if not v[1].exists()}
    with ProcessPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {
            n: pool.submit(render_card, str(src), str(png), exclude) for n, (src, png, exclude) in missing.items()
        }
        failed = {n for n, f in futures.items() if f.exception() is not None}
    cards: dict[str, str] = {}
    for d in designs:
        src = todo[d.name][1] if d.name in todo and d.name not in failed else None
        if src is not None:
            dest = out / "d" / d.name
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / "card.png")
            cards[d.name] = "card.png"
    return cards


def _files(paths: list[Path], dest: Path, rel: str) -> list[dict[str, Any]]:
    for p in paths:
        _place(p, dest / p.name)
    return [
        {"name": p.name, "href": f"{rel}/{p.name}", "kind": p.suffix.lstrip(".").upper(), "bytes": p.stat().st_size}
        for p in paths
    ]


def _viewer(src: list[Path], hd: Path, title: str, hidden: tuple[str, ...]) -> str | None:
    """handoff/viewer.html: the machine's own assembly.html on the vendored model-viewer, or a model-viewer page over the part GLB."""
    for p in src:
        if p.suffix == ".glb":
            _place(p, hd / p.name)
    html = next((p for p in src if p.suffix == ".html"), None)
    if html is not None:
        page = html.read_text().replace(MODEL_VIEWER_CDN, "../../../../assets/model-viewer.min.js")
        (hd / "viewer.html").write_text(page.replace("</head>", t.assembly_viewer_patch(hidden) + "</head>", 1))
        return "handoff/viewer.html"
    glb = next((p for p in src if p.suffix == ".glb"), None)
    if glb is None:
        return None
    (hd / "viewer.html").write_text(t.part_viewer(title, glb.name))
    return "handoff/viewer.html"


def _write_design(d: Design, r: Result, out: Path, cards: dict[str, str], built: str, validation: bool = False) -> None:
    """One backend's page, with that backend's own handoff STEP/STL (and, for a machine, its printable parts' files)."""
    page = out / "d" / d.name / r.backend
    hd = page / "handoff"
    hd.mkdir(parents=True, exist_ok=True)
    viewer = _viewer(viewer_files(r, d.name), hd, d.title, _hidden_bodies(d.spec))
    downloads = _files([p for p in r.handoff() if p.suffix in PRINT_SUFFIXES], hd, "handoff")
    leaves = []
    if d.machine:
        for design, ldir in d.leaf_dirs(r):
            leaf = ldir.name
            fb_path = _in_tree(ldir, "gate_feedback.json")
            lr = Result(r.backend, ldir, json.loads(fb_path.read_text()) if fb_path.is_file() else {})
            prints = [p for p in lr.handoff() if p.suffix in PRINT_SUFFIXES]
            leaves.append(
                {
                    "design": design,
                    "leaf": leaf,
                    "result": lr,
                    "files": _files(prints, page / "parts" / leaf, f"parts/{leaf}"),
                }
            )
    _place(d.spec_path, page / d.spec_path.name)
    props_path = r.handoff_file("properties.json")
    props = json.loads(props_path.read_text()) if props_path.is_file() and not d.machine else {}
    tabs = [(b, d.results[b]) for b in dict.fromkeys((*BACKENDS, *sorted(d.results))) if b in d.results]
    card = "../card.png" if d.name in cards else None
    sidecar = r.handoff_file("validation.json")
    if sidecar.is_file():
        _place(sidecar, hd / sidecar.name)
    flow = r.handoff_file("flow.html")
    if flow.is_file():
        _place(flow, hd / flow.name)
        for name in VIEWER_GLB_RE.findall(flow.read_text()):
            glb = r.handoff_file(name)
            if glb.is_file():
                _place(glb, hd / glb.name)
    map_page = r.handoff_file("map.html")
    if map_page.is_file():
        _place(map_page, hd / map_page.name)
    (page / "index.html").write_text(
        t.design_page(
            d,
            r,
            tabs,
            viewer,
            downloads,
            leaves,
            props,
            card,
            built,
            validation,
            flow=flow.is_file(),
            map_=map_page.is_file(),
        )
    )


def _git_label(repo: Path) -> str:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "an unversioned tree"
    return f"{head}{' with local changes' if dirty else ''}"


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.links += [v for k, v in attrs if v and (
            k in ("href", "src") or (tag == "model-viewer" and k == "data-scored-src")
            or (tag == "option" and k == "value" and v.lower().endswith(".glb"))
        )]


def check_links(out: Path) -> list[str]:
    """Every relative href/src in the built pages resolves to a file inside the output."""
    out = out.resolve()
    bad = []
    for page in out.rglob("*.html"):
        parser = _Links()
        parser.feed(page.read_text())
        for link in parser.links:
            u = urlsplit(link)
            if u.scheme or link.startswith(("#", "//")):
                continue
            path = unquote(u.path)
            target = (out / path.lstrip("/")) if path.startswith("/") else (page.parent / path)
            target = target.resolve()
            if path.endswith("/") or target.is_dir():
                target = target / "index.html"
            if not target.is_relative_to(out) or not target.is_file():
                bad.append(f"{page.relative_to(out)} -> {link}")
    return bad


def build_site(
    repo: Path,
    out: Path,
    *,
    manifest: Path | None = None,
    cache: Path = CARD_CACHE,
    jobs: int = 4,
    require_review: tuple[str, str] | None = None,
) -> list[Design]:
    repo = repo.resolve()
    if workspace.private():
        raise SiteBuildError("the public gallery is unavailable in the private workspace")
    private_roots = {(base / workspace.PRIVATE_NAME).resolve() for base in (workspace.CODE_ROOT, repo)}
    manifest = manifest or _in_tree(repo / "site", "designs.yaml")
    for path in (repo, out, manifest, cache):
        if any(path.resolve().is_relative_to(private_root) for private_root in private_roots):
            raise SiteBuildError(f"public gallery paths cannot point into the private workspace: {path}")
    cache = cache.resolve()
    with _site_output(out, repo) as staging:
        designs = discover(repo, load_overrides(manifest))
        if require_review:
            name, backend = require_review
            result = next((d.results[backend] for d in designs if d.name == name and backend in d.results), None)
            if result is None:
                raise SiteBuildError(
                    f"no public review for {name}/{backend}: check visibility, spec, gates and handoff mesh"
                )
            if not result.feedback.get("gates"):
                raise SiteBuildError(f"{name}/{backend} has no gate results to present")
            model = next((p for p in viewer_files(result, name) if p.suffix == ".glb"), None)
            if model:
                with model.open("rb") as f:
                    header = f.read(12)
                if (
                    header[:8] != b"glTF\x02\x00\x00\x00"
                    or int.from_bytes(header[8:12], "little") != model.stat().st_size
                ):
                    raise SiteBuildError(f"invalid handoff GLB: {model}; check the export and Git LFS checkout")
            elif result.ok:
                raise SiteBuildError(f"{name}/{backend} passed its gates but has no handoff GLB to display")
        if not designs:
            raise SiteBuildError(f"no design under {repo / 'results'} has gate feedback and a handoff mesh")
        _write_site(repo, staging, designs, cache, jobs)
    return designs


def _write_site(repo: Path, out: Path, designs: list[Design], cache: Path, jobs: int) -> None:
    validation = discover_validation(repo)
    assets = out / "assets"
    assets.mkdir()
    (assets / "site.css").write_text(t.CSS)
    _place(_in_tree(STATIC, VIEWER_RUNTIME), assets / VIEWER_RUNTIME)
    built = f"Built from {_git_label(repo)} on {datetime.now(UTC):%d %b %Y %H:%M} UTC"
    cards = _cards(designs, out, cache, jobs)
    for d in designs:
        for r in d.results.values():
            _write_design(d, r, out, cards, built, bool(validation["cases"]))
        (out / "d" / d.name / "index.html").write_text(t.redirect(f"{d.preferred.backend}/"))
    log = _in_tree(repo / "results", "_bakeoff", "published.yaml")
    bakeoffs = list((yaml.safe_load(log.read_text()) or {}).get("entries") or []) if log.is_file() else []
    (out / "bakeoff").mkdir()
    (out / "bakeoff" / "index.html").write_text(t.bakeoff_page(bakeoffs, designs, built, bool(validation["cases"])))
    if validation["cases"]:
        (out / "validation").mkdir()
        (out / "validation" / "index.html").write_text(t.validation_index_page(validation, built))
        for case in validation["cases"]:
            page = out / "validation" / case["id"]
            page.mkdir()
            (page / "index.html").write_text(t.validation_case_page(case, designs, built))
    (out / "index.html").write_text(t.index_page(designs, cards, built, bakeoffs, validation["cases"]))
    (out / "404.html").write_text(t.not_found(bool(validation["cases"])))
    bad = check_links(out)
    if bad:
        raise SiteBuildError("broken links in the built site:\n  " + "\n  ".join(bad[:20]))
