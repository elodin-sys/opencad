"""Stage a serial OpenFOAM laminar cascade using the installed OpenGrid wheel."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

import opengrid

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "cases/synthetic-cascade"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def foam_file(path, header_class, body):
    path.write_text(f"FoamFile {{ version 2.0; format ascii; class {header_class}; "
                    f'object {path.name}; }}\n' + body + "\n")


def field(path, cls, dims, interior, patches):
    common = {"periodic1": "type cyclic;", "periodic2": "type cyclic;",
              "front": "type empty;", "back": "type empty;"}
    blocks = "\n".join(f"{name} {{ {value} }}" for name, value in (patches | common).items())
    foam_file(path, cls, f"dimensions [{dims}];\ninternalField uniform {interior};\n"
              f"boundaryField\n{{\n{blocks}\n}}")


def stage(out, factor, su2_laminar=False):
    out.mkdir(parents=True, exist_ok=False)
    for directory in ("case/0", "case/constant", "case/system"):
        (out / directory).mkdir(parents=True)
    case = out / "case"
    source = FIXTURE / "camber-case.json"
    spec_source = FIXTURE / "mesh-spec.json"
    spec = json.loads(spec_source.read_text())
    spec.update(profile="openfoam", refinement_factor=factor)
    spec["spacing"]["first_layer_rule"] = {"kind": "d32_margin", "margin": 1.25}
    (out / "spec.json").write_text(json.dumps(spec, indent=2) + "\n")
    mesh = opengrid.mesh_section(source.read_text(), json.dumps(spec))
    quality = json.loads(mesh.metadata_json())["quality"]
    if quality["verdict"] not in {"PASS", "PASS_WITH_NOTES"}:
        raise ValueError(f"OpenGrid rejected mesh: {quality['verdict']}")
    poly = case / "constant/polyMesh"
    opengrid.write_section_openfoam(mesh, poly)
    for name in ("fvSchemes", "fvSolution"):
        shutil.copyfile(HERE / name, case / "system" / name)
    field(case / "0/U", "volVectorField", "0 1 -1 0 0 0 0", "(1 0 0)",
          {"inlet": "type fixedValue; value uniform (1 0 0);",
           "outlet": "type inletOutlet; inletValue uniform (0 0 0); value uniform (1 0 0);",
           "blade": "type noSlip;"})
    field(case / "0/p", "volScalarField", "0 2 -2 0 0 0 0", "0",
          {"inlet": "type zeroGradient;", "outlet": "type fixedValue; value uniform 0;",
           "blade": "type zeroGradient;"})
    foam_file(case / "constant/transportProperties", "dictionary", "transportModel Newtonian; nu 0.0004;")
    foam_file(case / "constant/turbulenceProperties", "dictionary", "simulationType laminar;")
    monitors = "\n".join(f"""
{station}Flux {{
    type surfaceFieldValue; libs (fieldFunctionObjects); regionType patch; name {station};
    operation sum; fields (phi); writeFields false; writeControl timeStep;
    writeInterval 1; writePrecision 16; log false;
}}""" for station in ("inlet", "outlet"))
    foam_file(case / "system/controlDict", "dictionary", f"""
application simpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime 650;
deltaT 1; writeControl timeStep; writeInterval 650; purgeWrite 0; writeFormat ascii;
writePrecision 16; writeCompression off; timeFormat general; timePrecision 8;
runTimeModifiable false; functions {{ {monitors} }}""")
    extension = Path(opengrid._opengrid.__file__)
    evidence = {"cells": mesh.cell_count, "mesh": mesh.semantic_sha256, "mesh_quality": quality["verdict"],
                "factor": factor, "input_sha256": sha(source), "template_sha256": sha(spec_source),
                "spec_sha256": sha(out / "spec.json"), "extension_sha256": sha(extension),
                "inputs": {str(p.relative_to(case)): sha(p) for p in sorted(case.rglob("*")) if p.is_file()}}
    if su2_laminar:
        su2 = out / "su2"
        su2.mkdir()
        markers = su2 / "writer.cfg"
        opengrid.write_section_su2(mesh, su2 / "mesh.su2", markers)
        periodic, = (line for line in markers.read_text().splitlines() if line.startswith("MARKER_PERIODIC="))
        (su2 / "run.cfg").write_text((HERE / "laminar.cfg.in").read_text() + periodic + "\n")
        evidence["su2_laminar_inputs"] = {p.name: sha(p) for p in sorted(su2.iterdir())}
    (out / "inputs.json").write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--factor", type=float, required=True, choices=[1., 1.25, 1.5625])
    parser.add_argument("--su2-laminar", action="store_true", help="Also stage the matched incompressible SU2 case on the same grid.")
    args = parser.parse_args()
    stage(args.out, args.factor, args.su2_laminar)
