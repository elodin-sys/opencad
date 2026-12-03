"""Independent rhoSimpleFoam cascade pilot."""

import json

import pytest

from opencad.sim import openfoam_compressible


def test_pilot_case_uses_total_inlet_static_outlet_and_native_periodic_mesh(tmp_path):
    mesh = tmp_path / "source.msh"
    mesh.write_text("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n")
    case = tmp_path / "case"
    info = openfoam_compressible.write_case(
        case, mesh, p0=143_500.0, t0=420.0, p_out=90_405.0, turbulence_pct=1.0, iterations=1200, processes=6,
    )
    assert info["image"] == "opencfd/openfoam-default:2412" and info["processes"] == 6
    assert (case / "ls89-native.msh").read_text() == mesh.read_text()
    p = (case / "0/p").read_text()
    t = (case / "0/T").read_text()
    u = (case / "0/U").read_text()
    assert "type totalPressure; p0 uniform 143500" in p and "outlet { type fixedValue; value uniform 90405" in p
    assert "type totalTemperature; gamma 1.4; T0 uniform 420" in t
    assert "pressureInletOutletVelocity" in u and "bladeWall { type noSlip;" in u
    create = (case / "system/createPatchDict").read_text()
    assert "name cyclic1" in create and "separationVector (0 0.0575 0)" in create and "neighbourPatch cyclic2" in create
    assert "application rhoSimpleFoam" in (case / "system/controlDict").read_text()
    assert "mpirun -np 6 rhoSimpleFoam" in (case / "Allrun").read_text()
    mass_case = tmp_path / "mass-case"
    openfoam_compressible.write_case(
        mass_case, mesh, p0=143_500.0, t0=420.0, p_out=90_405.0, mass_flow_kgs=0.004043,
    )
    assert "massFlowRate 0.004043" in (mass_case / "0/U").read_text()
    assert "inlet { type zeroGradient;" in (mass_case / "0/p").read_text()
    assert "inlet { type fixedValue;" in (mass_case / "0/T").read_text()


def test_pilot_run_uses_the_pinned_image_and_records_runtime(monkeypatch, tmp_path):
    (tmp_path / "system").mkdir()
    (tmp_path / "system/decomposeParDict").write_text("numberOfSubdomains 4; method scotch;\n")
    seen = {}

    def run(image, argv, **kwargs):
        seen.update(image=image, argv=argv, kwargs=kwargs)
        return {"code": 0, "runtime": "container", "seconds": 1.0}

    monkeypatch.setattr(openfoam_compressible.runtime, "run", run)
    monkeypatch.setattr(openfoam_compressible.runtime, "detect", lambda: "container")
    result = openfoam_compressible.run(tmp_path)
    assert result["code"] == 0 and seen["image"] == openfoam_compressible.IMAGE
    assert seen["kwargs"]["cpus"] == 4 and seen["argv"] == ["bash", "/case/Allrun"]
    assert json.loads((tmp_path / "pilot-run.json").read_text())["code"] == 0


def test_unconverged_external_pilot_is_reported_but_never_scored(tmp_path):
    (tmp_path / "log.rhoSimpleFoam").write_text(
        "Time = 2000\nDILUPBiCGStab:  Solving for Ux, Initial residual = 0.0068, Final residual = 1e-5, No Iterations 1\nEnd\n"
    )
    for name, value in (("inletFlux", -0.004043), ("outletFlux", 0.004042)):
        path = tmp_path / "postProcessing" / name / "0" / "surfaceFieldValue.dat"
        path.parent.mkdir(parents=True)
        path.write_text(f"# Time sum(phi)\n2000 {value}\n")
    result = openfoam_compressible.evaluate(tmp_path)
    assert result["status"] == "incomplete" and not result["converged"] and not result["scorable"]
    assert result["iterations"] == 2000 and result["mass_defect"] == pytest.approx(1 / 4043)
