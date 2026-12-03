"""Prepare a full-annulus OpenFOAM mesh on the Azure worker."""

import json
from pathlib import Path


def copy_machine(source, output, transfer_file):
    spec = json.loads(source.read_text(encoding="utf-8"))
    for row in spec["rows"]:
        relative = Path(row["case"]["path"])
        path = (source.parent / relative).resolve(strict=True)
        if relative.is_absolute() or ".." in relative.parts or not path.is_relative_to(source.parent):
            raise ValueError("Azure sliding row recipe must be relative to the machine recipe")
        transfer_file(path, output / "azure-sliding" / relative, max_bytes=16 * 1024 * 1024)
    transfer_file(source, output / "azure-sliding/machine-input.json", max_bytes=1024 * 1024)
    return "azure-sliding/machine-input.json"


def build_sliding(source, root, sim):
    import opengrid

    recipe = source.read_text(encoding="utf-8")
    for level in sim.levels():
        destination = root / level.label
        destination.mkdir(parents=True)
        record = opengrid.mesh_machine(recipe, str(source.parent), str(destination), factor=level.factor)
        if not (destination / "constant/polyMesh/faces").is_file():
            raise ValueError("The Azure MachineSpec did not generate an OpenFOAM mesh")
        (destination / "machine.json").write_text(record, encoding="utf-8")
    sim.settings["sliding_mesh"] = str(root / "{level}/constant/polyMesh")
    sim.settings["machine_record"] = str(root / "{level}/machine.json")
