"""Optional, unscored reference scene for an assembly review."""

from __future__ import annotations

import struct
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, Field
from pygltflib import GLTF2

from opencad import workspace
from opencad.review_visibility import VOLUME_OPACITY

REFERENCE_GLB = "reference-scene.glb"


class Layer(BaseModel):
    material: str = Field(min_length=1)
    label: str = Field(min_length=1)
    role: Literal["reference", "volume", "envelope"]
    opacity: float = Field(default=VOLUME_OPACITY, gt=0, lt=1)


class ReferenceScene(BaseModel):
    description: str
    layers: list[Layer] = Field(min_length=1)

    def controls(self) -> str:
        rows = []
        for layer in self.layers:
            reference = layer.role == "reference"
            attributes = 'checked data-original-material' if reference else f'data-opacity="{layer.opacity}"'
            rows.append(f'<label><input type="checkbox" data-material="{escape(layer.material)}" {attributes}> '
                        f'{escape(layer.label)}</label>')
        return (f'<section id="reference-controls"><p>{escape(self.description)}</p>'
                f'<fieldset><legend>Reference layers</legend>{"".join(rows)}</fieldset></section>')


def publish_reference(design: Path, handoff: Path) -> ReferenceScene | None:
    """Only register a portable model whose rendered materials are all declared."""
    target = handoff / REFERENCE_GLB
    workspace.guard_path(target, root=handoff)
    folder = design / "reference" / "review"
    manifest = workspace.guard_path(folder / "scene.json", root=design)
    if not manifest.is_file():
        target.unlink(missing_ok=True)
        return None
    source = workspace.guard_path(folder / "scene.glb", root=design)
    reference = ReferenceScene.model_validate_json(manifest.read_bytes())
    data = source.read_bytes()
    try:
        if len(data) < 20 or struct.unpack_from("<4sII", data) != (b"glTF", 2, len(data)):
            raise ValueError("incomplete GLB 2.0 header")
        model = GLTF2.load_from_bytes(data)
        if not model or not model.asset:
            raise ValueError("missing glTF asset")
    except (ValueError, TypeError, OSError, AttributeError, IndexError, KeyError, struct.error) as exc:
        raise ValueError("Invalid assembly reference GLB") from exc
    if model.asset.version != "2.0" or not model.binary_blob() or model.animations:
        raise ValueError("The assembly reference scene requires a static, self-contained GLB 2.0")
    if any(item.uri and not item.uri.startswith("data:") for item in [*model.buffers, *model.images]):
        raise ValueError("The assembly reference scene has an external asset")
    layers = {layer.material: layer for layer in reference.layers}
    if len(layers) != len(reference.layers) or not any(layer.role == "reference" for layer in layers.values()):
        raise ValueError("The assembly reference scene needs unique layer names and a visible reference layer")
    used = {p.material for mesh in model.meshes for p in mesh.primitives}
    if any(type(i) is not int or not 0 <= i < len(model.materials) for i in used):
        raise ValueError("Every assembly reference mesh must have a registered material")
    if {model.materials[i].name for i in used} != layers.keys():
        raise ValueError("Assembly reference layers must match the material names in scene.glb")
    visible = False
    for i in used:
        material = model.materials[i]
        pbr = material.pbrMetallicRoughness
        rgba = pbr.baseColorFactor if pbr and pbr.baseColorFactor is not None else [1, 1, 1, 1]
        if len(rgba) != 4 or not all(isinstance(v, (float, int)) and 0 <= v <= 1 for v in rgba):
            raise ValueError(f"Invalid baseColorFactor for reference material {material.name}")
        alpha = rgba[3]
        if layers[material.name].role != "reference":
            if material.alphaMode != "BLEND" or alpha != 0:
                raise ValueError(f"Reference volume {material.name} must start hidden (BLEND, alpha 0)")
        elif material.alphaMode == "MASK":
            visible |= alpha >= (material.alphaCutoff if material.alphaCutoff is not None else 0.5)
        else:
            visible |= material.alphaMode != "BLEND" or alpha > 0
    if not visible:
        raise ValueError("The assembly reference scene needs visible reference geometry")
    stream = NamedTemporaryFile(dir=handoff, delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        staged.chmod(source.stat().st_mode & 0o666)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return reference
