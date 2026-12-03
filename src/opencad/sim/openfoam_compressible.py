"""Bounded rhoSimpleFoam cascade pilot on an external native Gmsh mesh."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from opencad.sim import runtime

IMAGE = "opencfd/openfoam-default:2412"


def _write(path: Path, cls: str, obj: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "FoamFile\n{\n    version 2.0;\n    format ascii;\n"
        f"    class {cls};\n    object {obj};\n}}\n{body.strip()}\n",
        encoding="utf-8",
    )


def _patches(inlet: str, outlet: str, blade: str) -> dict[str, dict[str, str]]:
    return {
        "U": {
            inlet: "type pressureInletOutletVelocity; value uniform (50 0 0);",
            outlet: "type inletOutlet; inletValue uniform (0 0 0); value uniform (50 0 0);",
            blade: "type noSlip;",
        },
        "p": {
            inlet: "type totalPressure; p0 uniform {p0}; psi thermo:psi; gamma 1.4; value uniform {p0};",
            outlet: "type fixedValue; value uniform {pout};",
            blade: "type zeroGradient;",
        },
        "T": {
            inlet: "type totalTemperature; gamma 1.4; T0 uniform {t0}; psi thermo:psi; value uniform {t0};",
            outlet: "type inletOutlet; inletValue uniform {t0}; value uniform {t0};",
            blade: "type zeroGradient;",
        },
        "k": {
            inlet: "type fixedValue; value uniform {k};",
            outlet: "type inletOutlet; inletValue uniform {k}; value uniform {k};",
            blade: "type kqRWallFunction; value uniform {k};",
        },
        "omega": {
            inlet: "type fixedValue; value uniform {omega};",
            outlet: "type inletOutlet; inletValue uniform {omega}; value uniform {omega};",
            blade: "type omegaWallFunction; value uniform {omega};",
        },
        "nut": {
            inlet: "type calculated; value uniform 0;",
            outlet: "type calculated; value uniform 0;",
            blade: "type nutkWallFunction; value uniform 0;",
        },
        "alphat": {
            inlet: "type calculated; value uniform 0;",
            outlet: "type calculated; value uniform 0;",
            blade: "type compressible::alphatWallFunction; value uniform 0;",
        },
    }


def write_case(
    root: Path,
    mesh: Path,
    *,
    p0: float,
    t0: float,
    p_out: float,
    mass_flow_kgs: float | None = None,
    turbulence_pct: float = 1.0,
    iterations: int = 3000,
    processes: int = 8,
) -> dict[str, Any]:
    """Write a pressure-driven, adiabatic SST cascade case around a worker-authored native mesh."""

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    mesh_target = root / "ls89-native.msh"
    if mesh.resolve() != mesh_target.resolve():
        mesh_target.write_bytes(Path(mesh).read_bytes())
    speed = 50.0
    k = 1.5 * (turbulence_pct / 100.0 * speed) ** 2
    omega = math.sqrt(k) / (0.09 ** 0.25 * 0.004)
    values = {"p0": p0, "t0": t0, "pout": p_out, "k": k, "omega": omega, "mass": mass_flow_kgs or 0.0,
              "t_static": t0 - speed ** 2 / (2 * 1004.5)}
    patches = _patches("inlet", "outlet", "bladeWall")
    if mass_flow_kgs is not None:
        patches["U"]["inlet"] = "type flowRateInletVelocity; massFlowRate {mass}; rho rho; value uniform (50 0 0);"
        patches["p"]["inlet"] = "type zeroGradient;"
        patches["T"]["inlet"] = "type fixedValue; value uniform {t_static};"
    specs = {
        "U": ("volVectorField", "[0 1 -1 0 0 0 0]", "uniform (50 0 0)"),
        "p": ("volScalarField", "[1 -1 -2 0 0 0 0]", f"uniform {p_out:.9g}"),
        "T": ("volScalarField", "[0 0 0 1 0 0 0]", f"uniform {t0:.9g}"),
        "k": ("volScalarField", "[0 2 -2 0 0 0 0]", f"uniform {k:.9g}"),
        "omega": ("volScalarField", "[0 0 -1 0 0 0 0]", f"uniform {omega:.9g}"),
        "nut": ("volScalarField", "[0 2 -1 0 0 0 0]", "uniform 0"),
        "alphat": ("volScalarField", "[1 -1 -1 0 0 0 0]", "uniform 0"),
    }
    for field, (cls, dimensions, internal) in specs.items():
        rows = "\n".join(f"    {name} {{ {text.format(**values)} }}" for name, text in patches[field].items())
        _write(
            root / "0" / field,
            cls,
            field,
            f"dimensions {dimensions};\ninternalField {internal};\nboundaryField {{\n{rows}\n"
            '    cyclic1 { type cyclic; neighbourPatch cyclic2; }\n'
            '    cyclic2 { type cyclic; neighbourPatch cyclic1; }\n'
            '    frontEmpty { type empty; }\n    backEmpty { type empty; }\n}',
        )
    _write(
        root / "constant" / "thermophysicalProperties",
        "dictionary",
        "thermophysicalProperties",
        """
thermoType { type hePsiThermo; mixture pureMixture; transport const; thermo hConst;
             equationOfState perfectGas; specie specie; energy sensibleInternalEnergy; }
mixture
{
    specie { molWeight 28.965; }
    thermodynamics { Cp 1004.5; Hf 0; }
    transport { mu 1.846e-05; Pr 0.72; }
}
""",
    )
    _write(
        root / "constant" / "turbulenceProperties",
        "dictionary",
        "turbulenceProperties",
        "simulationType RAS;\nRAS { RASModel kOmegaSST; turbulence on; printCoeffs on; }",
    )
    _write(
        root / "system" / "createPatchDict",
        "dictionary",
        "createPatchDict",
        """
pointSync false;
patches
(
  { name cyclic1; patchInfo { type cyclic; neighbourPatch cyclic2; transform translational;
      separationVector (0 0.0575 0); matchTolerance 1e-4; } constructFrom patches; patches (periodic1); }
  { name cyclic2; patchInfo { type cyclic; neighbourPatch cyclic1; transform translational;
      separationVector (0 -0.0575 0); matchTolerance 1e-4; } constructFrom patches; patches (periodic2); }
  { name frontEmpty; patchInfo { type empty; } constructFrom patches; patches (front); }
  { name backEmpty; patchInfo { type empty; } constructFrom patches; patches (back); }
  { name bladeWall; patchInfo { type wall; } constructFrom patches; patches (blade); }
);
""",
    )
    _write(
        root / "system" / "controlDict",
        "dictionary",
        "controlDict",
        f"""
application rhoSimpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime {iterations}; deltaT 1;
writeControl timeStep; writeInterval 500; purgeWrite 2; writeFormat binary; writePrecision 8; runTimeModifiable false;
functions
{{
  MachNo {{ type MachNo; libs (fieldFunctionObjects); executeControl writeTime; writeControl writeTime; }}
  inletFlux {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 20;
    log false; writeFields false; regionType patch; name inlet; operation sum; fields (phi); }}
  outletFlux {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 20;
    log false; writeFields false; regionType patch; name outlet; operation sum; fields (phi); }}
  inletState {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 20;
    log false; writeFields false; regionType patch; name inlet; operation areaAverage; fields (p T); }}
  outletState {{ type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 20;
    log false; writeFields false; regionType patch; name outlet; operation areaAverage; fields (p T); }}
  bladePressure {{ type surfaces; libs (sampling); writeControl writeTime; surfaceFormat raw; fields (p);
    surfaces {{ blade {{ type patch; patches (bladeWall); interpolate false; triangulate false; }} }} }}
}}
""",
    )
    _write(
        root / "system" / "fvSchemes",
        "dictionary",
        "fvSchemes",
        """
ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; limited cellLimited Gauss linear 1;
              grad(U) $limited; grad(k) $limited; grad(omega) $limited; }
divSchemes { default none; div(phi,U) bounded Gauss upwind;
 energy bounded Gauss upwind; div(phi,e) $energy; div(phi,K) $energy; div(phi,Ekp) $energy;
 turbulence bounded Gauss upwind; div(phi,k) $turbulence; div(phi,omega) $turbulence;
 div(phid,p) Gauss upwind; div((phi|interpolate(rho)),p) bounded Gauss upwind;
 div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default linear; }
snGradSchemes { default corrected; }
wallDist { method meshWave; }
""",
    )
    _write(
        root / "system" / "fvSolution",
        "dictionary",
        "fvSolution",
        """
solvers
{
  p { solver GAMG; smoother GaussSeidel; tolerance 1e-7; relTol 0.01; }
  "(U|k|omega|e)" { solver PBiCGStab; preconditioner DILU; tolerance 1e-7; relTol 0.05; }
}
SIMPLE { residualControl { p 1e-5; U 1e-5; "(k|omega|e)" 1e-5; }
         nNonOrthogonalCorrectors 1; pMinFactor 0.1; pMaxFactor 2; }
relaxationFactors { fields { p 0.2; rho 0.01; } equations { U 0.1; e 0.2; "(k|omega)" 0.3; } }
""",
    )
    _write(root / "system" / "decomposeParDict", "dictionary", "decomposeParDict",
           f"numberOfSubdomains {processes}; method scotch;")
    (root / "Allrun").write_text(
        """#!/bin/bash
source /usr/lib/openfoam/openfoam2412/etc/bashrc
set -e
cd /case
export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
rm -rf constant/polyMesh processor[0-9]* [1-9]* postProcessing
gmshToFoam ls89-native.msh > log.gmshToFoam 2>&1
createPatch -overwrite > log.createPatch 2>&1
checkMesh > log.checkMesh 2>&1
decomposePar -force > log.decomposePar 2>&1
mpirun -np __PROCS__ rhoSimpleFoam -parallel > log.rhoSimpleFoam 2>&1
reconstructPar -latestTime > log.reconstructPar 2>&1
""".replace("__PROCS__", str(processes)),
        encoding="utf-8",
    )
    return {"image": IMAGE, "p0_pa": p0, "t0_k": t0, "p_out_pa": p_out, "mass_flow_kgs": mass_flow_kgs,
            "iterations": iterations, "processes": processes}


def run(root: Path, *, timeout_s: float = 7200, memory: str = "24G") -> dict[str, Any]:
    root = Path(root)
    result = runtime.run(
        IMAGE,
        ["bash", "/case/Allrun"],
        mounts={root: "/case"},
        workdir="/case",
        rt=runtime.detect(),
        cpus=int(re.search(r"numberOfSubdomains +(\d+)", (root / "system/decomposeParDict").read_text()).group(1)),
        memory=memory,
        timeout=timeout_s,
        log=root / "log.container",
    )
    (root / "pilot-run.json").write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    return result


def _last_table(path: Path) -> list[float]:
    rows = []
    for line in path.read_text(errors="replace").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            try:
                rows.append([float(value) for value in line.split()])
            except ValueError:
                pass
    return rows[-1] if rows else []


def evaluate(root: Path) -> dict[str, Any]:
    """External evidence only; an unconverged pilot never becomes a prediction."""

    root = Path(root)
    log = (root / "log.rhoSimpleFoam").read_text(errors="replace")
    iterations = [int(value) for value in re.findall(r"^Time = (\d+)", log, flags=re.MULTILINE)]
    residuals = {}
    for field in ("Ux", "Uy", "e", "p", "omega", "k"):
        found = re.findall(rf"Solving for {field}, Initial residual = ([0-9.eE+-]+)", log)
        if found:
            residuals[field] = float(found[-1])
    inlet = _last_table(root / "postProcessing/inletFlux/0/surfaceFieldValue.dat")
    outlet = _last_table(root / "postProcessing/outletFlux/0/surfaceFieldValue.dat")
    mi, mo = (abs(inlet[-1]), abs(outlet[-1])) if inlet and outlet else (None, None)
    defect = abs(mi - mo) / mi if mi and mo is not None else None
    converged = "convergence criteria satisfied" in log
    result = {
        "status": "ok" if converged and defect is not None and defect <= 0.001 else "incomplete",
        "iterations": max(iterations, default=0),
        "converged": converged,
        "final_initial_residuals": residuals,
        "mass_flow_in_kgs": mi,
        "mass_flow_out_kgs": mo,
        "mass_defect": defect,
        "reason": None if converged else "rhoSimpleFoam reached its declared iteration bound without residual convergence",
        "scorable": False,
    }
    (root / "pilot-evaluation.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
