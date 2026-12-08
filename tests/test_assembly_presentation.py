"""A reference scene is optional, portable, and visually distinct from the scored CAD."""

import json
import struct
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
import trimesh

from opencad import workspace
from opencad.assembly import viz
from opencad.assembly.presentation import REFERENCE_GLB, publish_reference
from opencad.review_visibility import VOLUME_OPACITY
from opencad.schemas import AssemblyPart
from opencad.site import VIEWER_RUNTIME
from opencad.truth.assembly_viz import _paint


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "CODE_ROOT", tmp_path)
    monkeypatch.setenv("OPENCAD_WORKSPACE", "ocad")
    design = tmp_path / "ocad/designs/fixture"
    folder = design / "reference/review"
    handoff = tmp_path / "ocad/results/build123d/fixture/handoff"
    folder.mkdir(parents=True)
    handoff.mkdir(parents=True)
    layers = [
        {"material": "finish", "label": "Tinted housing", "role": "reference"},
        {"material": "air", "label": "Air <volume>", "role": "volume"},
        {"material": "bounds", "label": "Envelope", "role": "envelope", "opacity": 0.12},
    ]
    model = trimesh.Scene()
    for layer in layers:
        name = layer["material"]
        alpha = 180 if layer["role"] == "reference" else 0
        mesh = _paint(trimesh.creation.box(), (80, 120, 160, alpha), name)
        model.add_geometry(mesh, geom_name=name, node_name=name)
    source = folder / "scene.glb"
    source.write_bytes(model.export(file_type="glb"))
    manifest = folder / "scene.json"
    manifest.write_text(json.dumps({"description": "Illustrative reference", "layers": layers}))
    return SimpleNamespace(design=design, handoff=handoff, manifest=manifest, source=source)


def _modify_glb(path, change):
    """Edit just the JSON chunk, retaining actual embedded mesh bytes and no external files."""
    original = path.read_bytes()
    json_size = struct.unpack_from("<I", original, 12)[0]
    document = json.loads(original[20 : 20 + json_size])
    change(document)
    encoded = json.dumps(document).encode()
    encoded += b" " * (-len(encoded) % 4)
    tail = original[20 + json_size :]
    path.write_bytes(
        struct.pack("<4sIII4s", b"glTF", 2, 20 + len(encoded) + len(tail), len(encoded), b"JSON") + encoded + tail
    )


class _ViewerTags(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.tags = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def all(self, name):
        return [attrs for tag, attrs in self.tags if tag == name]


def _page(scene, **options):
    contract = SimpleNamespace(intent="Measured housing", parts=[AssemblyPart(name="housing", design="housing")])
    actx = SimpleNamespace(name="fixture", contract=contract)
    return viz.write_html(
        scene.handoff / "assembly.html", actx, "assembly-clips.glb", ["explode"], {"ok": True}, {}, **options
    ).read_text()


def test_reference_and_scored_views_share_a_portable_handoff(scene):
    reference = publish_reference(scene.design, scene.handoff)
    assert (scene.handoff / REFERENCE_GLB).read_bytes() == scene.source.read_bytes()
    page = _page(scene, reference=reference)
    tags = _ViewerTags(page)
    (viewer,) = tags.all("model-viewer")
    assert viewer["src"] == REFERENCE_GLB and viewer["data-scored-src"] == "assembly-clips.glb"
    assert {REFERENCE_GLB, "assembly-clips.glb"}.issubset(option["value"] for option in tags.all("option"))
    assert any(script.get("src") == VIEWER_RUNTIME for script in tags.all("script"))
    assert (scene.handoff / VIEWER_RUNTIME).is_file() and "https://" not in page
    controls = {cb["data-material"]: cb for cb in tags.all("input") if "data-material" in cb}
    assert "checked" in controls["finish"] and "data-original-material" in controls["finish"]
    for name, opacity in [("air", VOLUME_OPACITY), ("bounds", 0.12)]:
        assert "checked" not in controls[name] and float(controls[name]["data-opacity"]) == opacity
    assert "Air &lt;volume&gt;" in page


def test_absent_manifest_removes_an_older_scene_and_keeps_the_scored_view(scene):
    publish_reference(scene.design, scene.handoff)
    scene.manifest.unlink()
    assert publish_reference(scene.design, scene.handoff) is None
    assert not (scene.handoff / REFERENCE_GLB).exists()
    (viewer,) = _ViewerTags(_page(scene)).all("model-viewer")
    assert viewer["src"] == "assembly-clips.glb" and "data-scored-src" not in viewer


def test_missing_asset_and_invalid_manifest(scene):
    scene.source.unlink()
    with pytest.raises(FileNotFoundError):
        publish_reference(scene.design, scene.handoff)
    scene.manifest.write_text("{")
    with pytest.raises(ValueError):
        publish_reference(scene.design, scene.handoff)
    assert not (scene.handoff / REFERENCE_GLB).exists()


@pytest.mark.parametrize("data", [b"", b"glTF", struct.pack("<4sII", b"glTF", 2, 12)])
def test_invalid_glb_can_be_reported_while_scored_cad_remains_available(scene, data):
    scene.source.write_bytes(data)
    with pytest.raises(ValueError) as failure:
        publish_reference(scene.design, scene.handoff)
    page = _page(scene, reference_error=str(failure.value))
    assert "Reference scene unavailable" in page and "assembly-clips.glb" in page
    assert not (scene.handoff / REFERENCE_GLB).exists()


@pytest.mark.parametrize(
    "change",
    [
        lambda doc: doc["buffers"][0].update(uri="external.bin"),
        lambda doc: doc.update(images=[{"uri": "external.png"}]),
        lambda doc: doc.update(animations=[{"channels": [], "samplers": []}]),
        lambda doc: doc["meshes"][0]["primitives"][0].update(material=99),
        lambda doc: doc["materials"][0].update(name="unregistered"),
    ],
)
def test_nonportable_or_undeclared_materials_are_rejected(scene, change):
    _modify_glb(scene.source, change)
    with pytest.raises(ValueError):
        publish_reference(scene.design, scene.handoff)
    assert not (scene.handoff / REFERENCE_GLB).exists()


@pytest.mark.parametrize("rgba", [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3, 1.5]])
def test_malformed_base_color_is_rejected_by_reference_validation(scene, rgba):
    _modify_glb(scene.source, lambda doc: doc["materials"][0]["pbrMetallicRoughness"].update(baseColorFactor=rgba))
    with pytest.raises(ValueError):
        publish_reference(scene.design, scene.handoff)


@pytest.mark.parametrize(
    "material, mode, alpha", [("air", "OPAQUE", 0), ("bounds", "BLEND", 1), ("finish", "BLEND", 0)]
)
def test_default_view_shows_reference_geometry_and_hides_all_volumes(scene, material, mode, alpha):
    def set_style(document):
        item = next(m for m in document["materials"] if m["name"] == material)
        item["alphaMode"] = mode
        item["pbrMetallicRoughness"]["baseColorFactor"][3] = alpha

    _modify_glb(scene.source, set_style)
    with pytest.raises(ValueError):
        publish_reference(scene.design, scene.handoff)


@pytest.mark.parametrize("path_name", ["source", "manifest", "target"])
def test_reference_files_cannot_cross_the_private_workspace_boundary(scene, tmp_path, path_name):
    path = scene.handoff / REFERENCE_GLB if path_name == "target" else getattr(scene, path_name)
    outside = tmp_path / path.name
    if path.exists():
        path.rename(outside)
    else:
        outside.write_bytes(b"unchanged")
    before = outside.read_bytes()
    path.symlink_to(outside)
    with pytest.raises(workspace.WorkspaceError):
        publish_reference(scene.design, scene.handoff)
    assert outside.read_bytes() == before
